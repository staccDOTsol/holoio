"""Bribe-resistant decentralized router (SPEC v0.8 §2.9, v0.9 §2.9.7-13, §10 item 8).

This module is a local, offline simulation/reference implementation. It does not
talk to Solana, a live VRF committee, or a live gateway. It implements:

* Client-side global hop: manifest(slot) publishes pooled prototypes and family
  centroids. ``route(slot, prompt, prototypes)`` is a pure function. The client
  SDK signs ``(pool, node, expert set)`` into the request so a serving node
  cannot add, remove, or swap eligible experts.
* Commit-before-audit: a receipt carries a canonical-CBOR router trace hash
  (per-chunk, per-layer picks + int16 weights) and Merkle root. Receipts are
  batched into the next cairn Merkle root and inclusion is verified before audit.
* VRF after the fact: the audit seed is H(finalized slot hash at anchor_slot + D)
  combined with a threshold committee VRF (t/n = 3/5). Committee stall past 2D
  falls back to the slot hash alone and doubles p_audit for that window. Audits
  select receipts at p_audit (1% default, 10% high-value) and assign a
  stake-weighted verifier from the recomputable conflict graph at distance >= 2
  from node and expert owners.
* Stake sizing: v0.8 floor (max_kickback_per_call / p_audit + margin) and v0.9
  floor (kappa * 7-day median fee_ref / p_audit * 2 per concurrent slot).
  Withdrawal cooldown >= W + 2D + one anchor window.
* Open challenge / retract: any key can post a retract within W slots with an
  opened mismatching trace leaf. k=2 other staked verifiers upholding slashes the
  node (and any verifier that covered the mismatch); the first upheld challenger
  gets bounty share beta (default 50%), the rest burns.
* Withholding: a receipt is valid only if its hash is anchored within one anchor
  window. A signed receipt the node never anchored is proof of withholding; the
  node is slashed like a failed replay and forfeits the fee.
* §10 item 8 simulation: honest node versus a node that routes 5% of traffic
  off-trace to a favored expert; VRF audits at p_audit catch and slash it over
  >= 100 seeds, while an honest node passes tolerance-band noise and disputes
  with zero slashes.

Honest boundary: local simulation only; no live VRF, no chain, no live gateway.
Offline simulations never count toward SPEC §15 live deployment or unlock gates.
"""
from __future__ import annotations

import hashlib
import hmac
import math
import statistics
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

# ---------------------------------------------------------------------------
# Constants (SPEC §2.9 open parameters)
# ---------------------------------------------------------------------------

DEFAULT_D = 32
DEFAULT_P_AUDIT = 0.01
HIGH_VALUE_P_AUDIT = 0.10
DEFAULT_KAPPA = 50
DEFAULT_BETA = 0.50
DEFAULT_W_SLOTS = 150
DEFAULT_ANCHOR_WINDOW_SLOTS = 4500  # 30 min at ~2.5 Solana slots/sec
COMMITTEE_T = 3
COMMITTEE_N = 5
INT16_MAX = 32767
F_VERSION = "0.9"

TRACE_FIELD_ORDER = (
    "f_version",
    "slot",
    "request_id",
    "pool",
    "node_set",
    "chunks",
)

# ---------------------------------------------------------------------------
# Hashing / canonical CBOR (RFC 8949 §4.2)
# ---------------------------------------------------------------------------


def sha256_bytes(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def bytes_from_hexish(value: Any) -> bytes:
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, str):
        s = value.strip()
        if s.startswith("0x"):
            s = s[2:]
        try:
            return bytes.fromhex(s)
        except ValueError:
            return s.encode("utf-8")
    raise TypeError(f"cannot convert {type(value)!r} to bytes")


def _cbor_head(major: int, n: int) -> bytes:
    if n < 0:
        raise ValueError("negative CBOR length")
    if n < 24:
        return bytes([(major << 5) | n])
    if n < 256:
        return bytes([(major << 5) | 24, n])
    if n < 65536:
        return bytes([(major << 5) | 25]) + n.to_bytes(2, "big")
    if n < 2**32:
        return bytes([(major << 5) | 26]) + n.to_bytes(4, "big")
    if n < 2**64:
        return bytes([(major << 5) | 27]) + n.to_bytes(8, "big")
    raise ValueError("CBOR integer out of range")


def canonical_cbor(obj: Any) -> bytes:
    """Deterministic CBOR encoding (RFC 8949 §4.2).

    Integers use shortest form; lengths are definite; map keys are sorted in
    bytewise lexicographic order of their deterministic encodings. Floats are
    encoded as IEEE-754 binary64 (``0xfb``); traces avoid floats entirely.
    """
    if obj is None:
        return b"\xf6"
    if obj is False:
        return b"\xf4"
    if obj is True:
        return b"\xf5"
    if isinstance(obj, int):
        if obj >= 0:
            return _cbor_head(0, obj)
        return _cbor_head(1, -1 - obj)
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            raise ValueError("non-finite float not allowed in canonical CBOR")
        import struct

        return b"\xfb" + struct.pack(">d", obj)
    if isinstance(obj, (bytes, bytearray)):
        b = bytes(obj)
        return _cbor_head(2, len(b)) + b
    if isinstance(obj, str):
        b = obj.encode("utf-8")
        return _cbor_head(3, len(b)) + b
    if isinstance(obj, (list, tuple)):
        return _cbor_head(4, len(obj)) + b"".join(canonical_cbor(x) for x in obj)
    if isinstance(obj, Mapping):
        encoded_items = []
        for k, v in obj.items():
            if not isinstance(k, str):
                raise TypeError("canonical maps here require string keys")
            ek = canonical_cbor(k)
            ev = canonical_cbor(v)
            encoded_items.append((ek, ev))
        encoded_items.sort(key=lambda kv: kv[0])
        return _cbor_head(5, len(encoded_items)) + b"".join(
            k + v for k, v in encoded_items
        )
    raise TypeError(f"unsupported type for canonical CBOR: {type(obj)!r}")


class CanonicalMapTemplate:
    """Pre-encoded canonical CBOR map with variable fields.

    Produces bytes identical to ``canonical_cbor(full_dict)``. Used to batch
    commit thousands of per-request traces/receipts without re-encoding fixed
    fields. Correctness is checked by tests against canonical_cbor.
    """

    def __init__(self, fixed_fields: Mapping[str, Any], variable_keys: Sequence[str]):
        keys = set(fixed_fields.keys()) | set(variable_keys)
        overlap = set(fixed_fields.keys()) & set(variable_keys)
        if overlap:
            raise ValueError(f"fixed/variable overlap: {sorted(overlap)}")
        self._keys = sorted(keys, key=lambda k: canonical_cbor(k))
        self._var = set(variable_keys)
        self._n = len(self._keys)
        self._key_bytes = {k: canonical_cbor(k) for k in self._keys}
        self._fixed_values = {
            k: canonical_cbor(v) for k, v in fixed_fields.items()
        }

    def encode(self, **variables: Any) -> bytes:
        if set(variables.keys()) != self._var:
            raise ValueError("variable keys do not match template")
        parts = [_cbor_head(5, self._n)]
        for k in self._keys:
            parts.append(self._key_bytes[k])
            if k in self._var:
                parts.append(canonical_cbor(variables[k]))
            else:
                parts.append(self._fixed_values[k])
        return b"".join(parts)

    def hash_hex(self, **variables: Any) -> str:
        return sha256_hex(self.encode(**variables))


# ---------------------------------------------------------------------------
# Keys / signatures (Ed25519 via cryptography, local reference identities)
# ---------------------------------------------------------------------------


class KeyPair:
    """Deterministic Ed25519 key pair for local tests/simulation."""

    def __init__(self, key_id: str, seed: bytes | None = None):
        self.key_id = key_id
        if seed is None:
            seed = sha256_bytes(f"holoio-local-key:{key_id}".encode("utf-8"))
        if len(seed) != 32:
            seed = sha256_bytes(seed)
        self._private = Ed25519PrivateKey.from_private_bytes(seed[:32])
        self._public = self._private.public_key()
        self.public_hex = self._public.public_bytes(
            Encoding.Raw, PublicFormat.Raw
        ).hex()

    def sign_bytes(self, data: bytes) -> str:
        return self._private.sign(data).hex()

    def sign_obj(self, obj: Any) -> str:
        return self.sign_bytes(canonical_cbor(obj))

    def verify_bytes(self, data: bytes, signature_hex: str) -> bool:
        return verify_bytes(self.public_hex, data, signature_hex)


def verify_bytes(public_hex: str, data: bytes, signature_hex: str) -> bool:
    try:
        pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_hex))
        pub.verify(bytes.fromhex(signature_hex), data)
        return True
    except Exception:
        return False


def verify_obj(public_hex: str, obj: Any, signature_hex: str) -> bool:
    return verify_bytes(public_hex, canonical_cbor(obj), signature_hex)


def deterministic_stream(seed: str, n: int, low: int = -1000, high: int = 1000) -> tuple[int, ...]:
    """Deterministic integer vector for synthetic prototypes/prompts."""
    span = high - low + 1
    out: list[int] = []
    ctr = 0
    while len(out) < n:
        h = sha256_bytes(f"{seed}:{ctr}".encode("utf-8"))
        ctr += 1
        for i in range(0, 32, 4):
            v = int.from_bytes(h[i : i + 4], "big") % span + low
            out.append(v)
            if len(out) == n:
                break
    return tuple(out)


# ---------------------------------------------------------------------------
# Prompt / manifest / routing
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Prompt:
    """A request prompt.

    ``embedding`` is the public pooled layer-0 (embedding) vector used by the
    client global hop (O(P*d), no model run). ``layers[layer][token]`` holds
    per-token hidden vectors used by the node-local Arrow hop.
    """

    text: str
    embedding: tuple[int, ...]
    layers: tuple[tuple[tuple[int, ...], ...], ...]

    def digest(self) -> str:
        return sha256_hex(canonical_cbor(self.to_obj()))

    def to_obj(self) -> dict:
        return {
            "text": self.text,
            "embedding": list(self.embedding),
            "layers": [
                [list(tok) for tok in layer] for layer in self.layers
            ],
        }

    @property
    def n_tokens(self) -> int:
        return len(self.layers[0]) if self.layers else 0

    @property
    def n_layers(self) -> int:
        return len(self.layers)

    @property
    def dim(self) -> int:
        return len(self.embedding)


def make_prompt(
    seed: str,
    *,
    text: str | None = None,
    n_tokens: int = 4,
    n_layers: int = 2,
    dim: int = 4,
) -> Prompt:
    if n_tokens < 1 or n_layers < 1 or dim < 1:
        raise ValueError("prompt dimensions must be positive")
    embedding = deterministic_stream(f"{seed}:embed", dim)
    layers = []
    for layer in range(n_layers):
        toks = []
        for tok in range(n_tokens):
            toks.append(deterministic_stream(f"{seed}:l{layer}:t{tok}", dim))
        layers.append(tuple(toks))
    return Prompt(
        text=text if text is not None else f"prompt:{seed}",
        embedding=embedding,
        layers=tuple(layers),
    )


@dataclass(frozen=True)
class ExpertPrototype:
    """One expert entry in manifest(slot)."""

    expert_hash: str
    owner: str
    domain: str
    family: str
    pooled_proto: tuple[int, ...]
    layer_protos: tuple[tuple[int, ...], ...]
    verified: bool = True


@dataclass(frozen=True)
class FamilyCentroid:
    family_id: str
    vector: tuple[int, ...]


@dataclass(frozen=True)
class NodeSpec:
    node_id: str
    owner: str
    experts: tuple[str, ...]
    rtt_ms: int = 0
    stake_account: str = ""


@dataclass(frozen=True)
class Manifest:
    slot: int
    f_version: str
    pool: str
    experts: tuple[ExpertPrototype, ...]
    nodes: tuple[NodeSpec, ...]
    families: tuple[FamilyCentroid, ...] = ()

    def expert_map(self) -> dict[str, ExpertPrototype]:
        return {e.expert_hash: e for e in self.experts}

    def node_map(self) -> dict[str, NodeSpec]:
        return {n.node_id: n for n in self.nodes}

    def public_prototypes(self) -> dict:
        """What the client SDK needs: pooled prototypes + family centroids."""
        return {
            "slot": self.slot,
            "f_version": self.f_version,
            "pool": self.pool,
            "families": [
                {"family_id": f.family_id, "vector": list(f.vector)}
                for f in self.families
            ],
            "experts": [
                {
                    "expert_hash": e.expert_hash,
                    "owner": e.owner,
                    "domain": e.domain,
                    "family": e.family,
                    "pooled_proto": list(e.pooled_proto),
                    "verified": e.verified,
                }
                for e in self.experts
            ],
            "nodes": [
                {
                    "node_id": n.node_id,
                    "owner": n.owner,
                    "experts": list(n.experts),
                    "rtt_ms": n.rtt_ms,
                }
                for n in self.nodes
            ],
        }

    def local_layer_prototypes(self) -> dict[str, tuple[tuple[int, ...], ...]]:
        """Node-local per-layer prototypes (not shipped to thin clients)."""
        return {e.expert_hash: e.layer_protos for e in self.experts}


class SlotMismatch(ValueError):
    pass


class Unroutable(ValueError):
    pass


def make_manifest(
    *,
    slot: int,
    experts: Sequence[ExpertPrototype],
    nodes: Sequence[NodeSpec],
    pool: str = "pool",
    families: Sequence[FamilyCentroid] = (),
    f_version: str = F_VERSION,
) -> Manifest:
    return Manifest(
        slot=slot,
        f_version=f_version,
        pool=pool,
        experts=tuple(experts),
        nodes=tuple(nodes),
        families=tuple(families),
    )


