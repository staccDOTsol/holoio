"""Global hop, Merkle trace, and intake drift checks (SPEC v0.10-v0.12).

Implements the three §16 scaling fixes:
  1. Client global hop on pooled layer-0 prompt embeddings (O(P*d)), scoring
     family centroids O(sqrt(E)*d), then pooled prototypes only for the chosen
     families.  Full per-layer prototypes live only on nodes (not here).
  2. Per-token, per-layer picks as deterministic CBOR (RFC 8949 §4.2) Merkle
     leaves; receipt carries the root only; open paths are O(log(T*L)).
  3. Intake drift check using an ANN prototype index + fixed random sample,
     O(E log E) index build and O(log E) lookup, plus O(k log k) canonical
     median check per expert.

Only stdlib + NumPy are used.  Everything is deterministic and offline; this
module produces offline simulation evidence, never live-gate evidence.
"""

from __future__ import annotations

import bisect
import hashlib
import math
import random
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence

import numpy as np


# ---------------------------------------------------------------------------
# Deterministic CBOR (RFC 8949 §4.2 core deterministic encoding)
# ---------------------------------------------------------------------------

def _cbor_head(major: int, arg: int) -> bytes:
    if arg < 0 or major < 0 or major > 7:
        raise ValueError(f"invalid CBOR head major={major} arg={arg}")
    if arg < 24:
        return bytes([(major << 5) | arg])
    if arg < 1 << 8:
        return bytes([(major << 5) | 24, arg])
    if arg < 1 << 16:
        return bytes([(major << 5) | 25]) + arg.to_bytes(2, "big")
    if arg < 1 << 32:
        return bytes([(major << 5) | 26]) + arg.to_bytes(4, "big")
    if arg < 1 << 64:
        return bytes([(major << 5) | 27]) + arg.to_bytes(8, "big")
    raise ValueError("integer too large for CBOR")


def cbor_encode(obj: Any) -> bytes:
    """Encode a Python value using RFC 8949 §4.2 core deterministic CBOR.

    Supported types: None/bool/int/bytes/str/list/tuple/dict.  Floats are
    rejected so canonical trace bytes never depend on platform float formatting.
    Map keys are sorted by their deterministic encoded bytes (bytewise
    lexicographic), which for text keys is length-first then bytewise.
    """
    if obj is None:
        return b"\xf6"
    if obj is True:
        return b"\xf5"
    if obj is False:
        return b"\xf4"
    if isinstance(obj, (bool, np.bool_)):
        return b"\xf5" if bool(obj) else b"\xf4"
    if isinstance(obj, (int, np.integer)):
        value = int(obj)
        if value >= 0:
            return _cbor_head(0, value)
        return _cbor_head(1, -1 - value)
    if isinstance(obj, (bytes, bytearray, memoryview)):
        raw = bytes(obj)
        return _cbor_head(2, len(raw)) + raw
    if isinstance(obj, str):
        raw = obj.encode("utf-8")
        return _cbor_head(3, len(raw)) + raw
    if isinstance(obj, (list, tuple)):
        parts = [_cbor_head(4, len(obj))]
        parts.extend(cbor_encode(item) for item in obj)
        return b"".join(parts)
    if isinstance(obj, Mapping):
        encoded_items = []
        for key, value in obj.items():
            ek = cbor_encode(key)
            ev = cbor_encode(value)
            encoded_items.append((ek, ev))
        encoded_items.sort(key=lambda pair: pair[0])
        parts = [_cbor_head(5, len(encoded_items))]
        for ek, ev in encoded_items:
            parts.append(ek)
            parts.append(ev)
        return b"".join(parts)
    if isinstance(obj, float):
        raise TypeError("floats are not allowed in canonical trace CBOR")
    raise TypeError(f"unsupported CBOR type: {type(obj)!r}")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _seed_repr(seed: Any) -> Any:
    """Normalise a routing seed into a CBOR-encodable value."""
    if isinstance(seed, (bool, np.bool_)):
        return str(bool(seed)).lower()
    if isinstance(seed, (int, np.integer)):
        return int(seed)
    if isinstance(seed, bytes):
        return bytes(seed)
    if isinstance(seed, str):
        return seed
    return str(seed)


def _require_int(name: str, value: Any, *, minimum: int | None = None) -> int:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)):
        raise ValueError(f"{name} must be an int")
    out = int(value)
    if minimum is not None and out < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return out


# ---------------------------------------------------------------------------
# Fixed-point int16 cosine and layer-0 pooling
# ---------------------------------------------------------------------------

def normalize_to_int16(vector: Any) -> np.ndarray:
    """L2-normalise a vector and quantise to int16 fixed point (scale 32767)."""
    arr = np.asarray(vector, dtype=np.float64)
    if arr.ndim != 1 or arr.size == 0:
        raise ValueError("vector must be non-empty 1-D")
    if not np.all(np.isfinite(arr)):
        raise ValueError("vector contains non-finite values")
    norm = float(np.sqrt(np.dot(arr, arr)))
    if norm == 0.0:
        return np.zeros(arr.shape[0], dtype=np.int16)
    scaled = np.rint(arr / norm * 32767.0)
    scaled = np.clip(scaled, -32767.0, 32767.0)
    return scaled.astype(np.int16)


