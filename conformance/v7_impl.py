"""conformance/v7_impl.py -- independent reference implementation for SPEC v0.7.

Self-contained (numpy only, no torch, no imports from ``holoio/*``).  This is the
normative semantics extracted from SPEC.md v0.7 (sections 0, 2.1-2.8, 6, 10,
12, 13, 14) used by ``tests/test_spec_v7_conformance.py``.

The point of this module is conformance, not performance: each helper mirrors a
single written clause closely enough that the test can construct a scenario
where the clause could be violated (before/after, just-below/just-above a
threshold, adversarial fork, drifted float, etc.) and show that the reference
behaviour matches the spec text.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
from dataclasses import dataclass, field
from typing import Any, Iterable

import numpy as np

# ---------------------------------------------------------------------------
# Open parameters fixed by SPEC v0.7 (section 2.8 "Open parameters" + §14)
# ---------------------------------------------------------------------------
INT16_SCALE = 32767
C_TOKENS = 64                      # §2.1 chunk size C
R_WINDOWS = 5                      # §2.2 accepted anchor windows
EPS = 0.02                         # §2.3 hysteresis
EPS_INT16 = int(round(EPS * INT16_SCALE))      # 655 int16 units
MU = 0.02                          # §2.1 migration margin
MU_INT16 = int(round(MU * INT16_SCALE))        # 655 int16 units
S_MAX = 0.25                       # §2.6 per-expert routing share cap
RHO = 0.10                         # §14 exploration budget
DELTA_EVAL = 1.0                   # §14 parasite-fork margin (eval points)
HEDGE_MULT = 2.0                   # §2.5 tau = 2 * p50
DECAY_EPOCHS = 4                   # §6 N epochs without verified calls
ROYALTY_RATE = 0.10                # §14 lineage royalties
TRUST_ALPHA = 0.25                 # §6 trust EMA
FEW_VERIFIED_CALLS = 3             # §14 "few verified calls"
DIVERSITY_MIN = 0.05               # §8/§14 monoculture gate
GENERAL_TOLERANCE = 0.02           # §13/§14 general-set regression tolerance
GENERAL_BASELINE = 1.00
ANCHOR_WINDOW_SLOTS = 150          # §13 open params: ~150 slots per window
SLASH_FRACTION = 0.5               # §6 deterministic mismatch stake slash
LAMBDA_PER_MS = (0.10 * INT16_SCALE) / 100.0   # §2.1/§2.8: 100 ms RTT = one score decile
F_VERSION = "v0.7"


# ---------------------------------------------------------------------------
# Hashing / canonical encoding
# ---------------------------------------------------------------------------
def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def h_hex(*parts: Any) -> str:
    h = hashlib.sha256()
    for p in parts:
        if isinstance(p, bytes):
            h.update(p)
        else:
            h.update(str(p).encode("utf-8"))
        h.update(b"\x1f")
    return h.hexdigest()


def h_int(*parts: Any) -> int:
    return int(h_hex(*parts)[:16], 16)


# ---------------------------------------------------------------------------
# §2.3 fixed-point int16 scores after L2 normalize
# ---------------------------------------------------------------------------
def l2_normalize(x: Any) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    n = np.linalg.norm(x, axis=-1, keepdims=True)
    return x / np.where(n == 0.0, 1.0, n)


def int16_cosine(v: Any, x: Any) -> int:
    """Signed int16 cosine after L2 normalization (fixed point)."""
    a = l2_normalize(v)
    b = l2_normalize(x)
    c = float(np.dot(a, b))
    return int(np.clip(round(c * INT16_SCALE), -INT16_SCALE, INT16_SCALE))


def arrow_scores(P: Any, X: Any) -> np.ndarray:
    """|int16 cosine| for prototypes P (N,d) against tokens X (M,d) -> (N,M) int32."""
    Pn = l2_normalize(P)
    Xn = l2_normalize(X)
    C = np.rint((Pn @ Xn.T) * INT16_SCALE)
    return np.clip(np.abs(C), 0, INT16_SCALE).astype(np.int32)


def quantize_cosine(c: float) -> int:
    return int(np.clip(round(float(c) * INT16_SCALE), -INT16_SCALE, INT16_SCALE))


# ---------------------------------------------------------------------------
# §2 base method: Arrow prototypes, GenKnowSub, fingerprint
# ---------------------------------------------------------------------------
def arrow_prototype(A: np.ndarray, B: np.ndarray, general: tuple | None = None):
    """Top right singular vector of B*A (GENKnowSub subtracts general B_g*A_g).

    Returns (unit_prototype, sigma1).  Prototype sign is canonicalized so that
    the largest-magnitude component is positive (stable acroess BLAS builds).
    """
    M = np.asarray(B, float) @ np.asarray(A, float)
    if general is not None:
        A_g, B_g = general
        M = M - np.asarray(B_g, float) @ np.asarray(A_g, float)
    U, S, Vh = np.linalg.svd(M, full_matrices=False)
    v = np.asarray(Vh[0], float)
    n = np.linalg.norm(v)
    if n > 0:
        v = v / n
    idx = int(np.argmax(np.abs(v)))
    if v[idx] < 0:
        v = -v
    return v, float(S[0])


def spec_fingerprint(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    """The exact snippet printed in SPEC section 2 (numpy transliteration)."""
    Qa, Ra = np.linalg.qr(np.asarray(A, float).T)
    Qb, Rb = np.linalg.qr(np.asarray(B, float))
    U, S, Vh = np.linalg.svd(Rb @ Ra.T)
    return Qa @ Vh[0]


def prototype_cosine(p: np.ndarray, q: np.ndarray) -> float:
    return float(np.dot(l2_normalize(p), l2_normalize(q)))


def normalize_prototype(p: Any) -> np.ndarray:
    """§2.6 prototype normalization: unit L2 norm regardless of adapter scale."""
    return l2_normalize(np.asarray(p, float))


def expert_hash(A: np.ndarray, B: np.ndarray, parent: str | None = None,
                domain: str = "default") -> str:
    """Content hash of the adapter weights + lineage/domain metadata (§2.7)."""
    A = np.ascontiguousarray(np.asarray(A, dtype=np.float64))
    B = np.ascontiguousarray(np.asarray(B, dtype=np.float64))
    h = hashlib.sha256()
    h.update(str(A.shape).encode())
    h.update(A.tobytes())
    h.update(str(B.shape).encode())
    h.update(B.tobytes())
    h.update(str(parent).encode())
    h.update(str(domain).encode())
    return h.hexdigest()[:16]


def retrain(A: np.ndarray, B: np.ndarray, noise: np.ndarray, parent: str,
            domain: str = "default", seed: int = 0):
    """§2.7 retrain: weights change -> a brand new expert hash with parent ptr."""
    rng = np.random.default_rng(seed)
    A2 = np.asarray(A, float) + 0.01 * noise
    B2 = np.asarray(B, float)
    h2 = expert_hash(A2, B2, parent=parent, domain=domain)
    return {"expert_hash": h2, "parent": parent, "A": A2, "B": B2,
            "old_hash": parent, "new_hash_differs": h2 != parent}


def rank1_adapter(direction: Any, scale: float = 1.0, dim: int | None = None):
    v = np.asarray(direction, float)
    if dim is not None:
        pad = np.zeros(dim)
        pad[: len(v)] = v
        v = pad
    v = v / np.linalg.norm(v)
    A = math.sqrt(scale) * v.reshape(1, -1)
    B = math.sqrt(scale) * v.reshape(-1, 1)
    return A, B


def rank2_adapter(d1: Any, s1: float, d2: Any, s2: float, dim: int = 16):
    u = np.zeros(dim); u[: len(d1)] = d1; u = u / np.linalg.norm(u)
    w = np.zeros(dim); w[: len(d2)] = d2; w = w / np.linalg.norm(w)
    A = np.stack([math.sqrt(s1) * u, math.sqrt(s2) * w], axis=0)
    B = np.stack([math.sqrt(s1) * u, math.sqrt(s2) * w], axis=1)
    return A, B


# ---------------------------------------------------------------------------
# Manifest
# ---------------------------------------------------------------------------
@dataclass
class ManifestEntry:
    expert_hash: str
    prototype: np.ndarray
    node: str
    base_hash: str = "base0"
    parent: str | None = None
    domain: str = "default"
    trust: float = 1.0
    verified_calls: int = 1
    eval_score: float = 0.0
    live: bool = True


@dataclass
class Manifest:
    slot: int
    entries: dict[str, ManifestEntry]
    f_version: str = F_VERSION
    anchor_window: int = 0

    def __post_init__(self):
        if self.anchor_window == 0 and self.slot:
            self.anchor_window = self.slot // ANCHOR_WINDOW_SLOTS

    def prototypes(self) -> dict[str, np.ndarray]:
        return {h: e.prototype for h, e in self.entries.items()}

    def at(self, slot: int) -> "Manifest":
        if int(slot) != int(self.slot):
            raise KeyError(f"manifest pinned at slot {self.slot}, asked for {slot}")
        return self

    def manifest_hash(self) -> str:
        body = {
            "slot": self.slot,
            "f_version": self.f_version,
            "entries": {
                h: {
                    "prototype_hex": np.asarray(e.prototype, float).round(12).tobytes().hex(),
                    "node": e.node, "base_hash": e.base_hash, "parent": e.parent,
                    "domain": e.domain, "trust": e.trust,
                    "verified_calls": e.verified_calls, "eval_score": e.eval_score,
                }
                for h, e in sorted(self.entries.items())
            },
        }
        return sha256_hex(canonical_json(body).encode())

    def with_slot(self, slot: int) -> "Manifest":
        return Manifest(slot=slot, entries=self.entries, f_version=self.f_version,
                        anchor_window=slot // ANCHOR_WINDOW_SLOTS)


def make_entry(A: np.ndarray, B: np.ndarray, node: str, general: tuple | None = None,
               parent: str | None = None, domain: str = "default",
               base_hash: str = "base0", eval_score: float = 0.0,
               trust: float = 1.0, verified_calls: int = 1) -> ManifestEntry:
    proto, _ = arrow_prototype(A, B, general=general)
    h = expert_hash(A, B, parent=parent, domain=domain)
    return ManifestEntry(expert_hash=h, prototype=normalize_prototype(proto),
                         node=node, base_hash=base_hash, parent=parent,
                         domain=domain, trust=trust, verified_calls=verified_calls,
                         eval_score=eval_score)


# ---------------------------------------------------------------------------
# §2.1 / §2.3 two-level WAN router with replayable fixed-point trace
# ---------------------------------------------------------------------------
def aggregate_nodes(manifest: Manifest, x: Any, node_rtt_ms: dict[str, float],
                    lambda_per_ms: float = LAMBDA_PER_MS, k_global: int = 4,
                    live_mask: dict[str, bool] | None = None) -> tuple[dict, dict]:
    """Global level: score prompt prefix against every manifest prototype, aggregate
    per node over the adapters that node holds (coverage-weighted), subtract
    lambda * RTT.  Returns (per_node, scores)."""
    hs = [h for h in sorted(manifest.entries)
          if (live_mask.get(h, True) if live_mask is not None else manifest.entries[h].live)]
    if not hs:
        return {}, {}
    P = np.stack([manifest.entries[h].prototype for h in hs])
    s = arrow_scores(P, np.asarray(x, float).reshape(1, -1))[:, 0]
    scores = {h: int(v) for h, v in zip(hs, s)}
    ranked = sorted(hs, key=lambda h: (-scores[h], h))
    topk = ranked[: min(k_global, len(ranked))]
    per_node: dict[str, dict] = {}
    for node in sorted({manifest.entries[h].node for h in hs}):
        held = [h for h in hs if manifest.entries[h].node == node]
        vals = [scores[h] for h in held]
        coverage = sum(1 for h in held if h in topk) / max(1, len(topk))
        coverage_weighted = coverage * (sum(vals) / len(vals))
        penalty = int(round(lambda_per_ms * node_rtt_ms.get(node, 0.0)))
        per_node[node] = {
            "held": len(held),
            "coverage": round(coverage, 6),
            "mean_score": round(sum(vals) / len(vals), 3),
            "coverage_weighted": round(coverage_weighted, 3),
            "lambda_rtt_penalty": penalty,
            "net": int(round(coverage_weighted)) - penalty,
        }
    return per_node, scores


def hysteresis_pick(incumbent: str | None, ranked: list[str],
                    scores: dict[str, int], eps: int = EPS_INT16) -> str:
    """§2.3 hysteresis: switch only when the challenger beats incumbent by eps."""
    if not ranked:
        return incumbent or ""
    best = ranked[0]
    if incumbent is None or incumbent not in scores:
        return best
    if best != incumbent and (scores[best] - scores[incumbent]) >= eps:
        return best
    return incumbent


def rank_experts(scores: dict[str, int], available: Iterable[str] | None = None) -> list[str]:
    """§2.3 ties broken by expert hash (ascending hash wins an equal score)."""
    hs = list(scores) if available is None else [h for h in scores if h in set(available)]
    return sorted(hs, key=lambda h: (-scores[h], h))


class ShareBudget:
    """§2.6 per-expert routing-share cap s_max per anchor window."""

    def __init__(self, total_weight: int, s_max: float, experts: Iterable[str]):
        self.total_weight = int(total_weight)
        self.s_max = float(s_max)
        self.capacity = max(1, int(math.floor(s_max * self.total_weight)))
        self.used: dict[str, int] = {h: 0 for h in experts}

    def available(self, h: str) -> bool:
        return self.used.get(h, 0) < self.capacity

    def take(self, h: str) -> None:
        self.used[h] = self.used.get(h, 0) + 1

    def shares(self) -> dict[str, float]:
        tot = max(1, sum(self.used.values()))
        return {h: c / tot for h, c in self.used.items() if c}


@dataclass
class ChunkRoute:
    chunk_index: int
    start: int
    end: int
    node: str
    tokens: list[list]           # [[expert_hash, weight_ppm], ...] per token


@dataclass
class Trace:
    slot: int
    f_version: str
    route_hash: str
    chunks: list[ChunkRoute]
    nodes: list[str]
    migrations: int
    re_prefills: int
    kv_transfers: int
    total_tokens: int
    counters: dict = field(default_factory=dict)


def hash_trace(slot: int, f_version: str, chunks: list[dict], C: int = C_TOKENS) -> str:
    """Canonical router trace hash: slot, f version, C, chosen experts+weights per chunk."""
    h = hashlib.sha256()
    h.update(canonical_json({"slot": int(slot), "f_version": f_version, "C": int(C)}).encode())
    for ch in chunks:
        h.update(canonical_json(ch).encode())
    return h.hexdigest()


class Router2Level:
    """Global per chunk of C tokens (WAN), local per token (node-resident Arrow)."""

    def __init__(self, node_rtt_ms: dict[str, float], C: int = C_TOKENS,
                 k_local: int = 2, k_global: int = 4,
                 lambda_per_ms: float = LAMBDA_PER_MS,
                 eps: int = EPS_INT16, mu: int = MU_INT16,
                 budget: ShareBudget | None = None,
                 deterministic_ties: bool = True):
        self.node_rtt_ms = dict(node_rtt_ms)
        self.C = int(C)
        self.k_local = int(k_local)
        self.k_global = int(k_global)
        self.lambda_per_ms = float(lambda_per_ms)
        self.eps = int(eps)
        self.mu = int(mu)
        self.budget = budget
        self.deterministic_ties = deterministic_ties
        self.counters = {
            "global_steps": 0,      # network-level node decisions (per chunk)
            "wan_round_trips": 0,   # network round trips for routing
            "local_steps": 0,       # per-token local routing steps
            "migrations": 0,
            "re_prefills": 0,
            "kv_transfers": 0,
            "local_candidates_scored": 0,
            "resident_adapter_ids": set(),
        }

    # -- helpers ----------------------------------------------------------
    def _resident(self, node: str, manifest: Manifest,
                  live_mask: dict[str, bool] | None) -> list[str]:
        hs = []
        for h, e in manifest.entries.items():
            if e.node != node:
                continue
            if live_mask is not None and not live_mask.get(h, True):
                continue
            if live_mask is None and not e.live:
                continue
            hs.append(h)
        if self.deterministic_ties:
            hs.sort()
        else:
            # insertion-order tie preference (negative control for §2.3 / §10.6)
            hs = list(hs)
        return hs

    def _local_chunk(self, node: str, chunk: np.ndarray, manifest: Manifest,
                     live_mask: dict[str, bool] | None, state: dict) -> list[list]:
        hs = self._resident(node, manifest, live_mask)
        L = int(chunk.shape[0])
        self.counters["local_steps"] += L
        self.counters["local_candidates_scored"] += L * len(hs)
        self.counters["resident_adapter_ids"].update(hs)
        if not hs:
            state["incumbent"] = None
            return [["none", 0] for _ in range(L)]
        P = np.stack([manifest.entries[h].prototype for h in hs])
        S = arrow_scores(P, chunk).T          # (L, R) int32
        R = len(hs)
        order = np.argsort(-S, axis=1, kind="stable")
        budget = self.budget
        if budget is None:
            kc = min(R, max(self.k_local + 2, 4))
        else:
            kc = R
        out: list[list] = []
        inc = state.get("incumbent")
        inc_i = hs.index(inc) if inc in hs else None
        last = ""
        for t in range(L):
            row = S[t]
            cand = order[t]
            best_i = None
            for j in cand[:kc]:
                j = int(j)
                if budget is None or budget.available(hs[j]):
                    best_i = j
                    break
            if best_i is None:
                best_i = int(cand[0])
            scores_dict = {hs[int(j)]: int(row[int(j)]) for j in cand[: max(kc, self.k_local)]}
            ranked = rank_experts(scores_dict)
            if self.deterministic_ties:
                pick_h = hysteresis_pick(hs[inc_i] if inc_i is not None else None,
                                         ranked, scores_dict, self.eps)
                # cap/availability: if incumbent is capped, fall through to best available
                if budget is not None and not budget.available(pick_h):
                    pick_h = hs[best_i]
                pick = hs.index(pick_h)
            else:
                # negative-control path: no hash tie-break, no hysteresis
                pick = best_i
            inc_i = pick
            inc = hs[pick]
            if budget is not None:
                budget.take(inc)
            # top-k weights among still-available experts (softmax, fixed ppm)
            kmax = min(self.k_local, R)
            chosen: list[int] = []
            for j in cand[:kc]:
                j = int(j)
                if budget is not None and not budget.available(hs[j]) and j != pick:
                    continue
                chosen.append(j)
                if len(chosen) >= kmax:
                    break
            if pick not in chosen:
                chosen = [pick] + chosen[: kmax - 1]
            sc = np.array([float(row[j]) for j in chosen])
            w = np.exp((sc - sc.max()) / (0.25 * INT16_SCALE))
            w = w / w.sum()
            ppm = np.floor(w * 1_000_000).astype(int)
            ppm[0] += 1_000_000 - int(ppm.sum())
            w_pick = int(ppm[chosen.index(pick)])
            out.append([inc, w_pick])
            last = inc
        state["incumbent"] = last or None
        return out

    # -- main -------------------------------------------------------------
    def route(self, slot: int, prompt: Any, manifest: Manifest,
              live_mask: dict[str, bool] | None = None,
              start_node: str | None = None) -> Trace:
        manifest.at(slot)                      # §2.2 slot-pinned manifest
        prompt = np.atleast_2d(np.asarray(prompt, float))
        T = int(prompt.shape[0])
        C = self.C
        current = start_node
        state: dict = {"incumbent": None}
        chunks_out: list[ChunkRoute] = []
        trace_chunks: list[dict] = []
        nodes: list[str] = []
        migrations = 0
        re_prefills = 0
        for ci, start in enumerate(range(0, T, C)):
            ch = prompt[start:start + C]
            prefix_vec = l2_normalize(prompt[: start + len(ch)].mean(axis=0))
            per_node, _ = aggregate_nodes(manifest, prefix_vec, self.node_rtt_ms,
                                          self.lambda_per_ms, self.k_global, live_mask)
            self.counters["global_steps"] += 1
            self.counters["wan_round_trips"] += 1
            if not per_node:
                raise ValueError("no live experts")
            best_node = sorted(per_node, key=lambda n: (-per_node[n]["net"], n))[0]
            if current is None:
                current = best_node
            elif best_node != current:
                cur_info = per_node.get(current)
                if cur_info is not None and (per_node[best_node]["net"] - cur_info["net"]) > self.mu:
                    migrations += 1
                    re_prefills += 1          # same base: one re-prefill, not KV transfer
                    current = best_node
            tokens = self._local_chunk(current, ch, manifest, live_mask, state)
            chunks_out.append(ChunkRoute(chunk_index=ci, start=start,
                                         end=start + len(ch), node=current, tokens=tokens))
            trace_chunks.append({"chunk": ci, "node": current, "tokens": tokens})
            nodes.append(current)
        self.counters["migrations"] = migrations
        self.counters["re_prefills"] = re_prefills
        assert re_prefills == migrations
        th = hash_trace(slot, manifest.f_version, trace_chunks, C)
        counters = dict(self.counters)
        counters["resident_adapter_ids"] = sorted(counters["resident_adapter_ids"])
        return Trace(slot=slot, f_version=manifest.f_version, route_hash=th,
                     chunks=chunks_out, nodes=nodes, migrations=migrations,
                     re_prefills=re_prefills, kv_transfers=0, total_tokens=T,
                     counters=counters)


def route(slot: int, prompt: Any, manifest: Manifest, node_rtt_ms: dict[str, float],
          live_mask: dict[str, bool] | None = None, start_node: str | None = None,
          **kwargs) -> Trace:
    """Pure function route(slot, prompt, prototypes(manifest(slot))) (§2.2)."""
    return Router2Level(node_rtt_ms, **kwargs).route(
        slot, prompt, manifest, live_mask=live_mask, start_node=start_node)


def replay_trace(slot: int, prompt: Any, manifest: Manifest, claimed_route_hash: str,
                 node_rtt_ms: dict[str, float], live_mask: dict[str, bool] | None = None,
                 start_node: str | None = None, **kwargs) -> dict:
    """§2.3 verifier replays the claimed trace; never re-routes to a new choice."""
    expected = route(slot, prompt, manifest, node_rtt_ms, live_mask=live_mask,
                     start_node=start_node, **kwargs)
    return {"match": expected.route_hash == claimed_route_hash,
            "expected": expected.route_hash,
            "claimed": claimed_route_hash,
            "replayed": True,
            "verifier_rerouted": False,
            "slot": slot,
            "f_version": manifest.f_version}


# ---------------------------------------------------------------------------
# §2.1 pool hop (unchanged: first hop picks the base-model pool)
# ---------------------------------------------------------------------------
class PoolHop:
    """First hop picks the base-model pool; two-level routing runs inside it."""

    def __init__(self, pools: dict[str, Manifest]):
        self.pools = dict(pools)
        self.hops = 0

    def route(self, base_hash: str, slot: int, prompt: Any,
              node_rtt_ms: dict[str, float], **kwargs) -> Trace:
        if base_hash not in self.pools:
            raise KeyError(f"unknown base pool {base_hash}")
        self.hops += 1
        base_manifest = self.pools[base_hash].at(slot)
        # pools never mix weights: restrict entries to the chosen base pool
        entries = {h: e for h, e in base_manifest.entries.items()
                   if e.base_hash == base_hash}
        pinned = Manifest(slot=slot, entries=entries,
                          f_version=base_manifest.f_version,
                          anchor_window=base_manifest.anchor_window)
        return route(slot, prompt, pinned, node_rtt_ms, **kwargs)


# ---------------------------------------------------------------------------
# §2.2 slot-pinned admission and in-flight requests
# ---------------------------------------------------------------------------
def slot_window(slot: int) -> int:
    return int(slot) // ANCHOR_WINDOW_SLOTS


def slot_accepted(request_slot: int, latest_slot: int, R: int = R_WINDOWS) -> dict:
    """Accept request slots within the last R anchor windows; refuse older."""
    req_w = slot_window(request_slot)
    latest_w = slot_window(latest_slot)
    diff = latest_w - req_w
    accepted = 0 <= diff < R
    reason = "accepted" if accepted else ("too_old" if diff >= R else "future_slot")
    return {"accepted": accepted, "request_slot": request_slot,
            "latest_slot": latest_slot, "request_window": req_w,
            "latest_window": latest_w, "window_diff": diff, "R": R,
            "reason": reason}


def admit(slot: int, latest_slot: int, R: int = R_WINDOWS) -> dict:
    return slot_accepted(slot, latest_slot, R)


@dataclass
class InflightRequest:
    request_id: str
    slot: int
    prompt: Any
    started_latest_slot: int
    start_node: str | None = None


def inflight_route(request: InflightRequest, manifests: dict[int, Manifest],
                   node_rtt_ms: dict[str, float], latest_slot: int, **kwargs) -> dict:
    """§2.2/§3 stage 7: in-flight requests finish on their starting slot."""
    admitted_start = slot_accepted(request.slot, request.started_latest_slot)
    assert admitted_start["accepted"], admitted_start
    manifest = manifests[request.slot]
    trace = route(request.slot, request.prompt, manifest, node_rtt_ms,
                  start_node=request.start_node, **kwargs)
    return {"request_id": request.request_id, "slot": request.slot,
            "finished_on_starting_slot": trace.slot == request.slot,
            "manifest_slot": manifest.slot,
            "trace": trace,
            "new_requests_accepted_now": slot_accepted(request.slot, latest_slot)["accepted"]}


# ---------------------------------------------------------------------------
# §2.4 sampling entropy: seed = H(slot_hash || request_id)
# ---------------------------------------------------------------------------
def sampling_seed(slot_hash: str, request_id: str) -> int:
    digest = sha256_hex((str(slot_hash) + "||" + str(request_id)).encode("utf-8"))
    return int(digest[:16], 16)


def sample_tokens(seed: int, n: int = 8, vocab: int = 256) -> list[int]:
    rng = random.Random(int(seed))
    return [rng.randrange(vocab) for _ in range(n)]


def reproduce_from_receipt(receipt: dict, n: int = 8, vocab: int = 256) -> list[int]:
    """Any output is reproducible from its receipt (§2.4)."""
    return sample_tokens(receipt["sampling_seed"], n=n, vocab=vocab)


# ---------------------------------------------------------------------------
# §0 receipt
# ---------------------------------------------------------------------------
def make_receipt(trace: Trace, request_id: str, slot_hash: str,
                 payment: dict, verification: dict) -> dict:
    """One receipt, three separate fields: payment, verification, slot (§0)."""
    return {
        "request_id": request_id,
        "payment": dict(payment),
        "verification": dict(verification),
        "slot": int(trace.slot),
        "slot_hash": slot_hash,
        "f_version": trace.f_version,
        "router_trace_hash": trace.route_hash,
        "sampling_seed": sampling_seed(slot_hash, request_id),
        "total_tokens": trace.total_tokens,
    }


# ---------------------------------------------------------------------------
# §2.5 churn: availability mask, hedge tau=2*p50, prototypes per expert hash
# ---------------------------------------------------------------------------
@dataclass
class Replica:
    node: str
    latency_ms: float
    live: bool = True


class ChurnRouter:
    def __init__(self, replicas: dict[str, list[Replica]],
                 tau_mult: float = HEDGE_MULT, p50_ms: float | None = None):
        self.replicas = {h: list(rs) for h, rs in replicas.items()}
        self.tau_mult = float(tau_mult)
        samples = sorted(r.latency_ms for rs in replicas.values() for r in rs)
        self.p50_ms = float(np.median(samples)) if p50_ms is None else float(p50_ms)
        self.tau_ms = self.tau_mult * self.p50_ms

    def live_replicas(self, h: str) -> list[Replica]:
        return [r for r in self.replicas.get(h, []) if r.live]

    def live_mask(self) -> dict[str, bool]:
        return {h: len(self.live_replicas(h)) > 0 for h in self.replicas}

    def select(self, ranked_hashes: list[str]) -> dict:
        """Top-k falls through unavailable experts; hedge after tau to a second replica."""
        for h in ranked_hashes:
            reps = self.live_replicas(h)
            if not reps:
                continue
            first = reps[0]
            if first.latency_ms > self.tau_ms and len(reps) > 1:
                second = reps[1]
                return {"expert": h, "replica": second.node, "primary": first.node,
                        "hedged": True, "primary_latency_ms": first.latency_ms,
                        "tau_ms": self.tau_ms, "exhausted": False}
            return {"expert": h, "replica": first.node, "primary": first.node,
                    "hedged": False, "primary_latency_ms": first.latency_ms,
                    "tau_ms": self.tau_ms, "exhausted": False}
        return {"expert": None, "replica": None, "hedged": False,
                "tau_ms": self.tau_ms, "exhausted": True}


class PrototypeStore:
    """§2.5/§2.7: prototypes belong to the expert hash, not the node."""

    def __init__(self):
        self._by_hash: dict[str, np.ndarray] = {}

    def register(self, expert_hash: str, prototype: Any) -> None:
        self._by_hash[expert_hash] = normalize_prototype(prototype)

    def get(self, expert_hash: str, node: str | None = None) -> np.ndarray | None:
        # node is accepted for API clarity and deliberately ignored
        return self._by_hash.get(expert_hash)

    def serve(self, expert_hash: str, node: str | None = None) -> dict:
        p = self.get(expert_hash, node)
        return {"expert_hash": expert_hash, "served_by": node,
                "prototype": None if p is None else p.tolist(),
                "prototype_keyed_by": "expert_hash"}

    def keys(self) -> list[str]:
        return sorted(self._by_hash)


class WeightsRegistry:
    """Canonical weight blobs keyed by expert hash (§2.7)."""

    def __init__(self):
        self._weights: dict[str, str] = {}

    def register(self, expert_hash: str, A: np.ndarray, B: np.ndarray) -> str:
        digest = sha256_hex(np.ascontiguousarray(A, float).tobytes() +
                            np.ascontiguousarray(B, float).tobytes())
        self._weights[expert_hash] = digest
        return digest

    def digest_for(self, expert_hash: str) -> str | None:
        return self._weights.get(expert_hash)


# ---------------------------------------------------------------------------
# §2.8 scale: coarse-to-fine clustering beyond a few hundred adapters
# ---------------------------------------------------------------------------
COARSE_THRESHOLD = 256   # "a few hundred" adapters per pool


class CoarseToFineIndex:
    def __init__(self, prototypes: dict[str, np.ndarray],
                 threshold: int = COARSE_THRESHOLD, family_sim: float = 0.9):
        self.prototypes = {h: normalize_prototype(v) for h, v in prototypes.items()}
        self.hashes = sorted(self.prototypes)
        self.threshold = int(threshold)
        self.family_sim = float(family_sim)
        self.flat = len(self.prototypes) <= self.threshold
        self.families: list[dict] = []
        if not self.flat:
            self._cluster()

    def _cluster(self) -> None:
        """Deterministic greedy clustering against running family centroids."""
        sums: list[np.ndarray] = []
        counts: list[int] = []
        member_of: dict[str, int] = {}
        for h in self.hashes:
            v = self.prototypes[h]
            best_i, best_sim = None, self.family_sim
            for i in range(len(sums)):
                centroid = normalize_prototype(sums[i] / counts[i])
                sim = float(np.dot(v, centroid))
                if sim >= best_sim:
                    best_i, best_sim = i, sim
            if best_i is None:
                sums.append(v.copy())
                counts.append(1)
                best_i = len(sums) - 1
            else:
                sums[best_i] = sums[best_i] + v
                counts[best_i] += 1
            member_of[h] = best_i
        groups: dict[int, list[str]] = {}
        for h, i in member_of.items():
            groups.setdefault(i, []).append(h)
        for i in sorted(groups):
            members = sorted(groups[i])
            proto = normalize_prototype(sums[i] / counts[i])
            self.families.append({"prototype": proto, "members": members})
        self.families.sort(key=lambda f: f["members"][0])

    def _flat_search(self, xn: np.ndarray, top_k: int) -> list[tuple[str, int]]:
        hs = self.hashes
        P = np.stack([self.prototypes[h] for h in hs])
        s = np.rint(np.abs(P @ xn) * INT16_SCALE).astype(np.int64)
        order = sorted(range(len(hs)), key=lambda i: (-int(s[i]), hs[i]))[:top_k]
        return [(hs[i], int(s[i])) for i in order]

    def search(self, x: Any, top_k: int = 1) -> dict:
        xn = l2_normalize(np.asarray(x, float))
        if self.flat:
            self._flat_search(xn, top_k)
            return {"coarse_to_fine": False, "families_scored": 0,
                    "members_scored": len(self.hashes),
                    "comparisons": len(self.hashes),
                    "top": self._flat_search(xn, top_k)}
        fam_scores = []
        for fi, f in enumerate(self.families):
            sc = int(round(abs(float(np.dot(f["prototype"], xn))) * INT16_SCALE))
            fam_scores.append((sc, f["members"][0], fi))
        fam_scores.sort(key=lambda t: (-t[0], t[1]))
        best = None
        members_scored = 0
        for _, _, fi in fam_scores[: max(1, min(len(fam_scores), top_k))]:
            for h in self.families[fi]["members"]:
                sc = int(round(abs(float(np.dot(self.prototypes[h], xn))) * INT16_SCALE))
                members_scored += 1
                key = (-sc, h)
                if best is None or key < best[0]:
                    best = (key, h, sc)
        return {"coarse_to_fine": True, "families_scored": len(self.families),
                "members_scored": members_scored,
                "comparisons": len(self.families) + members_scored,
                "top": [(best[1], best[2])]}


# ---------------------------------------------------------------------------
# §6 stake / spot checks
# ---------------------------------------------------------------------------
def spot_check_seed(slot_hash: str, epoch: int, n_requests: int) -> int:
    """Slot-hash-seeded spot-check sample."""
    return h_int("spot", slot_hash, str(epoch)) % max(1, int(n_requests))


class StakeBook:
    def __init__(self, stakes: dict[str, float]):
        self.stakes = {k: float(v) for k, v in stakes.items()}
        self.slashes: list[dict] = []

    def slash(self, node: str, fraction: float, reason: str) -> dict:
        before = self.stakes.get(node, 0.0)
        after = before * (1.0 - fraction)
        self.stakes[node] = after
        rec = {"node": node, "fraction": fraction, "reason": reason,
               "before": round(before, 6), "after": round(after, 6)}
        self.slashes.append(rec)
        return rec


def deterministic_mismatch(claimed_output_hash: str, ref_output_hash: str,
                           claimed_trace_hash: str, ref_trace_hash: str) -> dict:
    out_mm = claimed_output_hash != ref_output_hash
    trace_mm = claimed_trace_hash != ref_trace_hash
    return {"output_mismatch": out_mm, "trace_mismatch": trace_mm,
            "deterministic_mismatch": out_mm or trace_mm,
            "slash": out_mm or trace_mm}


def run_spot_check(stakes: StakeBook, node: str, claimed_output_hash: str,
                   ref_output_hash: str, claimed_trace_hash: str,
                   ref_trace_hash: str) -> dict:
    """§6: deterministic mismatch in output OR router trace slashes stake."""
    mm = deterministic_mismatch(claimed_output_hash, ref_output_hash,
                                claimed_trace_hash, ref_trace_hash)
    out = dict(mm)
    out["node"] = node
    if mm["slash"]:
        reason = "output_or_trace_mismatch"
        out["slash_record"] = stakes.slash(node, SLASH_FRACTION, reason)
    else:
        out["slash_record"] = None
    return out


# ---------------------------------------------------------------------------
# §13 cairns + pure manifest fold
# ---------------------------------------------------------------------------
def make_cairn(kind: str, task: str, prev: str | None, slot: int, body: bytes | str,
               key: str, lease: int | None = None, score: float | None = None,
               eval_set: str | None = None, staked: bool = True,
               parent: str | None = None, supports: list[str] | None = None) -> dict:
    if isinstance(body, str):
        body = body.encode("utf-8")
    c = {"schema": "qwg/cairn/1", "kind": kind, "task": task, "prev": prev,
         "slot": int(slot), "body": sha256_hex(body), "key": key, "staked": bool(staked)}
    if lease is not None:
        c["lease"] = int(lease)
    if score is not None:
        c["score"] = float(score)
    if eval_set is not None:
        c["eval_set"] = eval_set
    if parent is not None:
        c["parent"] = parent
    if supports is not None:
        c["supports"] = list(supports)
    return c


def cairn_id(c: dict) -> str:
    return sha256_hex(canonical_json(c).encode("utf-8"))[:16]


def fold_manifest(prev_manifest: dict, cairns: list[dict], slot: int,
                  W: int = 150, k: int = 2) -> dict:
    """§13: manifest(S) = f(manifest(S-1), cairns covered by finalized anchor).

    Pure and order-independent: cairns are processed in a canonical
    (slot, cairn_id) order.  A result counts only after k distinct staked
    verifier keys (not the worker's).  Upheld retracts (k staked supporters)
    drop the expert at this manifest and slash the worker.
    """
    state = json.loads(json.dumps(prev_manifest or {}))
    state.setdefault("experts", {})
    state.setdefault("verified", {})
    state.setdefault("slashes", {})
    state["slot"] = int(slot)
    state["f_version"] = F_VERSION
    ordered = sorted(cairns, key=lambda c: (int(c.get("slot", 0)), cairn_id(c)))
    results = [c for c in ordered if c["kind"] == "result"]
    verifies = [c for c in ordered if c["kind"] == "verify"]
    retracts = [c for c in ordered if c["kind"] == "retract"]
    experts = state["experts"]
    verified = state["verified"]
    for r in results:
        rid = cairn_id(r)
        if rid in verified:
            continue                      # already folded at an earlier slot (idempotent)
        worker_key = r["key"]
        scores: list[float] = []
        keys: set[str] = set()
        for v in verifies:
            if v.get("prev") != rid:
                continue
            if v["key"] == worker_key:          # worker cannot verify itself
                continue
            if not v.get("staked", True):
                continue
            keys.add(v["key"])
            scores.append(float(v.get("score", 0.0)))
        if len(keys) >= k:
            scores_sorted = sorted(scores)
            mid = len(scores_sorted) // 2
            median = (scores_sorted[mid] if len(scores_sorted) % 2 == 1
                      else 0.5 * (scores_sorted[mid - 1] + scores_sorted[mid]))
            h = r.get("body") or rid
            e = experts.setdefault(h, {
                "expert_hash": h, "parent": r.get("parent"), "domain": r.get("domain", "default"),
                "trust": 0.0, "verified_calls": 0, "revoked": False})
            e["trust"] = (1.0 - TRUST_ALPHA) * e["trust"] + TRUST_ALPHA * median
            e["verified_calls"] += 1
            verified[rid] = {"worker": worker_key, "score": median, "verifiers": sorted(keys),
                             "task": r.get("task"), "body": h, "parent": r.get("parent"),
                             "eval_set": r.get("eval_set")}
    for rt in retracts:
        rid = rt.get("prev")
        if rid not in verified:
            continue
        support = {rt["key"]} | set(rt.get("supports", []))
        staked_support = {kk for kk in support
                          if any(c.get("key") == kk and c.get("staked", True) for c in ordered)}
        if len(staked_support) >= k:
            rec = verified[rid]
            h = rec["body"]
            if h in experts:
                experts[h]["revoked"] = True
                experts[h]["revoked_at"] = int(slot)
                experts[h]["trust"] = 0.0
            state["slashes"][rec["worker"]] = state["slashes"].get(rec["worker"], 0) + 1
    canonical = sorted(h for h, e in experts.items() if not e["revoked"] and e["trust"] > 0)
    state["canonical"] = canonical
    state["manifest_hash"] = sha256_hex(canonical_json({
        "slot": int(slot), "f_version": F_VERSION,
        "experts": {h: {kk: vv for kk, vv in e.items()} for h, e in sorted(experts.items())},
        "canonical": canonical,
    }).encode())
    return state


# ---------------------------------------------------------------------------
# §14 fitness / market selection
# ---------------------------------------------------------------------------
@dataclass
class MarketExpert:
    expert_hash: str
    parent: str | None = None
    domain: str = "default"
    trust: float = 0.0                  # verified_quality (EMA of verify cairns)
    verified_calls: int = 0
    zero_quality: bool = False          # verified as worthless -> unroutable
    demand_weight: float = 0.0
    listed: bool = True
    canonical: bool = False
    revoked_reason: str | None = None
    eval_score: float = 0.0
    general_eval: float = GENERAL_BASELINE
    diversity: float = 1.0
    epochs_without_verify: int = 0
    routing_weight: float = 0.0
    revenue_received: float = 0.0
    royalties_received: float = 0.0


def niche_diversity(prototypes: list) -> float:
    """1 - mean pairwise |cos|: 0 for near-identical experts, ->1 for spread."""
    if len(prototypes) < 2:
        return 1.0
    P = np.stack([l2_normalize(p) for p in prototypes])
    n = len(P)
    C = np.abs(P @ P.T)
    off = (float(C.sum()) - n) / (n * (n - 1))
    return float(1.0 - off)


class Market:
    def __init__(self, rho: float = RHO, delta: float = DELTA_EVAL,
                 s_max: float = S_MAX, decay_epochs: int = DECAY_EPOCHS,
                 royalty_rate: float = ROYALTY_RATE, trust_alpha: float = TRUST_ALPHA,
                 diversity_min: float = DIVERSITY_MIN,
                 general_tolerance: float = GENERAL_TOLERANCE,
                 general_baseline: float = GENERAL_BASELINE,
                 few_verified: int = FEW_VERIFIED_CALLS,
                 min_verifies: int = 2):
        self.rho = float(rho)
        self.delta = float(delta)
        self.s_max = float(s_max)
        self.decay_epochs = int(decay_epochs)
        self.royalty_rate = float(royalty_rate)
        self.trust_alpha = float(trust_alpha)
        self.diversity_min = float(diversity_min)
        self.general_tolerance = float(general_tolerance)
        self.general_baseline = float(general_baseline)
        self.few_verified = int(few_verified)
        self.min_verifies = int(min_verifies)
        self.experts: dict[str, MarketExpert] = {}

    # -- registry ---------------------------------------------------------
    def add(self, expert_hash: str, parent: str | None = None, domain: str = "default",
            eval_score: float = 0.0, general_eval: float = GENERAL_BASELINE,
            diversity: float = 1.0) -> MarketExpert:
        e = MarketExpert(expert_hash=expert_hash, parent=parent, domain=domain,
                         eval_score=float(eval_score), general_eval=float(general_eval),
                         diversity=float(diversity))
        self.experts[expert_hash] = e
        return e

    def lineage(self, h: str) -> list[str]:
        out, cur, guard = [], self.experts.get(h), 0
        while cur is not None and cur.parent is not None and guard < 32:
            out.append(cur.parent)
            cur = self.experts.get(cur.parent)
            guard += 1
        return out

    # -- §6 trust: only verified-correct results move it ----------------
    def record_verify(self, h: str, quality: float, passed: bool = True) -> dict:
        e = self.experts[h]
        before = e.trust
        if not passed:
            return {"hash": h, "updated": False, "reason": "verification_failed",
                    "trust_before": before, "trust_after": e.trust}
        if quality <= 0.0:
            e.zero_quality = True
            return {"hash": h, "updated": False, "reason": "verified_zero_quality",
                    "trust_before": before, "trust_after": e.trust,
                    "zero_quality": True}
        e.trust = (1.0 - self.trust_alpha) * e.trust + self.trust_alpha * float(quality)
        e.verified_calls += 1
        e.epochs_without_verify = 0
        e.zero_quality = False
        return {"hash": h, "updated": True, "trust_before": round(before, 6),
                "trust_after": round(e.trust, 6), "alpha": self.trust_alpha}

    def record_payment(self, h: str, amount: float) -> dict:
        """§0 demand signal only: never truth, never router trust."""
        e = self.experts[h]
        trust_before = e.trust
        e.demand_weight += float(amount)
        e.revenue_received += float(amount)
        return {"hash": h, "amount": float(amount),
                "trust_before": trust_before, "trust_after": e.trust,
                "trust_changed": e.trust != trust_before}

    # -- §14 fitness ------------------------------------------------------
    def verified_quality(self, h: str) -> float:
        e = self.experts[h]
        return 0.0 if e.zero_quality else e.trust

    def demand_share(self, h: str) -> float:
        total = sum(e.demand_weight for e in self.experts.values())
        return 0.0 if total <= 0 else self.experts[h].demand_weight / total

    def fitness(self, h: str) -> float:
        return self.verified_quality(h) * self.demand_share(h)

    def routable(self, h: str) -> bool:
        e = self.experts[h]
        return bool(e.listed and not e.zero_quality and e.trust > 0.0)

    def fitness_table(self) -> dict:
        return {h: {"verified_quality": round(self.verified_quality(h), 6),
                    "demand_share": round(self.demand_share(h), 6),
                    "fitness": round(self.fitness(h), 6),
                    "routable": self.routable(h)}
                for h in sorted(self.experts)}

    # -- §14 exploration budget rho ------------------------------
    def _exploration_eligible(self, e: MarketExpert) -> bool:
        if not e.listed or e.zero_quality:
            return False
        return e.trust <= 0.0 or e.verified_calls < self.few_verified

    def exploration_allocation(self, total_weight: float) -> dict:
        budget = int(round(self.rho * float(total_weight)))
        gated = [e for e in self.experts.values() if self._exploration_eligible(e)]
        alloc: dict[str, int] = {}
        ucb: dict[str, float] = {}
        if not gated or budget <= 0:
            return {"budget": budget, "alloc": alloc, "gated": sorted(e.expert_hash for e in gated),
                    "ucb": ucb, "rho": self.rho}
        total_calls = 1 + sum(e.verified_calls for e in self.experts.values())
        for e in gated:
            ucb[e.expert_hash] = e.trust + math.sqrt(
                2.0 * math.log(1.0 + total_calls) / (1.0 + e.verified_calls))
        ssum = sum(ucb.values())
        order = sorted(ucb, key=lambda h: (-ucb[h], h))
        remaining = budget
        for i, h in enumerate(order):
            if i == len(order) - 1:
                alloc[h] = remaining
            else:
                w = int(math.floor(budget * ucb[h] / ssum))
                alloc[h] = w
                remaining -= w
        return {"budget": budget, "alloc": alloc, "gated": sorted(gated_hashes(gated)),
                "ucb": {h: round(v, 6) for h, v in ucb.items()}, "rho": self.rho}

    def allocated_weight(self, total_weight: float) -> dict:
        """Main routing weight among routable experts + exploration slice to gated."""
        total_weight = float(total_weight)
        expl = self.exploration_allocation(total_weight)
        main_budget = total_weight - expl["budget"]
        routable = [h for h, e in self.experts.items() if self.routable(h)]
        dsum = sum(self.experts[h].demand_weight for h in routable)
        main: dict[str, float] = {}
        if routable:
            if dsum > 0:
                for h in routable:
                    main[h] = round(main_budget * self.experts[h].demand_weight / dsum, 6)
            else:
                for h in routable:
                    main[h] = round(main_budget / len(routable), 6)
        return {"main": main, "exploration": expl["alloc"],
                "exploration_budget": expl["budget"], "main_budget": round(main_budget, 6),
                "main_total": round(sum(main.values()), 6),
                "routed_total": round(sum(main.values()) + sum(expl["alloc"].values()), 6)}

    # -- §6 decay / revive -------------------------------------------------
    def epoch_tick(self, verified_in_epoch: set[str] | None = None) -> dict:
        verified_in_epoch = set(verified_in_epoch or ())
        decayed, still = [], []
        for e in self.experts.values():
            if not e.listed:
                continue
            if e.expert_hash in verified_in_epoch:
                e.epochs_without_verify = 0
                continue
            e.epochs_without_verify += 1
            if e.epochs_without_verify >= self.decay_epochs:
                e.routing_weight = 0.0
                e.trust = 0.0
                e.zero_quality = True       # unroutable until re-verified
                decayed.append(e.expert_hash)
            else:
                still.append(e.expert_hash)
        return {"decayed": sorted(decayed), "still_weighted": sorted(still),
                "listed_count": sum(1 for e in self.experts.values() if e.listed),
                "deleted": 0, "decay_epochs": self.decay_epochs}

    def revive(self, h: str, quality: float = 0.8) -> dict:
        e = self.experts[h]
        was_listed = e.listed
        res = self.record_verify(h, quality)
        e.epochs_without_verify = 0
        return {"hash": h, "revived": self.routable(h), "still_listed": was_listed and e.listed,
                "trust": round(e.trust, 6), "verify": res}

    # -- §14 parasite fork / delta -----------------------------------------
    def fork_displaces(self, child_hash: str, parent_hash: str) -> dict:
        c, p = self.experts[child_hash], self.experts[parent_hash]
        diff = c.eval_score - p.eval_score
        return {"child": child_hash, "parent": parent_hash,
                "eval_diff": round(diff, 6), "delta": self.delta,
                "displaces": diff >= self.delta,
                "rule": "fork must beat parent on parent's eval by >= delta"}

    def apply_fork(self, parent_hash: str, child_hash: str,
                   niche_share: float = 0.30) -> dict:
        d = self.fork_displaces(child_hash, parent_hash)
        if d["displaces"]:
            return {"displaced": True, "eval_diff": d["eval_diff"],
                    "parent_share": 0.0, "child_share": niche_share,
                    "niche_total_before": niche_share, "niche_total_after": niche_share,
                    "child_gains_over_parent": True}
        parent_share = 0.6 * niche_share
        child_share = 0.4 * niche_share
        return {"displaced": False, "eval_diff": d["eval_diff"],
                "parent_share": parent_share, "child_share": child_share,
                "niche_total_before": niche_share, "niche_total_after": niche_share,
                "child_gains_over_parent": child_share > parent_share,
                "rule": "shares niche; royalties flow up"}

    # -- §14 royalties up lineage ------------------------------------------
    def pay_royalties(self, h: str, revenue: float, max_depth: int = 8) -> dict:
        out: list[dict] = []
        cur = self.experts[h].parent
        depth = 1
        while cur is not None and cur in self.experts and depth <= max_depth:
            royalty = float(revenue) * self.royalty_rate * (0.5 ** (depth - 1))
            self.experts[cur].royalties_received += royalty
            self.experts[cur].revenue_received += royalty
            out.append({"ancestor": cur, "depth": depth, "royalty": round(royalty, 6)})
            cur = self.experts[cur].parent
            depth += 1
        return {"hash": h, "revenue": float(revenue), "royalties": out,
                "total_royalty": round(sum(r["royalty"] for r in out), 6),
                "royalty_rate": self.royalty_rate}

    # -- §13/§14 canonical gates -------------------------------------------
    def canonical_gate(self, h: str) -> dict:
        e = self.experts[h]
        reasons: list[str] = []
        if not e.listed:
            reasons.append("not_listed")
        if e.zero_quality or e.trust <= 0.0:
            reasons.append("unverified_or_zero_quality")
        if e.verified_calls < self.min_verifies:
            reasons.append("insufficient_verifies")
        regression = self.general_baseline - e.general_eval
        if regression > self.general_tolerance + 1e-9:
            reasons.append("general_set_regression")
        if e.diversity < self.diversity_min:
            reasons.append("monoculture")
        e.canonical = len(reasons) == 0
        e.revoked_reason = reasons[0] if reasons else None
        return {"canonical": e.canonical, "reasons": reasons,
                "general_regression": round(regression, 6),
                "general_tolerance": self.general_tolerance,
                "diversity": round(e.diversity, 6),
                "diversity_min": self.diversity_min,
                "verified_calls": e.verified_calls}


def gated_hashes(gated: Iterable[MarketExpert]) -> list[str]:
    return [e.expert_hash for e in gated]
