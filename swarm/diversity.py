"""Anti-collapse semantic diversity metrics and training gate (SPEC section 8).

Closed LLM loops converge in meaning (Kong et al., Nat. Mach. Intell. 2026).
This module provides deterministic, dependency-light measurements of a pool's
semantic diversity *against a held-out external corpus*, plus a stop-training
gate and a small closed-loop simulation used as evidence.

Metrics (all deterministic, pure NumPy + holoio.xmemory.hash_embed):
  * mean/max pairwise cosine on hashed embeddings (self-similarity)
  * effective rank = exp(Shannon entropy of squared singular values)
  * semantic entropy = normalized entropy of cosine-threshold clusters
  * duplicate rate = fraction of items that are exact or near-duplicates
  * token bigram/trigram novelty fraction = batch n-grams absent from the
    held-out external reference corpus

Gate:
  should_train(batch, external_stats, thresholds) -> (decision: bool, reason: str)
"""
from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from holoio.xmemory import hash_embed, tokenize  # noqa: E402

DEFAULT_DIM = 256
DEFAULT_DUP_COSINE = 0.97
DEFAULT_CLUSTER_COSINE = 0.82

# Gate defaults. Ratio checks compare per-item normalized effective rank and
# normalized semantic entropy against external_stats so batch size does not
# distort the comparison.
DEFAULT_THRESHOLDS: dict[str, float] = {
    "max_mean_cosine": 0.80,
    "max_duplicate_rate": 0.30,
    "min_effective_rank": 2.0,
    "min_effective_rank_ratio": 0.60,
    "min_semantic_entropy": 0.45,
    "min_semantic_entropy_ratio": 0.50,
    "min_bigram_novelty": 0.10,
    "min_trigram_novelty": 0.10,
}


# --------------------------------------------------------------------- embeddings
def embed_texts(texts: Sequence[str], dim: int = DEFAULT_DIM) -> np.ndarray:
    """Deterministic unit-norm hashed embeddings via xmemory.hash_embed."""
    if len(texts) == 0:
        return np.zeros((0, dim), dtype=np.float64)
    rows = [np.asarray(hash_embed(str(t), dim), dtype=np.float64) for t in texts]
    mat = np.stack(rows, axis=0)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    out = np.divide(mat, norms, out=np.zeros_like(mat), where=norms > 0)
    return out


def cosine_matrix(emb: np.ndarray) -> np.ndarray:
    if emb.shape[0] == 0:
        return np.zeros((0, 0), dtype=np.float64)
    return emb @ emb.T


def pairwise_cosine_stats(emb: np.ndarray) -> dict[str, float]:
    n = emb.shape[0]
    if n < 2:
        return {"mean_pairwise_cosine": 0.0, "max_pairwise_cosine": 0.0, "min_pairwise_cosine": 0.0}
    sim = cosine_matrix(emb)
    off = sim[~np.eye(n, dtype=bool)]
    return {
        "mean_pairwise_cosine": float(off.mean()),
        "max_pairwise_cosine": float(off.max()),
        "min_pairwise_cosine": float(off.min()),
    }


def effective_rank(emb: np.ndarray) -> float:
    """exp(entropy) of squared singular-value spectrum; 1.0 for identical rows."""
    n = emb.shape[0]
    if n == 0:
        return 0.0
    if n == 1:
        return 1.0
    s = np.linalg.svd(emb, compute_uv=False)
    power = s.astype(np.float64) ** 2
    total = float(power.sum())
    if total <= 1e-12:
        return 0.0
    p = power[power > 0] / total
    ent = -float(np.sum(p * np.log(p)))
    return float(math.exp(ent))


def semantic_clusters(emb: np.ndarray, threshold: float = DEFAULT_CLUSTER_COSINE) -> list[int]:
    """Deterministic greedy-leader clustering by cosine similarity to leader."""
    n = emb.shape[0]
    if n == 0:
        return []
    leaders: list[np.ndarray] = []
    labels: list[int] = []
    for i in range(n):
        vec = emb[i]
        best_j = -1
        best_sim = -2.0
        for j, leader in enumerate(leaders):
            sim = float(np.dot(vec, leader))
            if sim > best_sim:
                best_sim = sim
                best_j = j
        if best_j >= 0 and best_sim >= threshold:
            labels.append(best_j)
        else:
            leaders.append(vec)
            labels.append(len(leaders) - 1)
    return labels