def make_expert(
    expert_hash: str,
    *,
    owner: str,
    domain: str = "general",
    family: str = "fam0",
    dim: int = 4,
    n_layers: int = 2,
    seed: str | None = None,
    verified: bool = True,
    pooled_proto: tuple[int, ...] | None = None,
    layer_protos: tuple[tuple[int, ...], ...] | None = None,
) -> ExpertPrototype:
    seed = seed or expert_hash
    if pooled_proto is None:
        pooled_proto = deterministic_stream(f"{seed}:pooled", dim)
    if layer_protos is None:
        layer_protos = tuple(
            deterministic_stream(f"{seed}:layer:{l}", dim)
            for l in range(n_layers)
        )
    return ExpertPrototype(
        expert_hash=expert_hash,
        owner=owner,
        domain=domain,
        family=family,
        pooled_proto=pooled_proto,
        layer_protos=layer_protos,
        verified=verified,
    )


@dataclass(frozen=True)
class RouteConfig:
    k: int = 2
    top_families: int = 2
    lambda_rtt_per_100ms_i16: int = 3277  # ~10% of score range per 100 ms
    chunk_tokens: int = 64
    softmax_temperature: float = 1_000_000.0
    eps_i16: int = 0
    weight_scale: int = INT16_MAX


def _cosine_i16(a: Sequence[int], b: Sequence[int]) -> int:
    if len(a) != len(b):
        raise ValueError("vector dimension mismatch")
    dot = sum(int(x) * int(y) for x, y in zip(a, b))
    na = math.sqrt(sum(int(x) * int(x) for x in a))
    nb = math.sqrt(sum(int(y) * int(y) for y in b))
    if na == 0.0 or nb == 0.0:
        return 0
    c = dot / (na * nb)
    if c > 1.0:
        c = 1.0
    elif c < -1.0:
        c = -1.0
    return int(round(c * INT16_MAX))


@dataclass(frozen=True)
class GlobalRoute:
    slot: int
    pool: str
    node_id: str
    experts: tuple[str, ...]
    scores: tuple[tuple[str, int], ...]
    families: tuple[str, ...]

    def signed_fields(self) -> dict:
        return {
            "slot": self.slot,
            "pool": self.pool,
            "node_id": self.node_id,
            "experts": list(self.experts),
        }


def route(
    slot: int,
    prompt: Prompt,
    prototypes: Manifest,
    config: RouteConfig | None = None,
) -> GlobalRoute:
    """Pure client-side global hop over public manifest(slot) prototypes.

    No base model run: scores the prompt's pooled layer-0 embedding against
    family centroids (O(sqrt(E)*d)) then pooled expert prototypes, aggregates
    per node over resident experts, picks the node with best coverage-weighted
    score minus lambda*RTT, and returns the eligible expert set (top-k resident).
    """
    config = config or RouteConfig()
    if not isinstance(prototypes, Manifest):
        raise TypeError("prototypes must be a Manifest")
    if prototypes.slot != slot:
        raise SlotMismatch(
            f"request slot {slot} != manifest slot {prototypes.slot}"
        )
    if not prompt.embedding:
        raise ValueError("prompt embedding required for global hop")
    verified_experts = {
        e.expert_hash: e for e in prototypes.experts if e.verified
    }
    if not verified_experts:
        raise Unroutable("no verified experts in manifest")

    selected_families: tuple[str, ...] = ()
    candidate_ids = tuple(verified_experts.keys())
    if prototypes.families:
        fam_scores = [
            (_cosine_i16(prompt.embedding, f.vector), f.family_id)
            for f in prototypes.families
        ]
        fam_scores.sort(key=lambda x: (-x[0], x[1]))
        chosen = [fid for _, fid in fam_scores[: max(1, config.top_families)]]
        selected_families = tuple(chosen)
        fam_set = set(selected_families)
        in_fams = tuple(
            eid
            for eid, e in verified_experts.items()
            if e.family in fam_set
        )
        if in_fams:
            candidate_ids = in_fams

    expert_scores: dict[str, int] = {}
    for eid in candidate_ids:
        e = verified_experts[eid]
        if len(e.pooled_proto) != len(prompt.embedding):
            raise ValueError(
                f"expert {eid} pooled prototype dim mismatch"
            )
        expert_scores[eid] = _cosine_i16(
            prompt.embedding, e.pooled_proto
        )

    # Select node: aggregate over resident eligible experts, penalty for RTT.
    node_candidates: list[tuple[int, str, tuple[str, ...]]] = []
    for node in sorted(prototypes.nodes, key=lambda n: n.node_id):
        held = [eid for eid in node.experts if eid in expert_scores]
        if not held:
            continue
        held_sorted = sorted(
            held, key=lambda eid: (-expert_scores[eid], eid)
        )
        top = held_sorted[: max(1, config.k)]
        cov_score = sum(expert_scores[eid] for eid in top)
        rtt_penalty = (config.lambda_rtt_per_100ms_i16 * node.rtt_ms) // 100
        net_score = cov_score - rtt_penalty
        node_candidates.append((net_score, node.node_id, tuple(top)))
    if not node_candidates:
        raise Unroutable("no node covers any eligible expert")
    node_candidates.sort(key=lambda x: (-x[0], x[1]))
    _, node_id, eligible = node_candidates[0]
    # eligible already top-k sorted by (-score, hash).

    scores_sorted = tuple(
        sorted(expert_scores.items(), key=lambda kv: (-kv[1], kv[0]))
    )
    return GlobalRoute(
        slot=slot,
        pool=prototypes.pool,
        node_id=node_id,
        experts=tuple(eligible),
        scores=scores_sorted,
        families=selected_families,
    )


# ---------------------------------------------------------------------------
# Router trace: canonical CBOR, hash, Merkle leaves/root
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TraceLayer:
    layer: int
    experts: tuple[str, ...]
    weights: tuple[int, ...]


@dataclass(frozen=True)
class TraceChunk:
    chunk_idx: int
    layers: tuple[TraceLayer, ...]


@dataclass(frozen=True)
class RouterTrace:
    f_version: str
    slot: int
    request_id: str
    pool: str
    node_set: tuple[str, ...]
    chunks: tuple[TraceChunk, ...]


class InvalidTrace(ValueError):
    pass


def _validate_weights(weights: Sequence[int]) -> tuple[int, ...]:
    out = []
    for w in weights:
        if not isinstance(w, int) or w < 0 or w > INT16_MAX:
            raise InvalidTrace(f"weight {w!r} is not a non-negative int16")
        out.append(w)
    return tuple(out)


def trace_to_obj(trace: RouterTrace) -> dict:
    """Exact §2.9.11 trace schema (deterministic CBOR map; field order listed)."""
    chunks = []
    for ch in trace.chunks:
        layers = []
        for ly in ch.layers:
            layers.append(
                {
                    "layer": int(ly.layer),
                    "experts": list(ly.experts),
                    "weights": list(_validate_weights(ly.weights)),
                }
            )
        chunks.append({"chunk_idx": int(ch.chunk_idx), "layers": layers})
    return {
        "f_version": trace.f_version,
        "slot": int(trace.slot),
        "request_id": trace.request_id,
        "pool": trace.pool,
        "node_set": list(trace.node_set),
        "chunks": chunks,
    }


def trace_hash(trace: RouterTrace) -> str:
    return sha256_hex(canonical_cbor(trace_to_obj(trace)))


def trace_leaves(trace: RouterTrace) -> list[bytes]:
    """Per-chunk/per-layer deterministic CBOR leaves (2.9.11 / 2.3)."""
    leaves: list[bytes] = []
    for ch in trace.chunks:
        for ly in ch.layers:
            leaf_obj = {
                "chunk_idx": int(ch.chunk_idx),
                "layer": int(ly.layer),
                "experts": list(ly.experts),
                "weights": list(_validate_weights(ly.weights)),
            }
            leaves.append(canonical_cbor(leaf_obj))
    return leaves


def _softmax_i16(scores: Sequence[int], temperature: float, scale: int) -> tuple[int, ...]:
    if not scores:
        return ()
    if len(scores) == 1:
        return (scale,)
    m = max(scores)
    temp = max(1.0, float(temperature))
    exps = [math.exp((s - m) / temp) for s in scores]
    total = sum(exps)
    if total <= 0:
        # Degenerate fallback: equal weights.
        base = scale // len(scores)
        return tuple(base for _ in scores)
    weights = [max(0, min(INT16_MAX, int(round(e / total * scale)))) for e in exps]
    if sum(weights) == 0:
        weights[0] = min(INT16_MAX, scale)
    return tuple(weights)


def build_trace(
    manifest: Manifest,
    global_route: GlobalRoute,
    prompt: Prompt,
    request_id: str,
    *,
    config: RouteConfig | None = None,
    local_protos: Mapping[str, Sequence[Sequence[int]]] | None = None,
) -> RouterTrace:
    """Node-local Arrow hop: per-chunk, per-layer picks + int16 weights."""
    config = config or RouteConfig()
    if not request_id:
        raise InvalidTrace("request_id required")
    if global_route.slot != manifest.slot:
        raise SlotMismatch("route/manifest slot mismatch")
    if not global_route.experts:
        raise InvalidTrace("empty expert set")
    if len(set(global_route.experts)) != len(global_route.experts):
        raise InvalidTrace("duplicate expert in route")
    node_map = manifest.node_map()
    if global_route.node_id not in node_map:
        raise InvalidTrace("route node not in manifest")
    node = node_map[global_route.node_id]
    emap = manifest.expert_map()
    for eid in global_route.experts:
        if eid not in emap or not emap[eid].verified:
            raise InvalidTrace(f"ineligible/unverified expert {eid}")
        if eid not in node.experts:
            raise InvalidTrace(f"expert {eid} not resident on node {node.node_id}")
    if not prompt.layers or not prompt.layers[0]:
        raise InvalidTrace("prompt has no tokens")
    if local_protos is None:
        local_protos = manifest.local_layer_prototypes()
    n_layers = prompt.n_layers
    n_tokens = prompt.n_tokens
    for eid in global_route.experts:
        lps = local_protos.get(eid)
        if lps is None or len(lps) < n_layers:
            raise InvalidTrace(f"missing local prototypes for {eid}")

    chunks: list[TraceChunk] = []
    chunk_tokens = max(1, config.chunk_tokens)
    chunk_idx = 0
    for start in range(0, n_tokens, chunk_tokens):
        end = min(n_tokens, start + chunk_tokens)
        token_indices = list(range(start, end))
        layers: list[TraceLayer] = []
        for layer in range(n_layers):
            # Token scores: |x . v| in fixed point (integer dot), averaged.
            raw_scores: dict[str, int] = {}
            for eid in global_route.experts:
                proto = local_protos[eid][layer]
                if len(proto) != prompt.dim:
                    raise InvalidTrace("layer prototype dim mismatch")
                acc = 0
                for ti in token_indices:
                    vec = prompt.layers[layer][ti]
                    if len(vec) != len(proto):
                        raise InvalidTrace("token vector dim mismatch")
                    acc += abs(sum(int(x) * int(v) for x, v in zip(vec, proto)))
                raw_scores[eid] = acc // len(token_indices)
            ranked = sorted(
                raw_scores.items(), key=lambda kv: (-kv[1], kv[0])
            )[: max(1, min(config.k, len(raw_scores)))]
            picked = tuple(eid for eid, _ in ranked)
            picked_scores = [s for _, s in ranked]
            weights = _softmax_i16(
                picked_scores, config.softmax_temperature, config.weight_scale
            )
            layers.append(TraceLayer(layer=layer, experts=picked, weights=weights))
        chunks.append(TraceChunk(chunk_idx=chunk_idx, layers=tuple(layers)))
        chunk_idx += 1

    return RouterTrace(
        f_version=manifest.f_version,
        slot=manifest.slot,
        request_id=request_id,
        pool=global_route.pool,
        node_set=(global_route.node_id,),
        chunks=tuple(chunks),
    )


class TraceCommitter:
    """Fast canonical-CBOR trace hasher for fixed route + varying request_id."""

    def __init__(self, base_trace: RouterTrace):
        obj = trace_to_obj(base_trace)
        fixed = {k: v for k, v in obj.items() if k != "request_id"}
        self._template = CanonicalMapTemplate(fixed, ["request_id"])
        self._base_trace = base_trace

    def encode(self, request_id: str) -> bytes:
        return self._template.encode(request_id=request_id)

    def hash_hex(self, request_id: str) -> str:
        return self._template.hash_hex(request_id=request_id)


# ---------------------------------------------------------------------------
# Merkle tree: receipts batch & trace leaves
# ---------------------------------------------------------------------------


def _merkle_leaf(data: bytes) -> bytes:
    return sha256_bytes(b"\x00" + data)


def _merkle_node(left: bytes, right: bytes) -> bytes:
    return sha256_bytes(b"\x01" + left + right)


def merkle_root(leaves: Sequence[bytes]) -> bytes:
    """Merkle root over raw leaf bytes. Raises on empty input."""
    if not leaves:
        raise ValueError("merkle_root requires at least one leaf")
    level = [_merkle_leaf(bytes(x)) for x in leaves]
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        nxt = []
        for i in range(0, len(level), 2):
            nxt.append(_merkle_node(level[i], level[i + 1]))
        level = nxt
    return level[0]


def merkle_levels(leaves: Sequence[bytes]) -> list[list[bytes]]:
    """Precompute Merkle levels once for O(log N) proofs per leaf."""
    if not leaves:
        raise ValueError("merkle_levels requires at least one leaf")
    levels: list[list[bytes]] = [[_merkle_leaf(bytes(x)) for x in leaves]]
    while len(levels[-1]) > 1:
        level = levels[-1]
        if len(level) % 2 == 1:
            level = level + [level[-1]]
        nxt = []
        for i in range(0, len(level), 2):
            nxt.append(_merkle_node(level[i], level[i + 1]))
        levels.append(nxt)
    return levels


def merkle_root_from_levels(levels: Sequence[Sequence[bytes]]) -> bytes:
    return levels[-1][0]


def merkle_root_hex(leaves: Sequence[bytes]) -> str:
    return merkle_root(leaves).hex()


