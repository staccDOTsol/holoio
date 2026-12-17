"""HOLOIO inference runtime: byte in -> bytes out, no external tools.

Learned base (byte transformer) handles policy/format/copy/reply generation.
Compiled in-weight circuits handle exact arithmetic/crypto/RAM/hologram organs.
The runtime imports no socket/hashlib/base64/cryptography/binascii/zlib etc.

Two interchangeable backends execute the same trained weights:
  * MLX (Apple silicon GPU) - default when `mlx` is importable
  * pure NumPy - for the Windows/AMD Radeon box (no MLX)
Greedy byte outputs must match across backends (verified by parity tests).
"""
from __future__ import annotations

import json
import struct
import numpy as np

try:
    import mlx.core as mx  # type: ignore
    from .model import load_checkpoint
    HAS_MLX = True
except Exception:  # pragma: no cover - numpy-only machines
    mx = None
    HAS_MLX = False

from .vocab import BOS, EOS, SEP, TASKS, TASKS_V2, DEFAULT_CFG
from .corpus import prompt_for, BT_HANDSHAKE_PREFIX
from .st import load_file, load_metadata
from .circuits import (
    CircuitBank, sha256, tor_v3_identity, tor_v3_onion_from_pubkey,
)
from .wire import tcp_synack_from_syn, udp_echo_wire, parse_tcp, parse_udp
from .hologram import HoloCodec
from .deltaram import DeltaRAM
from .xmemory import XMemory
from .protocol import *