def semantic_entropy(emb: np.ndarray, threshold: float = DEFAULT_CLUSTER_COSINE) -> float:
    """Normalized entropy of semantic cluster sizes in [0, 1]."""
    n = emb.shape[0]
    if n <= 1:
        return 0.0
    labels = semantic_clusters(emb, threshold=threshold)
    counts: dict[int, int] = {}
    for lab in labels:
        counts[lab] = counts.get(lab, 0) + 1
    if len(counts) <= 1:
        return 0.0
    p = np.asarray(list(counts.values()), dtype=np.float64) / float(n)
    ent = -float(np.sum(p * np.log(p)))
    return float(ent / math.log(n))


def duplicate_rate(
    texts: Sequence[str],
    emb: np.ndarray,
    cosine_threshold: float = DEFAULT_DUP_COSINE,
) -> float:
    """Fraction of items that repeat an earlier exact token signature or near-dup embedding."""
    n = len(texts)
    if n <= 1:
        return 0.0
    sim = cosine_matrix(emb)
    seen: set[tuple[str, ...]] = set()
    dups = 0
    for i, text in enumerate(texts):
        sig = tuple(tokenize(str(text)))
        near = bool(np.any(sim[i, :i] >= cosine_threshold)) if i > 0 else False
        if sig in seen or near:
            dups += 1
        seen.add(sig)
    return float(dups) / float(n)


def token_ngrams(text: str, n: int) -> set[tuple[str, ...]]:
    toks = tokenize(str(text))
    if n <= 0:
        raise ValueError("n must be positive")
    if len(toks) < n:
        return set()
    return {tuple(toks[i : i + n]) for i in range(len(toks) - n + 1)}


def ngram_novelty(
    batch_texts: Sequence[str],
    external_texts: Sequence[str],
    n: int,
) -> float:
    """Fraction of unique batch n-grams absent from the held-out external corpus."""
    batch_set: set[tuple[str, ...]] = set()
    for t in batch_texts:
        batch_set |= token_ngrams(t, n)
    if not batch_set:
        return 0.0
    ext_set: set[tuple[str, ...]] = set()
    for t in external_texts:
        ext_set |= token_ngrams(t, n)
    return float(len(batch_set - ext_set)) / float(len(batch_set))


def ngram_coverage(
    external_texts: Sequence[str],
    batch_texts: Sequence[str],
    n: int,
) -> float:
    """Fraction of unique external n-grams covered by the batch."""
    ext_set: set[tuple[str, ...]] = set()
    for t in external_texts:
        ext_set |= token_ngrams(t, n)
    if not ext_set:
        return 0.0
    batch_set: set[tuple[str, ...]] = set()
    for t in batch_texts:
        batch_set |= token_ngrams(t, n)
    return float(len(ext_set & batch_set)) / float(len(ext_set))


# ------------------------------------------------------------------------- metrics
def measure_pool(
    pool_texts: Sequence[str],
    external_texts: Sequence[str],
    dim: int = DEFAULT_DIM,
    dup_cosine: float = DEFAULT_DUP_COSINE,
    cluster_cosine: float = DEFAULT_CLUSTER_COSINE,
) -> dict[str, Any]:
    """Compute per-pool semantic diversity metrics against a held-out external set."""
    texts = [str(t) for t in pool_texts]
    external = [str(t) for t in external_texts]
    n = len(texts)
    emb = embed_texts(texts, dim=dim)
    cos = pairwise_cosine_stats(emb)
    labels = semantic_clusters(emb, threshold=cluster_cosine) if n else []
    num_clusters = len(set(labels)) if labels else 0
    return {
        "n": n,
        "external_n": len(external),
        "mean_pairwise_cosine": round(cos["mean_pairwise_cosine"], 6),
        "max_pairwise_cosine": round(cos["max_pairwise_cosine"], 6),
        "min_pairwise_cosine": round(cos["min_pairwise_cosine"], 6),
        "effective_rank": round(effective_rank(emb), 6),
        "effective_rank_norm": round(effective_rank(emb) / n, 6) if n else 0.0,
        "semantic_entropy": round(semantic_entropy(emb, threshold=cluster_cosine), 6),
        "num_semantic_clusters": num_clusters,
        "duplicate_rate": round(duplicate_rate(texts, emb, cosine_threshold=dup_cosine), 6),
        "bigram_novelty": round(ngram_novelty(texts, external, 2), 6),
        "trigram_novelty": round(ngram_novelty(texts, external, 3), 6),
        "bigram_external_coverage": round(ngram_coverage(external, texts, 2), 6),
        "trigram_external_coverage": round(ngram_coverage(external, texts, 3), 6),
    }