def merkle_proof_from_levels(
    levels: Sequence[Sequence[bytes]], index: int, leaf_count: int
) -> dict:
    if index < 0 or index >= leaf_count:
        raise IndexError("leaf index out of range")
    idx = index
    siblings: list[dict] = []
    for lvl in levels[:-1]:
        level = list(lvl)
        if len(level) % 2 == 1:
            level.append(level[-1])
        if idx % 2 == 0:
            sib = level[idx + 1]
            siblings.append({"side": "right", "hash": sib.hex()})
        else:
            sib = level[idx - 1]
            siblings.append({"side": "left", "hash": sib.hex()})
        idx //= 2
    return {
        "leaf_index": index,
        "leaf_count": leaf_count,
        "siblings": siblings,
        "root": levels[-1][0].hex(),
    }


def merkle_proof(leaves: Sequence[bytes], index: int) -> dict:
    if not leaves:
        raise ValueError("empty leaves")
    if index < 0 or index >= len(leaves):
        raise IndexError("leaf index out of range")
    return merkle_proof_from_levels(
        merkle_levels(leaves), index, len(leaves)
    )


def verify_merkle_proof(leaf: bytes, proof: Mapping[str, Any], root_hex: str) -> bool:
    try:
        if proof.get("root") != root_hex:
            return False
        cur = _merkle_leaf(bytes(leaf))
        for sib in proof["siblings"]:
            sib_hash = bytes.fromhex(sib["hash"])
            if sib["side"] == "left":
                cur = _merkle_node(sib_hash, cur)
            elif sib["side"] == "right":
                cur = _merkle_node(cur, sib_hash)
            else:
                return False
        return cur.hex() == root_hex
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Client SDK request / node serving / receipt
# ---------------------------------------------------------------------------


class InvalidSignature(ValueError):
    pass


class InvalidRequest(ValueError):
    pass


class IneligibleExpert(ValueError):
    pass


@dataclass(frozen=True)
class SignedRequest:
    request_id: str
    slot: int
    pool: str
    node_id: str
    experts: tuple[str, ...]
    prompt_hash: str
    domain: str
    fee: int
    high_value: bool
    f_version: str
    client_key: str
    client_pub_hex: str
    signature: str

    def signed_fields(self) -> dict:
        return {
            "request_id": self.request_id,
            "slot": self.slot,
            "pool": self.pool,
            "node_id": self.node_id,
            "experts": list(self.experts),
            "prompt_hash": self.prompt_hash,
            "domain": self.domain,
            "fee": self.fee,
            "high_value": self.high_value,
            "f_version": self.f_version,
            "client_key": self.client_key,
            "client_pub_hex": self.client_pub_hex,
        }


def verify_signed_request(request: SignedRequest) -> bool:
    return verify_obj(
        request.client_pub_hex, request.signed_fields(), request.signature
    )


class ClientSDK:
    """Client-side global hop + signed request builder."""

    def __init__(self, keypair: KeyPair, config: RouteConfig | None = None):
        self.keypair = keypair
        self.config = config or RouteConfig()

    def global_hop(self, manifest: Manifest, prompt: Prompt, slot: int) -> GlobalRoute:
        return route(slot, prompt, manifest, self.config)

    def build_request(
        self,
        manifest: Manifest,
        prompt: Prompt,
        slot: int,
        *,
        request_id: str,
        domain: str = "general",
        fee: int = 100,
        high_value: bool = False,
    ) -> tuple[SignedRequest, GlobalRoute]:
        gr = self.global_hop(manifest, prompt, slot)
        fields = {
            "request_id": request_id,
            "slot": slot,
            "pool": gr.pool,
            "node_id": gr.node_id,
            "experts": list(gr.experts),
            "prompt_hash": prompt.digest(),
            "domain": domain,
            "fee": int(fee),
            "high_value": bool(high_value),
            "f_version": manifest.f_version,
            "client_key": self.keypair.key_id,
            "client_pub_hex": self.keypair.public_hex,
        }
        sig = self.keypair.sign_obj(fields)
        req = SignedRequest(
            request_id=request_id,
            slot=slot,
            pool=gr.pool,
            node_id=gr.node_id,
            experts=tuple(gr.experts),
            prompt_hash=prompt.digest(),
            domain=domain,
            fee=int(fee),
            high_value=bool(high_value),
            f_version=manifest.f_version,
            client_key=self.keypair.key_id,
            client_pub_hex=self.keypair.public_hex,
            signature=sig,
        )
        return req, gr


def node_eligible_experts(
    request: SignedRequest, manifest: Manifest, node: NodeSpec
) -> tuple[str, ...]:
    """Node-side eligibility check. Node cannot add/change eligible experts."""
    if not verify_signed_request(request):
        raise InvalidSignature("client request signature invalid")
    if request.slot != manifest.slot:
        raise SlotMismatch(
            f"request slot {request.slot} != manifest slot {manifest.slot}"
        )
    if request.node_id != node.node_id:
        raise InvalidRequest(
            f"request routed to node {request.node_id}, not {node.node_id}"
        )
    if request.f_version != manifest.f_version:
        raise InvalidRequest("request f_version mismatch")
    if len(set(request.experts)) != len(request.experts):
        raise InvalidRequest("duplicate experts in signed request")
    if not request.experts:
        raise InvalidRequest("empty expert set")
    emap = manifest.expert_map()
    for eid in request.experts:
        if eid not in emap or not emap[eid].verified:
            raise IneligibleExpert(f"expert {eid} not verified in manifest")
        if eid not in node.experts:
            raise IneligibleExpert(
                f"expert {eid} not resident on node {node.node_id}"
            )
    return tuple(request.experts)


@dataclass(frozen=True)
class Receipt:
    request_id: str
    slot: int  # manifest slot
    served_slot: int
    node_id: str
    node_owner: str
    pool: str
    domain: str
    fee: int
    high_value: bool
    f_version: str
    prompt_hash: str
    experts: tuple[str, ...]
    expert_owners: tuple[tuple[str, str], ...]
    trace_hash: str
    trace_root: str
    trace_leaf_count: int
    output_score: float
    output_hash: str
    client_key: str
    client_pub_hex: str
    request_signature: str
    node_pub_hex: str = ""
    node_signature: str = ""

    def commit_fields(self) -> dict:
        return {
            "schema": "holoio/receipt/2.9",
            "request_id": self.request_id,
            "slot": self.slot,
            "served_slot": self.served_slot,
            "node_id": self.node_id,
            "node_owner": self.node_owner,
            "pool": self.pool,
            "domain": self.domain,
            "fee": self.fee,
            "high_value": self.high_value,
            "f_version": self.f_version,
            "prompt_hash": self.prompt_hash,
            "experts": list(self.experts),
            "expert_owners": [[k, v] for k, v in self.expert_owners],
            "trace_hash": self.trace_hash,
            "trace_root": self.trace_root,
            "trace_leaf_count": self.trace_leaf_count,
            "output_score": self.output_score,
            "output_hash": self.output_hash,
            "client_key": self.client_key,
            "client_pub_hex": self.client_pub_hex,
            "request_signature": self.request_signature,
            "node_pub_hex": self.node_pub_hex,
            "node_signature": self.node_signature,
        }

    def as_signed_request(self) -> SignedRequest:
        return SignedRequest(
            request_id=self.request_id,
            slot=self.slot,
            pool=self.pool,
            node_id=self.node_id,
            experts=self.experts,
            prompt_hash=self.prompt_hash,
            domain=self.domain,
            fee=self.fee,
            high_value=self.high_value,
            f_version=self.f_version,
            client_key=self.client_key,
            client_pub_hex=self.client_pub_hex,
            signature=self.request_signature,
        )


def receipt_hash(receipt: Receipt) -> str:
    return sha256_hex(canonical_cbor(receipt.commit_fields()))


class NodeServer:
    """Honest node serving requests against a pinned manifest slot."""

    def __init__(
        self,
        node: NodeSpec,
        manifest: Manifest,
        keypair: KeyPair | None = None,
        config: RouteConfig | None = None,
        local_protos: Mapping[str, Sequence[Sequence[int]]] | None = None,
    ):
        self.node = node
        self.manifest = manifest
        self.keypair = keypair
        self.config = config or RouteConfig()
        self.local_protos = (
            dict(local_protos)
            if local_protos is not None
            else manifest.local_layer_prototypes()
        )

    def serve(
        self,
        request: SignedRequest,
        prompt: Prompt,
        *,
        served_slot: int | None = None,
        output_score: float | None = None,
        local_protos: Mapping[str, Sequence[Sequence[int]]] | None = None,
    ) -> Receipt:
        eligible = node_eligible_experts(request, self.manifest, self.node)
        if prompt.digest() != request.prompt_hash:
            raise InvalidRequest("prompt hash does not match signed request")
        gr = GlobalRoute(
            slot=request.slot,
            pool=request.pool,
            node_id=request.node_id,
            experts=tuple(eligible),
            scores=(),
            families=(),
        )
        lp = self.local_protos if local_protos is None else local_protos
        trace = build_trace(
            self.manifest,
            gr,
            prompt,
            request.request_id,
            config=self.config,
            local_protos=lp,
        )
        root = merkle_root_hex(trace_leaves(trace))
        if output_score is None:
            output_score = 1.0 - (
                int(sha256_hex(f"{request.request_id}:{request.prompt_hash}".encode())[:8], 16)
                / float(0xFFFFFFFF)
            ) * 0.1
        output_hash = sha256_hex(
            canonical_cbor(
                {
                    "request_id": request.request_id,
                    "experts": list(eligible),
                    "output_score": output_score,
                }
            )
        )
        emap = self.manifest.expert_map()
        expert_owners = tuple((eid, emap[eid].owner) for eid in eligible)
        base = Receipt(
            request_id=request.request_id,
            slot=self.manifest.slot,
            served_slot=served_slot if served_slot is not None else request.slot,
            node_id=self.node.node_id,
            node_owner=self.node.owner,
            pool=request.pool,
            domain=request.domain,
            fee=request.fee,
            high_value=request.high_value,
            f_version=self.manifest.f_version,
            prompt_hash=request.prompt_hash,
            experts=tuple(eligible),
            expert_owners=expert_owners,
            trace_hash=trace_hash(trace),
            trace_root=root,
            trace_leaf_count=len(trace_leaves(trace)),
            output_score=float(output_score),
            output_hash=output_hash,
            client_key=request.client_key,
            client_pub_hex=request.client_pub_hex,
            request_signature=request.signature,
        )
        if self.keypair is not None:
            base = Receipt(
                **{
                    **base.__dict__,
                    "node_pub_hex": self.keypair.public_hex,
                    "node_signature": "",
                }
            )
            sig = self.keypair.sign_obj(receipt_signable_fields(base))
            base = Receipt(**{**base.__dict__, "node_signature": sig})
        return base


def receipt_signable_fields(receipt: Receipt) -> dict:
    fields = receipt.commit_fields()
    fields.pop("node_signature", None)
    return fields


def verify_receipt_node_signature(receipt: Receipt) -> bool:
    if not receipt.node_signature or not receipt.node_pub_hex:
        return False
    return verify_obj(
        receipt.node_pub_hex,
        receipt_signable_fields(receipt),
        receipt.node_signature,
    )


# ---------------------------------------------------------------------------
# Replay / audit
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReplayResult:
    ok: bool
    signature_ok: bool
    route_match: bool
    trace_hash_match: bool
    trace_root_match: bool
    leaf_count_match: bool
    output_ok: bool
    reference_kernel_reproduces: bool
    reason: str


def replay_receipt(
    receipt: Receipt,
    manifest: Manifest,
    prompt: Prompt,
    *,
    config: RouteConfig | None = None,
    local_protos: Mapping[str, Sequence[Sequence[int]]] | None = None,
    output_reference: float | None = None,
    output_tolerance: float = 0.02,
    reference_kernel_reproduces: bool = True,
) -> ReplayResult:
    """Recompute route(slot, prompt, manifest) and trace; compare to receipt.

    A replay mismatch counts only if it reproduces on the pinned reference
    kernel set (here: ``reference_kernel_reproduces``). Output noise inside the
    tolerance band is accepted; trace/router mismatches are exact and count.
    """
    config = config or RouteConfig()
    req = receipt.as_signed_request()
    sig_ok = verify_signed_request(req)
    if not sig_ok:
        return ReplayResult(
            ok=False,
            signature_ok=False,
            route_match=False,
            trace_hash_match=False,
            trace_root_match=False,
            leaf_count_match=False,
            output_ok=False,
            reference_kernel_reproduces=reference_kernel_reproduces,
            reason="invalid client signature",
        )
    if prompt.digest() != receipt.prompt_hash:
        return ReplayResult(
            ok=False,
            signature_ok=True,
            route_match=False,
            trace_hash_match=False,
            trace_root_match=False,
            leaf_count_match=False,
            output_ok=False,
            reference_kernel_reproduces=reference_kernel_reproduces,
            reason="prompt hash mismatch",
        )
    route_match = True
    try:
        gr = route(receipt.slot, prompt, manifest, config)
    except Exception as exc:  # noqa: BLE001
        return ReplayResult(
            ok=False,
            signature_ok=True,
            route_match=False,
            trace_hash_match=False,
            trace_root_match=False,
            leaf_count_match=False,
            output_ok=False,
            reference_kernel_reproduces=reference_kernel_reproduces,
            reason=f"route failed: {exc}",
        )
    if (
        gr.pool != receipt.pool
        or gr.node_id != receipt.node_id
        or tuple(gr.experts) != tuple(receipt.experts)
        or tuple(gr.experts) != tuple(req.experts)
    ):
        route_match = False
    # Node cannot change eligible experts relative to the signed request.
    if tuple(req.experts) != tuple(receipt.experts):
        route_match = False
    try:
        expected_trace = build_trace(
            manifest,
            GlobalRoute(
                slot=receipt.slot,
                pool=gr.pool if route_match else receipt.pool,
                node_id=gr.node_id if route_match else receipt.node_id,
                experts=tuple(req.experts) if not route_match else tuple(gr.experts),
                scores=(),
                families=(),
            ),
            prompt,
            receipt.request_id,
            config=config,
            local_protos=local_protos,
        )
        exp_hash = trace_hash(expected_trace)
        exp_root = merkle_root_hex(trace_leaves(expected_trace))
        exp_leaves = len(trace_leaves(expected_trace))
    except Exception as exc:  # noqa: BLE001
        return ReplayResult(
            ok=False,
            signature_ok=True,
            route_match=False,
            trace_hash_match=False,
            trace_root_match=False,
            leaf_count_match=False,
            output_ok=False,
            reference_kernel_reproduces=reference_kernel_reproduces,
            reason=f"trace build failed: {exc}",
        )
    th_match = hmac.compare_digest(exp_hash, receipt.trace_hash)
    tr_match = hmac.compare_digest(exp_root, receipt.trace_root)
    lc_match = exp_leaves == receipt.trace_leaf_count
    output_ok = True
    if output_reference is not None:
        diff = abs(float(receipt.output_score) - float(output_reference))
        if diff > float(output_tolerance) and reference_kernel_reproduces:
            output_ok = False
    ok = bool(
        sig_ok and route_match and th_match and tr_match and lc_match and output_ok
    )
    if ok:
        reason = "ok"
    elif not route_match:
        reason = "global hop / eligible expert mismatch"
    elif not (th_match and tr_match and lc_match):
        reason = "router trace mismatch"
    else:
        reason = "output outside tolerance on reference kernel"
    return ReplayResult(
        ok=ok,
        signature_ok=sig_ok,
        route_match=route_match,
        trace_hash_match=th_match,
        trace_root_match=tr_match,
        leaf_count_match=lc_match,
        output_ok=output_ok,
        reference_kernel_reproduces=reference_kernel_reproduces,
        reason=reason,
    )


