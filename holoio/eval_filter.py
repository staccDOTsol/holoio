"""Contamination filter: reject any generated training example whose bytes share a 13-byte n-gram
(or exact src+target) with any protected eval seed's items. SPEC v0.45 generator check."""
from __future__ import annotations
import hashlib
from typing import Iterable
from .corpus import fixed_eval_set
from .vocab import CORPORA

DEFAULT_EVAL_SEEDS = (3003, 7007, 8008, 8501, 8601, 9109)

def ngrams_bytes(data: bytes, n: int = 13) -> set[bytes]:
    if len(data) < n:
        return set()
    return {data[i:i+n] for i in range(len(data) - n + 1)}

def ngrams_text(text: str, n: int = 13) -> set[tuple[str, ...]]:
    toks = text.split()
    if len(toks) < n:
        return set()
    return {tuple(toks[i:i+n]) for i in range(len(toks) - n + 1)}

class EvalOverlapFilter:
    def __init__(self, seeds: Iterable[int] = DEFAULT_EVAL_SEEDS, n: int = 13, per_task: int = 40):
        self.seeds = tuple(int(s) for s in seeds)
        self.n = int(n)
        self.per_task = int(per_task)
        self.exact: set[tuple[int, bytes, bytes]] = set()
        self.grams: set[bytes] = set()
        self.items: int = 0
        tasks = list(CORPORA["v2"].values())
        for seed in self.seeds:
            for task, src, tgt in fixed_eval_set(seed, per_task=self.per_task, tasks=tasks):
                self.exact.add((int(task), bytes(src), bytes(tgt)))
                self.grams |= ngrams_bytes(bytes(src), self.n)
                self.grams |= ngrams_bytes(bytes(tgt), self.n)
                self.items += 1

    def is_clean(self, task: int, src: bytes, tgt: bytes) -> bool:
        if (int(task), bytes(src), bytes(tgt)) in self.exact:
            return False
        g1 = ngrams_bytes(bytes(src), self.n)
        if g1 & self.grams:
            return False
        g2 = ngrams_bytes(bytes(tgt), self.n)
        if g2 & self.grams:
            return False
        return True

    def overlap(self, items: Iterable[tuple[int, bytes, bytes]]) -> int:
        return sum(0 if self.is_clean(t, s, g) else 1 for t, s, g in items)

    def summary(self) -> dict:
        return {"schema": "holoio/eval_filter/1", "protected_seeds": list(self.seeds), "n": self.n,
                "protected_items": self.items, "protected_13grams": len(self.grams), "exact_items": len(self.exact),
                "method": "reject exact task|src|tgt and any 13-byte n-gram shared with protected eval items"}

def example_hash(task: int, src: bytes, tgt: bytes) -> str:
    h = hashlib.sha256(); h.update(int(task).to_bytes(4, "big")); h.update(b"|"); h.update(bytes(src)); h.update(b"|"); h.update(bytes(tgt)); return h.hexdigest()