# ---------------------------------------------------------------------------- gate
def should_train(
    batch: Sequence[str] | dict[str, Any],
    external_stats: dict[str, Any] | None,
    thresholds: dict[str, float] | None = None,
    external_texts: Sequence[str] | None = None,
) -> tuple[bool, str]:
    """Decide whether a candidate training batch is diverse enough to train on.

    ``batch`` may be a list of texts (requires ``external_texts`` for novelty
    measurement; otherwise novelty defaults to 1.0) or a precomputed metrics
    dict from :func:`measure_pool`.

    Returns ``(decision, reason)``. ``decision`` is True only when every
    diversity gate passes. One failing check is enough to fire the stop-training
    trigger.
    """
    th = dict(DEFAULT_THRESHOLDS)
    if thresholds:
        th.update(thresholds)

    if isinstance(batch, dict):
        metrics = batch
    else:
        metrics = measure_pool(batch, external_texts or [])

    fails: list[str] = []
    passes: list[str] = []

    def _num(key: str, default: float = 0.0) -> float:
        try:
            return float(metrics.get(key, default))
        except (TypeError, ValueError):
            return default

    def _check_max(key: str, limit: float) -> None:
        val = _num(key)
        if val > limit:
            fails.append(f"{key}={val:.3f} > {limit:.3f}")
        else:
            passes.append(f"{key}={val:.3f}")

    def _check_min(key: str, limit: float) -> None:
        val = _num(key)
        if val < limit:
            fails.append(f"{key}={val:.3f} < {limit:.3f}")
        else:
            passes.append(f"{key}={val:.3f}")

    _check_max("mean_pairwise_cosine", th["max_mean_cosine"])
    _check_max("duplicate_rate", th["max_duplicate_rate"])
    _check_min("effective_rank", th["min_effective_rank"])
    _check_min("semantic_entropy", th["min_semantic_entropy"])
    _check_min("bigram_novelty", th["min_bigram_novelty"])
    _check_min("trigram_novelty", th["min_trigram_novelty"])

    ext = external_stats or {}
    n = max(1.0, _num("n", float(len(batch) if not isinstance(batch, dict) else 1)))
    ext_n = max(1.0, float(ext.get("n", 1) or 1))

    # Sample-size-normalized effective rank vs external baseline.
    ext_rank = float(ext.get("effective_rank", 0.0) or 0.0)
    ratio_floor = th.get("min_effective_rank_ratio", 0.0)
    if ext_rank > 0 and ratio_floor > 0:
        batch_norm = _num("effective_rank") / n
        ext_norm = ext_rank / ext_n
        floor = ratio_floor * ext_norm
        if batch_norm < floor:
            fails.append(
                f"effective_rank_norm={batch_norm:.3f} < {ratio_floor:.2f}*external({ext_norm:.3f})={floor:.3f}"
            )
        else:
            passes.append(f"effective_rank_norm={batch_norm:.3f}>={floor:.3f}")

    # Semantic entropy ratio vs external baseline.
    ext_ent = float(ext.get("semantic_entropy", 0.0) or 0.0)
    ent_floor_ratio = th.get("min_semantic_entropy_ratio", 0.0)
    if ext_ent > 0 and ent_floor_ratio > 0:
        floor = ent_floor_ratio * ext_ent
        ent = _num("semantic_entropy")
        if ent < floor:
            fails.append(f"semantic_entropy={ent:.3f} < {ent_floor_ratio:.2f}*external({ext_ent:.3f})={floor:.3f}")
        else:
            passes.append(f"semantic_entropy={ent:.3f}>={floor:.3f}")

    if fails:
        return False, "blocked: " + "; ".join(fails) + " | passed: " + ", ".join(passes)
    return True, "passed: " + ", ".join(passes)