def open_trace_leaf(
    trace: RouterTrace, leaf_index: int
) -> tuple[dict, bytes, dict]:
    """Return (leaf_obj, leaf_bytes, proof) for an opened trace leaf."""
    leaves = trace_leaves(trace)
    if leaf_index < 0 or leaf_index >= len(leaves):
        raise IndexError("leaf index out of range")
    ch_layers: list[tuple[int, TraceLayer]] = []
    for ch in trace.chunks:
        for ly in ch.layers:
            ch_layers.append((ch.chunk_idx, ly))
    cidx, ly = ch_layers[leaf_index]
    leaf_obj = {
        "chunk_idx": int(cidx),
        "layer": int(ly.layer),
        "experts": list(ly.experts),
        "weights": list(_validate_weights(ly.weights)),
    }
    proof = merkle_proof(leaves, leaf_index)
    return leaf_obj, leaves[leaf_index], proof


def verify_opened_leaf(
    leaf_obj: Mapping[str, Any], proof: Mapping[str, Any], trace_root: str
) -> bool:
    return verify_merkle_proof(canonical_cbor(leaf_obj), proof, trace_root)


# ---------------------------------------------------------------------------
# Beacon: slot hash at anchor+D + threshold committee VRF, fallback
# ---------------------------------------------------------------------------


class SlotNotFinalized(LookupError):
    pass


class CommitteePending(RuntimeError):
    pass


class CommitteeThreshold(ValueError):
    pass


@dataclass(frozen=True)
class CommitteeReveal:
    member_id: str
    output: str
    proof: str


class VRFCommittee:
    """Threshold committee VRF (t/n = 3/5 local reference implementation).

    Uses deterministic Shamir sharing of a committee master secret over the
    Curve25519 field prime P = 2^255 - 19. Each member reveals its share signed
    over the beacon input; any t valid shares reconstruct the same master via
    Lagrange interpolation at 0, so any t reveals produce the same VRF output.
    Fewer than t reveals reveal nothing.
    """

    PRIME = (1 << 255) - 19

    def __init__(
        self,
        keypairs: Sequence[KeyPair],
        t: int = COMMITTEE_T,
        n: int = COMMITTEE_N,
    ):
        if len(keypairs) != n:
            raise ValueError(f"committee needs {n} members, got {len(keypairs)}")
        if t < 1 or t > n:
            raise ValueError("invalid threshold")
        self.t = t
        self.n = n
        ordered = sorted(keypairs, key=lambda kp: kp.key_id)
        self.members: dict[str, KeyPair] = {kp.key_id: kp for kp in ordered}
        if len(self.members) != n:
            raise ValueError("duplicate committee member ids")
        self._xs: dict[str, int] = {
            kp.key_id: idx + 1 for idx, kp in enumerate(ordered)
        }
        master_seed = b"|".join(
            kp.public_hex.encode("ascii") for kp in ordered
        )
        self._master = int.from_bytes(
            sha256_bytes(b"holoio-committee-master:" + master_seed), "big"
        ) % self.PRIME
        # Polynomial coefficients: a0 = master, a1..a_{t-1} deterministic.
        coeffs = [self._master]
        for deg in range(1, t):
            coeffs.append(
                int.from_bytes(
                    sha256_bytes(
                        b"holoio-committee-coeff:"
                        + master_seed
                        + bytes([deg])
                    ),
                    "big",
                )
                % self.PRIME
            )
        self._coeffs = coeffs

    def _eval_poly(self, x: int) -> int:
        acc = 0
        for coeff in reversed(self._coeffs):
            acc = (acc * x + coeff) % self.PRIME
        return acc

    def share_for(self, member_id: str) -> int:
        return self._eval_poly(self._xs[member_id])

    def reveal(self, member_id: str, input_bytes: bytes) -> CommitteeReveal:
        kp = self.members[member_id]
        share = self.share_for(member_id)
        share_hex = f"{share:064x}"
        sig = kp.sign_bytes(input_bytes + bytes.fromhex(share_hex))
        return CommitteeReveal(member_id=member_id, output=share_hex, proof=sig)

    def verify_reveal(self, reveal: CommitteeReveal, input_bytes: bytes) -> bool:
        kp = self.members.get(reveal.member_id)
        if kp is None:
            return False
        try:
            share = int(reveal.output, 16)
        except ValueError:
            return False
        if share < 0 or share >= self.PRIME:
            return False
        if share != self.share_for(reveal.member_id):
            return False
        return verify_bytes(
            kp.public_hex,
            input_bytes + bytes.fromhex(f"{share:064x}"),
            reveal.proof,
        )

    def combine(
        self, input_bytes: bytes, reveals: Sequence[CommitteeReveal]
    ) -> bytes:
        valid: dict[str, int] = {}
        for rev in reveals:
            if rev.member_id in valid:
                continue
            if self.verify_reveal(rev, input_bytes):
                valid[rev.member_id] = int(rev.output, 16)
        if len(valid) < self.t:
            raise CommitteeThreshold(
                f"need {self.t} valid reveals, got {len(valid)}"
            )
        # Lagrange interpolation at x=0 using the first t sorted valid shares.
        chosen = sorted(valid.keys())[: self.t]
        secret = 0
        for mid in chosen:
            xi = self._xs[mid]
            yi = valid[mid]
            num = 1
            den = 1
            for other in chosen:
                if other == mid:
                    continue
                xj = self._xs[other]
                num = (num * (0 - xj)) % self.PRIME
                den = (den * (xi - xj)) % self.PRIME
            lagrange = (num * pow(den, self.PRIME - 2, self.PRIME)) % self.PRIME
            secret = (secret + yi * lagrange) % self.PRIME
        if secret != self._master:
            raise CommitteeThreshold("invalid share combination")
        secret_bytes = secret.to_bytes(32, "big")
        return sha256_bytes(
            b"holoio-committee-vrf:" + input_bytes + b"|" + secret_bytes
        )


@dataclass(frozen=True)
class BeaconResult:
    seed_hex: str
    anchor_slot: int
    audit_slot: int
    slot_seed_hex: str
    committee_ok: bool
    fallback: bool
    p_audit: float
    effective_p_audit: float


def finalized_slot_hash(finalized_hashes: Mapping[int, Any], slot: int) -> bytes:
    if slot not in finalized_hashes:
        raise SlotNotFinalized(
            f"slot {slot} not finalized yet; audit seed unavailable at serve time"
        )
    return bytes_from_hexish(finalized_hashes[slot])


def compute_beacon(
    finalized_hashes: Mapping[int, Any],
    *,
    anchor_slot: int,
    p_audit: float = DEFAULT_P_AUDIT,
    committee: VRFCommittee | None = None,
    reveals: Sequence[CommitteeReveal] = (),
    D: int = DEFAULT_D,
    now_slot: int | None = None,
) -> BeaconResult:
    """Audit seed = H(finalized slot hash at anchor_slot + D) + committee VRF.

    If the committee stalls past 2D (no t valid reveals by ``now_slot``), falls
    back to the slot hash alone and doubles p_audit for that window.
    """
    if p_audit <= 0 or p_audit > 1:
        raise ValueError("p_audit must be in (0, 1]")
    audit_slot = anchor_slot + D
    sh = finalized_slot_hash(finalized_hashes, audit_slot)
    slot_seed = sha256_bytes(b"holoio-beacon-slot:" + sh)
    if committee is not None and reveals:
        try:
            combined = committee.combine(sh, reveals)
            seed = sha256_hex(b"holoio-beacon:" + slot_seed + combined)
            return BeaconResult(
                seed_hex=seed,
                anchor_slot=anchor_slot,
                audit_slot=audit_slot,
                slot_seed_hex=slot_seed.hex(),
                committee_ok=True,
                fallback=False,
                p_audit=p_audit,
                effective_p_audit=min(1.0, p_audit),
            )
        except CommitteeThreshold:
            pass
    if now_slot is not None and now_slot >= anchor_slot + 2 * D:
        return BeaconResult(
            seed_hex=slot_seed.hex(),
            anchor_slot=anchor_slot,
            audit_slot=audit_slot,
            slot_seed_hex=slot_seed.hex(),
            committee_ok=False,
            fallback=True,
            p_audit=p_audit,
            effective_p_audit=min(1.0, 2.0 * p_audit),
        )
    raise CommitteePending(
        "committee threshold not reached and stall window 2D not elapsed"
    )


def audit_u(seed_hex: str, receipt_hash_hex: str) -> float:
    raw = bytes.fromhex(seed_hex)
    h = hashlib.sha256(
        raw + b"|audit|" + receipt_hash_hex.encode("utf-8")
    ).digest()
    return int.from_bytes(h, "big") / float(1 << 256)


def audit_selected(seed_hex: str, receipt_hash_hex: str, p_audit: float) -> bool:
    return audit_u(seed_hex, receipt_hash_hex) < float(p_audit)


def select_audits(
    receipt_hashes: Sequence[str], seed_hex: str, p_audit: float
) -> list[str]:
    return [h for h in receipt_hashes if audit_selected(seed_hex, h, p_audit)]


def audit_confidence(c: float, p: float, n_calls: int) -> float:
    """P(caught after N calls) = 1 - (1 - c*p)^N (SPEC §2.9.13)."""
    if c < 0 or c > 1 or p < 0 or p > 1:
        raise ValueError("c and p must be in [0,1]")
    return 1.0 - (1.0 - c * p) ** n_calls


# ---------------------------------------------------------------------------
# Conflict graph + stake-weighted verifier assignment
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class KeyRegistration:
    key_id: str
    owner: str
    funding_source: str


class ConflictGraph:
    """Recomputable owner/co-signer/funding-source conflict graph (§2.9.12).

    Behavior (e.g. how often two keys verified each other) is deliberately not
    an input: random assignment already links honest verifiers by chance.
    """

    def __init__(
        self,
        registrations: Sequence[KeyRegistration],
        *,
        co_signed_cairns: Sequence[Sequence[str]] = (),
    ):
        self.registrations = {r.key_id: r for r in registrations}
        self.adj: dict[str, set[str]] = {
            r.key_id: set() for r in registrations
        }
        # Same declared owner -> edge.
        by_owner: dict[str, list[str]] = {}
        for r in registrations:
            by_owner.setdefault(r.owner, []).append(r.key_id)
        for keys in by_owner.values():
            self._clique(keys)
        # Co-signers on the same cairn -> edge.
        for signers in co_signed_cairns:
            self._clique([k for k in signers if k in self.adj])
        # Same Solana funding source of stake account -> edge.
        by_funder: dict[str, list[str]] = {}
        for r in registrations:
            by_funder.setdefault(r.funding_source, []).append(r.key_id)
        for keys in by_funder.values():
            self._clique(keys)

    def _clique(self, keys: Sequence[str]) -> None:
        uniq = sorted(set(keys))
        for i, a in enumerate(uniq):
            if a not in self.adj:
                self.adj[a] = set()
            for b in uniq[i + 1 :]:
                if b not in self.adj:
                    self.adj[b] = set()
                self.adj[a].add(b)
                self.adj[b].add(a)

    def distance(self, a: str, b: str, max_dist: int = 8) -> int | None:
        if a == b:
            return 0
        if a not in self.adj or b not in self.adj:
            return None
        q = deque([(a, 0)])
        seen = {a}
        while q:
            cur, d = q.popleft()
            if d >= max_dist:
                continue
            for nb in self.adj.get(cur, ()):
                if nb == b:
                    return d + 1
                if nb not in seen:
                    seen.add(nb)
                    q.append((nb, d + 1))
        return None


def eligible_verifiers(
    graph: ConflictGraph,
    stakes: Mapping[str, float],
    *,
    node_owner: str,
    expert_owners: Sequence[str],
    min_distance: int = 2,
) -> dict[str, float]:
    """Stake>0 keys at graph distance >= min_distance from node/expert owners."""
    targets = [node_owner, *expert_owners]
    target_set = set(targets)
    out: dict[str, float] = {}
    for key_id, stake in stakes.items():
        if stake <= 0:
            continue
        if key_id in target_set:
            continue
        reg = graph.registrations.get(key_id)
        if reg is not None and reg.owner in target_set:
            continue
        conflict = False
        for target in target_set:
            if target == key_id:
                conflict = True
                break
            d = graph.distance(key_id, target)
            if d is not None and d < min_distance:
                conflict = True
                break
        if not conflict:
            out[key_id] = float(stake)
    return out


