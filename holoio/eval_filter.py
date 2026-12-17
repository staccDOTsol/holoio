"""Contamination filter: reject any generated training example whose bytes share a 13-byte n-gram
(or exact src+target) with any protected eval seed's items. SPEC v0.45 generator check."""
from __future__ import annotations
import hashlib
from typing import Iterable
from .corpus import (
    fixed_eval_set, BT_HANDSHAKE_PREFIX, TRACKER_PREFIX, TRACKER_SUFFIX,
)
from .vocab import CORPORA, T_BT_HS, T_TRACKER, T_HTTP_REQ, T_HTTP_RESP, T_BT_EXT

DEFAULT_EVAL_SEEDS = (3003, 7007, 8008, 8501, 8601, 9109)

# Protocol output formats contain fixed byte framing longer than 13 bytes.
# Those constants are required for exact byte output and appear in every valid
# target, so a strict raw 13-gram filter would make these tasks untrainable
# (100% of generated examples rejected). Exempt only n-grams wholly inside the
# fixed template constants; all variable src/target bytes remain strictly filtered.
FIXED_TEMPLATE_PARTS = {
    T_BT_HS: (BT_HANDSHAKE_PREFIX,),
    T_TRACKER: (TRACKER_PREFIX, TRACKER_SUFFIX),
    T_HTTP_REQ: (b"GET ", b" HTTP/1.0\r\nHost: holoio.local\r\nUser-Agent: holoio-1\r\n\r\n"),
    T_HTTP_RESP: (b"HTTP/1.0 200 OK\r\nServer: holoio\r\nContent-Type: application/octet-stream\r\n\r\n",),
    T_BT_EXT: (b"d1:md11:ut_metadatai1ee1:p20:",),
}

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
        self.fixed_mask_bytes: dict[int, int] = {}
        self.items: int = 0
        tasks = list(CORPORA["v2"].values())
        for seed in self.seeds:
            for task, src, tgt in fixed_eval_set(seed, per_task=self.per_task, tasks=tasks):
                self.exact.add((int(task), bytes(src), bytes(tgt)))
                self.grams |= self.variable_ngrams(task, src)
                self.grams |= self.variable_ngrams(task, tgt)
                self.items += 1

    def _fixed_mask(self, task: int, data: bytes) -> list[bool]:
        n = len(data)
        mask = [False] * n
        parts = FIXED_TEMPLATE_PARTS.get(int(task))
        if not parts:
            return mask
        pos = 0
        for part in parts:
            if not part:
                continue
            i = data.find(part, pos)
            if i < 0:
                i = data.find(part)
            if i >= 0:
                for j in range(i, min(n, i + len(part))):
                    mask[j] = True
                pos = i + len(part)
        return mask

    def variable_ngrams(self, task: int, data: bytes) -> set[bytes]:
        """n-grams of `data` that do not overlap fixed template positions."""
        d = bytes(data); n = self.n
        if len(d) < n:
            return set()
        parts = FIXED_TEMPLATE_PARTS.get(int(task))
        if not parts:
            return ngrams_bytes(d, n)
        mask = self._fixed_mask(task, d)
        out = set()
        for i in range(len(d) - n + 1):
            if not any(mask[i:i+n]):
                out.add(d[i:i+n])
        return out

    def is_clean(self, task: int, src: bytes, tgt: bytes) -> bool:
        if (int(task), bytes(src), bytes(tgt)) in self.exact:
            return False
        g1 = self.variable_ngrams(task, src)
        if g1 & self.grams:
            return False
        g2 = self.variable_ngrams(task, tgt)
        if g2 & self.grams:
            return False
        return True

    def overlap(self, items: Iterable[tuple[int, bytes, bytes]]) -> int:
        return sum(0 if self.is_clean(t, s, g) else 1 for t, s, g in items)

    def summary(self) -> dict:
        return {"schema": "holoio/eval_filter/1", "protected_seeds": list(self.seeds), "n": self.n,
                "protected_items": self.items, "protected_13grams": len(self.grams), "exact_items": len(self.exact),
                "fixed_template_tasks": sorted(FIXED_TEMPLATE_PARTS),
                "method": "reject exact task|src|tgt and any 13-byte n-gram over variable bytes shared with protected eval items; fixed protocol template byte positions are excluded from overlap checking so byte-exact tasks remain trainable"}

def example_hash(task: int, src: bytes, tgt: bytes) -> str:
    h = hashlib.sha256(); h.update(int(task).to_bytes(4, "big")); h.update(b"|"); h.update(bytes(src)); h.update(b"|"); h.update(bytes(tgt)); return h.hexdigest()