class HoloIO:
    def __init__(self, checkpoint_path: str, persist_path: str | None = None,
                 name: str = "holoio", backend: str = "auto"):
        self.checkpoint_path = checkpoint_path
        self.persist_path = persist_path or checkpoint_path
        self.name = name
        tensors = load_file(checkpoint_path)
        meta = load_metadata(checkpoint_path)
        self.tensors = tensors
        self.meta = meta
        use_numpy = backend == "numpy" or (backend == "auto" and not HAS_MLX)
        if use_numpy:
            from .model_np import NumpyByteLlama
            cfg = json.loads(meta.get("config", "{}")) if meta.get("config") else DEFAULT_CFG
            self.model = NumpyByteLlama(cfg, tensors)
            self.backend = "numpy"
            self.is_numpy = True
        else:
            self.model, _t, _m = load_checkpoint(checkpoint_path)
            self.backend = "mlx"
            self.is_numpy = False
        # A learned-only HOLOIO-2 snapshot may omit compiled organ tensors
        # (`circ.*`, `holo.*`). Load them when present; commands that need a
        # missing organ raise a clear error instead of crashing construction.
        self.cb = CircuitBank(self.tensors) if "circ.sha256.h0" in self.tensors else None
        self.holo = HoloCodec(self.tensors) if "holo.codebook.re" in self.tensors else None
        self.ram = DeltaRAM.from_tensors(self.tensors)
        xmem_path = getattr(self, "xmem_path", None) or (self.persist_path + ".xmem.json")
        self.xmem_path = xmem_path
        self.xmem = XMemory(persist_path=xmem_path)
        self.requests = 0

    @property
    def nparams(self) -> int:
        return int(self.model.nparams())

    # -- learned byte transformer -----------------------------------------
    def lm_generate(self, task: int, src: bytes, max_new: int = 76, stop_at_eos: bool = True) -> bytes:
        prompt = prompt_for(task, src)
        if self.is_numpy:
            return self.model.generate(prompt, max_new=max_new, eos=EOS)
        cur = mx.array(np.array([prompt], dtype=np.int32))
        out = bytearray()
        for _ in range(max_new):
            logits = self.model(cur)
            nxt = int(mx.argmax(logits[0, -1, :]).item())
            if nxt == EOS and stop_at_eos:
                break
            out.append(nxt & 0xFF)
            cur = mx.concatenate([cur, mx.array(np.array([[nxt]], dtype=np.int32))], axis=1)
        return bytes(out)

    # -- unified byte API --------------------------------------------------
    def handle(self, cmd: int, payload: bytes) -> bytes:
        self.requests += 1
        if cmd == CMD_INFO:
            return json.dumps({
                "name": self.name, "format": self.meta.get("format", "holoio-1"),
                "backend": self.backend,
                "params": self.nparams,
                "holo_dim": self.holo.dim if self.holo is not None else None,
                "ram_slots": self.ram.slots, "ram_width": self.ram.width,
                "step": int(self.meta.get("step", 0)),
                "corpus": self.meta.get("corpus", "v1"),
                "has_circuits": self.cb is not None,
                "has_holo": self.holo is not None,
                "requests": self.requests,
            }).encode()

        if cmd == CMD_ECHO:
            if not (1 <= len(payload) <= 48):
                raise ValueError("echo payload must be 1..48 bytes")
            return self.lm_generate(TASKS["echo"], payload, max_new=len(payload) + 4)

        if cmd == CMD_FRAME:
            if not (1 <= len(payload) <= 32):
                raise ValueError("frame payload must be 1..32 bytes")
            return self.lm_generate(TASKS["frame"], payload, max_new=len(payload) + 4)

        if cmd == CMD_BT_HS:
            if len(payload) != 40:
                raise ValueError("bt_hs payload must be 40 bytes")
            return self.lm_generate(TASKS["bt_hs"], payload, max_new=72)

        if cmd == CMD_BT_MSG:
            if not (1 <= len(payload) <= 17):
                raise ValueError("bt_msg payload must be 1..17 bytes")
            return self.lm_generate(TASKS["bt_msg"], payload, max_new=len(payload) + 8)

        if cmd == CMD_TRACKER:
            if len(payload) != 6:
                raise ValueError("tracker payload must be 6 bytes")
            return self.lm_generate(TASKS["tracker"], payload, max_new=40)

        if cmd == CMD_CTX:
            if len(payload) != 11:
                raise ValueError("ctx payload must be 11 bytes")
            return self.lm_generate(TASKS["ctx"], payload, max_new=8)

        # -- HOLOIO-2 corpus v2 learned tasks ------------------------------
        if cmd == CMD_DNS_Q:
            if not (1 <= len(payload) <= 80):
                raise ValueError("dns_q payload must be 1..80 bytes")
            labels = payload.split(b".")
            if any(not (1 <= len(l) <= 63) for l in labels):
                raise ValueError("dns_q labels must be 1..63 bytes")
            # target length is len(payload) + 2 (length bytes + root zero)
            return self.lm_generate(TASKS_V2["dns_q"], payload, max_new=len(payload) + 8)

        if cmd == CMD_HTTP_REQ:
            if not (1 <= len(payload) <= 40):
                raise ValueError("http_req payload must be 1..40 bytes")
            # target = len(path) + 59 bytes of fixed HTTP/1.0 request framing
            return self.lm_generate(TASKS_V2["http_req"], payload, max_new=len(payload) + 64)

        if cmd == CMD_HTTP_RESP:
            if not (1 <= len(payload) <= 32):
                raise ValueError("http_resp payload must be 1..32 bytes")
            # target = len(body) + 73 bytes of fixed HTTP/1.0 response framing
            return self.lm_generate(TASKS_V2["http_resp"], payload, max_new=len(payload) + 80)

        if cmd == CMD_BT_EXT:
            if len(payload) != 20:
                raise ValueError("bt_ext payload must be 20 bytes")
            return self.lm_generate(TASKS_V2["bt_ext"], payload, max_new=64)

        if cmd == CMD_TCP_SYNACK:
            if self.cb is None:
                raise ValueError("checkpoint has no compiled circuit tensors (circ.*)")
            parse_tcp(payload)
            isn = int.from_bytes(sha256(self.cb, payload)[:4], "big")
            return tcp_synack_from_syn(payload, server_isn=isn)

        if cmd == CMD_UDP_ECHO:
            return udp_echo_wire(payload)

        if cmd == CMD_ONION:
            if self.cb is None:
                raise ValueError("checkpoint has no compiled circuit tensors (circ.*)")
            if len(payload) != 32:
                raise ValueError("onion payload must be a 32-byte ed25519 seed")
            ident = tor_v3_identity(self.cb, payload)
            return ident["hostname"] + b"\x00" + ident["pubkey"] + ident["expanded"]

        if cmd == CMD_ONION_PUB:
            if self.cb is None:
                raise ValueError("checkpoint has no compiled circuit tensors (circ.*)")
            if len(payload) != 32:
                raise ValueError("onion_pub payload must be a 32-byte ed25519 pubkey")
            return tor_v3_onion_from_pubkey(self.cb, payload)

        if cmd == CMD_MEM_W:
            if len(payload) < 2:
                raise ValueError("mem_w needs 2-byte key + value")
            key = int.from_bytes(payload[:2], "big")
            return self.ram.write(key, payload[2:])

        if cmd == CMD_MEM_R:
            if len(payload) != 2:
                raise ValueError("mem_r needs 2-byte key")
            return self.ram.read(int.from_bytes(payload, "big"))

        if cmd == CMD_MEM_WP:
            if len(payload) < 2:
                raise ValueError("mem_wp needs 2-byte key + value")
            key = int.from_bytes(payload[:2], "big")
            prev = self.ram.write(key, payload[2:])
            self.ram.persist(self.persist_path)
            # reload the tensor from disk so memory is literally the checkpoint weight
            self.ram = DeltaRAM.from_tensors(load_file(self.persist_path))
            return prev

        if cmd == CMD_MEM_RP:
            if len(payload) != 2:
                raise ValueError("mem_rp needs 2-byte key")
            ram_disk = DeltaRAM.from_tensors(load_file(self.persist_path))
            return ram_disk.read(int.from_bytes(payload, "big"))

        if cmd == CMD_HOLO_RT:
            if self.holo is None:
                raise ValueError("checkpoint has no hologram tensors (holo.*)")
            if not (1 <= len(payload) <= self.holo.slots):
                raise ValueError(f"holo_rt payload must be 1..{self.holo.slots} bytes")
            rec, score, _H = self.holo.roundtrip(payload)
            return rec + struct.pack(">f", score)

        if cmd == CMD_XMEM_ADD:
            text = payload.decode("utf-8", errors="replace")
            res = self.xmem.add_message(text)
            return json.dumps(res).encode()

        if cmd == CMD_XMEM_QUERY:
            question = payload.decode("utf-8", errors="replace")
            res = self.xmem.query(question)
            return json.dumps(res).encode()

        if cmd == CMD_XMEM_STATS:
            st = self.xmem.stats()
            st["persist_path"] = self.xmem_path
            return json.dumps(st).encode()

        raise ValueError(f"unknown command {cmd}")


def run_local_selftest(checkpoint_path: str):
    rt = HoloIO(checkpoint_path)
    info = json.loads(rt.handle(CMD_INFO, b""))
    return info