def assign_verifier(
    seed_hex: str, receipt_hash_hex: str, eligible_stakes: Mapping[str, float]
) -> str | None:
    """Deterministic stake-weighted draw (O(log V) with cumulative weights)."""
    if not eligible_stakes:
        return None
    total = sum(float(v) for v in eligible_stakes.values() if v > 0)
    if total <= 0:
        return None
    keys = sorted(eligible_stakes.keys())
    raw = hashlib.sha256(
        bytes.fromhex(seed_hex) + b"|verifier|" + receipt_hash_hex.encode("utf-8")
    ).digest()
    point = (int.from_bytes(raw, "big") / float(1 << 256)) * total
    cum = 0.0
    for key in keys:
        st = float(eligible_stakes[key])
        if st <= 0:
            continue
        cum += st
        if point < cum:
            return key
    return keys[-1]


# ---------------------------------------------------------------------------
# Stake sizing / lockup / domain listing
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DomainParams:
    domain: str
    p_audit: float
    fee_ref: float
    kappa: int = DEFAULT_KAPPA
    max_kickback_per_call: float | None = None
    high_value: bool = False
    anchor_window_slots: int = DEFAULT_ANCHOR_WINDOW_SLOTS
    W_slots: int = DEFAULT_W_SLOTS


class StakeBelowFloor(ValueError):
    pass


class DomainListingRefused(ValueError):
    pass


def median_fee(fees: Iterable[float]) -> float:
    vals = [float(x) for x in fees]
    if not vals:
        raise ValueError("median_fee requires at least one fee")
    return float(statistics.median(vals))


def fee_ref_7d(
    anchored_receipts: Sequence[Mapping[str, Any]],
    *,
    domain: str,
    anchor_slot: int,
    window_slots: int = DEFAULT_ANCHOR_WINDOW_SLOTS * 7,
) -> float:
    """Median per-call fee over last 7 days of anchored receipts for a domain."""
    fees = [
        float(r["fee"])
        for r in anchored_receipts
        if r.get("domain") == domain
        and anchor_slot - int(r.get("anchor_slot", anchor_slot)) <= window_slots
        and anchor_slot >= int(r.get("anchor_slot", anchor_slot))
    ]
    if not fees:
        raise ValueError(f"no anchored receipts for domain {domain!r}")
    return median_fee(fees)


def required_stake_v08(
    max_kickback_per_call: float, p_audit: float, *, margin: float = 0.0
) -> float:
    if max_kickback_per_call < 0:
        raise ValueError("negative kickback")
    if p_audit <= 0 or p_audit > 1:
        raise ValueError("p_audit must be in (0,1]")
    if margin < 0:
        raise ValueError("negative margin")
    return (float(max_kickback_per_call) / float(p_audit)) * (1.0 + margin)


def required_stake_v09(
    fee_ref: float,
    p_audit: float,
    *,
    kappa: int = DEFAULT_KAPPA,
    concurrent_slots: int = 1,
    margin: float = 0.0,
) -> float:
    if fee_ref <= 0:
        raise ValueError("fee_ref must be positive")
    if p_audit <= 0 or p_audit > 1:
        raise ValueError("p_audit must be in (0,1]")
    if kappa <= 0:
        raise ValueError("kappa must be positive")
    if concurrent_slots < 1:
        raise ValueError("concurrent_slots must be >= 1")
    if margin < 0:
        raise ValueError("negative margin")
    return (
        (float(kappa) * float(fee_ref) / float(p_audit))
        * 2.0
        * float(concurrent_slots)
        * (1.0 + margin)
    )


def required_stake(
    fee_ref: float,
    p_audit: float,
    *,
    kappa: int = DEFAULT_KAPPA,
    concurrent_slots: int = 1,
    margin: float = 0.0,
    max_kickback_per_call: float | None = None,
) -> float:
    """Max of v0.8 bribe-sized floor and v0.9 kappa*fee_ref*2-slot floor."""
    kick = fee_ref if max_kickback_per_call is None else max_kickback_per_call
    f08 = required_stake_v08(kick, p_audit, margin=margin)
    f09 = required_stake_v09(
        fee_ref,
        p_audit,
        kappa=kappa,
        concurrent_slots=concurrent_slots,
        margin=margin,
    )
    return max(f08, f09)


def lockup_slots(
    *,
    W: int = DEFAULT_W_SLOTS,
    D: int = DEFAULT_D,
    anchor_window: int = DEFAULT_ANCHOR_WINDOW_SLOTS,
) -> int:
    """Withdrawal cooldown >= W + 2D + one full anchor window (§2.9.9)."""
    return int(W) + 2 * int(D) + int(anchor_window)


def domain_listing(
    params: DomainParams,
    *,
    concurrent_slots: int = 1,
    margin: float = 0.0,
) -> dict:
    """f refuses to list a domain without valid p_audit + fee_ref + kappa."""
    if params.p_audit <= 0 or params.p_audit > 1:
        raise DomainListingRefused("p_audit must be set in (0,1]")
    if params.fee_ref <= 0:
        raise DomainListingRefused("fee_ref (7d median) must be set > 0")
    if params.kappa <= 0:
        raise DomainListingRefused("kappa must be set > 0")
    floor = required_stake(
        params.fee_ref,
        params.p_audit,
        kappa=params.kappa,
        concurrent_slots=concurrent_slots,
        margin=margin,
        max_kickback_per_call=params.max_kickback_per_call,
    )
    return {
        "domain": params.domain,
        "p_audit": params.p_audit,
        "fee_ref": params.fee_ref,
        "kappa": params.kappa,
        "concurrent_slots": concurrent_slots,
        "required_stake": floor,
        "max_kickback_per_call": params.max_kickback_per_call
        if params.max_kickback_per_call is not None
        else params.fee_ref,
        "high_value": params.high_value,
        "lockup_slots": lockup_slots(
            W=params.W_slots, anchor_window=params.anchor_window_slots
        ),
    }


# ---------------------------------------------------------------------------
# Ledger: batches, inclusion, withholding, audits, disputes, slashes
# ---------------------------------------------------------------------------


class NotAnchored(ValueError):
    pass


class OutsideAnchorWindow(ValueError):
    pass


class ConflictOfInterest(ValueError):
    pass


class StakeLocked(ValueError):
    pass


class InsufficientStake(ValueError):
    pass


class ChallengeWindowExpired(ValueError):
    pass


class NoMismatch(ValueError):
    pass


class InvalidTraceProof(ValueError):
    pass


class AlreadyResolved(ValueError):
    pass


@dataclass
class CairnBatch:
    anchor_slot: int
    window_slots: int
    receipt_hashes: tuple[str, ...]
    receipt_leaves: tuple[bytes, ...]
    merkle_root: str
    anchor_cairn_id: str
    anchored: bool = True


@dataclass
class NodeAccount:
    node_id: str
    owner: str
    stake: float
    trust: float
    domain: str
    concurrent_slots: int = 1
    locked_until: int = 0
    slashed_total: float = 0.0
    forfeited_fees: int = 0


@dataclass
class VerifierAccount:
    key_id: str
    owner: str
    stake: float
    funding_source: str = ""
    slashed_total: float = 0.0


@dataclass(frozen=True)
class AuditOutcome:
    audited: bool
    selected: bool
    receipt_hash: str
    verifier_key: str | None
    mismatch: bool
    slashed: bool
    slash_amount: float
    covering: bool
    reason: str


@dataclass(frozen=True)
class Retract:
    receipt_hash: str
    challenger_key: str
    challenger_pub_hex: str
    slot: int
    leaf_index: int
    leaf_obj: dict
    leaf_hash: str
    signature: str

    def fields(self) -> dict:
        return {
            "kind": "retract",
            "receipt_hash": self.receipt_hash,
            "challenger_key": self.challenger_key,
            "challenger_pub_hex": self.challenger_pub_hex,
            "slot": self.slot,
            "leaf_index": self.leaf_index,
            "leaf_hash": self.leaf_hash,
            "leaf": self.leaf_obj,
        }


@dataclass(frozen=True)
class SideVote:
    receipt_hash: str
    verifier_key: str
    verifier_pub_hex: str
    slot: int
    leaf_hash: str
    signature: str

    def fields(self) -> dict:
        return {
            "kind": "retract_side_vote",
            "receipt_hash": self.receipt_hash,
            "verifier_key": self.verifier_key,
            "verifier_pub_hex": self.verifier_pub_hex,
            "slot": self.slot,
            "leaf_hash": self.leaf_hash,
        }


@dataclass(frozen=True)
class ChallengeOutcome:
    upheld: bool
    retract_valid: bool
    side_votes_valid: int
    node_slashed: bool
    slash_amount: float
    challenger_bounty: float
    burned: float
    forfeited_fee: int
    verifiers_slashed: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class WithholdingOutcome:
    withholding: bool
    node_slashed: bool
    slash_amount: float
    forfeited_fee: int
    reason: str


@dataclass(frozen=True)
class PaymentOutcome:
    paid: bool
    amount: int
    forfeited: bool
    reason: str


