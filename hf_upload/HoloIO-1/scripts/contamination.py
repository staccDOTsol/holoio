"""SPEC v0.38 contamination guard: 13-gram overlap between training text and suite items."""
from __future__ import annotations
from typing import Iterable

def ngrams(text: str, n: int = 13) -> set[tuple[str, ...]]:
    toks = text.split()
    if len(toks) < n:
        return set()
    return {tuple(toks[i:i+n]) for i in range(len(toks)-n+1)}

def overlap_count(train_items: Iterable[str], suite_items: Iterable[str], n: int = 13) -> dict:
    suite_ng = set()
    for s in suite_items:
        suite_ng |= ngrams(s, n)
    flagged = 0; total = 0
    for t in train_items:
        total += 1
        if ngrams(t, n) & suite_ng:
            flagged += 1
    return {"n": n, "train_items": total, "suite_ngrams": len(suite_ng), "train_items_with_overlap": flagged,
            "overlap_rate": (flagged / total) if total else 0.0}

def dedup_train(train_items: Iterable[str], suite_items: Iterable[str], n: int = 13) -> tuple[list[str], dict]:
    suite_ng = set()
    for s in suite_items:
        suite_ng |= ngrams(s, n)
    kept = []; dropped = 0; total = 0
    for t in train_items:
        total += 1
        if ngrams(t, n) & suite_ng:
            dropped += 1
        else:
            kept.append(t)
    return kept, {"n": n, "train_items": total, "dropped": dropped, "kept": len(kept),
                  "overlap_rate": (dropped / total) if total else 0.0}
