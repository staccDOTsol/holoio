"""WAN router for SPEC v0.7 §2.1-2.8.

Synthetic-compatible reference implementation.  It does not require torch: all
routing math is int16 fixed-point after L2 normalisation, so two independent
nodes given the same slot, prompt and manifest prototypes produce the same
route, trace hash and sampling seed.

Key pieces
----------
§2.1  two-level routing: global per-request/per-chunk (C=64) node choice with
      coverage-weighted score minus lambda*RTT, local per-token/per-layer Arrow
      over resident adapters only, migration at chunk boundaries when another
      node wins by > mu, pool hop first hop.
§2.2  slot-pinned pure route(slot, prompt, prototypes(manifest(slot))); accept
      slots within R=5 anchor windows; in-flight requests finish on their start.
§2.3  int16 fixed-point |cosine| scores, ties by expert hash, hysteresis
      epsilon=0.02, router trace hash over chosen experts+weights per chunk,
      replay without re-routing, spot-check mismatch detection.
§2.4  sampling seed = H(slot_hash || request_id).
§2.5  churn: mask experts with no live replica, hedge to a second replica after
      tau=2*p50, top-k falls through, prototypes keyed by expert hash.
§2.6  prototype normalisation, GenKnowSub hook, per-expert share cap s_max=25%
      per anchor window, trace-mismatch detection.
§2.7  retrain creates a new expert hash; stale prototypes cannot route to it.
§2.8  coarse-to-fine prototype families above a threshold.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import dataclass, replace
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

# ---------------------------------------------------------------------------
# Open parameters from SPEC v0.7 §2
# ---------------------------------------------------------------------------
CHUNK_TOKENS = 64
R_WINDOWS = 5
EPSILON = 0.02
MU = 0.02
S_MAX = 0.25
COARSE_THRESHOLD = 200

INT16_MAX = 32767
EPS_I16 = int(round(EPSILON * INT16_MAX))       # 655
MU_I16 = int(round(MU * INT16_MAX))             # 655
DECILE_I16 = int(round(0.1 * INT16_MAX))        # 3277, one score decile
LAMBDA_DECILE_PER_100MS = DECILE_I16            # 100 ms costs DECILE_I16
DEFAULT_ANCHOR_WINDOW_SLOTS = 1800


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------
class RouterError(Exception):
    pass


class StaleSlotError(RouterError):
    pass


class SlotMismatchError(RouterError):
    pass


class NoRoutableExpertError(RouterError):
    pass


# ---------------------------------------------------------------------------
# Fixed-point numeric helpers
# ---------------------------------------------------------------------------
def _round_half_away(x: np.ndarray) -> np.ndarray:
    return np.where(x >= 0, np.floor(x + 0.5), -np.floor(-x + 0.5))


def l2_normalize_rows(arr: np.ndarray) -> np.ndarray:
    """L2-normalise the last axis in float64."""
    a = np.asarray(arr, dtype=np.float64)
    norm = np.linalg.norm(a, axis=-1, keepdims=True)
    out = np.zeros_like(a)
    nz = norm[..., 0] > 0
    out[nz] = a[nz] / norm[nz]
    return out


def quantize_vectors(arr: np.ndarray) -> np.ndarray:
    """L2-normalise last axis and quantize to int16 (scale 32767)."""
    a = np.asarray(arr)
    if a.dtype == np.int16:
        return a
    n = l2_normalize_rows(a)
    return np.clip(_round_half_away(n * INT16_MAX), -INT16_MAX, INT16_MAX).astype(np.int16)


def quantize_vector(vec: Iterable[float]) -> np.ndarray:
    return quantize_vectors(np.asarray(vec, dtype=np.float64))


def quantize_prototypes(protos: np.ndarray) -> np.ndarray:
    """Quantize [..., L, d] prototype array, keeping int16 inputs unchanged."""
    a = np.asarray(protos)
    if a.dtype == np.int16:
        return a
    return quantize_vectors(a)


def abs_cosine_i16_from_dots(dots: np.ndarray) -> np.ndarray:
    """Convert int16-scale dot products (sum a*b, a,b in [-32767,32767])
    into absolute int16 cosine scores in [0, 32767].

    Purely integer arithmetic so independent nodes agree bit-for-bit.
    """
    d = np.asarray(dots, dtype=np.int64)
    ad = np.abs(d)
    q = (ad + (INT16_MAX // 2)) // INT16_MAX
    return np.clip(q, 0, INT16_MAX).astype(np.int64)


def score_tokens_vs_layer(tokens_q: np.ndarray, protos_q: np.ndarray) -> np.ndarray:
    """Return int64 [T, E] absolute cosine scores (int16 scale)."""
    if tokens_q.size == 0 or protos_q.size == 0:
        return np.zeros((tokens_q.shape[0], protos_q.shape[0]), dtype=np.int64)
    dots = tokens_q.astype(np.int64) @ protos_q.astype(np.int64).T
    return abs_cosine_i16_from_dots(dots)


def score_vector_vs_protos(pool_q: np.ndarray, protos_q: np.ndarray) -> np.ndarray:
    """Score [L, d] pooled prompt vector against [E, L, d] prototypes -> [E]."""
    pool_q = np.asarray(pool_q, dtype=np.int16)
    protos_q = np.asarray(protos_q, dtype=np.int16)
    if protos_q.shape[0] == 0:
        return np.zeros((0,), dtype=np.int64)
    L = pool_q.shape[0]
    acc = np.zeros((protos_q.shape[0],), dtype=np.int64)
    for l in range(L):
        dots = protos_q[:, l, :].astype(np.int64) @ pool_q[l].astype(np.int64)
        acc += abs_cosine_i16_from_dots(dots)
    if L > 1:
        acc = (acc + (L // 2)) // L
    return acc


def _pooled_prefix_q(cumsum: np.ndarray, end: int) -> np.ndarray:
    """Mean-pool the first `end` tokens per layer, then L2-normalise + int16.

    cumsum has shape [L, T, d] (int64 cumulative sums of quantized tokens).
    """
    L, _, d = cumsum.shape
    end = max(1, int(end))
    sums = cumsum[:, end - 1, :]                   # [L, d]
    vec = sums.astype(np.float64) / float(end)
    norm = np.linalg.norm(vec, axis=1, keepdims=True)
    out = np.zeros((L, d), dtype=np.float64)
    nz = norm[:, 0] > 0
    out[nz] = vec[nz] / norm[nz]
    return np.clip(_round_half_away(out * INT16_MAX), -INT16_MAX, INT16_MAX).astype(np.int16)


# ---------------------------------------------------------------------------
# Arrow / GenKnowSub fingerprints
# ---------------------------------------------------------------------------
def fingerprint(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    """Arrow fingerprint (SPEC §2): top right singular vector of B @ A.

    A has shape [r, d], B has shape [d, r].  Uses the exact QR/SVD recipe from
    SPEC so rank-1 and low-rank LoRA updates produce a unit prototype.
    """
    A = np.asarray(A, dtype=np.float64)
    B = np.asarray(B, dtype=np.float64)
    if A.ndim == 1:
        A = A[None, :]
    if B.ndim == 1:
        B = B[:, None]
    Qa, Ra = np.linalg.qr(A.T)
    Qb, Rb = np.linalg.qr(B)
    U, S, Vh = np.linalg.svd(Rb @ Ra.T)
    v = Qa @ Vh[0]
    n = np.linalg.norm(v)
    if n > 0:
        v = v / n
    return v


def arrow_prototype_i16(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    return quantize_vector(fingerprint(A, B))


class GenKnowSubHook:
    """GenKnowSub: subtract a trained general adapter update before fingerprints.

    The general update is B_g @ A_g.  We keep the subtraction as a stacked
    low-rank system so the Arrow QR/SVD recipe still applies directly:
        [B_e, B_g] @ [A_e; -A_g] = B_e A_e - B_g A_g
    """

    def __init__(self, general_A: np.ndarray, general_B: np.ndarray):
        self.general_A = np.asarray(general_A, dtype=np.float64)
        self.general_B = np.asarray(general_B, dtype=np.float64)
        if self.general_A.ndim == 1:
            self.general_A = self.general_A[None, :]
        if self.general_B.ndim == 1:
            self.general_B = self.general_B[:, None]

    def delta(self, A: np.ndarray, B: np.ndarray) -> np.ndarray:
        return np.asarray(B, dtype=np.float64) @ np.asarray(A, dtype=np.float64) - (
            self.general_B @ self.general_A
        )

    def subtracted_system(self, A: np.ndarray, B: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        A = np.asarray(A, dtype=np.float64)
        B = np.asarray(B, dtype=np.float64)
        if A.ndim == 1:
            A = A[None, :]
        if B.ndim == 1:
            B = B[:, None]
        A_comb = np.vstack([A, -self.general_A])
        B_comb = np.hstack([B, self.general_B])
        return A_comb, B_comb

    def prototype(self, A: np.ndarray, B: np.ndarray) -> np.ndarray:
        A_comb, B_comb = self.subtracted_system(A, B)
        return arrow_prototype_i16(A_comb, B_comb)


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class RouterConfig:
    chunk_size: int = CHUNK_TOKENS
    r_windows: int = R_WINDOWS
    anchor_window_slots: int = DEFAULT_ANCHOR_WINDOW_SLOTS
    migration_mu_i16: int = MU_I16
    hysteresis_eps_i16: int = EPS_I16
    top_k: int = 2
    coverage_top_k: int = 4
    latency_decile_i16: int = LAMBDA_DECILE_PER_100MS  # per 100 ms
    share_cap: float = S_MAX
    coarse_threshold: int = COARSE_THRESHOLD
    max_families: int = 16
    coarse_top_families: int = 2
    use_coarse_to_fine: bool = True
    softmax_temp: float = 0.15
    global_mode: str = "chunk"  # "chunk" or "request"
    scheme_version: str = "router_wan/v0.7"


@dataclass(frozen=True)
class ExpertSpec:
    expert_hash: str
    prototypes: np.ndarray  # int16 [L, d], L2-normalised per layer
    verified: bool = True
    trust: float = 1.0
    pool: str = "base"
    parent: Optional[str] = None
    domain: str = ""
    retrained_from: Optional[str] = None


@dataclass(frozen=True)
class NodeSpec:
    node_id: str
    rtt_ms: float
    held: frozenset[str]
    live: Optional[frozenset[str]] = None  # None means all held are live

    @property
    def live_held(self) -> frozenset[str]:
        if self.live is None:
            return frozenset(self.held)
        return frozenset(self.held) & frozenset(self.live)


@dataclass(frozen=True)
class Manifest:
    slot: int
    slot_hash: str
    pool: str
    experts: Dict[str, ExpertSpec]
    nodes: Dict[str, NodeSpec]
    families: Optional[Dict[str, Tuple[str, ...]]] = None


@dataclass(frozen=True)
class PrototypeSnapshot:
    slot: int
    slot_hash: str
    pool: str
    experts: Dict[str, ExpertSpec]   # verified + trust>0 only (gated)
    nodes: Dict[str, NodeSpec]
    families: Tuple[Tuple[str, ...], ...] = ()
    family_protos: Optional[np.ndarray] = None  # int16 [F, L, d]
    coarse_to_fine: bool = False


@dataclass(frozen=True)
class Prompt:
    request_id: str
    layers: np.ndarray  # int16 [L, T, d]
    pool: Optional[str] = None

    @property
    def num_tokens(self) -> int:
        return int(self.layers.shape[1])

    @property
    def num_layers(self) -> int:
        return int(self.layers.shape[0])


def make_expert(
    expert_hash: str,
    prototypes: np.ndarray,
    *,
    verified: bool = True,
    trust: float = 1.0,
    pool: str = "base",
    parent: Optional[str] = None,
    domain: str = "",
    retrained_from: Optional[str] = None,
) -> ExpertSpec:
    protos = quantize_prototypes(prototypes)
    protos.setflags(write=False)
    return ExpertSpec(
        expert_hash=expert_hash,
        prototypes=protos,
        verified=verified,
        trust=trust,
        pool=pool,
        parent=parent,
        domain=domain,
        retrained_from=retrained_from,
    )


def make_prompt(layers: np.ndarray, request_id: str, pool: Optional[str] = None) -> Prompt:
    arr = np.asarray(layers)
    if arr.dtype != np.int16:
        arr = quantize_vectors(arr)
    else:
        arr = np.array(arr, dtype=np.int16, copy=True)
    arr.setflags(write=False)
    return Prompt(request_id=request_id, layers=arr, pool=pool)


def anchor_window(slot: int, window_slots: int) -> int:
    return int(slot) // max(1, int(window_slots))


def accepts_slot(
    request_slot: int,
    current_slot: int,
    config: Optional[RouterConfig] = None,
) -> bool:
    """Accept slots in the current or last R anchor windows (inclusive)."""
    cfg = config or RouterConfig()
    if request_slot > current_slot:
        return False
    req_w = anchor_window(request_slot, cfg.anchor_window_slots)
    cur_w = anchor_window(current_slot, cfg.anchor_window_slots)
    return 0 <= (cur_w - req_w) <= cfg.r_windows


def latency_penalty_i16(rtt_ms: float, config: Optional[RouterConfig] = None) -> int:
    cfg = config or RouterConfig()
    if rtt_ms <= 0:
        return 0
    # 100 ms RTT costs exactly cfg.latency_decile_i16 (one score decile).
    return int(round(cfg.latency_decile_i16 * float(rtt_ms) / 100.0))


# ---------------------------------------------------------------------------
# Coarse-to-fine prototype families (§2.8)
# ---------------------------------------------------------------------------
def _coarse_vectors(protos: np.ndarray) -> np.ndarray:
    """[E, L, d] int16 prototypes -> [E, d] float unit coarse vectors."""
    f = protos.astype(np.float64)
    norm = np.linalg.norm(f, axis=2, keepdims=True)
    nz = norm[..., 0] > 0
    unit = np.zeros_like(f)
    unit[nz] = f[nz] / norm[nz]
    coarse = unit.mean(axis=1)
    cn = np.linalg.norm(coarse, axis=1, keepdims=True)
    cnz = cn[:, 0] > 0
    coarse[cnz] = coarse[cnz] / cn[cnz]
    return coarse


def cluster_prototypes(
    expert_hashes: Sequence[str],
    experts: Mapping[str, ExpertSpec],
    max_families: int = 16,
) -> Tuple[Tuple[str, ...], ...]:
    """Deterministic spherical k-means clustering into coarse families."""
    hashes = list(expert_hashes)
    E = len(hashes)
    if E == 0:
        return ()
    k = max(1, min(int(max_families), E))
    if k == 1:
        return (tuple(hashes),)
    protos = np.stack([experts[h].prototypes for h in hashes], axis=0)  # [E,L,d]
    X = _coarse_vectors(protos)
    # Deterministic farthest-first initialisation (no RNG, hash-order stable).
    centers = [X[0].copy()]
    min_dist = 1.0 - X @ centers[0]
    for _ in range(1, k):
        nxt = int(np.argmax(min_dist))  # argmax tie picks lowest hash index
        centers.append(X[nxt].copy())
        d_new = 1.0 - X @ centers[-1]
        min_dist = np.minimum(min_dist, d_new)
    C = np.stack(centers, axis=0)  # [k, d]
    for _ in range(6):
        assign = np.argmax(X @ C.T, axis=1)  # ties -> lowest family index
        new_C = []
        for ci in range(k):
            members = np.where(assign == ci)[0]
            if members.size == 0:
                new_C.append(C[ci])
                continue
            mean = X[members].mean(axis=0)
            n = np.linalg.norm(mean)
            if n > 0:
                mean = mean / n
            new_C.append(mean)
        C = np.stack(new_C, axis=0)
    assign = np.argmax(X @ C.T, axis=1)
    fams: List[Tuple[str, ...]] = []
    for ci in range(k):
        members = [hashes[i] for i in range(E) if int(assign[i]) == ci]
        if members:
            fams.append(tuple(members))
    return tuple(fams)


def _family_prototypes(
    families: Sequence[Sequence[str]],
    experts: Mapping[str, ExpertSpec],
) -> np.ndarray:
    protos_list = []
    for fam in families:
        arr = np.stack([experts[h].prototypes for h in fam], axis=0).astype(np.float64)
        mean = arr.mean(axis=0)  # [L, d]
        norm = np.linalg.norm(mean, axis=1, keepdims=True)
        nz = norm[:, 0] > 0
        unit = np.zeros_like(mean)
        unit[nz] = mean[nz] / norm[nz]
        protos_list.append(
            np.clip(_round_half_away(unit * INT16_MAX), -INT16_MAX, INT16_MAX).astype(np.int16)
        )
    return np.stack(protos_list, axis=0)


def prototypes(manifest: Manifest, config: Optional[RouterConfig] = None) -> PrototypeSnapshot:
    """Pure prototypes(manifest(slot)) view.  Unverified/trust-zero gated out."""
    cfg = config or RouterConfig()
    routable: Dict[str, ExpertSpec] = {}
    for h in sorted(manifest.experts):
        e = manifest.experts[h]
        if not e.verified or e.trust <= 0.0:
            continue
        # Defensive normalisation: prototypes are always L2-normalised int16.
        p = quantize_prototypes(e.prototypes)
        p = np.ascontiguousarray(p, dtype=np.int16)
        p.setflags(write=False)
        routable[h] = replace(e, prototypes=p)
    families: Tuple[Tuple[str, ...], ...] = ()
    family_protos = None
    coarse = False
    if len(routable) > cfg.coarse_threshold and cfg.use_coarse_to_fine:
        if manifest.families:
            tmp = []
            for _, members in sorted(manifest.families.items()):
                valid = tuple(sorted(h for h in members if h in routable))
                if valid:
                    tmp.append(valid)
            families = tuple(tmp)
        else:
            families = cluster_prototypes(sorted(routable), routable, cfg.max_families)
        if families:
            family_protos = _family_prototypes(families, routable)
            family_protos.setflags(write=False)
            coarse = True
    return PrototypeSnapshot(
        slot=manifest.slot,
        slot_hash=manifest.slot_hash,
        pool=manifest.pool,
        experts=routable,
        nodes=dict(manifest.nodes),
        families=families,
        family_protos=family_protos,
        coarse_to_fine=coarse,
    )


# ---------------------------------------------------------------------------
# Churn helpers (§2.5)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class HedgePlan:
    expert_hash: str
    replicas: Tuple[Tuple[str, float], ...]  # (node_id, rtt_ms) sorted
    primary: Optional[str]
    secondary: Optional[str]
    tau_ms: float

    def to_dict(self) -> dict:
        return {
            "expert_hash": self.expert_hash,
            "replicas": [{"node_id": n, "rtt_ms": r} for n, r in self.replicas],
            "primary": self.primary,
            "secondary": self.secondary,
            "tau_ms": self.tau_ms,
        }


def replica_nodes(snapshot: PrototypeSnapshot, expert_hash: str) -> Tuple[Tuple[str, float], ...]:
    rows = []
    for nid in sorted(snapshot.nodes):
        node = snapshot.nodes[nid]
        if expert_hash in node.live_held:
            rows.append((nid, float(node.rtt_ms)))
    rows.sort(key=lambda t: (t[1], t[0]))
    return tuple(rows)


def hedge_plan(snapshot: PrototypeSnapshot, expert_hash: str, p50_ms: float) -> HedgePlan:
    reps = replica_nodes(snapshot, expert_hash)
    return HedgePlan(
        expert_hash=expert_hash,
        replicas=reps,
        primary=reps[0][0] if reps else None,
        secondary=reps[1][0] if len(reps) > 1 else None,
        tau_ms=2.0 * float(p50_ms),
    )


def select_replica(
    plan: HedgePlan,
    *,
    primary_latency_ms: Optional[float] = None,
    failed_nodes: Sequence[str] = (),
) -> Tuple[Optional[str], bool, bool]:
    """Return (node_id, hedged, fallthrough).

    Hedge to the second replica when the primary has failed or exceeds
    tau=2*p50.  If no replica remains, fallthrough=True tells the caller to use
    the next expert from the top-k list.
    """
    failed = set(failed_nodes)
    p = plan.primary
    if p is not None and p not in failed:
        if primary_latency_ms is None or primary_latency_ms <= plan.tau_ms:
            return p, False, False
    s = plan.secondary
    if s is not None and s not in failed:
        return s, True, False
    return None, True, True


def select_live_expert(
    snapshot: PrototypeSnapshot,
    ordered_experts: Sequence[str],
    *,
    failed_experts: Sequence[str] = (),
) -> Optional[str]:
    """Top-k fallthrough helper: first expert with a live replica."""
    failed = set(failed_experts)
    for h in ordered_experts:
        if h in failed:
            continue
        if h in snapshot.experts and replica_nodes(snapshot, h):
            return h
    return None


# ---------------------------------------------------------------------------
# Share cap state (§2.6)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ShareState:
    window: int
    counts: Tuple[Tuple[str, int], ...] = ()
    total: int = 0

    def as_dict(self) -> Dict[str, int]:
        return {h: c for h, c in self.counts}


def _share_state_for_slot(slot: int, cfg: RouterConfig, state: Optional[ShareState]):
    window = anchor_window(slot, cfg.anchor_window_slots)
    if state is None:
        return None, {}, 0, window
    if state.window != window:
        return state, {}, 0, window
    return state, state.as_dict(), int(state.total), window


# ---------------------------------------------------------------------------
# Trace
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class TokenLayerChoice:
    token: int
    layer: int
    experts: Tuple[str, ...]
    weights_i16: Tuple[int, ...]


@dataclass(frozen=True)
class ChunkTrace:
    index: int
    token_start: int
    token_end: int
    node: str
    node_scores: Tuple[Tuple[str, int, int, int], ...]  # (node, score, penalty, net)
    migrated: bool
    re_prefill: bool
    candidates_scored: int
    choices: Tuple[TokenLayerChoice, ...]

    @property
    def top1_per_token_layer(self) -> Tuple[Tuple[int, int, str], ...]:
        return tuple((c.token, c.layer, c.experts[0]) for c in self.choices)


@dataclass(frozen=True)
class RouteResult:
    slot: int
    request_id: str
    pool: str
    sampling_seed: str
    trace_hash: str
    trace: Tuple[ChunkTrace, ...]
    migrations: int
    re_prefills: int
    kv_transfer: bool = False
    coarse_to_fine: bool = False
    pool_hop_scores: Optional[Dict[str, int]] = None
    share_state: Optional[ShareState] = None

    @property
    def nodes(self) -> Tuple[str, ...]:
        return tuple(c.node for c in self.trace)

    def chosen_experts(self) -> Tuple[Tuple[int, int, Tuple[str, ...], Tuple[int, ...]], ...]:
        out = []
        for c in self.trace:
            for ch in c.choices:
                out.append((ch.token, ch.layer, ch.experts, ch.weights_i16))
        return tuple(out)


def router_trace_hash(trace: Sequence[ChunkTrace]) -> str:
    """Canonical sha256 over chosen experts+weights per chunk (plus node/global
    scores and migration flags so inflation/mismatch is detectable)."""
    payload = []
    for c in trace:
        payload.append(
            {
                "index": c.index,
                "tokens": [c.token_start, c.token_end],
                "node": c.node,
                "node_scores": [[nid, s, p, net] for nid, s, p, net in c.node_scores],
                "migrated": bool(c.migrated),
                "re_prefill": bool(c.re_prefill),
                "candidates_scored": int(c.candidates_scored),
                "choices": [
                    [ch.token, ch.layer, list(ch.experts), list(ch.weights_i16)]
                    for ch in c.choices
                ],
            }
        )
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def sampling_seed(slot_hash: str, request_id: str) -> str:
    """SPEC §2.4: sampling seed = H(slot_hash || request_id)."""
    return hashlib.sha256((str(slot_hash) + "||" + str(request_id)).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Global node scoring (§2.1)
# ---------------------------------------------------------------------------
def _node_scores(
    snapshot: PrototypeSnapshot,
    candidate_hashes: Sequence[str],
    candidate_scores: Mapping[str, int],
    config: RouterConfig,
) -> Tuple[Tuple[str, int, int, int], ...]:
    total = len(candidate_hashes)
    if total == 0:
        return ()
    rows = []
    for nid in sorted(snapshot.nodes):
        node = snapshot.nodes[nid]
        held = sorted(
            h for h in node.live_held
            if h in snapshot.experts and h in candidate_scores
        )
        if not held:
            continue
        ranked = sorted(
            ((int(candidate_scores[h]), h) for h in held),
            key=lambda t: (-t[0], t[1]),
        )[: config.coverage_top_k]
        topk_mean = int(round(sum(s for s, _ in ranked) / float(len(ranked))))
        # Coverage-weighted score: top-k match mean * fraction of candidates held.
        node_score = int(round(topk_mean * (len(held) / float(total))))
        pen = latency_penalty_i16(node.rtt_ms, config)
        rows.append((nid, node_score, pen, node_score - pen))
    return tuple(rows)


def _choose_node(
    rows: Sequence[Tuple[str, int, int, int]],
    incumbent: Optional[str],
    config: RouterConfig,
) -> Tuple[str, bool]:
    """Pick best node; migrate only if challenger beats incumbent by > mu."""
    if not rows:
        raise NoRoutableExpertError("no node has a live routable adapter")
    best = rows[0]
    for row in rows[1:]:
        if row[3] > best[3] or (row[3] == best[3] and row[0] < best[0]):
            best = row
    if incumbent is None:
        return best[0], False
    by_id = {r[0]: r for r in rows}
    if incumbent not in by_id:
        return best[0], True
    if best[0] != incumbent and (best[3] - by_id[incumbent][3]) > config.migration_mu_i16:
        return best[0], True
    return incumbent, False


# ---------------------------------------------------------------------------
# Local Arrow routing (§2.1, §2.3)
# ---------------------------------------------------------------------------
def _softmax_weights_i16(scores: Sequence[int], temp: float) -> Tuple[int, ...]:
    if len(scores) == 1:
        return (INT16_MAX,)
    s = np.asarray(scores, dtype=np.float64) / float(INT16_MAX)
    z = (s - s.max()) / max(1e-9, float(temp))
    e = np.exp(z)
    w = e / e.sum()
    raw = np.floor(w * INT16_MAX).astype(np.int64)
    rem = INT16_MAX - int(raw.sum())
    if rem > 0:
        # largest-remainder distribution, deterministic tie by index
        frac = w * INT16_MAX - raw
        order = sorted(range(len(raw)), key=lambda i: (-frac[i], i))
        for i in order[:rem]:
            raw[i] += 1
    elif rem < 0:
        order = sorted(range(len(raw)), key=lambda i: (raw[i], i))
        for i in order[: -rem]:
            if raw[i] > 0:
                raw[i] -= 1
    return tuple(int(x) for x in raw)


def _local_chunk_choices(
    chunk_index: int,
    chunk_start: int,
    chunk_tokens_q: np.ndarray,  # [L, Tc, d]
    resident_hashes: Sequence[str],
    resident_protos: np.ndarray,  # [Er, L, d]
    incumbents: List[Optional[str]],
    config: RouterConfig,
    share_counts: Optional[Dict[str, int]],
    share_total: int,
) -> Tuple[Tuple[TokenLayerChoice, ...], Dict[str, int], int]:
    L, Tc, d = chunk_tokens_q.shape
    Er = len(resident_hashes)
    if Er == 0:
        raise NoRoutableExpertError("selected node has no live resident adapter")
    hash_to_idx = {h: i for i, h in enumerate(resident_hashes)}

    # Scores per layer: [Tc, Er] int64
    layer_scores = []
    for l in range(L):
        layer_scores.append(
            score_tokens_vs_layer(chunk_tokens_q[l], resident_protos[:, l, :])
        )

    counts = share_counts if share_counts is not None else None
    total = int(share_total)
    cap_enabled = counts is not None
    s_cap = float(config.share_cap)
    choices: List[TokenLayerChoice] = []

    for t in range(Tc):
        global_tok = chunk_start + t
        for l in range(L):
            row = layer_scores[l][t]
            order = np.argsort(-row, kind="stable")  # ties -> lowest hash index
            inc_hash = incumbents[l]
            inc_idx = hash_to_idx.get(inc_hash) if inc_hash is not None else None

            new_total = total + 1
            if cap_enabled:
                cap_count = max(1, int(math.ceil(s_cap * new_total - 1e-12)))
                blocked = {
                    resident_hashes[i]
                    for i in range(Er)
                    if counts.get(resident_hashes[i], 0) + 1 > cap_count
                }
            else:
                blocked = set()

            top_idx = None
            for oi in order:
                idx = int(oi)
                if resident_hashes[idx] not in blocked:
                    top_idx = idx
                    break
            if top_idx is None:
                top_idx = int(order[0])

            chosen_idx = top_idx
            if inc_idx is not None:
                inc_hash_name = resident_hashes[inc_idx]
                if inc_hash_name not in blocked:
                    if top_idx == inc_idx:
                        chosen_idx = inc_idx
                    else:
                        if int(row[top_idx]) - int(row[inc_idx]) <= config.hysteresis_eps_i16:
                            chosen_idx = inc_idx
                        else:
                            chosen_idx = top_idx

            # Top-k list: chosen top1 plus next best unblocked experts.
            selected: List[int] = [chosen_idx]
            for oi in order:
                if len(selected) >= config.top_k:
                    break
                idx = int(oi)
                if idx in selected:
                    continue
                if resident_hashes[idx] in blocked:
                    continue
                selected.append(idx)
            if len(selected) < config.top_k:
                for oi in order:
                    if len(selected) >= config.top_k:
                        break
                    idx = int(oi)
                    if idx not in selected:
                        selected.append(idx)
            selected = selected[: max(1, config.top_k)]
            chosen_hash = resident_hashes[chosen_idx]
            incumbents[l] = chosen_hash
            if cap_enabled:
                counts[chosen_hash] = counts.get(chosen_hash, 0) + 1
                total = new_total
            selected_scores = [int(row[i]) for i in selected]
            weights = _softmax_weights_i16(selected_scores, config.softmax_temp)
            choices.append(
                TokenLayerChoice(
                    token=global_tok,
                    layer=l,
                    experts=tuple(resident_hashes[i] for i in selected),
                    weights_i16=weights,
                )
            )
    return tuple(choices), counts, total


# ---------------------------------------------------------------------------
# Pure route(slot, prompt, prototypes(manifest(slot)))
# ---------------------------------------------------------------------------
def route(
    slot: int,
    prompt: Prompt,
    prototypes: PrototypeSnapshot,
    *,
    current_slot: Optional[int] = None,
    in_flight: bool = False,
    config: Optional[RouterConfig] = None,
    share_state: Optional[ShareState] = None,
) -> RouteResult:
    """Pure slot-pinned routing decision.

    The result depends only on (slot, prompt, prototypes, config, optional
    share_state).  If current_slot is given and in_flight is False, stale slots
    (older than R anchor windows) are refused.  In-flight requests pass
    in_flight=True and finish on their starting slot/manifest.
    """
    cfg = config or RouterConfig()
    if prototypes.slot != slot:
        raise SlotMismatchError(
            f"slot {slot} does not match manifest prototype slot {prototypes.slot}"
        )
    if current_slot is not None and not in_flight:
        if not accepts_slot(slot, current_slot, cfg):
            raise StaleSlotError(
                f"slot {slot} is older than R={cfg.r_windows} anchor windows "
                f"from current slot {current_slot}"
            )
    if prompt.num_tokens <= 0:
        raise RouterError("prompt has no tokens")
    if not prototypes.experts:
        raise NoRoutableExpertError("manifest has no verified/routable experts")

    # Churn mask (§2.5): an expert needs at least one live replica to be routed.
    live_any = set()
    for node in prototypes.nodes.values():
        live_any.update(h for h in node.live_held if h in prototypes.experts)
    all_hashes = sorted(live_any)
    if not all_hashes:
        raise NoRoutableExpertError("no live expert replica in manifest")
    all_protos = np.stack([prototypes.experts[h].prototypes for h in all_hashes], axis=0)

    layers_q = prompt.layers  # [L, T, d]
    L, T, d = layers_q.shape
    cumsum = np.cumsum(layers_q.astype(np.int64), axis=1)

    # Share state
    _, sh_counts_in, sh_total_in, sh_window = _share_state_for_slot(slot, cfg, share_state)
    if share_state is not None:
        sh_counts: Optional[Dict[str, int]] = dict(sh_counts_in)
    else:
        sh_counts = None
    sh_total = sh_total_in

    chunk_size = max(1, int(cfg.chunk_size))
    chunk_ranges = [
        (i, start, min(start + chunk_size, T))
        for i, start in enumerate(range(0, T, chunk_size))
    ]

    incumbents: List[Optional[str]] = [None] * L
    prev_node: Optional[str] = None
    migrations = 0
    re_prefills = 0
    trace_chunks: List[ChunkTrace] = []
    request_node: Optional[str] = None
    request_node_rows: Optional[Tuple[Tuple[str, int, int, int], ...]] = None
    cached_global = None

    for chunk_index, start, end in chunk_ranges:
        prefix_end = T if cfg.global_mode == "request" else end
        if cached_global is not None and cfg.global_mode == "request":
            candidates_scored, candidate_scores, node_rows = cached_global
        else:
            pool_q = _pooled_prefix_q(cumsum, prefix_end)
            candidates_scored = len(all_hashes)
            if prototypes.coarse_to_fine and cfg.use_coarse_to_fine and prototypes.family_protos is not None:
                fam_scores = score_vector_vs_protos(pool_q, prototypes.family_protos)
                fam_order = sorted(
                    range(len(fam_scores)), key=lambda i: (-int(fam_scores[i]), i)
                )
                keep = max(1, min(int(cfg.coarse_top_families), len(fam_order)))
                cand_set = set()
                for fi in fam_order[:keep]:
                    cand_set.update(prototypes.families[fi])
                cand_hashes = sorted(cand_set)
                cand_protos = np.stack(
                    [prototypes.experts[h].prototypes for h in cand_hashes], axis=0
                )
                cand_scores_arr = score_vector_vs_protos(pool_q, cand_protos)
                candidate_scores = {
                    h: int(s) for h, s in zip(cand_hashes, cand_scores_arr)
                }
                candidates_scored = len(cand_hashes)
                node_rows = _node_scores(
                    prototypes, cand_hashes, candidate_scores, cfg
                )
            else:
                cand_scores_arr = score_vector_vs_protos(pool_q, all_protos)
                candidate_scores = {
                    h: int(s) for h, s in zip(all_hashes, cand_scores_arr)
                }
                node_rows = _node_scores(
                    prototypes, all_hashes, candidate_scores, cfg
                )
            if cfg.global_mode == "request":
                cached_global = (candidates_scored, candidate_scores, node_rows)

        if cfg.global_mode == "request":
            if request_node is None:
                request_node, mig_flag = _choose_node(node_rows, None, cfg)
                migrated = False
            else:
                migrated = False
            node_id = request_node
            node_rows_used = request_node_rows or node_rows
            request_node_rows = node_rows_used
        else:
            node_id, migrate_flag = _choose_node(node_rows, prev_node, cfg)
            migrated = bool(prev_node is not None and migrate_flag and node_id != prev_node)
            node_rows_used = node_rows

        if migrated:
            migrations += 1
            re_prefills += 1

        node = prototypes.nodes[node_id]
        resident_hashes = sorted(
            h for h in node.live_held if h in prototypes.experts
        )
        resident_protos = np.stack(
            [prototypes.experts[h].prototypes for h in resident_hashes], axis=0
        )
        # Hysteresis incumbents that are no longer resident reset to None.
        resident_set = set(resident_hashes)
        for l in range(L):
            if incumbents[l] is not None and incumbents[l] not in resident_set:
                incumbents[l] = None

        chunk_tokens_q = layers_q[:, start:end, :]
        choices, sh_counts, sh_total = _local_chunk_choices(
            chunk_index,
            start,
            chunk_tokens_q,
            resident_hashes,
            resident_protos,
            incumbents,
            cfg,
            sh_counts,
            sh_total,
        )
        trace_chunks.append(
            ChunkTrace(
                index=chunk_index,
                token_start=start,
                token_end=end,
                node=node_id,
                node_scores=node_rows_used,
                migrated=migrated,
                re_prefill=migrated,
                candidates_scored=int(candidates_scored),
                choices=choices,
            )
        )
        prev_node = node_id

    trace_tuple = tuple(trace_chunks)
    thash = router_trace_hash(trace_tuple)
    seed = sampling_seed(prototypes.slot_hash, prompt.request_id)
    out_share = None
    if share_state is not None:
        out_share = ShareState(
            window=sh_window,
            counts=tuple(sorted((sh_counts or {}).items())),
            total=int(sh_total),
        )
    return RouteResult(
        slot=slot,
        request_id=prompt.request_id,
        pool=prototypes.pool,
        sampling_seed=seed,
        trace_hash=thash,
        trace=trace_tuple,
        migrations=migrations,
        re_prefills=re_prefills,
        kv_transfer=False,
        coarse_to_fine=bool(prototypes.coarse_to_fine and cfg.use_coarse_to_fine),
        pool_hop_scores=None,
        share_state=out_share,
    )


# ---------------------------------------------------------------------------
# Pool hop (first hop of two-hop router)
# ---------------------------------------------------------------------------
def pick_pool(
    prompt: Prompt,
    pool_snapshots: Mapping[str, PrototypeSnapshot],
    config: Optional[RouterConfig] = None,
) -> Tuple[str, Dict[str, int]]:
    """First hop: pick base-model pool, then route inside it."""
    cfg = config or RouterConfig()
    if prompt.pool is not None and prompt.pool in pool_snapshots:
        return prompt.pool, {str(prompt.pool): INT16_MAX}
    if not pool_snapshots:
        raise RouterError("no pools available")
    cumsum = np.cumsum(prompt.layers.astype(np.int64), axis=1)
    pool_q = _pooled_prefix_q(cumsum, prompt.num_tokens)
    scores: Dict[str, int] = {}
    for name in sorted(pool_snapshots):
        snap = pool_snapshots[name]
        if not snap.experts:
            scores[name] = 0
            continue
        hashes = sorted(snap.experts)
        protos = np.stack([snap.experts[h].prototypes for h in hashes], axis=0)
        s = score_vector_vs_protos(pool_q, protos)
        scores[name] = int(s.max()) if s.size else 0
    best = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    return best, scores


def two_hop_route(
    slot: int,
    prompt: Prompt,
    pool_snapshots: Mapping[str, PrototypeSnapshot],
    *,
    current_slot: Optional[int] = None,
    in_flight: bool = False,
    config: Optional[RouterConfig] = None,
    share_state: Optional[ShareState] = None,
) -> RouteResult:
    cfg = config or RouterConfig()
    pool_name, pool_scores = pick_pool(prompt, pool_snapshots, cfg)
    snap = pool_snapshots[pool_name]
    res = route(
        slot,
        prompt,
        snap,
        current_slot=current_slot,
        in_flight=in_flight,
        config=cfg,
        share_state=share_state,
    )
    return replace(res, pool_hop_scores=pool_scores)


# ---------------------------------------------------------------------------
# Slot-pinned router with in-flight start-slot pinning (§2.2)
# ---------------------------------------------------------------------------
class SlotPinnedRouter:
    """Holds manifests by slot and enforces R-window acceptance + in-flight."""

    def __init__(
        self,
        manifests: Sequence[Manifest],
        config: Optional[RouterConfig] = None,
    ):
        self.config = config or RouterConfig()
        self.manifests: Dict[int, Manifest] = {int(m.slot): m for m in manifests}
        self.snapshots: Dict[int, PrototypeSnapshot] = {
            int(m.slot): prototypes(m, self.config) for m in manifests
        }
        self._inflight: Dict[str, dict] = {}

    def manifest_at(self, request_slot: int) -> Manifest:
        candidates = [s for s in self.manifests if s <= request_slot]
        if not candidates:
            raise StaleSlotError(f"no manifest at or before slot {request_slot}")
        s = max(candidates)
        return self.manifests[s]

    def accepts(self, request_slot: int, current_slot: int) -> bool:
        return accepts_slot(request_slot, current_slot, self.config)

    def route_request(
        self,
        request_slot: int,
        prompt: Prompt,
        current_slot: int,
        *,
        in_flight: bool = False,
        share_state: Optional[ShareState] = None,
    ) -> RouteResult:
        if not in_flight and not self.accepts(request_slot, current_slot):
            raise StaleSlotError(
                f"slot {request_slot} refused at current slot {current_slot} "
                f"(R={self.config.r_windows} windows)"
            )
        manifest = self.manifest_at(request_slot)
        return route(
            manifest.slot,
            prompt,
            self.snapshots[manifest.slot],
            current_slot=current_slot,
            in_flight=in_flight,
            config=self.config,
            share_state=share_state,
        )

    def start_request(
        self,
        request_id: str,
        request_slot: int,
        prompt: Prompt,
        current_slot: int,
    ) -> dict:
        if not self.accepts(request_slot, current_slot):
            raise StaleSlotError(f"slot {request_slot} refused for new request")
        manifest = self.manifest_at(request_slot)
        rec = {
            "request_id": request_id,
            "request_slot": int(request_slot),
            "manifest_slot": int(manifest.slot),
            "prompt": prompt,
            "snapshot": self.snapshots[manifest.slot],
        }
        self._inflight[request_id] = rec
        return rec

    def continue_request(self, request_id: str, current_slot: int) -> RouteResult:
        rec = self._inflight[request_id]
        return route(
            rec["manifest_slot"],
            rec["prompt"],
            rec["snapshot"],
            current_slot=current_slot,
            in_flight=True,
            config=self.config,
        )

    def finish_request(self, request_id: str, current_slot: int) -> RouteResult:
        rec = self._inflight.pop(request_id)
        return route(
            rec["manifest_slot"],
            rec["prompt"],
            rec["snapshot"],
            current_slot=current_slot,
            in_flight=True,
            config=self.config,
        )


# ---------------------------------------------------------------------------
# Trace replay and spot checks (§2.3, §2.6)
# ---------------------------------------------------------------------------
def replay_trace(trace: Sequence[ChunkTrace]) -> dict:
    """Verifier replays the trace as-is; it never re-routes or scores models."""
    expert_weight_totals: Dict[str, int] = {}
    chunks = []
    valid = True
    for c in trace:
        chunk_nodes = c.node
        n_choices = 0
        for ch in c.choices:
            n_choices += 1
            if len(ch.experts) != len(ch.weights_i16):
                valid = False
            if sum(ch.weights_i16) != INT16_MAX:
                valid = False
            if any(w < 0 for w in ch.weights_i16):
                valid = False
            for h, w in zip(ch.experts, ch.weights_i16):
                expert_weight_totals[h] = expert_weight_totals.get(h, 0) + int(w)
        chunks.append(
            {
                "index": c.index,
                "node": chunk_nodes,
                "tokens": [c.token_start, c.token_end],
                "choices": n_choices,
                "migrated": bool(c.migrated),
            }
        )
    return {
        "valid": valid,
        "trace_hash": router_trace_hash(trace),
        "chunks": chunks,
        "expert_weight_totals": dict(sorted(expert_weight_totals.items())),
    }


def verify_trace_replay(result: RouteResult) -> bool:
    rep = replay_trace(result.trace)
    return bool(rep["valid"] and rep["trace_hash"] == result.trace_hash)


def verify_trace_consistency(result: RouteResult) -> dict:
    rep = replay_trace(result.trace)
    ok = bool(rep["valid"] and rep["trace_hash"] == result.trace_hash)
    return {
        "ok": ok,
        "valid_weights": rep["valid"],
        "trace_hash_match": rep["trace_hash"] == result.trace_hash,
    }


def spot_check(
    slot: int,
    prompt: Prompt,
    prototypes: PrototypeSnapshot,
    claimed_trace_hash: str,
    *,
    config: Optional[RouterConfig] = None,
    current_slot: Optional[int] = None,
    in_flight: bool = False,
    share_state: Optional[ShareState] = None,
) -> dict:
    """Recompute route(slot, prompt, manifest(slot)) and compare trace hash.

    Detects score inflation / forged weights / wrong node or experts: any
    mismatch fails the spot check.
    """
    expected = route(
        slot,
        prompt,
        prototypes,
        config=config,
        current_slot=current_slot,
        in_flight=in_flight,
        share_state=share_state,
    )
    ok = expected.trace_hash == claimed_trace_hash
    return {
        "ok": ok,
        "mismatch": not ok,
        "expected_trace_hash": expected.trace_hash,
        "claimed_trace_hash": claimed_trace_hash,
        "reason": None if ok else "router_trace_mismatch",
    }


# ---------------------------------------------------------------------------
# Synthetic benchmark helpers (honest synthetic numeric data)
# ---------------------------------------------------------------------------
SYNTHETIC_LABEL = (
    "synthetic numeric prototypes/token vectors built for router simulation; "
    "not real model weights, not a real-model throughput or quality claim"
)


def _synthetic_common_and_unique(rng: np.random.Generator, d: int):
    common = rng.standard_normal(d)
    common /= np.linalg.norm(common)
    return common


def _orthogonal_unit(rng: np.random.Generator, d: int, against: Sequence[np.ndarray]):
    v = rng.standard_normal(d)
    for a in against:
        v = v - np.dot(v, a) * a
    n = np.linalg.norm(v)
    if n < 1e-9:
        v = rng.standard_normal(d)
        for a in against:
            v = v - np.dot(v, a) * a
        n = np.linalg.norm(v)
    return v / n


def synthetic_expert_bank(
    n_experts: int,
    *,
    n_layers: int = 2,
    dim: int = 32,
    seed: int = 1234,
    common_scale: float = 2.0,
    unique_scale: float = 1.0,
):
    """Build a synthetic low-rank adapter bank with a shared general component.

    raw Arrow picks the shared common direction (hijack-like) while GenKnowSub
    subtracts the general adapter and recovers each expert's unique direction.
    Returns (hashes, common_dirs [L,D], arrow_protos [E,L,D], gks_protos [E,L,D],
    unique_dirs [E,L,D], general (A,B) per layer).
    """
    rng = np.random.default_rng(seed)
    L, D = n_layers, dim
    common = []          # v_g per layer [D]
    common_out = []      # u_g per layer [D]
    general_AB = []
    for _ in range(L):
        vg = _synthetic_common_and_unique(rng, D)
        ug = _synthetic_common_and_unique(rng, D)
        common.append(vg)
        common_out.append(ug)
        # general adapter: B_g @ A_g = common_scale * u_g v_g^T
        Ag = math.sqrt(common_scale) * vg[None, :]
        Bg = math.sqrt(common_scale) * ug[:, None]
        general_AB.append((Ag, Bg))
    unique_hashes = [f"expert_{i:04d}" for i in range(n_experts)]
    unique_dirs = np.zeros((n_experts, L, D), dtype=np.float64)
    arrow_arr = np.zeros((n_experts, L, D), dtype=np.float64)
    gks_arr = np.zeros((n_experts, L, D), dtype=np.float64)
    hooks = [GenKnowSubHook(Ag, Bg) for Ag, Bg in general_AB]
    for ei in range(n_experts):
        for l in range(L):
            ve = _orthogonal_unit(rng, D, [common[l]])
            ue = _orthogonal_unit(rng, D, [common_out[l]])
            unique_dirs[ei, l] = ve
            # expert adapter B_e @ A_e = common + unique
            Ae = np.vstack([
                math.sqrt(common_scale) * common[l][None, :],
                math.sqrt(unique_scale) * ve[None, :],
            ])  # [2,D]
            Be = np.hstack([
                math.sqrt(common_scale) * common_out[l][:, None],
                math.sqrt(unique_scale) * ue[:, None],
            ])  # [D,2]
            arrow_arr[ei, l] = quantize_vector(fingerprint(Ae, Be))
            gks_arr[ei, l] = hooks[l].prototype(Ae, Be)
    return (
        unique_hashes,
        np.stack(common, axis=0),
        quantize_prototypes(arrow_arr),
        quantize_prototypes(gks_arr),
        unique_dirs,
        general_AB,
    )


def synthetic_prompts(
    unique_dirs: np.ndarray,
    common_dirs: np.ndarray,
    *,
    n_requests: int = 8,
    tokens_per_request: int = 256,
    n_layers: int = 2,
    dim: int = 32,
    seed: int = 5678,
    noise: float = 0.12,
    common_mix: float = 0.30,
):
    """Generate token vectors whose target expert is one expert per request."""
    rng = np.random.default_rng(seed)
    E = unique_dirs.shape[0]
    requests = []
    for ri in range(n_requests):
        target = int(rng.integers(0, E))
        layers = np.zeros((n_layers, tokens_per_request, dim), dtype=np.float64)
        for l in range(n_layers):
            for t in range(tokens_per_request):
                x = (
                    unique_dirs[target, l]
                    + common_mix * common_dirs[l]
                    + noise * rng.standard_normal(dim)
                )
                layers[l, t] = x
        prompts = make_prompt(layers, request_id=f"bench-req-{ri:04d}")
        targets = np.full((tokens_per_request,), target, dtype=np.int64)
        requests.append((prompts, targets))
    return requests


def _bench_score_tokens_all(tokens_by_layer: np.ndarray, protos: np.ndarray) -> np.ndarray:
    """Score all T tokens against all E prototypes across L layers -> [T,E]."""
    L, T, _ = tokens_by_layer.shape
    E = protos.shape[0]
    acc = np.zeros((T, E), dtype=np.int64)
    for l in range(L):
        acc += score_tokens_vs_layer(tokens_by_layer[l], protos[:, l, :])
    if L > 1:
        acc = (acc + (L // 2)) // L
    return acc


def bench_per_token(
    requests,
    protos: np.ndarray,
    *,
    reps: int = 1,
):
    """Naive per-token global routing baseline: score every token vs all E."""
    t0 = time.perf_counter()
    correct = 0
    total = 0
    for _ in range(reps):
        for prompt, targets in requests:
            scores = _bench_score_tokens_all(prompt.layers, protos)
            chosen = np.argmax(scores, axis=1)
            if _ == 0:
                correct += int((chosen == targets).sum())
                total += len(targets)
    elapsed = time.perf_counter() - t0
    tokens = sum(len(tg) for _, tg in requests) * reps
    return {
        "throughput_tokens_per_s": float(tokens / elapsed) if elapsed > 0 else 0.0,
        "score": float(correct / total) if total else 0.0,
        "elapsed_s": elapsed,
        "tokens": tokens,
    }


def bench_per_chunk(
    requests,
    protos: np.ndarray,
    *,
    chunk_size: int = CHUNK_TOKENS,
    reps: int = 1,
):
    """Per-chunk global routing: pool prompt prefix, score once per C tokens."""
    t0 = time.perf_counter()
    correct = 0
    total = 0
    L = protos.shape[1]
    for _ in range(reps):
        for prompt, targets in requests:
            layers = prompt.layers
            T = layers.shape[1]
            cumsum = np.cumsum(layers.astype(np.int64), axis=1)
            for start in range(0, T, chunk_size):
                end = min(start + chunk_size, T)
                pool_q = _pooled_prefix_q(cumsum, end)
                acc = np.zeros((protos.shape[0],), dtype=np.int64)
                for l in range(L):
                    dots = protos[:, l, :].astype(np.int64) @ pool_q[l].astype(np.int64)
                    acc += abs_cosine_i16_from_dots(dots)
                if L > 1:
                    acc = (acc + (L // 2)) // L
                chosen = int(np.argmax(acc))
                if _ == 0:
                    correct += int((targets[start:end] == chosen).sum())
                    total += (end - start)
    elapsed = time.perf_counter() - t0
    tokens = sum(len(tg) for _, tg in requests) * reps
    return {
        "throughput_tokens_per_s": float(tokens / elapsed) if elapsed > 0 else 0.0,
        "score": float(correct / total) if total else 0.0,
        "elapsed_s": elapsed,
        "tokens": tokens,
    }


def run_same_slot_mismatch_benchmark(
    n_requests: int = 1000,
    *,
    n_experts: int = 8,
    tokens_per_request: int = 64,
    seed: int = 2026,
) -> dict:
    """Two independent nodes on the same slot route the same N requests."""
    rng = np.random.default_rng(seed)
    L, D = 2, 32
    experts: Dict[str, ExpertSpec] = {}
    for i in range(n_experts):
        protos = np.zeros((L, D), dtype=np.float64)
        for l in range(L):
            protos[l] = rng.standard_normal(D)
        experts[f"e{i:02d}"] = make_expert(f"e{i:02d}", protos)
    hashes = sorted(experts)
    half = max(1, len(hashes) // 2)
    nodes_a = {
        "node-a": NodeSpec("node-a", 20.0, frozenset(hashes[:half])),
        "node-b": NodeSpec("node-b", 35.0, frozenset(hashes[half:])),
    }
    nodes_b = {
        "node-b": NodeSpec("node-b", 35.0, frozenset(hashes[half:])),
        "node-a": NodeSpec("node-a", 20.0, frozenset(hashes[:half])),
    }
    m_a = Manifest(101, "slot-hash-101", "base", experts, nodes_a)
    # same slot/hash, deliberately reversed dict insertion order for B
    experts_b = {h: experts[h] for h in reversed(hashes)}
    m_b = Manifest(101, "slot-hash-101", "base", experts_b, nodes_b)
    cfg = RouterConfig()
    snap_a = prototypes(m_a, cfg)
    snap_b = prototypes(m_b, cfg)
    mismatches = 0
    trace_mismatches = 0
    seed_mismatches = 0
    t0 = time.perf_counter()
    for i in range(n_requests):
        layers = np.zeros((L, tokens_per_request, D), dtype=np.float64)
        for l in range(L):
            layers[l] = rng.standard_normal((tokens_per_request, D))
        prompt = make_prompt(layers, request_id=f"req-{i:04d}")
        ra = route(101, prompt, snap_a, config=cfg)
        rb = route(101, prompt, snap_b, config=cfg)
        if ra.nodes != rb.nodes:
            mismatches += 1
        if ra.trace_hash != rb.trace_hash:
            trace_mismatches += 1
        if ra.sampling_seed != rb.sampling_seed:
            seed_mismatches += 1
    elapsed = time.perf_counter() - t0
    return {
        "requests": n_requests,
        "nodes": 2,
        "same_slot": 101,
        "mismatches": mismatches,
        "trace_mismatches": trace_mismatches,
        "seed_mismatches": seed_mismatches,
        "elapsed_s": elapsed,
        "requests_per_s": float(n_requests / elapsed) if elapsed > 0 else 0.0,
    }


def run_scale_benchmark(
    expert_counts: Sequence[int] = (10, 100, 1000),
    *,
    n_requests: int = 6,
    tokens_per_request: int = 256,
    seed: int = 31415,
) -> List[dict]:
    """Throughput/score table at 10/100/1000 experts (synthetic numeric data)."""
    rows = []
    for requested_n in expert_counts:
        n = int(requested_n)
        (
            hashes,
            common_dirs,
            arrow_protos,
            gks_protos,
            unique_dirs,
            _,
        ) = synthetic_expert_bank(n, seed=seed + n)
        # hash order is expert_0000.. so arrays already sorted by hash
        requests = synthetic_prompts(
            unique_dirs,
            common_dirs,
            n_requests=n_requests,
            tokens_per_request=tokens_per_request,
            seed=seed + n + 1,
        )
        modes = {}
        for proto_name, protos in (("arrow", arrow_protos), ("genknowsub", gks_protos)):
            # one warmup pass then timed reps
            pt = bench_per_token(requests, protos, reps=2)
            pc = bench_per_chunk(requests, protos, reps=2)
            modes[f"per_token_{proto_name}"] = {
                "throughput_tokens_per_s": pt["throughput_tokens_per_s"],
                "score": pt["score"],
                "elapsed_s": pt["elapsed_s"],
            }
            modes[f"per_chunk_{proto_name}"] = {
                "throughput_tokens_per_s": pc["throughput_tokens_per_s"],
                "score": pc["score"],
                "elapsed_s": pc["elapsed_s"],
            }
        rows.append(
            {
                "experts": n,
                "layers": 2,
                "dim": 32,
                "tokens_per_request": tokens_per_request,
                "requests": n_requests,
                "modes": modes,
            }
        )
    return rows