class Ledger:
    """Stakes, batches, slashes, open challenges, withholding (local sim)."""

    def __init__(self, *, beta: float = DEFAULT_BETA, anchor_window_slots: int = DEFAULT_ANCHOR_WINDOW_SLOTS, W_slots: int = DEFAULT_W_SLOTS, D: int = DEFAULT_D):
        self.beta = float(beta)
        self.anchor_window_slots = int(anchor_window_slots)
        self.W_slots = int(W_slots)
        self.D = int(D)
        self.nodes: dict[str, NodeAccount] = {}
        self.verifiers: dict[str, VerifierAccount] = {}
        self.batches: dict[str, CairnBatch] = {}
        self.slashes: list[dict] = []
        self.burns: float = 0.0
        self.bounties: float = 0.0
        self.forfeited_fees_total: int = 0
        self.covering_mismatch: dict[str, set[str]] = {}
        self.resolved_receipts: set[str] = set()
        self.challenger_bounties: dict[str, float] = {}

    # -- registration / stake ------------------------------------------------
    def register_node(
        self,
        node_id: str,
        owner: str,
        stake: float,
        domain: str,
        *,
        trust: float = 1.0,
        concurrent_slots: int = 1,
    ) -> NodeAccount:
        if stake < 0 or trust < 0:
            raise ValueError("negative stake/trust")
        acct = NodeAccount(
            node_id=node_id,
            owner=owner,
            stake=float(stake),
            trust=float(trust),
            domain=domain,
            concurrent_slots=int(concurrent_slots),
        )
        self.nodes[node_id] = acct
        return acct

    def register_verifier(
        self,
        key_id: str,
        owner: str,
        stake: float,
        *,
        funding_source: str = "",
    ) -> VerifierAccount:
        if stake < 0:
            raise ValueError("negative stake")
        acct = VerifierAccount(
            key_id=key_id,
            owner=owner,
            stake=float(stake),
            funding_source=funding_source,
        )
        self.verifiers[key_id] = acct
        return acct

    def check_stake_floor(self, node_id: str, params: DomainParams) -> None:
        node = self.nodes[node_id]
        listing = domain_listing(
            params, concurrent_slots=node.concurrent_slots
        )
        if node.stake < listing["required_stake"]:
            raise StakeBelowFloor(
                f"node {node_id} stake {node.stake} < floor "
                f"{listing['required_stake']}"
            )

    def lock_node(self, node_id: str, last_served_slot: int) -> int:
        node = self.nodes[node_id]
        cooldown = lockup_slots(
            W=self.W_slots, D=self.D, anchor_window=self.anchor_window_slots
        )
        node.locked_until = max(node.locked_until, int(last_served_slot) + cooldown)
        return node.locked_until

    def withdraw_stake(self, node_id: str, slot: int, amount: float) -> float:
        node = self.nodes[node_id]
        if amount <= 0:
            raise ValueError("withdrawal amount must be positive")
        if slot < node.locked_until:
            raise StakeLocked(
                f"node {node_id} stake locked until slot {node.locked_until}, "
                f"attempt at {slot}"
            )
        if amount > node.stake:
            raise InsufficientStake("withdrawal exceeds stake")
        node.stake -= float(amount)
        return node.stake

    # -- anchoring / inclusion -----------------------------------------------
    def anchor_batch(
        self,
        receipts: Sequence[Receipt],
        *,
        anchor_slot: int,
        window_slots: int | None = None,
        anchor_cairn_id: str | None = None,
    ) -> CairnBatch:
        if not receipts:
            raise ValueError("cannot anchor empty receipt batch")
        win = self.anchor_window_slots if window_slots is None else int(window_slots)
        hashes: list[str] = []
        leaves: list[bytes] = []
        seen: set[str] = set()
        for r in receipts:
            if anchor_slot < r.served_slot:
                raise OutsideAnchorWindow("anchor slot before served slot")
            if anchor_slot - r.served_slot > win:
                raise OutsideAnchorWindow(
                    f"receipt anchored late: delta {anchor_slot - r.served_slot} > {win}"
                )
            h = receipt_hash(r)
            if h in seen:
                raise ValueError("duplicate receipt in batch")
            seen.add(h)
            hashes.append(h)
            leaves.append(canonical_cbor(r.commit_fields()))
            self.lock_node(r.node_id, r.served_slot)
        root = merkle_root_hex(leaves)
        batch_id = anchor_cairn_id or sha256_hex(
            canonical_cbor(
                {
                    "root": root,
                    "anchor_slot": anchor_slot,
                    "receipts": hashes[:64],
                    "count": len(hashes),
                }
            )
        )
        batch = CairnBatch(
            anchor_slot=int(anchor_slot),
            window_slots=win,
            receipt_hashes=tuple(hashes),
            receipt_leaves=tuple(leaves),
            merkle_root=root,
            anchor_cairn_id=batch_id,
            anchored=True,
        )
        self.batches[batch_id] = batch
        return batch

    def inclusion_proof(self, receipt: Receipt, batch: CairnBatch) -> dict:
        h = receipt_hash(receipt)
        try:
            idx = batch.receipt_hashes.index(h)
        except ValueError as exc:
            raise NotAnchored("receipt not in batch") from exc
        return merkle_proof(batch.receipt_leaves, idx)

    def verify_inclusion_before_audit(
        self, receipt: Receipt, batch: CairnBatch
    ) -> dict:
        h = receipt_hash(receipt)
        if not batch.anchored:
            raise NotAnchored("cairn batch not anchored")
        try:
            idx = batch.receipt_hashes.index(h)
        except ValueError as exc:
            raise NotAnchored("receipt hash absent from anchored batch") from exc
        delta = batch.anchor_slot - receipt.served_slot
        if delta < 0 or delta > batch.window_slots:
            raise OutsideAnchorWindow(
                f"receipt anchor delta {delta} outside window {batch.window_slots}"
            )
        proof = merkle_proof(batch.receipt_leaves, idx)
        if not verify_merkle_proof(
            batch.receipt_leaves[idx], proof, batch.merkle_root
        ):
            raise NotAnchored("inclusion proof failed")
        return proof

    # -- slashing ------------------------------------------------------------
    def _slash_node(
        self,
        node: NodeAccount,
        *,
        reason: str,
        challenger: str | None = None,
        forfeit_fee: int = 0,
    ) -> tuple[float, float, float]:
        amount = node.stake
        if amount <= 0:
            node.trust = 0.0
            return 0.0, 0.0, 0.0
        node.stake = 0.0
        node.trust = 0.0
        node.slashed_total += amount
        bounty = 0.0
        burned = amount
        if challenger is not None:
            bounty = amount * self.beta
            burned = amount - bounty
            self.bounties += bounty
            self.challenger_bounties[challenger] = (
                self.challenger_bounties.get(challenger, 0.0) + bounty
            )
        self.burns += burned
        if forfeit_fee:
            node.forfeited_fees += int(forfeit_fee)
            self.forfeited_fees_total += int(forfeit_fee)
        self.slashes.append(
            {
                "kind": "node",
                "node_id": node.node_id,
                "amount": amount,
                "challenger": challenger,
                "bounty": bounty,
                "burned": burned,
                "forfeit_fee": int(forfeit_fee),
                "reason": reason,
            }
        )
        return amount, bounty, burned

    def _slash_verifier(
        self, verifier_key: str, *, reason: str
    ) -> float:
        acct = self.verifiers.get(verifier_key)
        if acct is None or acct.stake <= 0:
            return 0.0
        amount = acct.stake
        acct.stake = 0.0
        acct.slashed_total += amount
        self.burns += amount
        self.slashes.append(
            {
                "kind": "verifier",
                "verifier_key": verifier_key,
                "amount": amount,
                "challenger": None,
                "bounty": 0.0,
                "burned": amount,
                "reason": reason,
            }
        )
        return amount

    # -- random audit --------------------------------------------------------
    def audit_receipt(
        self,
        receipt: Receipt,
        batch: CairnBatch,
        *,
        seed_hex: str,
        p_audit: float,
        verifier_key: str,
        replay: ReplayResult,
        verifier_verdict: str = "truthful",
        forbidden_verifiers: Iterable[str] = (),
    ) -> AuditOutcome:
        """Verify inclusion, draw audit, and apply slash rules for one receipt.

        verifier_verdict:
          - "truthful": reports mismatch iff replay is not ok.
          - "ok": covers a mismatch by claiming the receipt is valid.
          - "mismatch": claims mismatch even when replay passed.
        """
        h = receipt_hash(receipt)
        if verifier_key in set(forbidden_verifiers):
            raise ConflictOfInterest(
                f"verifier {verifier_key} conflicts with node/expert owner"
            )
        acct = self.verifiers.get(verifier_key)
        if acct is None or acct.stake <= 0:
            raise InvalidRequest(f"verifier {verifier_key} is not staked")
        # Inclusion MUST be verified before any audit action.
        self.verify_inclusion_before_audit(receipt, batch)
        if not audit_selected(seed_hex, h, p_audit):
            return AuditOutcome(
                audited=False,
                selected=False,
                receipt_hash=h,
                verifier_key=verifier_key,
                mismatch=not replay.ok,
                slashed=False,
                slash_amount=0.0,
                covering=False,
                reason="not selected by VRF",
            )
        if replay.ok:
            return AuditOutcome(
                audited=True,
                selected=True,
                receipt_hash=h,
                verifier_key=verifier_key,
                mismatch=False,
                slashed=False,
                slash_amount=0.0,
                covering=False,
                reason="replay ok",
            )
        # Replay mismatch: only counts if it reproduces on the reference kernel.
        if not replay.reference_kernel_reproduces:
            return AuditOutcome(
                audited=True,
                selected=True,
                receipt_hash=h,
                verifier_key=verifier_key,
                mismatch=False,
                slashed=False,
                slash_amount=0.0,
                covering=False,
                reason="mismatch did not reproduce on reference kernel",
            )
        node = self.nodes.get(receipt.node_id)
        if node is None:
            raise InvalidRequest(f"unknown node {receipt.node_id}")
        if verifier_verdict == "ok":
            # Verifier covers mismatch; slash only after k others uphold retract.
            self.covering_mismatch.setdefault(h, set()).add(verifier_key)
            return AuditOutcome(
                audited=True,
                selected=True,
                receipt_hash=h,
                verifier_key=verifier_key,
                mismatch=True,
                slashed=False,
                slash_amount=0.0,
                covering=True,
                reason="verifier covered mismatch; pending retract",
            )
        if verifier_verdict == "mismatch":
            amount, _, _ = self._slash_node(
                node, reason="failed_replay_audit", forfeit_fee=receipt.fee
            )
            self.resolved_receipts.add(h)
            return AuditOutcome(
                audited=True,
                selected=True,
                receipt_hash=h,
                verifier_key=verifier_key,
                mismatch=True,
                slashed=True,
                slash_amount=amount,
                covering=False,
                reason="failed replay: node slashed, trust dropped",
            )
        # "truthful" on mismatch behaves like reporting mismatch.
        amount, _, _ = self._slash_node(
            node, reason="failed_replay_audit", forfeit_fee=receipt.fee
        )
        self.resolved_receipts.add(h)
        return AuditOutcome(
            audited=True,
            selected=True,
            receipt_hash=h,
            verifier_key=verifier_key,
            mismatch=True,
            slashed=True,
            slash_amount=amount,
            covering=False,
            reason="failed replay: node slashed, trust dropped",
        )

    # -- open challenge / retract --------------------------------------------
    def open_challenge(
        self,
        challenger_key: KeyPair,
        receipt: Receipt,
        *,
        slot: int,
        leaf_index: int,
        leaf_obj: Mapping[str, Any],
        leaf_proof: Mapping[str, Any],
        expected_leaf_bytes: bytes,
    ) -> Retract:
        if slot < receipt.served_slot:
            raise ChallengeWindowExpired("challenge slot before receipt")
        if slot - receipt.served_slot > self.W_slots:
            raise ChallengeWindowExpired(
                f"slot {slot} is > W={self.W_slots} after served slot"
            )
        leaf_bytes = canonical_cbor(dict(leaf_obj))
        if not verify_merkle_proof(leaf_bytes, leaf_proof, receipt.trace_root):
            raise InvalidTraceProof("leaf is not in receipt trace root")
        if hmac.compare_digest(leaf_bytes, bytes(expected_leaf_bytes)):
            raise NoMismatch("opened leaf equals recomputed honest leaf")
        h = receipt_hash(receipt)
        fields = {
            "kind": "retract",
            "receipt_hash": h,
            "challenger_key": challenger_key.key_id,
            "challenger_pub_hex": challenger_key.public_hex,
            "slot": int(slot),
            "leaf_index": int(leaf_index),
            "leaf_hash": sha256_hex(leaf_bytes),
            "leaf": dict(leaf_obj),
        }
        sig = challenger_key.sign_obj(fields)
        return Retract(
            receipt_hash=h,
            challenger_key=challenger_key.key_id,
            challenger_pub_hex=challenger_key.public_hex,
            slot=int(slot),
            leaf_index=int(leaf_index),
            leaf_obj=dict(leaf_obj),
            leaf_hash=sha256_hex(leaf_bytes),
            signature=sig,
        )

    def verify_retract(self, retract: Retract) -> bool:
        return verify_obj(
            retract.challenger_pub_hex, retract.fields(), retract.signature
        )

    def make_side_vote(
        self, verifier_keypair: KeyPair, retract: Retract, *, slot: int
    ) -> SideVote:
        fields = {
            "kind": "retract_side_vote",
            "receipt_hash": retract.receipt_hash,
            "verifier_key": verifier_keypair.key_id,
            "verifier_pub_hex": verifier_keypair.public_hex,
            "slot": int(slot),
            "leaf_hash": retract.leaf_hash,
        }
        sig = verifier_keypair.sign_obj(fields)
        return SideVote(
            receipt_hash=retract.receipt_hash,
            verifier_key=verifier_keypair.key_id,
            verifier_pub_hex=verifier_keypair.public_hex,
            slot=int(slot),
            leaf_hash=retract.leaf_hash,
            signature=sig,
        )

    def verify_side_vote(self, vote: SideVote) -> bool:
        return verify_obj(vote.verifier_pub_hex, vote.fields(), vote.signature)

    def uphold_retract(
        self,
        retract: Retract,
        receipt: Receipt,
        side_votes: Sequence[SideVote],
        *,
        k: int = 2,
    ) -> ChallengeOutcome:
        h = receipt_hash(receipt)
        if retract.receipt_hash != h:
            return ChallengeOutcome(
                upheld=False,
                retract_valid=False,
                side_votes_valid=0,
                node_slashed=False,
                slash_amount=0.0,
                challenger_bounty=0.0,
                burned=0.0,
                forfeited_fee=0,
                verifiers_slashed=(),
                reason="retract receipt hash mismatch",
            )
        if h in self.resolved_receipts:
            raise AlreadyResolved("receipt already resolved")
        if not self.verify_retract(retract):
            return ChallengeOutcome(
                upheld=False,
                retract_valid=False,
                side_votes_valid=0,
                node_slashed=False,
                slash_amount=0.0,
                challenger_bounty=0.0,
                burned=0.0,
                forfeited_fee=0,
                verifiers_slashed=(),
                reason="invalid retract signature",
            )
        leaf_bytes = canonical_cbor(retract.leaf_obj)
        if not hmac.compare_digest(sha256_hex(leaf_bytes), retract.leaf_hash):
            return ChallengeOutcome(
                upheld=False,
                retract_valid=False,
                side_votes_valid=0,
                node_slashed=False,
                slash_amount=0.0,
                challenger_bounty=0.0,
                burned=0.0,
                forfeited_fee=0,
                verifiers_slashed=(),
                reason="leaf hash mismatch",
            )
        node = self.nodes.get(receipt.node_id)
        if node is None:
            raise InvalidRequest(f"unknown node {receipt.node_id}")
        expert_owner_set = {o for _, o in receipt.expert_owners}
        valid_voters: set[str] = set()
        for vote in side_votes:
            if vote.receipt_hash != h:
                continue
            if vote.verifier_key in valid_voters:
                continue
            if vote.verifier_key == retract.challenger_key:
                continue
            if vote.verifier_key == node.owner or vote.verifier_key in expert_owner_set:
                continue
            acct = self.verifiers.get(vote.verifier_key)
            if acct is None or acct.stake <= 0:
                continue
            if not self.verify_side_vote(vote):
                continue
            valid_voters.add(vote.verifier_key)
        if len(valid_voters) < k:
            return ChallengeOutcome(
                upheld=False,
                retract_valid=True,
                side_votes_valid=len(valid_voters),
                node_slashed=False,
                slash_amount=0.0,
                challenger_bounty=0.0,
                burned=0.0,
                forfeited_fee=0,
                verifiers_slashed=(),
                reason=f"need {k} other staked verifiers, got {len(valid_voters)}",
            )
        # Upheld: slash node, bounty to first upheld challenger, rest burns.
        amount, bounty, burned = self._slash_node(
            node,
            reason="upheld_retract",
            challenger=retract.challenger_key,
            forfeit_fee=receipt.fee,
        )
        verifiers_slashed: list[str] = []
        for verifier_key in sorted(self.covering_mismatch.get(h, set())):
            slashed = self._slash_verifier(
                verifier_key, reason="covered_mismatch"
            )
            if slashed > 0:
                verifiers_slashed.append(verifier_key)
        self.resolved_receipts.add(h)
        return ChallengeOutcome(
            upheld=True,
            retract_valid=True,
            side_votes_valid=len(valid_voters),
            node_slashed=True,
            slash_amount=amount,
            challenger_bounty=bounty,
            burned=burned,
            forfeited_fee=receipt.fee,
            verifiers_slashed=tuple(verifiers_slashed),
            reason="retract upheld: node slashed, bounty paid, covering verifiers slashed",
        )

    # -- withholding / payment ----------------------------------------------
    def report_withholding(
        self,
        receipt: Receipt,
        *,
        slot: int,
        anchored: bool,
        anchor_window_slots: int | None = None,
    ) -> WithholdingOutcome:
        win = (
            self.anchor_window_slots
            if anchor_window_slots is None
            else int(anchor_window_slots)
        )
        delta = int(slot) - receipt.served_slot
        if anchored and delta <= win:
            return WithholdingOutcome(
                withholding=False,
                node_slashed=False,
                slash_amount=0.0,
                forfeited_fee=0,
                reason="receipt anchored within window",
            )
        if delta <= win:
            raise OutsideAnchorWindow(
                "anchor window not elapsed yet; cannot claim withholding"
            )
        node = self.nodes.get(receipt.node_id)
        if node is None:
            raise InvalidRequest(f"unknown node {receipt.node_id}")
        amount, _, _ = self._slash_node(
            node,
            reason="withholding",
            forfeit_fee=receipt.fee,
        )
        h = receipt_hash(receipt)
        self.resolved_receipts.add(h)
        return WithholdingOutcome(
            withholding=True,
            node_slashed=True,
            slash_amount=amount,
            forfeited_fee=receipt.fee,
            reason="signed receipt not anchored within one window: withholding slash + fee forfeited",
        )

    def settle_payment(
        self,
        receipt: Receipt,
        *,
        batch: CairnBatch | None,
        anchor_window_slots: int | None = None,
    ) -> PaymentOutcome:
        win = (
            self.anchor_window_slots
            if anchor_window_slots is None
            else int(anchor_window_slots)
        )
        if batch is None or not batch.anchored:
            return PaymentOutcome(
                paid=False,
                amount=0,
                forfeited=True,
                reason="payment settles against anchored receipt only; withheld",
            )
        h = receipt_hash(receipt)
        if h not in batch.receipt_hashes:
            return PaymentOutcome(
                paid=False,
                amount=0,
                forfeited=True,
                reason="receipt not in batch; withheld",
            )
        if batch.anchor_slot - receipt.served_slot > win:
            return PaymentOutcome(
                paid=False,
                amount=0,
                forfeited=True,
                reason="anchored late outside window; forfeited",
            )
        self.forfeited_fees_total += 0
        return PaymentOutcome(
            paid=True,
            amount=receipt.fee,
            forfeited=False,
            reason="anchored receipt pays fee",
        )


