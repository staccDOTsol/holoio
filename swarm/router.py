"""NumPy-only Arrow router, GenKnowSub, gating, trust weighting, two-hop
routing, and batched grouped LoRA application for the HoloIO swarm (SPEC §2, §6).

No torch / MLX import. All math is float64 NumPy.

Key pieces
----------
- ``fingerprint(A, B)``: Arrow per-adapter prototype, the unit top right
  singular vector of ``B @ A`` computed without forming ``B @ A`` in the
  routing path, exactly via the SPEC QR/SVD formula.
- ``subtract_general_update`` / ``fingerprint_genknowsub``: GenKnowSub. A
  trained general adapter update is subtracted from an adapter update before
  the prototype is computed (low-rank refactor through SVD, then the same
  QR/SVD fingerprint).
- ``ArrowRouter``: per-layer, per-adapter scoring ``|x·v|`` -> top-k ->
  softmax. Unverified experts are gated out entirely before any scoring.
  Optional trust weighting (effective score = ``|x·v| * trust``) is a
  separate extension applied only after gating.
- ``TwoHopRouter``: request classifier (pool + domain bucket) narrows
  candidates, then Arrow scores inside that bucket (with a deterministic
  fallback if a bucket is empty).
- ``apply_lora_grouped``: S-LoRA / Punica-style grouped matmul, one batched
  matmul per expert for the tokens routed to it. Compare with
  ``apply_lora_sequential`` in tests.
- ``run_synthetic_benchmark``: held-out synthetic slot-data comparison of
  base vs Arrow vs Arrow+GenKnowSub, plus separate gating and trust
  ablations. Synthetic data and constructed LoRA updates are explicitly
  labeled as such in the returned metrics.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

__all__ = [
    "fingerprint",
    "fingerprint_genknowsub",
    "subtract_general_update",
    "refactor_matrix",
    "arrow_prototypes",
    "Expert",
    "RouteDecision",
    "ArrowRouter",
    "TwoHopDecision",
    "TwoHopRouter",
    "RidgeClassifier",
    "apply_lora_grouped",
    "apply_lora_sequential",
    "run_synthetic_benchmark",
    "make_synthetic_slot_problem",
]


# ---------------------------------------------------------------------------
# Arrow fingerprints and GenKnowSub
# ---------------------------------------------------------------------------

def _as_float_array(a: Any, name: str) -> np.ndarray:
    arr = np.asarray(a, dtype=np.float64)
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} contains non-finite values")
    return arr


def fingerprint(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    """Arrow per-adapter prototype: top right singular vector of ``B @ A``.

    Parameters
    ----------
    A : array [r, d_in]
        LoRA down-projection (A in ``delta_W = B @ A``).
    B : array [d_out, r]
        LoRA up-projection.

    Returns
    -------
    v : array [d_in]
        Unit vector (or zeros for a genuinely degenerate factorisation).
        Sign is arbitrary; Arrow scores use ``|x·v|``.

    Formula (SPEC §2)::

        Qa, Ra = qr(A.T); Qb, Rb = qr(B)
        U, S, Vh = svd(Rb @ Ra.T)
        return Qa @ Vh[0]

    Because ``B @ A = Qb (Rb Ra.T) Qa.T``, ``Qa @ Vh[0]`` is the top right
    singular vector of ``B @ A`` without ever forming the ``d_out x d_in``
    product. Reduced QR/SVD also handles ranks larger than either dimension.
    """
    A = _as_float_array(A, "A")
    B = _as_float_array(B, "B")
    if A.ndim != 2 or B.ndim != 2:
        raise ValueError("A and B must be 2-D matrices")
    if A.shape[0] != B.shape[1]:
        raise ValueError(
            f"incompatible LoRA factors: A has r={A.shape[0]} rows, "
            f"B has r={B.shape[1]} columns"
        )
    if A.shape[0] == 0:
        raise ValueError("LoRA rank must be >= 1")

    Qa, Ra = np.linalg.qr(A.T, mode="reduced")
    Qb, Rb = np.linalg.qr(B, mode="reduced")
    # Qb is deliberately factored out: U is not needed for the right vector.
    _, _, Vh = np.linalg.svd(Rb @ Ra.T, full_matrices=False)
    v = Qa @ Vh[0]
    norm = float(np.linalg.norm(v))
    if norm > 0.0:
        v = v / norm
    return v


def refactor_matrix(W: np.ndarray, rank: Optional[int] = None) -> Tuple[np.ndarray, np.ndarray]:
    """Return ``(A, B)`` with ``B @ A == truncated SVD of W``.

    This is the low-rank refactor used after GenKnowSub subtraction so the
    result can be fed back through the same ``fingerprint(A, B)`` QR/SVD path.
    """
    W = _as_float_array(W, "W")
    if W.ndim != 2:
        raise ValueError("W must be a 2-D matrix")
    d_out, d_in = W.shape
    if d_out == 0 or d_in == 0:
        raise ValueError("W must be non-empty")
    max_rank = min(d_out, d_in)
    r = max_rank if rank is None else int(rank)
    if r < 1 or r > max_rank:
        raise ValueError(f"rank must be in [1, {max_rank}]")
    U, S, Vh = np.linalg.svd(W, full_matrices=False)
    A = Vh[:r, :].copy()
    B = (U[:, :r] * S[:r]).copy()
    return A, B


def subtract_general_update(
    A: np.ndarray,
    B: np.ndarray,
    A_gen: np.ndarray,
    B_gen: np.ndarray,
    alpha: float = 1.0,
) -> Tuple[np.ndarray, np.ndarray]:
    """GenKnowSub: remove ``alpha * (B_gen @ A_gen)`` from ``B @ A``.

    Returns low-rank factors ``(A_sub, B_sub)`` whose product is the
    subtracted update. ``alpha`` defaults to 1 (full subtraction).
    """
    A = _as_float_array(A, "A")
    B = _as_float_array(B, "B")
    A_gen = _as_float_array(A_gen, "A_gen")
    B_gen = _as_float_array(B_gen, "B_gen")
    if A.ndim != 2 or B.ndim != 2 or A_gen.ndim != 2 or B_gen.ndim != 2:
        raise ValueError("all LoRA factors must be 2-D")
    if A.shape[0] != B.shape[1] or A_gen.shape[0] != B_gen.shape[1]:
        raise ValueError("factor ranks mismatch")
    if A.shape[1] != A_gen.shape[1] or B.shape[0] != B_gen.shape[0]:
        raise ValueError("factor model dimensions mismatch")
    # Exact low-rank difference without forming/SVD-ing the d_out x d_in matrix:
    #   B @ A - alpha * B_gen @ A_gen == [B, -alpha * B_gen] @ [A; A_gen]
    # fingerprint() then runs reduced QR/SVD on rank (r + r_gen) only.
    A_sub = np.vstack([A, A_gen])
    B_sub = np.hstack([B, (-float(alpha)) * B_gen])
    return A_sub, B_sub


def fingerprint_genknowsub(
    A: np.ndarray,
    B: np.ndarray,
    A_gen: np.ndarray,
    B_gen: np.ndarray,
    alpha: float = 1.0,
) -> np.ndarray:
    """Prototype after subtracting the general adapter update (GenKnowSub)."""
    A_sub, B_sub = subtract_general_update(A, B, A_gen, B_gen, alpha=alpha)
    return fingerprint(A_sub, B_sub)


def _normalize_layers(layers: Any) -> Dict[int, Tuple[np.ndarray, np.ndarray]]:
    if not isinstance(layers, dict):
        raise TypeError("layers must be a dict mapping layer index -> (A, B)")
    out: Dict[int, Tuple[np.ndarray, np.ndarray]] = {}
    for layer, pair in layers.items():
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            raise ValueError(f"layer {layer}: expected (A, B)")
        A = _as_float_array(pair[0], f"layer {layer} A")
        B = _as_float_array(pair[1], f"layer {layer} B")
        if A.ndim != 2 or B.ndim != 2:
            raise ValueError(f"layer {layer}: A and B must be 2-D")
        if A.shape[0] != B.shape[1]:
            raise ValueError(f"layer {layer}: A/B rank mismatch")
        out[int(layer)] = (A, B)
    return out


def arrow_prototypes(
    layers: Dict[int, Tuple[np.ndarray, np.ndarray]],
    general_layers: Optional[Dict[int, Tuple[np.ndarray, np.ndarray]]] = None,
    alpha: float = 1.0,
) -> Dict[int, np.ndarray]:
    """Per-layer prototypes from ``{layer: (A, B)}``.

    If ``general_layers`` is supplied, GenKnowSub subtraction happens per
    layer before fingerprinting.
    """
    norm_layers = _normalize_layers(layers)
    gen = _normalize_layers(general_layers) if general_layers is not None else None
    prototypes: Dict[int, np.ndarray] = {}
    for layer, (A, B) in norm_layers.items():
        if gen is None:
            prototypes[layer] = fingerprint(A, B)
        else:
            if layer not in gen:
                raise KeyError(f"general_adapter has no layer {layer}")
            Ag, Bg = gen[layer]
            prototypes[layer] = fingerprint_genknowsub(A, B, Ag, Bg, alpha=alpha)
    return prototypes


# ---------------------------------------------------------------------------
# Routing data structures
# ---------------------------------------------------------------------------

def _softmax(scores: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    s = np.asarray(scores, dtype=np.float64) / float(temperature)
    if s.size == 0:
        return np.zeros(0, dtype=np.float64)
    m = float(np.max(s))
    e = np.exp(s - m)
    total = float(np.sum(e))
    if not np.isfinite(total) or total == 0.0:
        return np.full(s.shape, 1.0 / s.size, dtype=np.float64)
    return e / total


@dataclass
class Expert:
    """One same-base adapter expert registered with the router."""

    id: str
    layers: Dict[int, Tuple[np.ndarray, np.ndarray]]
    verified: bool = True
    trust: float = 1.0
    pool: str = "default"
    domain: str = "default"
    meta: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise ValueError("expert id must be a non-empty string")
        self.layers = _normalize_layers(self.layers)
        if not self.layers:
            raise ValueError(f"expert {self.id}: no layers")
        self.verified = bool(self.verified)
        self.trust = float(self.trust)
        if not np.isfinite(self.trust) or self.trust < 0.0:
            raise ValueError(f"expert {self.id}: trust must be finite and >= 0")
        self.pool = str(self.pool)
        self.domain = str(self.domain)


@dataclass
class RouteDecision:
    """Result of top-k Arrow routing for one token at one layer."""

    layer: int
    expert_ids: Tuple[str, ...]
    weights: np.ndarray
    scores: np.ndarray
    candidate_ids: Tuple[str, ...] = ()

    def as_dict(self) -> Dict[str, float]:
        return {eid: float(w) for eid, w in zip(self.expert_ids, self.weights)}


class ArrowRouter:
    """Per-layer Arrow router over same-base adapters.

    Gating is structural: only experts with ``verified=True`` enter
    ``active_ids`` and have prototypes computed. Unverified experts are
    retained only as ``gated_ids`` and can never be selected, scored, or
    handed non-zero weights, even if passed explicitly in ``candidates``.
    """

    def __init__(
        self,
        experts: Iterable[Expert],
        general_layers: Optional[Dict[int, Tuple[np.ndarray, np.ndarray]]] = None,
        gks: bool = False,
        top_k: int = 1,
        temperature: float = 1.0,
        alpha: float = 1.0,
        use_trust: bool = False,
    ) -> None:
        if int(top_k) < 1:
            raise ValueError("top_k must be >= 1")
        if not np.isfinite(temperature) or float(temperature) <= 0.0:
            raise ValueError("temperature must be finite and > 0")
        self.top_k = int(top_k)
        self.temperature = float(temperature)
        self.gks = bool(gks)
        self.alpha = float(alpha)
        self.use_trust = bool(use_trust)

        self.experts: Dict[str, Expert] = {}
        self.active_ids: Tuple[str, ...] = ()
        self.gated_ids: Tuple[str, ...] = ()
        for expert in experts:
            if not isinstance(expert, Expert):
                raise TypeError("experts must be Expert instances")
            if expert.id in self.experts:
                raise ValueError(f"duplicate expert id {expert.id!r}")
            self.experts[expert.id] = expert

        active = [e for e in self.experts.values() if e.verified]
        gated = [e for e in self.experts.values() if not e.verified]
        self.active_ids = tuple(e.id for e in active)
        self.gated_ids = tuple(e.id for e in gated)
        self._index = {eid: i for i, eid in enumerate(self.active_ids)}
        self.trust_vector = np.array([self.experts[eid].trust for eid in self.active_ids], dtype=np.float64)

        gen = None
        if self.gks:
            if general_layers is None:
                raise ValueError("gks=True requires general_layers")
            gen = _normalize_layers(general_layers)

        self.layers: Tuple[int, ...] = ()
        self.prototypes: Dict[int, np.ndarray] = {}
        if active:
            layer_sets = [set(e.layers.keys()) for e in active]
            common = set.intersection(*layer_sets)
            first = layer_sets[0]
            if common != first or any(s != first for s in layer_sets):
                raise ValueError("all active experts must expose the same layers")
            self.layers = tuple(sorted(common))
            for layer in self.layers:
                vecs = []
                for e in active:
                    A, B = e.layers[layer]
                    if self.gks:
                        assert gen is not None
                        if layer not in gen:
                            raise KeyError(f"general_adapter has no layer {layer}")
                        Ag, Bg = gen[layer]
                        A2, B2 = subtract_general_update(A, B, Ag, Bg, alpha=self.alpha)
                        vecs.append(fingerprint(A2, B2))
                    else:
                        vecs.append(fingerprint(A, B))
                P = np.stack(vecs, axis=0)
                # Fingerprints are already unit norm; keep explicit guard.
                norms = np.linalg.norm(P, axis=1, keepdims=True)
                norms[norms == 0.0] = 1.0
                self.prototypes[layer] = P / norms

    # -- scoring / routing -------------------------------------------------

    def _check_layer(self, layer: int) -> None:
        if int(layer) not in self.prototypes:
            raise KeyError(f"no prototypes for layer {layer}; available={list(self.prototypes)}")

    def _check_x(self, x: Any, layer: int) -> np.ndarray:
        vec = _as_float_array(x, "x")
        if vec.ndim != 1:
            raise ValueError("x must be a 1-D token/request hidden vector")
        d = self.prototypes[int(layer)].shape[1]
        if vec.shape[0] != d:
            raise ValueError(f"layer {layer}: expected x dim {d}, got {vec.shape[0]}")
        return vec

    def _candidate_indices(self, candidates: Optional[Sequence[str]]) -> np.ndarray:
        if not self.active_ids:
            raise RuntimeError("no verified experts available (all experts gated out)")
        if candidates is None:
            return np.arange(len(self.active_ids), dtype=np.int64)
        if isinstance(candidates, str):
            candidates = [candidates]
        seen = set()
        idx: List[int] = []
        for cid in candidates:
            if cid not in self.experts:
                raise KeyError(f"unknown expert {cid!r}")
            # Unverified experts are dropped here even if a caller asks for them.
            if cid in self._index and cid not in seen:
                seen.add(cid)
                idx.append(self._index[cid])
        if not idx:
            raise ValueError("no verified candidate experts after gating")
        return np.asarray(idx, dtype=np.int64)

    def score_layer(self, x: Any, layer: int) -> Dict[str, float]:
        """Raw ``|x·v|`` scores for active (verified) experts only."""
        self._check_layer(layer)
        vec = self._check_x(x, layer)
        P = self.prototypes[int(layer)]
        raw = np.abs(P @ vec)
        return {eid: float(s) for eid, s in zip(self.active_ids, raw)}

    def route_layer(
        self,
        x: Any,
        layer: int,
        candidates: Optional[Sequence[str]] = None,
    ) -> RouteDecision:
        """Top-k ``|x·v|`` -> softmax weights for one token/layer."""
        if not self.active_ids:
            raise RuntimeError("no verified experts available (all experts gated out)")
        self._check_layer(layer)
        vec = self._check_x(x, layer)
        cand_idx = self._candidate_indices(candidates)
        P = self.prototypes[int(layer)]
        raw = np.abs(P[cand_idx] @ vec)
        effective = raw * self.trust_vector[cand_idx] if self.use_trust else raw
        order = np.argsort(-effective, kind="stable")
        k = min(self.top_k, len(cand_idx))
        sel_local = order[:k]
        sel_idx = cand_idx[sel_local]
        sel_scores = effective[sel_local]
        probs = _softmax(sel_scores, self.temperature)
        return RouteDecision(
            layer=int(layer),
            expert_ids=tuple(self.active_ids[i] for i in sel_idx),
            weights=probs,
            scores=sel_scores.astype(np.float64, copy=True),
            candidate_ids=tuple(self.active_ids[i] for i in cand_idx),
        )

    def route_layers(
        self,
        hiddens: Dict[int, np.ndarray],
        candidates: Optional[Sequence[str]] = None,
    ) -> Dict[int, RouteDecision]:
        """Route per-layer hidden vectors ``{layer: x}``."""
        out: Dict[int, RouteDecision] = {}
        for layer, x in hiddens.items():
            out[int(layer)] = self.route_layer(x, int(layer), candidates=candidates)
        return out

    def route_weights(
        self,
        x: Any,
        layer: int,
        candidates: Optional[Sequence[str]] = None,
    ) -> np.ndarray:
        """Dense weights aligned with ``active_ids`` for grouped application."""
        dec = self.route_layer(x, layer, candidates=candidates)
        W = np.zeros(len(self.active_ids), dtype=np.float64)
        for eid, w in zip(dec.expert_ids, dec.weights):
            W[self._index[eid]] = w
        return W

    def aggregate_weights(
        self,
        decisions: Dict[int, RouteDecision],
        layers: Optional[Sequence[int]] = None,
    ) -> Dict[str, float]:
        """Average selected-adapter weights across layers."""
        if layers is None:
            keys = list(decisions.keys())
        else:
            keys = [int(l) for l in layers]
        if not keys:
            return {}
        acc: Dict[str, float] = {}
        for layer in keys:
            dec = decisions[layer]
            for eid, w in zip(dec.expert_ids, dec.weights):
                acc[eid] = acc.get(eid, 0.0) + float(w)
        return {eid: w / len(keys) for eid, w in acc.items()}

    # -- batched application ----------------------------------------------

    def apply_batched(
        self,
        X: np.ndarray,
        layer: int,
        base_out: Optional[np.ndarray] = None,
        candidates: Optional[Sequence[str]] = None,
    ) -> Tuple[np.ndarray, np.ndarray, List[RouteDecision]]:
        """Route every row of ``X`` and apply experts with grouped matmul.

        Returns ``(out, dense_weights, decisions)`` where ``out`` is
        ``base_out + sum_e w[n,e] * B_e A_e x_n`` in S-LoRA/Punica grouped
        form and ``dense_weights`` is ``[N, n_active]`` aligned with
        ``active_ids``.
        """
        if not self.active_ids:
            raise RuntimeError("no verified experts available (all experts gated out)")
        self._check_layer(layer)
        X_arr = _as_float_array(X, "X")
        if X_arr.ndim != 2:
            raise ValueError("X must be [N, d_model]")
        N = X_arr.shape[0]
        E = len(self.active_ids)
        W = np.zeros((N, E), dtype=np.float64)
        decisions: List[RouteDecision] = []
        for n in range(N):
            dec = self.route_layer(X_arr[n], layer, candidates=candidates)
            decisions.append(dec)
            for eid, w in zip(dec.expert_ids, dec.weights):
                W[n, self._index[eid]] = w
        A_list = [self.experts[eid].layers[int(layer)][0] for eid in self.active_ids]
        B_list = [self.experts[eid].layers[int(layer)][1] for eid in self.active_ids]
        out = apply_lora_grouped(X_arr, W, A_list, B_list, base_out=base_out)
        return out, W, decisions


# ---------------------------------------------------------------------------
# Two-hop: request classifier (pool + domain bucket) -> Arrow inside
# ---------------------------------------------------------------------------

class RidgeClassifier:
    """Closed-form ridge classifier (one-hot targets), NumPy only."""

    def __init__(self, alpha: float = 1.0) -> None:
        self.alpha = float(alpha)
        self.classes_: List[Any] = []
        self.coef_: Optional[np.ndarray] = None

    def fit(self, X: np.ndarray, y: Sequence[Any]) -> "RidgeClassifier":
        X_arr = _as_float_array(X, "X")
        if X_arr.ndim != 2:
            raise ValueError("X must be [N, d]")
        if len(y) != X_arr.shape[0]:
            raise ValueError("X and y lengths differ")
        # Deterministic class order (sorted by repr for mixed types).
        classes = sorted(set(y), key=lambda v: (str(type(v)), repr(v)))
        self.classes_ = list(classes)
        Y = np.zeros((X_arr.shape[0], len(classes)), dtype=np.float64)
        for i, label in enumerate(y):
            Y[i, self.classes_.index(label)] = 1.0
        Xb = np.hstack([X_arr, np.ones((X_arr.shape[0], 1), dtype=np.float64)])
        reg = self.alpha * np.eye(Xb.shape[1], dtype=np.float64)
        reg[-1, -1] = 0.0  # don't regularise bias
        self.coef_ = np.linalg.solve(Xb.T @ Xb + reg, Xb.T @ Y)
        return self

    def decision_function(self, X: np.ndarray) -> np.ndarray:
        if self.coef_ is None:
            raise RuntimeError("classifier not fitted")
        X_arr = _as_float_array(X, "X")
        if X_arr.ndim == 1:
            X_arr = X_arr[None, :]
        if X_arr.ndim != 2:
            raise ValueError("X must be [N, d] or [d]")
        Xb = np.hstack([X_arr, np.ones((X_arr.shape[0], 1), dtype=np.float64)])
        return Xb @ self.coef_

    def predict(self, X: np.ndarray) -> List[Any]:
        scores = self.decision_function(X)
        idx = np.argmax(scores, axis=1)
        return [self.classes_[int(i)] for i in idx]

    def predict_one(self, x: np.ndarray) -> Any:
        return self.predict(np.asarray(x, dtype=np.float64))[0]


@dataclass
class TwoHopDecision:
    """Result of two-hop routing: hop-1 bucket, then Arrow inside."""

    pool: Any
    bucket: Any
    candidates: Tuple[str, ...]
    fallback: bool
    decision: RouteDecision

    @property
    def expert_ids(self) -> Tuple[str, ...]:
        return self.decision.expert_ids

    @property
    def weights(self) -> np.ndarray:
        return self.decision.weights


class TwoHopRouter:
    """Hop 1: request classifier picks (pool, domain bucket).

    Hop 2: Arrow scores only verified experts registered to that pool+bucket.
    If a bucket has no verified expert, falls back to the pool, then to all
    verified experts (``fallback=True``), never to unverified experts.
    """

    def __init__(
        self,
        arrow: ArrowRouter,
        pool_classifier: Optional[RidgeClassifier] = None,
        bucket_classifier: Optional[RidgeClassifier] = None,
    ) -> None:
        self.arrow = arrow
        self.pool_classifier = pool_classifier
        self.bucket_classifier = bucket_classifier

    def fit_request_classifiers(
        self,
        X: np.ndarray,
        pools: Sequence[Any],
        buckets: Sequence[Any],
        alpha: float = 1.0,
    ) -> "TwoHopRouter":
        X_arr = _as_float_array(X, "X")
        self.pool_classifier = RidgeClassifier(alpha=alpha).fit(X_arr, pools)
        self.bucket_classifier = RidgeClassifier(alpha=alpha).fit(X_arr, buckets)
        return self

    def _hop1_candidates(self, request_x: Any) -> Tuple[Any, Any, Tuple[str, ...], bool]:
        if self.pool_classifier is None or self.bucket_classifier is None:
            raise RuntimeError("fit_request_classifiers() must be called first")
        if not self.arrow.active_ids:
            raise RuntimeError("no verified experts available (all experts gated out)")
        x = _as_float_array(request_x, "request_x")
        pool = self.pool_classifier.predict_one(x)
        bucket = self.bucket_classifier.predict_one(x)
        active = self.arrow.active_ids
        candidates = tuple(
            eid
            for eid in active
            if self.arrow.experts[eid].pool == pool
            and self.arrow.experts[eid].domain == bucket
        )
        fallback = False
        if not candidates:
            candidates = tuple(eid for eid in active if self.arrow.experts[eid].pool == pool)
            fallback = True
        if not candidates:
            candidates = tuple(active)
            fallback = True
        return pool, bucket, candidates, fallback

    def route_layer(
        self,
        request_x: Any,
        x_hidden: Any,
        layer: int,
    ) -> TwoHopDecision:
        pool, bucket, candidates, fallback = self._hop1_candidates(request_x)
        dec = self.arrow.route_layer(x_hidden, layer, candidates=candidates)
        return TwoHopDecision(
            pool=pool,
            bucket=bucket,
            candidates=candidates,
            fallback=fallback,
            decision=dec,
        )

    def route_layers(
        self,
        request_x: Any,
        hiddens: Dict[int, np.ndarray],
    ) -> Dict[int, TwoHopDecision]:
        pool, bucket, candidates, fallback = self._hop1_candidates(request_x)
        out: Dict[int, TwoHopDecision] = {}
        for layer, x in hiddens.items():
            dec = self.arrow.route_layer(x, int(layer), candidates=candidates)
            out[int(layer)] = TwoHopDecision(
                pool=pool,
                bucket=bucket,
                candidates=candidates,
                fallback=fallback,
                decision=dec,
            )
        return out


# ---------------------------------------------------------------------------
# Batched grouped LoRA application (S-LoRA / Punica style)
# ---------------------------------------------------------------------------

def apply_lora_grouped(
    X: np.ndarray,
    weights: np.ndarray,
    A_list: Sequence[np.ndarray],
    B_list: Sequence[np.ndarray],
    base_out: Optional[np.ndarray] = None,
) -> np.ndarray:
    """Apply many LoRA adapters with per-token weights using grouped matmul.

    Parameters
    ----------
    X : [N, d_in] token batch.
    weights : [N, E] per-token adapter weights (dense, zeros allowed).
    A_list, B_list : length-E sequences of LoRA factors; delta_W_e = B_e @ A_e.
    base_out : optional [N, d_out] base model output to add to.

    For each expert, the tokens with non-zero weight are gathered and one
    batched ``(X_e @ A_e.T) @ B_e.T`` matmul is done, then scatter-added with
    the token weights (Punica / S-LoRA grouped-GEMM pattern). No per-token
    Python matmul inside the expert loop.
    """
    X_arr = _as_float_array(X, "X")
    W = _as_float_array(weights, "weights")
    if X_arr.ndim != 2:
        raise ValueError("X must be [N, d_in]")
    if W.ndim != 2:
        raise ValueError("weights must be [N, E]")
    N, d_in = X_arr.shape
    E = len(A_list)
    if len(B_list) != E:
        raise ValueError("A_list and B_list lengths differ")
    if W.shape != (N, E):
        raise ValueError(f"weights shape {W.shape} != ({N}, {E})")
    if base_out is not None:
        out = _as_float_array(base_out, "base_out").copy()
        if out.ndim != 2 or out.shape[0] != N:
            raise ValueError("base_out must be [N, d_out]")
    else:
        if E == 0:
            raise ValueError("base_out is required when there are no experts")
        d_out = _as_float_array(B_list[0], "B_list[0]").shape[0]
        out = np.zeros((N, d_out), dtype=np.float64)

    for e in range(E):
        w = W[:, e]
        idx = np.flatnonzero(w != 0.0)
        if idx.size == 0:
            continue
        A = _as_float_array(A_list[e], f"A_list[{e}]")
        B = _as_float_array(B_list[e], f"B_list[{e}]")
        if A.ndim != 2 or B.ndim != 2:
            raise ValueError(f"adapter {e}: A and B must be 2-D")
        if A.shape[1] != d_in or B.shape[1] != A.shape[0] or B.shape[0] != out.shape[1]:
            raise ValueError(
                f"adapter {e}: incompatible shapes A={A.shape}, B={B.shape}, "
                f"X dim={d_in}, out dim={out.shape[1]}"
            )
        delta = (X_arr[idx] @ A.T) @ B.T
        out[idx] += w[idx, None] * delta
    return out


def apply_lora_sequential(
    X: np.ndarray,
    weights: np.ndarray,
    A_list: Sequence[np.ndarray],
    B_list: Sequence[np.ndarray],
    base_out: Optional[np.ndarray] = None,
) -> np.ndarray:
    """Reference per-token sequential application for correctness checks."""
    X_arr = _as_float_array(X, "X")
    W = _as_float_array(weights, "weights")
    if X_arr.ndim != 2:
        raise ValueError("X must be [N, d_in]")
    if W.ndim != 2:
        raise ValueError("weights must be [N, E]")
    N, d_in = X_arr.shape
    E = len(A_list)
    if len(B_list) != E:
        raise ValueError("A_list and B_list lengths differ")
    if W.shape != (N, E):
        raise ValueError(f"weights shape {W.shape} != ({N}, {E})")
    if base_out is not None:
        out = _as_float_array(base_out, "base_out").copy()
        if out.ndim != 2 or out.shape[0] != N:
            raise ValueError("base_out must be [N, d_out]")
    else:
        if E == 0:
            raise ValueError("base_out is required when there are no experts")
        d_out = _as_float_array(B_list[0], "B_list[0]").shape[0]
        out = np.zeros((N, d_out), dtype=np.float64)

    # Pre-cast adapter factors once (sequential reference; not the fast path).
    factors = []
    for e in range(E):
        A = _as_float_array(A_list[e], f"A_list[{e}]")
        B = _as_float_array(B_list[e], f"B_list[{e}]")
        if A.ndim != 2 or B.ndim != 2:
            raise ValueError(f"adapter {e}: A and B must be 2-D")
        if A.shape[1] != d_in or B.shape[1] != A.shape[0] or B.shape[0] != out.shape[1]:
            raise ValueError(f"adapter {e}: incompatible shapes")
        factors.append((A, B))

    for n in range(N):
        x = X_arr[n]
        for e in range(E):
            w = W[n, e]
            if w == 0.0:
                continue
            A, B = factors[e]
            out[n] += w * (B @ (A @ x))
    return out


# ---------------------------------------------------------------------------
# Synthetic slot benchmark (SPEC §2/§6 comparison)
# ---------------------------------------------------------------------------

def _orthonormal_rows(rng: np.random.Generator, n_rows: int, d: int) -> np.ndarray:
    if n_rows > d:
        raise ValueError("need n_rows <= d for orthonormal rows")
    G = rng.normal(size=(d, n_rows))
    Q, _ = np.linalg.qr(G, mode="reduced")
    return Q.T.copy()  # [n_rows, d], rows orthonormal


def _orth_unit(rng: np.random.Generator, d: int, against: Optional[np.ndarray] = None) -> np.ndarray:
    for _ in range(50):
        v = rng.normal(size=d)
        if against is not None:
            v = v - np.dot(v, against) * against
        n = np.linalg.norm(v)
        if n > 1e-8:
            return v / n
    raise RuntimeError("failed to sample orthogonal vector")


def make_synthetic_slot_problem(
    seed: int = 20261217,
    d: int = 24,
    n_classes: int = 4,
    n_domains: int = 4,
    rank_task: int = 2,
    rank_gen: int = 1,
    n_train: int = 120,
    n_test: int = 60,
    noise: float = 0.28,
    base_scale: float = 0.35,
    task_scale: float = 4.0,
    task_scale2: float = 0.5,
    gen_scale: float = 12.0,
    gen_scale2: float = 1.0,
) -> Dict[str, Any]:
    """Build deterministic synthetic same-base adapters + later-slot test data.

    Each domain ``k`` has a cluster centre ``p_k`` and label ``k``. The base
    classifier ``W_base`` is random (near chance). Each specialist adapter
    update is ``task_k + general`` where ``general`` is a shared low-rank
    update with a larger top singular value than the task update, so raw
    Arrow prototypes are contaminated by the common direction. GenKnowSub
    subtracts the general adapter update, exposing the domain direction.

    The LoRA updates are constructed from orthonormal directions (not
    gradient-trained); this is explicitly a synthetic routing benchmark.
    """
    if rank_task not in (1, 2):
        raise ValueError("this synthetic builder supports rank_task in (1, 2)")
    if rank_gen < 1 or n_domains + rank_gen > d:
        raise ValueError("need 1 <= rank_gen and n_domains + rank_gen <= d")
    rng = np.random.default_rng(seed)
    dirs = _orthonormal_rows(rng, n_domains + rank_gen, d)
    P = dirs[:n_domains]
    G = dirs[n_domains:n_domains + rank_gen]

    W_base = rng.normal(scale=base_scale, size=(n_classes, d))

    # Shared general adapter update: rank_gen, singular values gen_scale,
    # gen_scale2. The top left singular vector is uniform across classes so
    # the shared update is an equal logit shift (does not change argmax) while
    # still dominating the raw right singular vector (gen_scale > task_scale).
    if rank_gen == 1:
        ug = np.ones((1, n_classes), dtype=np.float64) / np.sqrt(n_classes)
    else:
        ug = _orthonormal_rows(rng, rank_gen, n_classes)
    A_gen = G.copy()  # [rank_gen, d]
    B_gen = np.stack(
        [ug[j] * (gen_scale if j == 0 else gen_scale2) for j in range(rank_gen)],
        axis=1,
    )  # [n_classes, rank_gen]

    general_layers: Dict[int, Tuple[np.ndarray, np.ndarray]] = {
        0: (A_gen.copy(), B_gen.copy()),
        1: (A_gen.copy(), B_gen.copy()),
    }

    experts: List[Expert] = []
    domain_dirs: Dict[int, np.ndarray] = {}
    for k in range(n_domains):
        p = P[k]
        domain_dirs[k] = p
        # Task rank-2 update: top singular value task_scale along u=e_k, v=p_k.
        u1 = np.zeros(n_classes, dtype=np.float64)
        u1[k] = 1.0
        u2 = _orth_unit(rng, n_classes, against=u1)
        v1 = p.copy()
        v2 = _orth_unit(rng, d, against=p)
        A_task = np.vstack([v1, v2])[:rank_task, :]
        B_task = np.stack(
            [
                u1 * (task_scale if j == 0 else task_scale2)
                for j in range(rank_task)
            ],
            axis=1,
        )
        # (rank_task is 2 in the benchmark; keep generic if rank_task == 1)
        if rank_task == 1:
            A_task = v1[None, :]
            B_task = (u1 * task_scale)[:, None]

        # Specialist factors include BOTH task update and shared general update.
        A_spec = np.vstack([A_task, A_gen])
        B_spec = np.hstack([B_task, B_gen])
        layers = {
            0: (A_spec.copy(), B_spec.copy()),
            1: (A_spec.copy(), B_spec.copy()),
        }
        experts.append(
            Expert(
                id=f"adapter-{k}",
                layers=layers,
                verified=True,
                trust=1.0,
                pool=f"pool-{k // 2}",
                domain=f"domain-{k}",
                meta={"domain_index": k},
            )
        )

    # Slot-ordered train (earlier slots) and held-out test (later slots).
    train: List[Dict[str, Any]] = []
    test: List[Dict[str, Any]] = []
    slot = 0
    for k in range(n_domains):
        for _ in range(n_train):
            x = P[k] + noise * rng.normal(size=d)
            train.append({"slot": slot, "x": x, "y": k, "domain": k})
            slot += 1
    # Held-out later slots: generated after all training slots, independent noise.
    test_slot = max(len(train), 10_000)
    for k in range(n_domains):
        for _ in range(n_test):
            x = P[k] + noise * rng.normal(size=d)
            test.append({"slot": test_slot, "x": x, "y": k, "domain": k})
            test_slot += 1

    return {
        "d": d,
        "n_classes": n_classes,
        "n_domains": n_domains,
        "W_base": W_base,
        "domain_dirs": P,
        "general_dirs": G,
        "general_layers": general_layers,
        "experts": experts,
        "train": train,
        "test": test,
        "params": {
            "seed": seed,
            "noise": noise,
            "task_scale": task_scale,
            "gen_scale": gen_scale,
        },
    }


def _classify_with_decisions(
    problem: Dict[str, Any],
    experts_by_id: Dict[str, Expert],
    decisions: Sequence[RouteDecision],
) -> Tuple[float, float]:
    """Apply per-example top-k weights to adapter updates and score labels."""
    W_base = problem["W_base"]
    test = problem["test"]
    correct = 0
    top1_correct = 0
    for item, dec in zip(test, decisions):
        x = item["x"]
        logits = W_base @ x
        for eid, w in zip(dec.expert_ids, dec.weights):
            A, B = experts_by_id[eid].layers[1]
            logits = logits + float(w) * (B @ (A @ x))
        if int(np.argmax(logits)) == int(item["y"]):
            correct += 1
        if dec.expert_ids:
            top_idx = experts_by_id[dec.expert_ids[0]].meta.get("domain_index", -1)
            if top_idx == item["y"]:
                top1_correct += 1
    n = len(test)
    return correct / n, top1_correct / n


def _route_dataset(
    router: ArrowRouter,
    test: Sequence[Dict[str, Any]],
    layer: int = 1,
    candidates: Optional[Sequence[str]] = None,
) -> List[RouteDecision]:
    return [router.route_layer(item["x"], layer, candidates=candidates) for item in test]


def run_synthetic_benchmark(seed: int = 20261217) -> Dict[str, Any]:
    """Compare base vs Arrow vs Arrow+GenKnowSub on held-out synthetic slots.

    Also runs two separate ablations after gating:
    - gating: add a high-scoring *unverified* adversarial expert and verify it
      never changes routes or accuracy;
    - trust: add a *verified* corrupted expert with the same prototype/domain
      as one good expert but low trust, then compare use_trust False vs True.

    Returns a JSON-serialisable metrics dict. All numbers are measured here.
    """
    problem = make_synthetic_slot_problem(seed=seed)
    experts = problem["experts"]
    general_layers = problem["general_layers"]
    test = problem["test"]
    W_base = problem["W_base"]

    base_correct = sum(
        1 for item in test if int(np.argmax(W_base @ item["x"])) == int(item["y"])
    )
    base_acc = base_correct / len(test)

    experts_by_id = {e.id: e for e in experts}

    arrow_router = ArrowRouter(experts, top_k=1, gks=False)
    arrow_decs = _route_dataset(arrow_router, test, layer=1)
    arrow_acc, arrow_route_acc = _classify_with_decisions(problem, experts_by_id, arrow_decs)

    gks_router = ArrowRouter(
        experts,
        general_layers=general_layers,
        gks=True,
        top_k=1,
    )
    gks_decs = _route_dataset(gks_router, test, layer=1)
    gks_acc, gks_route_acc = _classify_with_decisions(problem, experts_by_id, gks_decs)

    # Top-k=2 (softmax weighting) sensitivity check on the same held-out slots.
    arrow_k2 = ArrowRouter(experts, top_k=2, gks=False)
    k2_arrow_acc, k2_arrow_route = _classify_with_decisions(
        problem, experts_by_id, _route_dataset(arrow_k2, test, layer=1)
    )
    gks_k2 = ArrowRouter(experts, general_layers=general_layers, gks=True, top_k=2)
    k2_gks_acc, k2_gks_route = _classify_with_decisions(
        problem, experts_by_id, _route_dataset(gks_k2, test, layer=1)
    )

    # Raw vs cleaned prototype similarity: max abs dot between expert 0 raw and avg raw.
    raw_P = arrow_router.prototypes[1]
    gks_P = gks_router.prototypes[1]
    raw_pairwise = np.abs(raw_P @ raw_P.T)
    gks_pairwise = np.abs(gks_P @ gks_P.T)
    offdiag = ~np.eye(len(experts), dtype=bool)

    # ---- Gating ablation: add unverified adversarial expert ---------------
    # Its cleaned prototype is domain-0's direction (so without gating, listed
    # first, it would tie/steal domain-0 queries) and its update boosts a
    # WRONG class. Marked unverified so it must be gated out entirely.
    p0 = problem["domain_dirs"][0]
    wrong_B_task = np.zeros((problem["n_classes"], 1), dtype=np.float64)
    wrong_B_task[(0 + 1) % problem["n_classes"], 0] = problem["params"]["task_scale"]
    A_bad = np.vstack([p0[None, :], problem["general_layers"][1][0]])
    B_bad = np.hstack([wrong_B_task, problem["general_layers"][1][1]])
    bad_layers = {0: (A_bad.copy(), B_bad.copy()), 1: (A_bad.copy(), B_bad.copy())}
    unverified = Expert(
        id="unverified-adversary",
        layers=bad_layers,
        verified=False,
        trust=1.0,
        pool=experts[0].pool,
        domain=experts[0].domain,
        meta={"domain_index": 999},
    )
    gated_router = ArrowRouter(
        [unverified] + list(experts),
        general_layers=general_layers,
        gks=True,
        top_k=1,
    )
    gated_decs = _route_dataset(gated_router, test, layer=1)
    gated_acc, gated_route_acc = _classify_with_decisions(
        problem, {**experts_by_id, unverified.id: unverified}, gated_decs
    )
    unverified_selected = sum(
        1 for dec in gated_decs if unverified.id in dec.expert_ids
    )

    # ---- Trust ablation (verified experts only, after gating) -------------
    # Add a verified but corrupted expert: same domain-0 prototype direction
    # (so raw Arrow scores are highest on domain-0) and an update that boosts
    # the WRONG class, with trust=0.1. A good domain-0 expert has a slightly
    # tilted prototype (p0 + 0.15 p1) so the corrupted duplicate genuinely
    # outscores it on raw |x dot v|. With top_k=1 and no trust, the corrupted
    # expert steals domain-0 queries; trust weighting score*trust suppresses
    # it and the good expert wins again.
    wrong_B_task = np.zeros((problem["n_classes"], 1), dtype=np.float64)
    wrong_B_task[(0 + 1) % problem["n_classes"], 0] = problem["params"]["task_scale"]
    p0 = problem["domain_dirs"][0]
    A_noisy = np.vstack([p0[None, :], problem["general_layers"][1][0]])
    B_noisy = np.hstack([wrong_B_task, problem["general_layers"][1][1]])
    noisy_layers = {0: (A_noisy.copy(), B_noisy.copy()), 1: (A_noisy.copy(), B_noisy.copy())}
    noisy = Expert(
        id="low-trust-noisy",
        layers=noisy_layers,
        verified=True,
        trust=0.1,
        pool=experts[0].pool,
        domain="domain-0",
        meta={"domain_index": 999},
    )
    # Good domain-0 expert with a slightly tilted prototype to create overlap.
    A0, B0 = experts[0].layers[1]
    p1 = problem["domain_dirs"][1]
    v_tilt = p0 + 0.15 * p1
    v_tilt = v_tilt / np.linalg.norm(v_tilt)
    A_overlap = A0.copy()
    A_overlap[0] = v_tilt
    good0_layers = {
        0: (A_overlap.copy(), B0.copy()),
        1: (A_overlap.copy(), B0.copy()),
    }
    good0 = Expert(
        id="adapter-0-overlap",
        layers=good0_layers,
        verified=True,
        trust=1.0,
        pool=experts[0].pool,
        domain="domain-0",
        meta={"domain_index": 0},
    )
    trust_experts = [noisy, good0] + [e for e in experts if e.id != "adapter-0"]
    trust_off_router = ArrowRouter(trust_experts, general_layers=general_layers, gks=True, top_k=1, use_trust=False)
    trust_on_router = ArrowRouter(trust_experts, general_layers=general_layers, gks=True, top_k=1, use_trust=True)
    trust_off_decs = _route_dataset(trust_off_router, test, layer=1)
    trust_on_decs = _route_dataset(trust_on_router, test, layer=1)
    te_map = {e.id: e for e in trust_experts}
    trust_off_acc, trust_off_route_acc = _classify_with_decisions(problem, te_map, trust_off_decs)
    trust_on_acc, trust_on_route_acc = _classify_with_decisions(problem, te_map, trust_on_decs)
    noisy_selected_off = sum(1 for d in trust_off_decs if noisy.id in d.expert_ids)
    noisy_selected_on = sum(1 for d in trust_on_decs if noisy.id in d.expert_ids)

    return {
        "kind": "synthetic-slot-benchmark",
        "disclaimer": (
            "Synthetic data; LoRA updates constructed from orthonormal directions, "
            "not gradient-trained. Held-out later slots; 4 same-base adapters."
        ),
        "config": {
            **problem["params"],
            "d": problem["d"],
            "n_classes": problem["n_classes"],
            "n_domains": problem["n_domains"],
            "n_train_per_domain": len(problem["train"]) // problem["n_domains"],
            "n_test_per_domain": len(test) // problem["n_domains"],
            "n_adapters": len(experts),
            "top_k": 1,
            "train_slot_range": [problem["train"][0]["slot"], problem["train"][-1]["slot"]],
            "test_slot_range": [test[0]["slot"], test[-1]["slot"]],
        },
        "accuracy": {
            "base": round(base_acc, 6),
            "arrow": round(arrow_acc, 6),
            "arrow_gks": round(gks_acc, 6),
            "delta_gks_minus_arrow": round(gks_acc - arrow_acc, 6),
            "delta_gks_minus_base": round(gks_acc - base_acc, 6),
        },
        "routing_accuracy_top1": {
            "arrow": round(arrow_route_acc, 6),
            "arrow_gks": round(gks_route_acc, 6),
        },
        "top_k_2_sensitivity": {
            "accuracy": {
                "arrow": round(k2_arrow_acc, 6),
                "arrow_gks": round(k2_gks_acc, 6),
            },
            "routing_accuracy_top1": {
                "arrow": round(k2_arrow_route, 6),
                "arrow_gks": round(k2_gks_route, 6),
            },
        },
        "prototype_diagnostics": {
            "raw_mean_offdiag_abs_cos": round(float(raw_pairwise[offdiag].mean()), 6),
            "gks_mean_offdiag_abs_cos": round(float(gks_pairwise[offdiag].mean()), 6),
        },
        "gating_ablation": {
            "n_gated_out": len(gated_router.gated_ids),
            "gated_ids": list(gated_router.gated_ids),
            "unverified_selected_count": int(unverified_selected),
            "accuracy_with_unverified_present": round(gated_acc, 6),
            "same_as_arrow_gks": bool(abs(gated_acc - gks_acc) < 1e-12),
            "route_accuracy_with_unverified_present": round(gated_route_acc, 6),
        },
        "trust_ablation_after_gating": {
            "experts": [e.id for e in trust_experts],
            "trust_off_accuracy": round(trust_off_acc, 6),
            "trust_on_accuracy": round(trust_on_acc, 6),
            "delta_trust_on_minus_off": round(trust_on_acc - trust_off_acc, 6),
            "trust_off_route_accuracy": round(trust_off_route_acc, 6),
            "trust_on_route_accuracy": round(trust_on_route_acc, 6),
            "low_trust_selected_off": int(noisy_selected_off),
            "low_trust_selected_on": int(noisy_selected_on),
            "note": (
                "All experts verified. Low-trust expert (trust=0.1) has the "
                "domain-0 prototype direction and a wrong-class update; tested "
                "as a separate extension with top_k=1."
            ),
        },
    }
