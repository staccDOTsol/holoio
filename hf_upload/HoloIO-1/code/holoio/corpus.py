"""Deterministic byte-level I/O corpus for HOLOIO training/eval.

Each example is a byte-stream transcript:
    [BOS] [TASK] <input bytes> [SEP] <target bytes> [EOS]
The model is trained with cross-entropy on the target bytes + EOS only.

All values are bytes (0..255) - no tokenizer, no modality encoder.
"""
from __future__ import annotations

import numpy as np

from .vocab import (
    BOS, EOS, SEP, PAD, VOCAB_SIZE,
    T_ECHO, T_FRAME, T_BT_HS, T_BT_MSG, T_TRACKER, T_CTX, T_ACK,
    T_DNS_Q, T_HTTP_REQ, T_HTTP_RESP, T_BT_EXT, TASKS, TASKS_V2, CORPORA,
)

MAX_LEN = 128
MAX_LEN_V2 = 176
BT_HANDSHAKE_PREFIX = b"\x13BitTorrent protocol" + b"\x00" * 8
TRACKER_PREFIX = b"d8:intervali1800e5:peers6:"
TRACKER_SUFFIX = b"e"
ACK_FLAGS = b"\x12\x18"

BT_MSG_RULES = {
    0: ("fixed", 0),
    1: ("fixed", 0),
    2: ("fixed", 0),
    3: ("fixed", 0),
    4: ("fixed", 4),
    5: ("fixed", 8),
    6: ("fixed", 12),
    7: ("fixed", 16),
    8: ("fixed", 12),
}


def bt_wire_message(type_byte: int, args: bytes) -> bytes:
    """Reference bit-torrent peer wire message framing (no external libs)."""
    body = bytes([type_byte]) + args
    return len(body).to_bytes(4, "big") + body


def make_example(rng: np.random.Generator, task: int, fixed_len: int | None = None):
    """Return (src, tgt) raw byte strings for a task."""
    if task == T_ECHO:
        n = fixed_len or int(rng.integers(1, 49))
        src = rng.integers(0, 256, n, dtype=np.uint8).tobytes()
        return src, src
    if task == T_FRAME:
        n = fixed_len or int(rng.integers(1, 33))
        src = rng.integers(0, 256, n, dtype=np.uint8).tobytes()
        return src, bytes([n]) + src
    if task == T_BT_HS:
        src = rng.integers(0, 256, 40, dtype=np.uint8).tobytes()
        return src, BT_HANDSHAKE_PREFIX + src
    if task == T_BT_MSG:
        t = int(rng.integers(0, 9))
        if fixed_len is not None:
            t = fixed_len % 9
        _kind, argn = BT_MSG_RULES[t]
        args = rng.integers(0, 256, argn, dtype=np.uint8).tobytes()
        src = bytes([t]) + args
        return src, bt_wire_message(t, args)
    if task == T_TRACKER:
        src = rng.integers(0, 256, 6, dtype=np.uint8).tobytes()
        return src, TRACKER_PREFIX + src + TRACKER_SUFFIX
    if task == T_CTX:
        k1 = int(rng.integers(0, 256))
        k2 = int(rng.integers(0, 255))
        if k2 >= k1:
            k2 += 1
        v1 = rng.integers(0, 256, 4, dtype=np.uint8).tobytes()
        v2 = rng.integers(0, 256, 4, dtype=np.uint8).tobytes()
        q = k1 if int(rng.integers(0, 2)) == 0 else k2
        src = bytes([k1]) + v1 + bytes([k2]) + v2 + bytes([q])
        tgt = v1 if q == k1 else v2
        return src, tgt
    if task == T_ACK:
        seq = int(rng.integers(0, 2**32))
        window = rng.integers(0, 256, 2, dtype=np.uint8).tobytes()
        src = seq.to_bytes(4, "big") + window
        ack = ((seq + 1) % (2**32)).to_bytes(4, "big")
        tgt = ack + window + ACK_FLAGS
        return src, tgt
    if task == T_DNS_Q:
        nlabels = int(rng.integers(2, 5))
        labels = []
        for _ in range(nlabels):
            L = int(rng.integers(1, 11)) if fixed_len is None else fixed_len
            labels.append(bytes(int(c) for c in rng.integers(97, 123, L, dtype=np.uint8)))
        src = b".".join(labels)
        tgt = b"".join(bytes([len(l)]) + l for l in labels) + b"\x00"
        return src, tgt
    if task == T_HTTP_REQ:
        n = int(rng.integers(4, 33)) if fixed_len is None else fixed_len
        alphabet = b"abcdefghijklmnopqrstuvwxyz0123456789/_-.?=&"
        path = b"/" + bytes(alphabet[int(c)] for c in rng.integers(0, len(alphabet), n, dtype=np.uint8))
        tgt = b"GET " + path + b" HTTP/1.0\r\nHost: holoio.local\r\nUser-Agent: holoio-1\r\n\r\n"
        return path, tgt
    if task == T_HTTP_RESP:
        n = int(rng.integers(1, 33)) if fixed_len is None else fixed_len
        body = rng.integers(0, 256, n, dtype=np.uint8).tobytes()
        tgt = (b"HTTP/1.0 200 OK\r\nServer: holoio\r\n"
               b"Content-Type: application/octet-stream\r\n\r\n" + body)
        return body, tgt
    if task == T_BT_EXT:
        peer = rng.integers(0, 256, 20, dtype=np.uint8).tobytes()
        tgt = b"d1:md11:ut_metadatai1ee1:p20:" + peer + b"e"
        return peer, tgt
    raise ValueError(task)