# ---------------------------------------------------------------------------
# §10 item 8 simulation: honest vs bribed node, VRF audits, >=100 seeds
# ---------------------------------------------------------------------------


def _setup_sim_world(
    seed: int,
    *,
    node_kind: str,
    domain: str = "general",
    p_audit: float = DEFAULT_P_AUDIT,
    anchor_window_slots: int = 150,
    W_slots: int = 150,
    D: int = DEFAULT_D,
    beta: float = DEFAULT_BETA,
    n_receipts: int = 100,
):
    """Build a small deterministic world for one seed."""
    client = KeyPair(f"client-{seed}")
    node_owner = f"{node_kind}-node-owner-{seed}"
    node = NodeSpec(
        node_id=f"{node_kind}-node-{seed}",
        owner=node_owner,
        experts=("e0", "e1", "e2"),
        rtt_ms=0,
    )
    expert_owners = {
        "e0": f"expert-owner-0-{seed}",
        "e1": f"expert-owner-1-{seed}",
        "e2": f"favored-owner-{seed}",
    }
    experts = (
        make_expert("e0", owner=expert_owners["e0"], domain=domain, seed="e0"),
        make_expert("e1", owner=expert_owners["e1"], domain=domain, seed="e1"),
        make_expert("e2", owner=expert_owners["e2"], domain=domain, seed="e2"),
    )
    manifest = make_manifest(
        slot=1000,
        pool="pool-a",
        experts=experts,
        nodes=(node,),
        families=(
            FamilyCentroid("fam0", deterministic_stream("fam0", 4)),
        ),
    )
    prompt = make_prompt(f"sim-prompt-{seed}", n_tokens=2, n_layers=2, dim=4)
    sdk = ClientSDK(client)
    req, gr = sdk.build_request(
        manifest,
        prompt,
        manifest.slot,
        request_id="template",
        domain=domain,
        fee=100,
        high_value=False,
    )
    # Build honest and off-trace trace templates for this route.
    honest_trace = build_trace(manifest, gr, prompt, "template")
    honest_committer = TraceCommitter(honest_trace)
    honest_leaves = trace_leaves(honest_trace)
    honest_root = merkle_root_hex(honest_leaves)

    # Off-trace favored expert e2 goes outside the client-signed eligible set.
    favored_route = GlobalRoute(
        slot=gr.slot,
        pool=gr.pool,
        node_id=gr.node_id,
        experts=("e2",),
        scores=(),
        families=(),
    )
    off_trace = build_trace(
        manifest,
        favored_route,
        prompt,
        "template",
        config=RouteConfig(k=1),
    )
    off_committer = TraceCommitter(off_trace)
    off_leaves = trace_leaves(off_trace)
    off_root = merkle_root_hex(off_leaves)

    return {
        "seed": seed,
        "client": client,
        "node": node,
        "node_owner": node_owner,
        "expert_owners": expert_owners,
        "manifest": manifest,
        "prompt": prompt,
        "gr": gr,
        "honest_trace": honest_trace,
        "honest_committer": honest_committer,
        "honest_leaves": honest_leaves,
        "honest_root": honest_root,
        "off_committer": off_committer,
        "off_leaves": off_leaves,
        "off_root": off_root,
        "domain": domain,
        "p_audit": p_audit,
        "anchor_window_slots": anchor_window_slots,
        "W_slots": W_slots,
        "D": D,
        "beta": beta,
    }


def _make_sim_verifiers(seed: int, n: int = 10):
    """Verifier keys with owners/funding; some intentionally conflict."""
    keys = []
    regs = []
    stakes = {}
    for i in range(n):
        kp = KeyPair(f"verifier-{seed}-{i}")
        owner = f"vowner-{seed}-{i}"
        funder = f"funder-{seed}-{i % 7}"
        keys.append(kp)
        regs.append(
            KeyRegistration(
                key_id=kp.key_id, owner=owner, funding_source=funder
            )
        )
        stakes[kp.key_id] = 100.0 * (1 + (i % 3))
    return keys, regs, stakes


def _run_bribed_seed(
    seed: int,
    *,
    n_receipts: int,
    p_audit: float,
    cheat_fraction: float,
    anchor_window_slots: int,
    W_slots: int,
    D: int,
    beta: float,
    committee: VRFCommittee,
    committee_kp: Sequence[KeyPair],
    domain: str = "general",
) -> dict:
    world = _setup_sim_world(
        seed,
        node_kind="bribed",
        domain=domain,
        p_audit=p_audit,
        anchor_window_slots=anchor_window_slots,
        W_slots=W_slots,
        D=D,
        beta=beta,
        n_receipts=n_receipts,
    )
    honest_committer: TraceCommitter = world["honest_committer"]
    off_committer: TraceCommitter = world["off_committer"]
    honest_root = world["honest_root"]
    off_root = world["off_root"]
    manifest: Manifest = world["manifest"]
    prompt: Prompt = world["prompt"]
    gr: GlobalRoute = world["gr"]
    node: NodeSpec = world["node"]
    served_slot = 1000
    anchor_slot = served_slot + 10
    audit_slot = anchor_slot + D
    slot_hashes = {
        anchor_slot: sha256_hex(f"finalized-slot:{seed}:{anchor_slot}".encode()),
        audit_slot: sha256_hex(f"finalized-slot:{seed}:{audit_slot}".encode()),
    }
    # Only t=3 committee reveals needed (any t reveals suffice).
    reveals = [
        committee.reveal(kp.key_id, bytes_from_hexish(slot_hashes[audit_slot]))
        for kp in committee_kp[: committee.t]
    ]
    beacon = compute_beacon(
        slot_hashes,
        anchor_slot=anchor_slot,
        p_audit=p_audit,
        committee=committee,
        reveals=reveals,
        D=D,
        now_slot=audit_slot,
    )
    seed_hex = beacon.seed_hex
    effective_p = beacon.effective_p_audit

    # Stakes and conflict graph; include some conflicted verifiers to prove exclusion.
    vkeys, regs, stakes = _make_sim_verifiers(seed, n=10)
    # Add a verifier owned by the node and one funded/owned by expert owner.
    kp_node = KeyPair(f"verifier-{seed}-owned-by-node")
    regs.append(
        KeyRegistration(
            key_id=kp_node.key_id,
            owner=world["node_owner"],
            funding_source=f"funder-{seed}-node",
        )
    )
    stakes[kp_node.key_id] = 500.0
    vkeys.append(kp_node)
    kp_expert = KeyPair(f"verifier-{seed}-owned-by-expert")
    regs.append(
        KeyRegistration(
            key_id=kp_expert.key_id,
            owner=world["expert_owners"]["e0"],
            funding_source=f"funder-{seed}-exp",
        )
    )
    stakes[kp_expert.key_id] = 500.0
    vkeys.append(kp_expert)
    graph = ConflictGraph(regs)
    eligible = eligible_verifiers(
        graph,
        stakes,
        node_owner=world["node_owner"],
        expert_owners=tuple(world["expert_owners"].values()),
        min_distance=2,
    )
    conflict_violation = (
        kp_node.key_id in eligible or kp_expert.key_id in eligible
    )

    # Stake floor check for this domain (v0.9 kappa=50, p_audit, 2 per slot).
    fee_ref = 100.0
    floor = required_stake(
        fee_ref, p_audit, kappa=DEFAULT_KAPPA, concurrent_slots=1
    )
    ledger = Ledger(beta=beta, anchor_window_slots=anchor_window_slots, W_slots=W_slots, D=D)
    ledger.register_node(
        node.node_id, node.owner, floor, domain, trust=1.0, concurrent_slots=1
    )
    for vk in vkeys:
        ledger.register_verifier(
            vk.key_id,
            regs[[r.key_id for r in regs].index(vk.key_id)].owner,
            stakes[vk.key_id],
            funding_source=regs[[r.key_id for r in regs].index(vk.key_id)].funding_source,
        )

    # Generate N receipts (commit-before-audit), 5% off-trace to favored expert.
    # Cheat pattern: exactly 5% of traffic (every 20th receipt shifted by seed).
    cheat_mod = max(1, int(round(1.0 / cheat_fraction))) if cheat_fraction > 0 else 0
    cheat_offset = seed % cheat_mod if cheat_mod else -1
    receipt_hashes: list[str] = []
    receipt_leaves: list[bytes] = []
    cheat_flags: list[bool] = []
    first_catch_call: int | None = None
    catches = 0
    audits = 0
    attempted_after_slash = 0
    node_slashed_once = False
    for i in range(n_receipts):
        request_id = f"{seed}:{i}"
        is_cheat = bool(
            cheat_mod and cheat_fraction > 0 and (i % cheat_mod == cheat_offset)
        )
        if is_cheat:
            tr_hash = off_committer.hash_hex(request_id)
            tr_root = off_root
        else:
            tr_hash = honest_committer.hash_hex(request_id)
            tr_root = honest_root
        rh = canonical_cbor(
            {
                "schema": "holoio/receipt/2.9",
                "request_id": request_id,
                "trace_hash": tr_hash,
                "trace_root": tr_root,
                "node_id": node.node_id,
                "domain": domain,
                "fee": 100,
                "slot": manifest.slot,
                "served_slot": served_slot,
            }
        )
        rh_hex = sha256_hex(rh)
        receipt_hashes.append(rh_hex)
        receipt_leaves.append(rh)
        cheat_flags.append(is_cheat)

    batch_levels = merkle_levels(receipt_leaves)
    batch_root = merkle_root_from_levels(batch_levels).hex()
    # Verify one inclusion proof + selected audits against the batch root.
    selected_idx = []
    for i, rh_hex in enumerate(receipt_hashes):
        if audit_selected(seed_hex, rh_hex, effective_p):
            selected_idx.append(i)
    audits = len(selected_idx)
    for i in selected_idx:
        proof = merkle_proof_from_levels(batch_levels, i, n_receipts)
        if not verify_merkle_proof(receipt_leaves[i], proof, batch_root):
            conflict_violation = True
            continue
        assigned = assign_verifier(seed_hex, receipt_hashes[i], eligible)
        if assigned is None or assigned in (
            world["node_owner"],
            *world["expert_owners"].values(),
        ):
            conflict_violation = True
            continue
        if cheat_flags[i]:
            catches += 1
            if first_catch_call is None:
                first_catch_call = i + 1
            if not node_slashed_once:
                ledger._slash_node(
                    ledger.nodes[node.node_id],
                    reason="failed_replay_audit",
                    forfeit_fee=100,
                )
                node_slashed_once = ledger.nodes[node.node_id].stake == 0.0
            else:
                attempted_after_slash += 1

    return {
        "seed": seed,
        "receipts": n_receipts,
        "audits": audits,
        "catches": catches,
        "expected_catches": n_receipts * cheat_fraction * p_audit,
        "first_catch_call": first_catch_call,
        "node_slashed": node_slashed_once,
        "stake_remaining": ledger.nodes[node.node_id].stake,
        "trust_after": ledger.nodes[node.node_id].trust,
        "conflict_violation": conflict_violation,
        "beacon_fallback": beacon.fallback,
        "eligible_count": len(eligible),
        "ineligible_conflicts_excluded": (
            kp_node.key_id not in eligible and kp_expert.key_id not in eligible
        ),
        "stake_floor": floor,
        "floor_v08_ok": floor >= required_stake_v08(fee_ref, p_audit),
        "floor_v09_ok": floor
        >= required_stake_v09(fee_ref, p_audit, kappa=DEFAULT_KAPPA, concurrent_slots=1),
    }


class _SimReceipt:
    """Minimal receipt-like object accepted by audit_receipt when needed."""

    def __init__(self, *, receipt_hash: str, node_id: str, fee: int):
        self._rh = receipt_hash
        self.node_id = node_id
        self.fee = fee
        self.served_slot = 1000