# --------------------------------------------------------------------- simulation
POOL_CONFIGS: dict[str, dict[str, Any]] = {
    "solana-idl": {
        "boilerplate": "validator report cluster slot status ok",
        "subjects": [
            "mint", "vault", "oracle", "relayer", "indexer", "keeper",
            "program", "account", "escrow", "ledger", "sequencer", "delegate",
        ],
        "verbs": [
            "verifies", "finalizes", "routes", "settles", "mirrors", "audits",
            "batches", "commits",
        ],
        "objects": [
            "instruction", "manifest", "receipt", "commitment", "checkpoint", "proof",
            "signature", "slot", "epoch", "lineage",
        ],
        "adjectives": [
            "canonical", "ephemeral", "signed", "anchored", "sharded", "writable",
            "frozen", "rented",
        ],
        "units": [
            "lamports", "bytes", "slots", "epochs", "nodes", "keys", "proofs", "hashes",
        ],
    },
    "tor-protocol": {
        "boilerplate": "onion circuit handshake relay status ok",
        "subjects": [
            "client", "guard", "middle", "exit", "service", "descriptor",
            "directory", "introduction", "rendezvous", "cell", "stream", "key",
        ],
        "verbs": [
            "extends", "encrypts", "publishes", "bootstraps", "rotates", "verifies",
            "frames", "relays",
        ],
        "objects": [
            "circuit", "onion", "consensus", "handshake", "payload", "checksum",
            "identity", "introduction", "token", "packet",
        ],
        "adjectives": [
            "v3", "layered", "ephemeral", "authenticated", "padded", "rotated",
            "sealed", "verified",
        ],
        "units": [
            "hops", "cells", "bytes", "seconds", "keys", "circuits", "relays", "frames",
        ],
    },
}


def generate_corpus(cfg: dict[str, Any], n: int, rng: np.random.Generator) -> list[str]:
    """Deterministic synthetic domain corpus with shared boilerplate + unique combos."""
    out: list[str] = []
    seen: set[str] = set()
    attempts = 0
    while len(out) < n:
        attempts += 1
        if attempts > n * 200:
            raise RuntimeError("could not generate unique corpus")
        parts = [
            cfg["boilerplate"],
            str(rng.choice(cfg["subjects"])),
            str(rng.choice(cfg["verbs"])),
            str(rng.choice(cfg["objects"])),
            str(rng.choice(cfg["adjectives"])),
            str(rng.choice(cfg["units"])),
        ]
        text = " ".join(parts)
        if text in seen:
            continue
        seen.add(text)
        out.append(text)
    return out


def echo_round(
    prev_texts: Sequence[str],
    boilerplate: str,
    rng: np.random.Generator,
    round_idx: int,
    base_rate: float = 0.10,
    rate_step: float = 0.14,
) -> list[str]:
    """One closed-loop round: agents echo peers and drift toward boilerplate."""
    n = len(prev_texts)
    alpha = min(0.95, base_rate + rate_step * round_idx)
    out: list[str] = []
    for i in range(n):
        parent = str(prev_texts[(i + 1 + round_idx) % n])
        if rng.random() < alpha:
            out.append(boilerplate)
        else:
            out.append(parent)
    return out