def encode_example(task: int, src: bytes, tgt: bytes, max_len: int = MAX_LEN):
    seq = [BOS, task] + list(src) + [SEP] + list(tgt) + [EOS]
    if len(seq) > max_len:
        raise ValueError(f"example too long: {len(seq)} > {max_len}")
    return seq


def pad_batch(seqs, max_len: int = MAX_LEN):
    """Right-pad token sequences. Returns (x, y, mask) numpy arrays.
    `y` is next-token target aligned with x positions; mask=1 on target/EOS positions."""
    n = len(seqs)
    x = np.zeros((n, max_len), dtype=np.int32)
    y = np.zeros((n, max_len), dtype=np.int32)
    m = np.zeros((n, max_len), dtype=np.float32)
    for i, seq in enumerate(seqs):
        L = len(seq)
        x[i, :L] = seq
        y[i, :L - 1] = seq[1:]
        # predict token seq[j+1] at position j; target positions are after SEP
        sep_pos = seq.index(SEP)
        for j in range(sep_pos, L - 1):
            m[i, j] = 1.0
    return x, y, m


def build_dataset(n_per_task: int, seed: int, tasks=None, max_len: int = MAX_LEN):
    """Generate `n_per_task` examples for each task, shuffled."""
    tasks = tasks or list(TASKS.values())
    rng = np.random.default_rng(seed)
    seqs = []
    for task in tasks:
        for _ in range(n_per_task):
            src, tgt = make_example(rng, task)
            seqs.append(encode_example(task, src, tgt, max_len=max_len))
    rng.shuffle(seqs)
    return seqs


def prompt_for(task: int, src: bytes):
    return [BOS, task] + list(src) + [SEP]


def target_for(task: int, src: bytes):
    if task == T_ECHO:
        return src
    if task == T_FRAME:
        return bytes([len(src)]) + src
    if task == T_BT_HS:
        return BT_HANDSHAKE_PREFIX + src
    if task == T_TRACKER:
        return TRACKER_PREFIX + src + TRACKER_SUFFIX
    if task == T_ACK:
        seq = int.from_bytes(src[:4], "big")
        ack = ((seq + 1) % 2**32).to_bytes(4, "big")
        return ack + src[4:6] + ACK_FLAGS
    if task == T_BT_MSG:
        return bt_wire_message(src[0], src[1:])
    if task == T_CTX:
        k1, v1, k2, v2, q = src[0], src[1:5], src[5], src[6:10], src[10]
        return v1 if q == k1 else v2
    if task == T_DNS_Q:
        labels = src.split(b".")
        return b"".join(bytes([len(l)]) + l for l in labels) + b"\x00"
    if task == T_HTTP_REQ:
        return b"GET " + src + b" HTTP/1.0\r\nHost: holoio.local\r\nUser-Agent: holoio-1\r\n\r\n"
    if task == T_HTTP_RESP:
        return (b"HTTP/1.0 200 OK\r\nServer: holoio\r\n"
                b"Content-Type: application/octet-stream\r\n\r\n" + src)
    if task == T_BT_EXT:
        return b"d1:md11:ut_metadatai1ee1:p20:" + src + b"e"
    raise ValueError(task)


def fixed_eval_set(seed: int, per_task: int = 40, tasks=None):
    """Evaluation examples with fixed source lengths per task so prompts can be
    batched without padding. Returns list of (task_name, src, expected_tgt)."""
    tasks = tasks or list(TASKS.values())
    rng = np.random.default_rng(seed)
    out = []
    for task in tasks:
        if task == T_DNS_Q:
            for _ in range(per_task):
                src, tgt = make_example(rng, task, fixed_len=6)
                out.append((task, src, tgt))
            continue
        if task == T_HTTP_REQ:
            for _ in range(per_task):
                src, tgt = make_example(rng, task, fixed_len=16)
                out.append((task, src, tgt))
            continue
        if task == T_HTTP_RESP:
            for _ in range(per_task):
                src, tgt = make_example(rng, task, fixed_len=24)
                out.append((task, src, tgt))
            continue
        if task == T_ECHO:
            for _ in range(per_task):
                src, tgt = make_example(rng, task, fixed_len=32)
                out.append((task, src, tgt))
        elif task == T_FRAME:
            for _ in range(per_task):
                src, tgt = make_example(rng, task, fixed_len=16)
                out.append((task, src, tgt))
        elif task == T_BT_MSG:
            # one fixed wire size per message type (all prompts batched by length below)
            types = [0, 4, 5, 6, 7, 8]
            for t in types:
                for _ in range(max(1, per_task // len(types))):
                    _kind, argn = BT_MSG_RULES[t]
                    args = rng.integers(0, 256, argn, dtype=np.uint8).tobytes()
                    src = bytes([t]) + args
                    out.append((task, src, bt_wire_message(t, args)))
        else:
            for _ in range(per_task):
                src, tgt = make_example(rng, task)
                out.append((task, src, tgt))
    return out