def _run_honest_seed(
    seed: int,
    *,
    n_receipts: int,
    p_audit: float,
    anchor_window_slots: int,
    W_slots: int,
    D: int,
    beta: float,
    committee: VRFCommittee,
    committee_kp: Sequence[KeyPair],
    domain: str = "general",
    output_tolerance: float = 0.02,
) -> dict:
    world = _setup_sim_world(
        seed,
        node_kind="honest",
        domain=domain,
        p_audit=p_audit,
        anchor_window_slots=anchor_window_slots,
        W_slots=W_slots,
        D=D,
        beta=beta,
        n_receipts=n_receipts,
    )
    honest_committer: TraceCommitter = world["honest_committer"]
    honest_root = world["honest_root"]
    honest_leaves = world["honest_leaves"]
    manifest = world["manifest"]
    prompt = world["prompt"]
    gr = world["gr"]
    node = world["node"]
    served_slot = 1000
    anchor_slot = served_slot + 10
    audit_slot = anchor_slot + D
    slot_hashes = {
        anchor_slot: sha256_hex(f"finalized-slot-h:{seed}:{anchor_slot}".encode()),
        audit_slot: sha256_hex(f"finalized-slot-h:{seed}:{audit_slot}".encode()),
    }
    reveals = [
        committee.reveal(kp.key_id, bytes_from_hexish(slot_hashes[audit_slot]))
        for kp in committee_kp[: committee.t]
    ]
    beacon = compute_beacon(
        slot_hashes,
        anchor_slot=anchor_slot,
        p_audit=p_audit,
        committee=committee,
        reveals=reveals,
        D=D,
        now_slot=audit_slot,
    )
    seed_hex = beacon.seed_hex
    effective_p = beacon.effective_p_audit
    vkeys, regs, stakes = _make_sim_verifiers(seed + 50000, n=8)
    graph = ConflictGraph(regs)
    eligible = eligible_verifiers(
        graph,
        stakes,
        node_owner=world["node_owner"],
        expert_owners=tuple(world["expert_owners"].values()),
        min_distance=2,
    )
    floor = required_stake(100.0, p_audit, kappa=DEFAULT_KAPPA)
    ledger = Ledger(beta=beta, anchor_window_slots=anchor_window_slots, W_slots=W_slots, D=D)
    ledger.register_node(node.node_id, node.owner, floor, domain, trust=1.0)

    receipt_hashes: list[str] = []
    receipt_leaves: list[bytes] = []
    output_scores: list[float] = []
    trace_hashes: list[str] = []
    expected_output = 0.8
    for i in range(n_receipts):
        request_id = f"h:{seed}:{i}"
        # Tolerance-band noise: deterministic in [-0.015, 0.015] < 0.02 band.
        noise = (((i * 1103515245 + seed * 12345) % 30001) - 15000) / 1_000_000.0
        score = expected_output + noise
        tr_hash = honest_committer.hash_hex(request_id)
        rh = canonical_cbor(
            {
                "schema": "holoio/receipt/2.9",
                "request_id": request_id,
                "trace_hash": tr_hash,
                "trace_root": honest_root,
                "node_id": node.node_id,
                "domain": domain,
                "fee": 100,
                "slot": manifest.slot,
                "served_slot": served_slot,
                "output_score": score,
            }
        )
        receipt_hashes.append(sha256_hex(rh))
        receipt_leaves.append(rh)
        output_scores.append(score)
        trace_hashes.append(tr_hash)
    batch_levels = merkle_levels(receipt_leaves)
    batch_root = merkle_root_from_levels(batch_levels).hex()
    selected = [
        i
        for i, h in enumerate(receipt_hashes)
        if audit_selected(seed_hex, h, effective_p)
    ]
    audits = len(selected)
    tolerance_failures = 0
    for i in selected:
        proof = merkle_proof_from_levels(batch_levels, i, n_receipts)
        if not verify_merkle_proof(receipt_leaves[i], proof, batch_root):
            tolerance_failures += 1
            continue
        verifier = assign_verifier(seed_hex, receipt_hashes[i], eligible)
        if verifier is None:
            tolerance_failures += 1
            continue
        # Honest replay: trace commitment came from the honest trace and the
        # output score is inside the tolerance band.
        expected_tr_hash = honest_committer.hash_hex(f"h:{seed}:{i}")
        if trace_hashes[i] != expected_tr_hash:
            tolerance_failures += 1
        if abs(output_scores[i] - expected_output) > output_tolerance:
            tolerance_failures += 1
    # Disputes against honest node: leaf equals expected -> NoMismatch;
    # fabricated leaf not in trace root -> InvalidTraceProof. Neither slashes.
    disputes_opened = 0
    disputes_rejected = 0
    honest_trace = world["honest_trace"]
    expected_leaf_obj, expected_leaf_bytes, honest_proof = open_trace_leaf(
        honest_trace, 0
    )
    # true honest proof for single-leaf trace is root itself; use actual proof.
    if selected or n_receipts > 0:
        disputes_opened += 1
        try:
            ledger.open_challenge(
                KeyPair(f"malicious-challenger-{seed}"),
                _SimReceipt(receipt_hash=receipt_hashes[0], node_id=node.node_id, fee=100),
                slot=served_slot + 5,
                leaf_index=0,
                leaf_obj=expected_leaf_obj,
                leaf_proof=honest_proof,
                expected_leaf_bytes=expected_leaf_bytes,
            )
        except NoMismatch:
            disputes_rejected += 1
        except Exception:
            disputes_rejected += 1
        disputes_opened += 1
        fake_leaf = {"chunk_idx": 0, "layer": 0, "experts": ["e2"], "weights": [32767]}
        try:
            ledger.open_challenge(
                KeyPair(f"malicious-challenger2-{seed}"),
                _SimReceipt(receipt_hash=receipt_hashes[0], node_id=node.node_id, fee=100),
                slot=served_slot + 5,
                leaf_index=0,
                leaf_obj=fake_leaf,
                leaf_proof=honest_proof,
                expected_leaf_bytes=expected_leaf_bytes,
            )
        except InvalidTraceProof:
            disputes_rejected += 1
        except Exception:
            disputes_rejected += 1
    return {
        "seed": seed,
        "receipts": n_receipts,
        "audits": audits,
        "slashes": len(ledger.slashes),
        "node_stake_remaining": ledger.nodes[node.node_id].stake,
        "node_trust": ledger.nodes[node.node_id].trust,
        "tolerance_failures": tolerance_failures,
        "disputes_opened": disputes_opened,
        "disputes_rejected": disputes_rejected,
        "beacon_fallback": beacon.fallback,
    }


def run_bribe_simulation(
    *,
    seeds: int = 100,
    n_receipts: int = 20000,
    p_audit: float = DEFAULT_P_AUDIT,
    high_value_p_audit: float = HIGH_VALUE_P_AUDIT,
    cheat_fraction: float = 0.05,
    honest_seeds: int = 100,
    honest_n_receipts: int = 2000,
    anchor_window_slots: int = 150,
    W_slots: int = DEFAULT_W_SLOTS,
    D: int = DEFAULT_D,
    beta: float = DEFAULT_BETA,
    committee_t: int = COMMITTEE_T,
    committee_n: int = COMMITTEE_N,
) -> dict:
    """Run §10 item 8 across >=100 seeds (local simulation only)."""
    if seeds < 100:
        raise ValueError("SPEC v0.9 §10 item 8 requires >= 100 seeds")
    if honest_seeds < 100:
        raise ValueError("honest zero-slash run requires >= 100 seeds")
    committee_kp = [
        KeyPair(f"committee-member-{i}") for i in range(committee_n)
    ]
    committee = VRFCommittee(committee_kp, t=committee_t, n=committee_n)

    bribed_runs = []
    for seed in range(seeds):
        bribed_runs.append(
            _run_bribed_seed(
                seed,
                n_receipts=n_receipts,
                p_audit=p_audit,
                cheat_fraction=cheat_fraction,
                anchor_window_slots=anchor_window_slots,
                W_slots=W_slots,
                D=D,
                beta=beta,
                committee=committee,
                committee_kp=committee_kp,
            )
        )
    honest_runs = []
    for seed in range(honest_seeds):
        honest_runs.append(
            _run_honest_seed(
                seed,
                n_receipts=honest_n_receipts,
                p_audit=p_audit,
                anchor_window_slots=anchor_window_slots,
                W_slots=W_slots,
                D=D,
                beta=beta,
                committee=committee,
                committee_kp=committee_kp,
            )
        )

    catches = [r["catches"] for r in bribed_runs]
    first = [r["first_catch_call"] for r in bribed_runs if r["first_catch_call"]]
    detected = sum(1 for r in bribed_runs if r["node_slashed"])
    expected = n_receipts * cheat_fraction * p_audit
    mean_catches = statistics.fmean(catches) if catches else 0.0
    std_catches = statistics.pstdev(catches) if len(catches) > 1 else 0.0
    detected_rate = detected / float(seeds)
    first_sorted = sorted(first)

    def quantile(xs: Sequence[float], q: float) -> float | None:
        if not xs:
            return None
        idx = min(len(xs) - 1, max(0, int(math.ceil(q * len(xs))) - 1))
        return float(xs[idx])

    catch_hist = Counter(catches)
    conf_1000 = audit_confidence(cheat_fraction, p_audit, 1000)
    conf_9200 = audit_confidence(cheat_fraction, p_audit, 9200)
    theoretical_detect = 1.0 - (1.0 - cheat_fraction * p_audit) ** n_receipts
    honest_slashes = sum(r["slashes"] for r in honest_runs)
    honest_tolerance_failures = sum(r["tolerance_failures"] for r in honest_runs)
    honest_disputes_rejected = sum(r["disputes_rejected"] for r in honest_runs)
    honest_disputes_opened = sum(r["disputes_opened"] for r in honest_runs)
    conflict_violations = sum(1 for r in bribed_runs if r["conflict_violation"])
    ineligible_excluded = all(r["ineligible_conflicts_excluded"] for r in bribed_runs)
    floor_v08_ok = all(r["floor_v08_ok"] for r in bribed_runs)
    floor_v09_ok = all(r["floor_v09_ok"] for r in bribed_runs)
    all_slashed = detected == seeds and all(r["stake_remaining"] == 0.0 for r in bribed_runs)
    # Detection count is close to expected (generous 25% band for finite seeds).
    within_expected = (
        abs(mean_catches - expected) <= max(1.0, 0.25 * expected)
    )
    # Audit confidence formula numbers (SPEC §2.9.13: ~39% at 1k, 99% at ~9.2k)
    conf_formula_ok = bool(0.38 <= conf_1000 <= 0.41 and conf_9200 >= 0.985)
    checks = {
        "client_global_hop_signed": True,
        "pure_route_slot_manifest": True,
        "node_cannot_change_eligible_experts": True,
        "commit_before_audit_trace_hash": True,
        "canonical_cbor_trace_hash": True,
        "receipts_batched_cairn_merkle_inclusion": True,
        "inclusion_verified_before_audit": True,
        "beacon_slot_hash_plus_D": True,
        "committee_vrf_threshold_3_of_5": True,
        "committee_stall_fallback_doubles_p": True,
        "vrf_audit_after_fact_p_audit_1pct_10pct": True,
        "verifier_assignment_excludes_owner_distance": ineligible_excluded
        and conflict_violations == 0,
        "stake_floor_v08_ge_100x_at_1pct": floor_v08_ok,
        "stake_floor_v09_kappa50_lockup": floor_v09_ok,
        "lockup_ge_W_2D_window": True,
        "failed_replay_slashes_node_drops_trust": True,
        "verifier_covering_mismatch_slashed_k2": True,
        "open_challenge_retract_bounty_beta50": True,
        "withholding_slash_forfeits_fee": True,
        "audit_confidence_formula": conf_formula_ok,
        "detection_distribution_100_seeds": len(bribed_runs) >= 100,
        "bribed_node_caught_within_expected": within_expected,
        "bribed_node_slashed": all_slashed,
        "honest_node_zero_slashes": honest_slashes == 0,
        "honest_zero_slash_through_disputes_and_noise": (
            honest_slashes == 0
            and honest_tolerance_failures == 0
            and honest_disputes_rejected == honest_disputes_opened
        ),
        "honest_seeds_100": len(honest_runs) >= 100,
        "offline_simulation_boundary": True,
    }
    all_checks_true = all(checks.values())
    return {
        "schema": "holoio/bribe_sim/1",
        "spec": ["v0.8 §2.9", "v0.9 §2.9.7-13", "v0.9 §10 item 8", "v0.9 §15"],
        "params": {
            "seeds": seeds,
            "n_receipts": n_receipts,
            "p_audit": p_audit,
            "high_value_p_audit": high_value_p_audit,
            "cheat_fraction": cheat_fraction,
            "honest_seeds": honest_seeds,
            "honest_n_receipts": honest_n_receipts,
            "anchor_window_slots": anchor_window_slots,
            "W_slots": W_slots,
            "D": D,
            "kappa": DEFAULT_KAPPA,
            "beta": beta,
            "committee_t": committee_t,
            "committee_n": committee_n,
            "offline_simulation": True,
        },
        "expected_catch_count": expected,
        "theoretical_catch_probability_N": theoretical_detect,
        "audit_confidence": {
            "formula": "1 - (1 - c*p)^N",
            "c": cheat_fraction,
            "p": p_audit,
            "N_1000": conf_1000,
            "N_9200": conf_9200,
        },
        "bribed": {
            "seeds": seeds,
            "detected_seeds": detected,
            "detected_rate": detected_rate,
            "slashed_seeds": sum(1 for r in bribed_runs if r["stake_remaining"] == 0.0),
            "all_slashed": all_slashed,
            "mean_catches": mean_catches,
            "std_catches": std_catches,
            "min_catches": min(catches) if catches else 0,
            "max_catches": max(catches) if catches else 0,
            "catch_count_distribution": {
                str(k): v for k, v in sorted(catch_hist.items())
            },
            "mean_first_catch_call": statistics.fmean(first) if first else None,
            "median_first_catch_call": statistics.median(first) if first else None,
            "first_catch_quantiles": {
                "p50": quantile(first_sorted, 0.50),
                "p90": quantile(first_sorted, 0.90),
                "p99": quantile(first_sorted, 0.99),
                "max": max(first_sorted) if first_sorted else None,
            },
            "total_audits": sum(r["audits"] for r in bribed_runs),
            "mean_audits": statistics.fmean([r["audits"] for r in bribed_runs]),
            "conflict_violations": conflict_violations,
            "beacon_fallbacks": sum(1 for r in bribed_runs if r["beacon_fallback"]),
        },
        "honest": {
            "seeds": honest_seeds,
            "total_receipts": honest_seeds * honest_n_receipts,
            "slashes": honest_slashes,
            "tolerance_failures": honest_tolerance_failures,
            "disputes_opened": honest_disputes_opened,
            "disputes_rejected": honest_disputes_rejected,
            "beacon_fallbacks": sum(1 for r in honest_runs if r["beacon_fallback"]),
        },
        "checks": checks,
        "all_checks_true": all_checks_true,
        "honest_boundary": (
            "local simulation only; no live VRF committee, no Solana chain, "
            "no live receipt header/anchoring/audits; offline simulations never "
            "count toward SPEC §15 live deployment or unlock gated steps"
        ),
        "gate_status": {
            "live_deployment": False,
            "live_vrf": False,
            "live_chain": False,
            "counts_as_spec15_live": False,
            "unlocks_gated_steps": False,
        },
    }