def simulate_pool(
    pool_name: str,
    cfg: dict[str, Any],
    *,
    seed: int = 42,
    n_agents: int = 10,
    echo_rounds: int = 6,
    external_ref_n: int = 36,
    thresholds: dict[str, float] | None = None,
    dim: int = DEFAULT_DIM,
) -> dict[str, Any]:
    """Run closed-loop collapse -> stop gate -> outside-evidence injection for one pool."""
    pool_seed = seed + sum(ord(c) for c in pool_name)
    rng = np.random.default_rng(pool_seed)

    external_ref = generate_corpus(cfg, external_ref_n, rng)
    external_evidence = generate_corpus(cfg, n_agents, rng)
    initial = generate_corpus(cfg, n_agents, rng)

    external_stats = measure_pool(external_ref, external_ref, dim=dim)
    rounds: list[dict[str, Any]] = []

    m0 = measure_pool(initial, external_ref, dim=dim)
    d0, r0 = should_train(m0, external_stats, thresholds)
    rounds.append({
        "phase": "initial", "round": 0, "metrics": m0,
        "train_allowed": d0, "reason": r0,
    })

    prev = initial
    trigger_round: int | None = None
    for r_idx in range(1, echo_rounds + 1):
        prev = echo_round(prev, cfg["boilerplate"], rng, r_idx)
        m = measure_pool(prev, external_ref, dim=dim)
        dec, reason = should_train(m, external_stats, thresholds)
        if not dec and trigger_round is None:
            trigger_round = r_idx
        rounds.append({
            "phase": "echo", "round": r_idx, "metrics": m,
            "train_allowed": dec, "reason": reason,
        })

    final_echo = prev
    injected = list(external_evidence)
    m_inj = measure_pool(injected, external_ref, dim=dim)
    d_inj, r_inj = should_train(m_inj, external_stats, thresholds)
    rounds.append({
        "phase": "injected", "round": echo_rounds + 1, "metrics": m_inj,
        "train_allowed": d_inj, "reason": r_inj,
    })

    im = rounds[0]["metrics"]
    fm = rounds[-2]["metrics"]
    jm = rounds[-1]["metrics"]

    checks = {
        "initial_allows_training": bool(rounds[0]["train_allowed"]) is True,
        "echo_mean_cosine_increases": fm["mean_pairwise_cosine"] > im["mean_pairwise_cosine"] + 0.20,
        "echo_effective_rank_declines": fm["effective_rank"] < im["effective_rank"] * 0.55,
        "echo_semantic_entropy_declines": fm["semantic_entropy"] < im["semantic_entropy"] * 0.55,
        "echo_bigram_novelty_declines": fm["bigram_novelty"] < im["bigram_novelty"] * 0.50,
        "echo_trigram_novelty_declines": fm["trigram_novelty"] < im["trigram_novelty"] * 0.50,
        "echo_duplicate_rate_rises": fm["duplicate_rate"] > im["duplicate_rate"] + 0.50,
        "stop_training_trigger_fires": trigger_round is not None and bool(rounds[-2]["train_allowed"]) is False,
        "final_echo_blocked": bool(rounds[-2]["train_allowed"]) is False,
        "injection_restores_mean_cosine": jm["mean_pairwise_cosine"] < fm["mean_pairwise_cosine"] - 0.20,
        "injection_restores_effective_rank": (
            jm["effective_rank"] > fm["effective_rank"] * 1.50
            and jm["effective_rank"] >= im["effective_rank"] * 0.60
        ),
        "injection_restores_semantic_entropy": (
            jm["semantic_entropy"] > fm["semantic_entropy"] + 0.25
            and jm["semantic_entropy"] >= im["semantic_entropy"] * 0.60
        ),
        "injection_restores_novelty": (
            jm["bigram_novelty"] > fm["bigram_novelty"] + 0.25
            and jm["trigram_novelty"] > fm["trigram_novelty"] + 0.25
        ),
        "injection_clears_stop_trigger": bool(rounds[-1]["train_allowed"]) is True,
    }
    return {
        "pool": pool_name,
        "boilerplate": cfg["boilerplate"],
        "params": {
            "seed": seed,
            "n_agents": n_agents,
            "echo_rounds": echo_rounds,
            "external_ref_n": external_ref_n,
            "dim": dim,
        },
        "external_stats": external_stats,
        "rounds": rounds,
        "trigger_round": trigger_round,
        "checks": checks,
        "all_checks": all(checks.values()),
        "final_echo_texts_unique": len(set(final_echo)),
    }


def simulate_collapse(
    *,
    seed: int = 42,
    pool_names: Sequence[str] | None = None,
    n_agents: int = 10,
    echo_rounds: int = 6,
    external_ref_n: int = 36,
    thresholds: dict[str, float] | None = None,
    dim: int = DEFAULT_DIM,
) -> dict[str, Any]:
    """Run the closed-loop anti-collapse simulation across one or more pools."""
    names = list(pool_names) if pool_names is not None else list(POOL_CONFIGS.keys())
    th = dict(DEFAULT_THRESHOLDS)
    if thresholds:
        th.update(thresholds)
    pools: dict[str, Any] = {}
    flattened: dict[str, bool] = {}
    for name in names:
        if name not in POOL_CONFIGS:
            raise KeyError(f"unknown pool {name!r}")
        res = simulate_pool(
            name, POOL_CONFIGS[name], seed=seed, n_agents=n_agents,
            echo_rounds=echo_rounds, external_ref_n=external_ref_n,
            thresholds=thresholds, dim=dim,
        )
        pools[name] = res
        for k, v in res["checks"].items():
            flattened[f"{name}.{k}"] = bool(v)
    all_ok = all(flattened.values()) if flattened else False
    flattened["all_pools"] = all_ok
    return {
        "spec_section": "8",
        "description": "Closed-loop semantic collapse simulation with stop-training gate and outside-evidence injection",
        "seed": seed,
        "thresholds": th,
        "pools": pools,
        "checks": flattened,
        "all_checks": bool(all_ok and all(p["all_checks"] for p in pools.values())),
    }
