"""HOLOIO byte vocabulary.

Every modality is raw bytes. Tokens 0..255 are literal byte values. Everything
else is a control symbol. There is no text/image/audio-specific tokenizer.
"""
from __future__ import annotations

VOCAB_SIZE = 272

# Control tokens
BOS = 256
EOS = 257
SEP = 258
T_ECHO = 259
T_FRAME = 260
T_BT_HS = 261
T_BT_MSG = 262
T_TRACKER = 263
T_CTX = 264
T_ACK = 265
PAD = 266
T_DNS_Q = 267
T_HTTP_REQ = 268
T_HTTP_RESP = 269
T_BT_EXT = 270

TASKS = {
    "echo": T_ECHO,
    "frame": T_FRAME,
    "bt_hs": T_BT_HS,
    "bt_msg": T_BT_MSG,
    "tracker": T_TRACKER,
    "ctx": T_CTX,
    "ack": T_ACK,
}
TASKS_V2 = {
    **TASKS,
    "dns_q": T_DNS_Q,
    "http_req": T_HTTP_REQ,
    "http_resp": T_HTTP_RESP,
    "bt_ext": T_BT_EXT,
}
CORPORA = {"v1": TASKS, "v2": TASKS_V2}
TASK_NAMES = {v: k for k, v in TASKS_V2.items()}

CONTROL_NAMES = {
    BOS: "<BOS>",
    EOS: "<EOS>",
    SEP: "<SEP>",
    T_ECHO: "<T_ECHO>",
    T_FRAME: "<T_FRAME>",
    T_BT_HS: "<T_BT_HS>",
    T_BT_MSG: "<T_BT_MSG>",
    T_TRACKER: "<T_TRACKER>",
    T_CTX: "<T_CTX>",
    T_ACK: "<T_ACK>",
    PAD: "<PAD>",
    T_DNS_Q: "<T_DNS_Q>",
    T_HTTP_REQ: "<T_HTTP_REQ>",
    T_HTTP_RESP: "<T_HTTP_RESP>",
    T_BT_EXT: "<T_BT_EXT>",
}

# Byte-level framing for external I/O ("everything is bits n bytes").
# A BLOB is magic(4) + kind(1) + length(4, BE) + raw bytes + crc32(4, BE).
BLOB_MAGIC = b"HIOB"
BLOB_VERSION = 1


def token_name(t: int) -> str:
    if 0 <= t < 256:
        return CONTROL_NAMES.get(t, "")
    return CONTROL_NAMES.get(t, f"<{t}>")


# Transformer config shared by MLX and NumPy backends.
DEFAULT_CFG = {
    "vocab_size": VOCAB_SIZE,
    "dim": 256,
    "n_layers": 6,
    "n_heads": 4,
    "n_kv_heads": 4,
    "ff_dim": 768,
    "max_len": 128,
    "rope_base": 10000.0,
}