def _round_div_signed(numer: int, denom: int) -> int:
    if numer >= 0:
        return (numer + denom // 2) // denom
    return -(((-numer) + denom // 2) // denom)


def int16_cosine(q_scaled: np.ndarray, v_scaled: np.ndarray) -> int:
    """Deterministic int16 cosine score from two L2-normalised int16 vectors.

    Uses exact integer arithmetic so two clients on different kernels cannot
    disagree on near-ties (SPEC §2.3).  Result is in [-32767, 32767].
    """
    q = np.asarray(q_scaled, dtype=np.int64).reshape(-1)
    v = np.asarray(v_scaled, dtype=np.int64).reshape(-1)
    if q.shape != v.shape:
        raise ValueError(f"vector shape mismatch: {q.shape} vs {v.shape}")
    dot = int(np.dot(q, v))
    score = _round_div_signed(dot, 32767)
    if score > 32767:
        score = 32767
    elif score < -32767:
        score = -32767
    return score


def pool_layer0_embeddings(prompt_embeddings: Any) -> np.ndarray:
    """Mean-pool P layer-0 prompt vectors in O(P*d), no base model run."""
    arr = np.asarray(prompt_embeddings, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    if arr.ndim != 2 or arr.shape[0] == 0 or arr.shape[1] == 0:
        raise ValueError("prompt_embeddings must have shape (P, d), P>0, d>0")
    if not np.all(np.isfinite(arr)):
        raise ValueError("prompt_embeddings contains non-finite values")
    return arr.mean(axis=0)


def pool_layer0_tokens(token_ids: Sequence[int], embedding_matrix: Any) -> np.ndarray:
    """Gather layer-0 embeddings for prompt token ids and mean-pool them.

    This is a table lookup over the prompt prefix only, not a base-model
    forward pass; cost is O(P*d).
    """
    mat = np.asarray(embedding_matrix, dtype=np.float64)
    if mat.ndim != 2 or mat.shape[0] == 0 or mat.shape[1] == 0:
        raise ValueError("embedding_matrix must have shape (vocab, d)")
    if not np.all(np.isfinite(mat)):
        raise ValueError("embedding_matrix contains non-finite values")
    ids = [_require_int("token_id", t, minimum=0) for t in token_ids]
    if not ids:
        raise ValueError("token_ids must be non-empty")
    if any(t >= mat.shape[0] for t in ids):
        raise ValueError("token_id out of vocabulary range")
    return mat[np.asarray(ids, dtype=np.int64)].mean(axis=0)


# ---------------------------------------------------------------------------
# Manifest (thin client data) and node layer prototypes
# ---------------------------------------------------------------------------

def _validate_int16_vector(vector: Any, dim: int) -> np.ndarray:
    arr = np.asarray(vector)
    if arr.ndim != 1 or arr.shape[0] != dim:
        raise ValueError(f"vector must have shape ({dim},), got {arr.shape}")
    if arr.dtype == np.int16:
        return arr.copy()
    if np.issubdtype(arr.dtype, np.integer):
        vals = arr.astype(np.int64)
        if np.any(vals < -32768) or np.any(vals > 32767):
            raise ValueError("int16 vector values out of range")
        return vals.astype(np.int16)
    arrf = arr.astype(np.float64)
    if not np.all(np.isfinite(arrf)):
        raise ValueError("vector contains non-finite values")
    if np.any(arrf < -32768.0) or np.any(arrf > 32767.0):
        raise ValueError("vector values out of int16 range")
    return np.rint(arrf).astype(np.int16)


@dataclass
class GlobalHopManifest:
    """Slot-pinned manifest metadata for the client global hop.

    Holds only condensed layer-0 artifacts: one centroid per family and one
    pooled layer-0 prototype per expert.  Per-layer prototypes are NOT part of
    this object (nodes keep a separate ``NodeLayerPrototypeStore``).
    """

    slot: int
    pool: str
    f_version: str
    dim: int
    family_centroids: dict[str, np.ndarray]
    family_members: dict[str, tuple[str, ...]]
    expert_nodes: dict[str, tuple[str, ...]]
    expert_prototypes: dict[str, np.ndarray]
    node_rtt_ms: dict[str, float] = field(default_factory=dict)
    _digest: str | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self.slot = _require_int("slot", self.slot, minimum=0)
        if not isinstance(self.pool, str) or not self.pool:
            raise ValueError("pool must be a non-empty string")
        if not isinstance(self.f_version, str) or not self.f_version:
            raise ValueError("f_version must be a non-empty string")
        self.dim = _require_int("dim", self.dim, minimum=1)
        if set(self.family_centroids) != set(self.family_members):
            raise ValueError("family_centroids and family_members keys must match")
        if not self.family_members:
            raise ValueError("manifest has no families")
        centroids: dict[str, np.ndarray] = {}
        members: dict[str, tuple[str, ...]] = {}
        seen_experts: set[str] = set()
        for fid, raw_centroid in self.family_centroids.items():
            if not isinstance(fid, str) or not fid:
                raise ValueError("family id must be a non-empty string")
            centroids[fid] = _validate_int16_vector(raw_centroid, self.dim)
            fam_members = tuple(self.family_members[fid])
            if not fam_members:
                raise ValueError(f"family {fid} has no members")
            for eid in fam_members:
                if not isinstance(eid, str) or not eid:
                    raise ValueError("expert hash must be a non-empty string")
                if eid in seen_experts:
                    raise ValueError(f"expert {eid} appears in multiple families")
                if eid not in self.expert_nodes or eid not in self.expert_prototypes:
                    raise ValueError(f"expert {eid} missing metadata/prototype")
                seen_experts.add(eid)
            members[fid] = fam_members
        if seen_experts != set(self.expert_nodes) or seen_experts != set(self.expert_prototypes):
            raise ValueError("family membership must cover all experts exactly once")
        self.family_centroids = centroids
        self.family_members = members
        nodes: dict[str, tuple[str, ...]] = {}
        for eid, raw_nodes in self.expert_nodes.items():
            node_tuple = tuple(raw_nodes)
            if not node_tuple:
                raise ValueError(f"expert {eid} has no node assignment")
            if any(not isinstance(n, str) or not n for n in node_tuple):
                raise ValueError("node ids must be non-empty strings")
            nodes[eid] = node_tuple
        self.expert_nodes = nodes
        protos: dict[str, np.ndarray] = {}
        for eid, raw_proto in self.expert_prototypes.items():
            protos[eid] = _validate_int16_vector(raw_proto, self.dim)
        self.expert_prototypes = protos
        rtt: dict[str, float] = {}
        all_nodes = sorted({n for ns in nodes.values() for n in ns})
        for n in all_nodes:
            value = float(self.node_rtt_ms.get(n, 0.0))
            if not math.isfinite(value) or value < 0.0:
                raise ValueError(f"invalid RTT for node {n}")
            rtt[n] = value
        self.node_rtt_ms = rtt

    @property
    def n_experts(self) -> int:
        return len(self.expert_prototypes)

    @property
    def n_families(self) -> int:
        return len(self.family_members)

    def manifest_digest(self) -> str:
        if self._digest is None:
            payload = {
                "slot": self.slot,
                "pool": self.pool,
                "f_version": self.f_version,
                "dim": self.dim,
                "families": {
                    fid: {
                        "centroid": self.family_centroids[fid].astype(">i2").tobytes(),
                        "members": list(self.family_members[fid]),
                    }
                    for fid in sorted(self.family_members)
                },
                "experts": {
                    eid: {
                        "nodes": list(self.expert_nodes[eid]),
                        "prototype": self.expert_prototypes[eid].astype(">i2").tobytes(),
                    }
                    for eid in sorted(self.expert_prototypes)
                },
                "node_rtt_ms": {n: str(r) for n, r in sorted(self.node_rtt_ms.items())},
            }
            self._digest = sha256_hex(cbor_encode(payload))
        return self._digest

    def fetch_centroids(self) -> dict[str, np.ndarray]:
        """Family centroid table, O(sqrt(E)*d) for a square-root family split."""
        return dict(self.family_centroids)

    def fetch_family_prototypes(self, family_id: str) -> dict[str, np.ndarray]:
        """Pooled layer-0 prototypes for one family only."""
        if family_id not in self.family_members:
            raise KeyError(family_id)
        return {eid: self.expert_prototypes[eid] for eid in self.family_members[family_id]}

    def per_layer_prototype_count(self) -> int:
        """A thin client manifest intentionally ships zero per-layer prototypes."""
        return 0


@dataclass
class NodeLayerPrototypeStore:
    """Full per-layer Arrow prototypes, held on serving nodes only."""

    expert_hashes: tuple[str, ...]
    layers: int
    dim: int
    per_layer: dict[str, dict[int, np.ndarray]] = field(default_factory=dict)

    def add_expert(self, expert_hash: str, layer_prototypes: Mapping[int, Any]) -> None:
        if expert_hash not in self.expert_hashes:
            raise ValueError("unknown expert")
        if set(int(k) for k in layer_prototypes) != set(range(self.layers)):
            raise ValueError("node store needs one prototype per layer")
        self.per_layer[expert_hash] = {
            int(layer): _validate_int16_vector(vec, self.dim)
            for layer, vec in layer_prototypes.items()
        }

    def vector_count(self) -> int:
        return sum(len(layers) for layers in self.per_layer.values())

    def bytes_estimate(self) -> int:
        return self.vector_count() * self.dim * 2


class ThinClientCache:
    """Client-side cache: only centroids + chosen-family pooled prototypes."""

    def __init__(self) -> None:
        self.centroids: dict[str, np.ndarray] | None = None
        self.family_prototypes: dict[str, dict[str, np.ndarray]] = {}
        self.bytes_fetched = 0
        self.centroid_vectors_fetched = 0
        self.expert_vectors_fetched = 0
        self.families_fetched: list[str] = []
        self.family_centroid_evals = 0
        self.expert_prototype_evals = 0

    def get_centroids(self, manifest: GlobalHopManifest) -> dict[str, np.ndarray]:
        if self.centroids is None:
            self.centroids = manifest.fetch_centroids()
            n = len(self.centroids)
            self.centroid_vectors_fetched += n
            self.bytes_fetched += n * manifest.dim * 2
        return self.centroids

    def get_family(self, manifest: GlobalHopManifest, family_id: str) -> dict[str, np.ndarray]:
        if family_id not in self.family_prototypes:
            protos = manifest.fetch_family_prototypes(family_id)
            self.family_prototypes[family_id] = protos
            self.families_fetched.append(family_id)
            self.expert_vectors_fetched += len(protos)
            self.bytes_fetched += len(protos) * manifest.dim * 2
        return self.family_prototypes[family_id]

    def vectors_held(self) -> int:
        centroid_count = 0 if self.centroids is None else len(self.centroids)
        return centroid_count + sum(len(p) for p in self.family_prototypes.values())


@dataclass(frozen=True)
class GlobalHopResult:
    slot: int
    pool: str
    f_version: str
    seed: Any
    query_digest: str
    prompt_tokens: int
    family_scores: dict[str, int]
    selected_families: tuple[str, ...]
    candidate_scores: dict[str, int]
    node_id: str
    node_values_milli: dict[str, int]
    expert_set: tuple[str, ...]
    expert_scores: dict[str, int]
    route_digest: str
    stats: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "slot": self.slot,
            "pool": self.pool,
            "f_version": self.f_version,
            "seed": self.seed if isinstance(self.seed, (int, str)) else repr(self.seed),
            "query_digest": self.query_digest,
            "prompt_tokens": self.prompt_tokens,
            "family_scores": dict(self.family_scores),
            "selected_families": list(self.selected_families),
            "candidate_scores": dict(self.candidate_scores),
            "node_id": self.node_id,
            "node_values_milli": dict(self.node_values_milli),
            "expert_set": list(self.expert_set),
            "expert_scores": dict(self.expert_scores),
            "route_digest": self.route_digest,
            "stats": dict(self.stats),
        }


def _query_from_prompt(
    dim: int,
    *,
    prompt_embeddings: Any | None,
    prompt_token_ids: Sequence[int] | None,
    layer0_embedding_matrix: Any | None,
    layer0_mean: Any | None,
) -> tuple[np.ndarray, int]:
    if layer0_mean is not None:
        arr = np.asarray(layer0_mean, dtype=np.float64)
        if arr.ndim != 1 or arr.shape[0] != dim:
            raise ValueError(f"layer0_mean must have shape ({dim},)")
        if not np.all(np.isfinite(arr)):
            raise ValueError("layer0_mean contains non-finite values")
        return normalize_to_int16(arr), 1
    if prompt_embeddings is not None:
        arr = np.asarray(prompt_embeddings, dtype=np.float64)
        if arr.ndim == 1:
            arr = arr.reshape(1, -1)
        if arr.ndim != 2 or arr.shape[0] == 0 or arr.shape[1] != dim:
            raise ValueError(f"prompt_embeddings must have shape (P, {dim})")
        if not np.all(np.isfinite(arr)):
            raise ValueError("prompt_embeddings contains non-finite values")
        return normalize_to_int16(arr.mean(axis=0)), int(arr.shape[0])
    if prompt_token_ids is not None:
        if layer0_embedding_matrix is None:
            raise ValueError("prompt_token_ids requires layer0_embedding_matrix")
        mat = np.asarray(layer0_embedding_matrix, dtype=np.float64)
        if mat.ndim != 2 or mat.shape[1] != dim or mat.shape[0] == 0:
            raise ValueError(f"layer0_embedding_matrix must have shape (vocab, {dim})")
        if not np.all(np.isfinite(mat)):
            raise ValueError("layer0_embedding_matrix contains non-finite values")
        ids = [_require_int("token_id", t, minimum=0) for t in prompt_token_ids]
        if not ids:
            raise ValueError("prompt_token_ids must be non-empty")
        if any(t >= mat.shape[0] for t in ids):
            raise ValueError("token_id out of vocabulary range")
        return normalize_to_int16(mat[np.asarray(ids, dtype=np.int64)].mean(axis=0)), len(ids)
    raise ValueError("one of prompt_embeddings, prompt_token_ids, or layer0_mean is required")


def client_global_hop(
    manifest: GlobalHopManifest,
    *,
    slot: int,
    seed: Any,
    prompt_embeddings: Any | None = None,
    prompt_token_ids: Sequence[int] | None = None,
    layer0_embedding_matrix: Any | None = None,
    layer0_mean: Any | None = None,
    top_k: int = 4,
    top_families: int = 1,
    lambda_rtt: float = 10.0,
    cache: ThinClientCache | None = None,
    enforce_slot: bool = True,
) -> GlobalHopResult:
    """Client-side global hop on pooled layer-0 prompt embeddings.

    Pure function of (slot, prompt, seed, manifest): no RNG, no base model run,
    no per-layer prototypes.  Ties are broken by expert/family/node hash id.
    """
    if not isinstance(manifest, GlobalHopManifest):
        raise TypeError("manifest must be GlobalHopManifest")
    slot = _require_int("slot", slot, minimum=0)
    if enforce_slot and slot != manifest.slot:
        raise ValueError(f"slot {slot} does not match manifest slot {manifest.slot}")
    top_k = _require_int("top_k", top_k, minimum=1)
    top_families = _require_int("top_families", top_families, minimum=1)
    if not math.isfinite(float(lambda_rtt)) or float(lambda_rtt) < 0.0:
        raise ValueError("lambda_rtt must be finite and >= 0")
    cache = cache if cache is not None else ThinClientCache()

    query, prompt_tokens = _query_from_prompt(
        manifest.dim,
        prompt_embeddings=prompt_embeddings,
        prompt_token_ids=prompt_token_ids,
        layer0_embedding_matrix=layer0_embedding_matrix,
        layer0_mean=layer0_mean,
    )
    seed_n = _seed_repr(seed)
    query_digest = sha256_hex(query.astype(">i2").tobytes())

    # Hop 1: score family centroids only, O(sqrt(E)*d) for sqrt families.
    centroids = cache.get_centroids(manifest)
    family_scores: dict[str, int] = {}
    for fid in sorted(centroids):
        family_scores[fid] = int16_cosine(query, centroids[fid])
    cache.family_centroid_evals += len(family_scores)
    selected_families = tuple(
        sorted(family_scores, key=lambda fid: (-family_scores[fid], fid))[:top_families]
    )

    # Hop 2: fetch and score pooled prototypes only inside chosen families.
    candidate_scores: dict[str, int] = {}
    expert_prototype_evals = 0
    for fid in selected_families:
        family_protos = cache.get_family(manifest, fid)
        expert_prototype_evals += len(family_protos)
        for eid in sorted(family_protos):
            candidate_scores[eid] = int16_cosine(query, family_protos[eid])
    cache.expert_prototype_evals += expert_prototype_evals
    if not candidate_scores:
        raise RuntimeError("no candidate experts in selected families")

    # Aggregate per node: coverage-weighted top-k score minus lambda*RTT.
    by_node: dict[str, list[tuple[str, int]]] = {}
    for eid in sorted(candidate_scores):
        score = candidate_scores[eid]
        for node_id in manifest.expert_nodes[eid]:
            by_node.setdefault(node_id, []).append((eid, score))
    node_values_milli: dict[str, int] = {}
    for node_id in sorted(by_node):
        ranked = sorted(by_node[node_id], key=lambda item: (-item[1], item[0]))[:top_k]
        coverage_sum = sum(score for _, score in ranked)
        # Missing top-k slots count as 0 coverage (divide by k).
        coverage_milli = _round_div_signed(coverage_sum * 1000, top_k)
        penalty_milli = int(round(float(lambda_rtt) * manifest.node_rtt_ms.get(node_id, 0.0) * 1000.0))
        node_values_milli[node_id] = coverage_milli - penalty_milli
    chosen_node = min(by_node, key=lambda n: (-node_values_milli[n], n))

    selected_ranked = sorted(
        ((eid, score) for eid, score in candidate_scores.items()
         if chosen_node in manifest.expert_nodes[eid]),
        key=lambda item: (-item[1], item[0]),
    )[:top_k]
    expert_set = tuple(eid for eid, _ in selected_ranked)
    if not expert_set:
        raise RuntimeError("chosen node holds none of the candidate experts")
    expert_scores = {eid: score for eid, score in selected_ranked}

    route_payload = {
        "slot": slot,
        "pool": manifest.pool,
        "f_version": manifest.f_version,
        "seed": seed_n,
        "manifest_digest": manifest.manifest_digest(),
        "query_digest": query_digest,
        "family_scores": family_scores,
        "selected_families": list(selected_families),
        "node_id": chosen_node,
        "node_values_milli": node_values_milli,
        "expert_set": list(expert_set),
        "expert_scores": expert_scores,
    }
    route_digest = sha256_hex(cbor_encode(route_payload))

    stats = {
        "family_centroid_evals": len(family_scores),
        "expert_prototype_evals": expert_prototype_evals,
        "centroid_vectors_scored": len(family_scores),
        "selected_families": list(selected_families),
        "families_fetched_total": list(cache.families_fetched),
        "cache_centroid_vectors": cache.centroid_vectors_fetched,
        "cache_expert_vectors": cache.expert_vectors_fetched,
        "cache_vectors_held": cache.vectors_held(),
        "cache_bytes_fetched": cache.bytes_fetched,
    }
    return GlobalHopResult(
        slot=slot,
        pool=manifest.pool,
        f_version=manifest.f_version,
        seed=seed_n,
        query_digest=query_digest,
        prompt_tokens=prompt_tokens,
        family_scores=family_scores,
        selected_families=selected_families,
        candidate_scores=candidate_scores,
        node_id=chosen_node,
        node_values_milli=node_values_milli,
        expert_set=expert_set,
        expert_scores=expert_scores,
        route_digest=route_digest,
        stats=stats,
    )


def build_synthetic_manifest(
    *,
    E: int = 100,
    dim: int = 32,
    slot: int = 0,
    seed: int = 7,
    n_families: int | None = None,
    node_ids: Sequence[str] = ("node-0", "node-1"),
    pool: str = "synthetic-pool",
    f_version: str = "f-v0.12",
    rtt_ms: Mapping[str, float] | None = None,
) -> GlobalHopManifest:
    """Deterministic clustered synthetic manifest for tests/sims."""
    E = _require_int("E", E, minimum=1)
    dim = _require_int("dim", dim, minimum=1)
    slot = _require_int("slot", slot, minimum=0)
    if not node_ids:
        raise ValueError("at least one node id required")
    nodes = tuple(str(n) for n in node_ids)
    if any(not n for n in nodes):
        raise ValueError("node ids must be non-empty")
    F = int(n_families) if n_families is not None else int(math.ceil(math.sqrt(E)))
    if F < 1:
        raise ValueError("n_families must be >= 1")
    F = min(F, E)
    rng = np.random.default_rng(seed)
    axes = rng.normal(size=(F, dim))
    axes /= np.maximum(np.linalg.norm(axes, axis=1, keepdims=True), 1e-12)

    family_ids = [f"fam-{i:04d}" for i in range(F)]
    sizes = [E // F + (1 if i < E % F else 0) for i in range(F)]
    centroids: dict[str, np.ndarray] = {}
    members: dict[str, tuple[str, ...]] = {}
    prototypes: dict[str, np.ndarray] = {}
    expert_nodes: dict[str, tuple[str, ...]] = {}
    global_idx = 0
    for fam_idx, size in enumerate(sizes):
        raw_sum = np.zeros(dim, dtype=np.float64)
        fam_members: list[str] = []
        for j in range(size):
            raw = axes[fam_idx] * 0.85 + rng.normal(scale=0.15, size=dim)
            norm = float(np.linalg.norm(raw))
            raw = raw / max(norm, 1e-12)
            raw_sum += raw
            eid = sha256_hex(f"expert:{seed}:{slot}:{fam_idx}:{j}".encode())[:16]
            prototypes[eid] = normalize_to_int16(raw)
            expert_nodes[eid] = (nodes[global_idx % len(nodes)],)
            fam_members.append(eid)
            global_idx += 1
        fid = family_ids[fam_idx]
        members[fid] = tuple(fam_members)
        centroids[fid] = normalize_to_int16(raw_sum / max(size, 1))
    if rtt_ms is None:
        rtt = {node: float(i * 5) for i, node in enumerate(nodes)}
    else:
        rtt = {node: float(rtt_ms.get(node, 0.0)) for node in nodes}
    return GlobalHopManifest(
        slot=slot,
        pool=pool,
        f_version=f_version,
        dim=dim,
        family_centroids=centroids,
        family_members=members,
        expert_nodes=expert_nodes,
        expert_prototypes=prototypes,
        node_rtt_ms=rtt,
    )


# ---------------------------------------------------------------------------
# Deterministic CBOR trace leaves + Merkle tree (SPEC §2.3, §2.9.11, §16 fix 2)
# ---------------------------------------------------------------------------

_LEAF_DOMAIN = b"\x00"
_NODE_DOMAIN = b"\x01"


def make_trace_leaf(
    *,
    chunk_idx: int,
    token_idx: int,
    layer: int,
    experts: Sequence[str],
    weights: Sequence[int],
) -> bytes:
    """Canonical CBOR leaf for one per-token, per-layer routing pick."""
    chunk_idx = _require_int("chunk_idx", chunk_idx, minimum=0)
    token_idx = _require_int("token_idx", token_idx, minimum=0)
    layer = _require_int("layer", layer, minimum=0)
    experts = list(experts)
    if not experts:
        raise ValueError("experts must be non-empty")
    if any(not isinstance(e, str) or not e for e in experts):
        raise ValueError("expert hashes must be non-empty strings")
    weight_list: list[int] = []
    if len(weights) != len(experts):
        raise ValueError("weights and experts must have equal length")
    for w in weights:
        wi = _require_int("weight", w)
        if wi < -32768 or wi > 32767:
            raise ValueError("weights must fit int16")
        weight_list.append(wi)
    obj = {
        "chunk": chunk_idx,
        "experts": experts,
        "layer": layer,
        "token": token_idx,
        "weights": weight_list,
    }
    return cbor_encode(obj)


def _leaf_hash(leaf_bytes: bytes) -> bytes:
    return hashlib.sha256(_LEAF_DOMAIN + leaf_bytes).digest()


def _node_hash(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(_NODE_DOMAIN + left + right).digest()


class TraceMerkleTree:
    """Binary SHA-256 Merkle tree over canonical CBOR trace leaves."""

    def __init__(self, leaves: Sequence[bytes]) -> None:
        leaf_tuple = tuple(bytes(x) for x in leaves)
        if not leaf_tuple:
            raise ValueError("trace needs at least one leaf")
        self.leaves = leaf_tuple
        self.n_leaves = len(leaf_tuple)
        level = [_leaf_hash(leaf) for leaf in leaf_tuple]
        self.levels: list[list[bytes]] = [level]
        while len(level) > 1:
            next_level: list[bytes] = []
            for i in range(0, len(level), 2):
                if i + 1 < len(level):
                    next_level.append(_node_hash(level[i], level[i + 1]))
                else:
                    next_level.append(level[i])
            level = next_level
            self.levels.append(level)
        self.root_bytes = self.levels[-1][0]
        self.root = self.root_bytes.hex()

    def open(self, leaf_index: int) -> dict[str, Any]:
        idx = _require_int("leaf_index", leaf_index, minimum=0)
        if idx >= self.n_leaves:
            raise IndexError("leaf_index out of range")
        pos = idx
        path: list[dict[str, Any]] = []
        for level in self.levels[:-1]:
            width = len(level)
            if pos % 2 == 0:
                if pos + 1 < width:
                    path.append({"sibling": level[pos + 1].hex(), "position": "right"})
                else:
                    path.append({"sibling": None, "position": "promote"})
            else:
                path.append({"sibling": level[pos - 1].hex(), "position": "left"})
            pos //= 2
        return {
            "leaf_index": idx,
            "n_leaves": self.n_leaves,
            "leaf": self.leaves[idx],
            "path": path,
            "root": self.root,
        }

    def proof_size(self) -> int:
        if self.n_leaves == 1:
            return 0
        return (self.n_leaves - 1).bit_length()


def verify_merkle_proof(
    root_hex: str,
    proof: Mapping[str, Any],
    *,
    expected_leaf: bytes | None = None,
) -> bool:
    """Verify an opened leaf path against a Merkle root.  O(log N)."""
    try:
        if not isinstance(root_hex, str) or len(root_hex) != 64:
            return False
        root = bytes.fromhex(root_hex)
        idx = int(proof["leaf_index"])
        n = int(proof["n_leaves"])
        leaf = proof["leaf"]
        path = list(proof["path"])
        if not isinstance(leaf, (bytes, bytearray)):
            return False
        leaf = bytes(leaf)
        if n < 1 or idx < 0 or idx >= n:
            return False
        if expected_leaf is not None and leaf != bytes(expected_leaf):
            return False
        expected_levels = 0 if n == 1 else (n - 1).bit_length()
        if len(path) != expected_levels:
            return False
        h = _leaf_hash(leaf)
        pos = idx
        for level in range(expected_levels):
            entry = path[level]
            width = (n + (1 << level) - 1) // (1 << level)
            position = entry["position"]
            sibling_hex = entry.get("sibling")
            if position == "promote":
                if sibling_hex is not None or pos % 2 != 0 or pos + 1 < width:
                    return False
            elif position == "right":
                if sibling_hex is None or pos % 2 != 0 or pos + 1 >= width:
                    return False
                h = _node_hash(h, bytes.fromhex(sibling_hex))
            elif position == "left":
                if sibling_hex is None or pos % 2 != 1:
                    return False
                h = _node_hash(bytes.fromhex(sibling_hex), h)
            else:
                return False
            pos //= 2
        return pos == 0 and h == root
    except Exception:
        return False


def build_trace_merkle_root(leaves: Sequence[bytes]) -> str:
    return TraceMerkleTree(leaves).root


def compute_pick_weights(scores: Sequence[int]) -> list[int]:
    """Convert positive pick scores to int16 weights summing to 32767."""
    if not scores:
        raise ValueError("scores must be non-empty")
    positive = [max(1, int(s)) for s in scores]
    total = sum(positive)
    weights = [int(s * 32767 // total) for s in positive]
    weights[-1] += 32767 - sum(weights)
    if any(w < 0 or w > 32767 for w in weights):
        raise RuntimeError("weight quantisation out of int16 range")
    return weights


def _local_pick_score(
    prefix: bytes,
    token_idx: int,
    layer: int,
    expert_hash: str,
) -> int:
    data = prefix + cbor_encode([token_idx, layer, expert_hash])
    return int.from_bytes(hashlib.sha256(data).digest()[:4], "big")


def deterministic_local_picks(
    *,
    slot: int,
    seed: Any,
    prompt_digest: str,
    expert_set: Sequence[str],
    n_tokens: int,
    n_layers: int,
    top_k: int = 4,
    chunk_size: int = 64,
) -> list[bytes]:
    """Deterministic per-token/per-layer local-Arrow picks as CBOR leaves.

    Stand-in for the node-local Arrow computation in offline tests/sims: it is
    a pure function of (slot, prompt, seed, manifest-selected expert set), and
    therefore recomputable by an auditor.
    """
    n_tokens = _require_int("n_tokens", n_tokens, minimum=1)
    n_layers = _require_int("n_layers", n_layers, minimum=1)
    top_k = _require_int("top_k", top_k, minimum=1)
    chunk_size = _require_int("chunk_size", chunk_size, minimum=1)
    experts = tuple(expert_set)
    if len(experts) < top_k:
        raise ValueError("expert_set smaller than top_k")
    seed_n = _seed_repr(seed)
    prefix = cbor_encode([int(slot), seed_n, prompt_digest])
    leaves: list[bytes] = []
    for token_idx in range(n_tokens):
        chunk_idx = token_idx // chunk_size
        for layer in range(n_layers):
            scored = [
                (_local_pick_score(prefix, token_idx, layer, eid), eid)
                for eid in experts
            ]
            scored.sort(key=lambda item: (-item[0], item[1]))
            chosen = scored[:top_k]
            weights = compute_pick_weights([score for score, _ in chosen])
            leaves.append(
                make_trace_leaf(
                    chunk_idx=chunk_idx,
                    token_idx=token_idx,
                    layer=layer,
                    experts=[eid for _, eid in chosen],
                    weights=weights,
                )
            )
    return leaves


@dataclass(frozen=True)
class TraceReceipt:
    f_version: str
    slot: int
    request_id: str
    pool: str
    node_set: tuple[str, ...]
    trace_root: str
    n_tokens: int
    n_layers: int

    def to_cbor(self) -> bytes:
        if len(self.trace_root) != 64:
            raise ValueError("trace_root must be 32-byte sha256 hex")
        return cbor_encode(
            {
                "f_version": self.f_version,
                "slot": int(self.slot),
                "request_id": self.request_id,
                "pool": self.pool,
                "node_set": list(self.node_set),
                "trace_root": bytes.fromhex(self.trace_root),
                "n_tokens": int(self.n_tokens),
                "n_layers": int(self.n_layers),
            }
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "f_version": self.f_version,
            "slot": self.slot,
            "request_id": self.request_id,
            "pool": self.pool,
            "node_set": list(self.node_set),
            "trace_root": self.trace_root,
            "n_tokens": self.n_tokens,
            "n_layers": self.n_layers,
        }


def make_trace_receipt(
    *,
    f_version: str,
    slot: int,
    request_id: str,
    pool: str,
    node_set: Sequence[str],
    trace_root: str,
    n_tokens: int,
    n_layers: int,
) -> TraceReceipt:
    return TraceReceipt(
        f_version=str(f_version),
        slot=_require_int("slot", slot, minimum=0),
        request_id=str(request_id),
        pool=str(pool),
        node_set=tuple(str(n) for n in node_set),
        trace_root=str(trace_root),
        n_tokens=_require_int("n_tokens", n_tokens, minimum=1),
        n_layers=_require_int("n_layers", n_layers, minimum=1),
    )


@dataclass
class RouteTrace:
    route: GlobalHopResult
    leaves: tuple[bytes, ...]
    tree: TraceMerkleTree
    root: str
    receipt: TraceReceipt

    def open_leaf(self, leaf_index: int) -> dict[str, Any]:
        return self.tree.open(leaf_index)


def build_route_trace(
    manifest: GlobalHopManifest,
    *,
    slot: int,
    seed: Any,
    request_id: str,
    n_tokens: int,
    n_layers: int,
    top_k: int = 4,
    chunk_size: int = 64,
    prompt_embeddings: Any | None = None,
    prompt_token_ids: Sequence[int] | None = None,
    layer0_embedding_matrix: Any | None = None,
    layer0_mean: Any | None = None,
    top_families: int = 1,
    lambda_rtt: float = 10.0,
    f_version: str | None = None,
    enforce_slot: bool = True,
) -> RouteTrace:
    """Route then build deterministic CBOR Merkle trace + O(1) receipt."""
    route = client_global_hop(
        manifest,
        slot=slot,
        seed=seed,
        prompt_embeddings=prompt_embeddings,
        prompt_token_ids=prompt_token_ids,
        layer0_embedding_matrix=layer0_embedding_matrix,
        layer0_mean=layer0_mean,
        top_k=top_k,
        top_families=top_families,
        lambda_rtt=lambda_rtt,
        enforce_slot=enforce_slot,
    )
    leaves = deterministic_local_picks(
        slot=slot,
        seed=seed,
        prompt_digest=route.query_digest,
        expert_set=route.expert_set,
        n_tokens=n_tokens,
        n_layers=n_layers,
        top_k=top_k,
        chunk_size=chunk_size,
    )
    tree = TraceMerkleTree(leaves)
    receipt = make_trace_receipt(
        f_version=f_version if f_version is not None else manifest.f_version,
        slot=slot,
        request_id=request_id,
        pool=manifest.pool,
        node_set=(route.node_id,),
        trace_root=tree.root,
        n_tokens=n_tokens,
        n_layers=n_layers,
    )
    return RouteTrace(
        route=route,
        leaves=tuple(leaves),
        tree=tree,
        root=tree.root,
        receipt=receipt,
    )


def audit_trace_leaf(
    proof: Mapping[str, Any],
    *,
    expected_root: str,
    recomputed_leaf: bytes | None = None,
    expected_leaf_index: int | None = None,
) -> dict[str, Any]:
    """Audit one opened leaf against expected root and recomputed leaf bytes."""
    proof_ok = verify_merkle_proof(expected_root, proof, expected_leaf=recomputed_leaf)
    index_ok = True if expected_leaf_index is None else int(proof.get("leaf_index", -1)) == int(expected_leaf_index)
    return {
        "ok": bool(proof_ok and index_ok),
        "proof_ok": bool(proof_ok),
        "index_ok": bool(index_ok),
        "leaf_index": int(proof.get("leaf_index", -1)),
        "root_matches": proof.get("root") == expected_root,
        "leaf_matches_recomputed": (
            None if recomputed_leaf is None else bytes(proof.get("leaf", b"")) == bytes(recomputed_leaf)
        ),
    }


# ---------------------------------------------------------------------------
# Intake drift ANN + fixed random sample (SPEC §16 fix 3, §3 stage 4)
# ---------------------------------------------------------------------------

class PrototypeANNIndex:
    """Approximate nearest-neighbour index over cosine-normalised prototypes.

    Uses R deterministic random projections with sorted projection arrays:
    build O(E*R*d), query O(R*(log E + window) + C*d).  Deterministic for a
    given seed.  Exact int16 cosine reranking keeps scores consistent with the
    router's fixed-point scores.
    """

    def __init__(
        self,
        expert_ids: Sequence[str],
        prototypes: Any,
        *,
        seed: int = 0,
        n_projections: int = 4,
        window: int = 8,
    ) -> None:
        ids = tuple(str(x) for x in expert_ids)
        if not ids:
            raise ValueError("PrototypeANNIndex needs at least one expert")
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate expert ids")
        mat = np.asarray(prototypes, dtype=np.float64)
        if mat.ndim != 2 or mat.shape[0] != len(ids) or mat.shape[1] == 0:
            raise ValueError("prototypes must have shape (E, d)")
        if not np.all(np.isfinite(mat)):
            raise ValueError("prototypes contain non-finite values")
        n_projections = _require_int("n_projections", n_projections, minimum=1)
        window = _require_int("window", window, minimum=1)
        self.ids = ids
        self.index_of = {eid: i for i, eid in enumerate(ids)}
        self.dim = int(mat.shape[1])
        self.vectors = np.stack([normalize_to_int16(row) for row in mat]).astype(np.int16)
        self.n_projections = n_projections
        self.window = window
        rng = np.random.default_rng(seed)
        self.projections = rng.normal(size=(n_projections, self.dim)).astype(np.float64)
        vectors_f = self.vectors.astype(np.float64) / 32767.0
        projections = vectors_f @ self.projections.T  # (E, R)
        self.sorted_values: list[np.ndarray] = []
        self.sorted_indices: list[np.ndarray] = []
        for r in range(n_projections):
            order = np.argsort(projections[:, r], kind="stable")
            self.sorted_indices.append(order)
            self.sorted_values.append(projections[order, r])

    @property
    def n_experts(self) -> int:
        return len(self.ids)

    def cosine(self, query_vector: Any, expert_id: str) -> int:
        q = normalize_to_int16(query_vector)
        idx = self.index_of[expert_id]
        return int16_cosine(q, self.vectors[idx])

    def query(self, query_vector: Any, *, top_n: int = 16) -> list[tuple[str, int]]:
        top_n = _require_int("top_n", top_n, minimum=1)
        q = normalize_to_int16(query_vector)
        qf = q.astype(np.float64) / 32767.0
        candidates: set[int] = set()
        for r in range(self.n_projections):
            proj = float(np.dot(qf, self.projections[r]))
            values = self.sorted_values[r]
            pos = int(bisect.bisect_left(values, proj))
            lo = max(0, pos - self.window)
            hi = min(len(values), pos + self.window + 1)
            order = self.sorted_indices[r]
            for j in range(lo, hi):
                candidates.add(int(order[j]))
        n = len(self.ids)
        if len(candidates) < min(top_n, n):
            # Constant-factor widening keeps query sublinear for fixed params.
            for r in range(self.n_projections):
                proj = float(np.dot(qf, self.projections[r]))
                values = self.sorted_values[r]
                pos = int(bisect.bisect_left(values, proj))
                lo = max(0, pos - 4 * self.window)
                hi = min(len(values), pos + 4 * self.window + 1)
                order = self.sorted_indices[r]
                for j in range(lo, hi):
                    candidates.add(int(order[j]))
        scored = [(self.ids[i], int16_cosine(q, self.vectors[i])) for i in candidates]
        scored.sort(key=lambda item: (-item[1], item[0]))
        return scored[:top_n]


def check_intake_drift(
    index: PrototypeANNIndex,
    candidate_vector: Any,
    evaluator: Callable[[str, Any], float],
    *,
    top_n: int = 16,
    sample_size: int = 8,
    seed: int = 0,
    tolerance: float = 0.02,
) -> dict[str, Any]:
    """Fast intake drift check: ANN cosine neighbours + fixed random sample.

    Candidate evaluations are bounded by top_n + sample_size (not E), so over
    a pool's life intake checking is O(E log E) including index build.
    """
    top_n = _require_int("top_n", top_n, minimum=1)
    sample_size = _require_int("sample_size", sample_size, minimum=0)
    tolerance = float(tolerance)
    if not math.isfinite(tolerance) or tolerance < 0.0:
        raise ValueError("tolerance must be finite and >= 0")
    q = normalize_to_int16(candidate_vector)
    q_digest = sha256_hex(q.astype(">i2").tobytes())
    ann_ranked = index.query(candidate_vector, top_n=min(top_n, index.n_experts))
    ann_ids = [eid for eid, _ in ann_ranked]
    ann_set = set(ann_ids)
    remaining = [eid for eid in index.ids if eid not in ann_set]
    rng = random.Random(f"{int(seed)}:{q_digest}")
    if sample_size == 0:
        sample_ids: list[str] = []
    elif len(remaining) <= sample_size:
        sample_ids = list(remaining)
    else:
        sample_ids = rng.sample(remaining, sample_size)
    sample_ids = sorted(sample_ids)
    candidate_ids = ann_ids + [eid for eid in sample_ids if eid not in ann_set]
    evaluated = {eid: float(evaluator(eid, candidate_vector)) for eid in candidate_ids}
    drifted = sorted(eid for eid, value in evaluated.items() if value >= tolerance)
    return {
        "candidate_ids": candidate_ids,
        "ann_ids": ann_ids,
        "sample_ids": sample_ids,
        "candidate_checks": len(candidate_ids),
        "evaluated": evaluated,
        "drifted": drifted,
        "tolerance": tolerance,
        "query_digest": q_digest,
    }


def check_intake_drift_all(
    index: PrototypeANNIndex,
    candidate_vector: Any,
    evaluator: Callable[[str, Any], float],
    *,
    tolerance: float = 0.02,
) -> dict[str, Any]:
    """All-vs-all O(E) reference used to validate fast intake checks in tests."""
    tolerance = float(tolerance)
    evaluated = {
        eid: float(evaluator(eid, candidate_vector))
        for eid in index.ids
    }
    drifted = sorted(eid for eid, value in evaluated.items() if value >= tolerance)
    return {
        "evaluated": evaluated,
        "drifted": drifted,
        "candidate_checks": len(index.ids),
        "tolerance": tolerance,
    }


# ---------------------------------------------------------------------------
# Canonical verify check: median of k verifies in O(k log k) (SPEC §16 table)
# ---------------------------------------------------------------------------

def merge_sort_count(values: Sequence[float]) -> tuple[list[float], int]:
    """Stable merge sort with exact comparison count; O(k log k)."""
    comparisons = 0

    def _sort(arr: list[float]) -> list[float]:
        nonlocal comparisons
        if len(arr) <= 1:
            return arr
        mid = len(arr) // 2
        left = _sort(arr[:mid])
        right = _sort(arr[mid:])
        merged: list[float] = []
        i = j = 0
        while i < len(left) and j < len(right):
            comparisons += 1
            if left[i] <= right[j]:
                merged.append(left[i])
                i += 1
            else:
                merged.append(right[j])
                j += 1
        merged.extend(left[i:])
        merged.extend(right[j:])
        return merged

    return _sort(list(values)), comparisons


def canonical_verify_check(
    verifies: Iterable[Mapping[str, Any]],
    *,
    threshold: float,
    k_min: int = 2,
    worker_key: str | None = None,
    owner_key: str | None = None,
    required_eval_set_hash: str | None = None,
    tolerance: float = 0.0,
) -> dict[str, Any]:
    """Canonical status via median of k distinct staked verifies.

    Sorting the k scores dominates, O(k log k) per expert.  Duplicate keys are
    ignored, the worker/owner key and unstaked keys are excluded, and scores
    must match the eval-set hash when one is required.
    """
    k_min = _require_int("k_min", k_min, minimum=1)
    if not math.isfinite(float(threshold)):
        raise ValueError("threshold must be finite")
    excluded = {key for key in (worker_key, owner_key) if key is not None}
    seen: set[str] = set()
    scores: list[float] = []
    rejected = {"unstaked": 0, "excluded_key": 0, "duplicate": 0, "eval_set_mismatch": 0, "invalid": 0}
    for verify in verifies:
        key = verify.get("key")
        if not isinstance(key, str) or not key:
            rejected["invalid"] += 1
            continue
        if key in excluded:
            rejected["excluded_key"] += 1
            continue
        if not bool(verify.get("staked", True)):
            rejected["unstaked"] += 1
            continue
        if required_eval_set_hash is not None and verify.get("eval_set_hash") != required_eval_set_hash:
            rejected["eval_set_mismatch"] += 1
            continue
        try:
            score = float(verify["score"])
        except (KeyError, TypeError, ValueError):
            rejected["invalid"] += 1
            continue
        if not math.isfinite(score):
            rejected["invalid"] += 1
            continue
        if key in seen:
            rejected["duplicate"] += 1
            continue
        seen.add(key)
        scores.append(score)
    sorted_scores, comparisons = merge_sort_count(scores)
    k = len(sorted_scores)
    if k == 0:
        median = None
    elif k % 2 == 1:
        median = sorted_scores[k // 2]
    else:
        median = (sorted_scores[k // 2 - 1] + sorted_scores[k // 2]) / 2.0
    canonical = bool(k >= k_min and median is not None and median >= float(threshold) - float(tolerance))
    return {
        "canonical": canonical,
        "k": k,
        "k_min": k_min,
        "median": median,
        "threshold": float(threshold),
        "comparisons": comparisons,
        "rejected": rejected,
        "scores": sorted_scores,
    }


__all__ = [
    "GlobalHopManifest",
    "GlobalHopResult",
    "NodeLayerPrototypeStore",
    "PrototypeANNIndex",
    "RouteTrace",
    "ThinClientCache",
    "TraceMerkleTree",
    "TraceReceipt",
    "audit_trace_leaf",
    "build_route_trace",
    "build_synthetic_manifest",
    "build_trace_merkle_root",
    "canonical_verify_check",
    "cbor_encode",
    "check_intake_drift",
    "check_intake_drift_all",
    "client_global_hop",
    "compute_pick_weights",
    "deterministic_local_picks",
    "int16_cosine",
    "make_trace_leaf",
    "make_trace_receipt",
    "merge_sort_count",
    "normalize_to_int16",
    "pool_layer0_embeddings",
    "pool_layer0_tokens",
    "sha256_hex",
    "verify_merkle_proof",
]
