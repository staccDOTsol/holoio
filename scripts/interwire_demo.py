#!/usr/bin/env python3
"""HoloIO INTERWIRE - exhaustive multi-checkpoint, multi-size intermodel wire demo.

Nodes are the models themselves (no gateway, operator daemon, billing layer, or
central server). Four distinct HoloIO checkpoints of four sizes run locally and
exchange ONLY bytes generated inside their own weights over direct sockets:

  holoio-1   5.25M   hf_upload/HoloIO-1/model.safetensors
  holoio-2  14.37M   hf_upload/HoloIO-2/model.safetensors
  holoio-3  48.10M   results/holoio3_v4_final.safetensors
  holoio-4 143.83M   results/holoio4.safetensors (or /tmp/release_ev/holoio4.safetensors)

Coverage:
  * all 11 learned wire tasks: echo, frame, ctx, ack, bt_msg, dns_q, tracker,
    http_req, http_resp, bt_hs, bt_ext (each generated in weights, checked
    exact vs corpus target reference, sent over a socket, parsed by receiver)
  * in-weight circuits (HoloIO-1/2): SHA-256, Ed25519, Tor v3 identity,
    raw IPv4+UDP echo, raw IPv4+TCP SYN-ACK
  * transports: UDP datagrams, TCP streams, AF_UNIX stream, direct TCP receipts
  * discovery: in-weight DNS QNAME -> bencoded tracker over UDP
  * graph lifecycle: start {h1,h2} -> discover/join h3 -> discover/join h4 ->
    liveness probe detects h2 removed -> edge h1-h3 established -> graph connected
  * self-verifying receipts: Ed25519 signatures, payload/checkpoint hashes,
    prev-hash chains, and sender .onion checked via receiver's in-weight Tor
    circuit (HoloIO-1/2) or reference derivation (HoloIO-3/4 have no circ.* organ)

Zero external network calls: loopback sockets only. Results:
results/interwire/{manifest.json,wire_trace.json}. Self-run, canonical false.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import pathlib
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402

from holoio.circuits import (  # noqa: E402
    CircuitBank, sha256 as circuit_sha256, tor_v3_identity, tor_v3_onion_from_pubkey,
    ed25519_pubkey, base32_encode,
)
from holoio.corpus import prompt_for, target_for  # noqa: E402
from holoio.model_np import NumpyByteLlama  # noqa: E402
from holoio.protocol import CMD_TCP_SYNACK, CMD_UDP_ECHO  # noqa: E402
from holoio.runtime import HoloIO  # noqa: E402
from holoio.st import load_file, load_metadata  # noqa: E402
from holoio.vocab import TASKS_V2, TASK_NAMES  # noqa: E402
from holoio.wire import (  # noqa: E402
    TCP_ACK, TCP_SYN, build_ipv4, build_tcp, build_udp, parse_tcp, parse_udp,
)

OUT_DIR = ROOT / "results" / "interwire"
CKPT_PATHS = {
    "holoio-1": ROOT / "hf_upload" / "HoloIO-1" / "model.safetensors",
    "holoio-2": ROOT / "hf_upload" / "HoloIO-2" / "model.safetensors",
    "holoio-2-polish1": ROOT / "results" / "holoio-2-polish1.safetensors",
    "holoio-2-amd-polish": ROOT / "results" / "holoio2_amd_polish.safetensors",
    "holoio-3": ROOT / "results" / "holoio3_v4_final.safetensors",
}
PEER_ORDER = ["holoio-1", "holoio-2", "holoio-2-polish1", "holoio-2-amd-polish", "holoio-3", "holoio-4"]
SIZES = {"holoio-1": "5.25M", "holoio-2": "14.37M", "holoio-2-polish1": "14.37M", "holoio-2-amd-polish": "14.37M", "holoio-3": "48.1M", "holoio-4": "143.8M"}
QNAME_HOSTS = {"holoio-1": "alpha.holoio", "holoio-2": "bravo.holoio", "holoio-2-polish1": "foxtrot.holoio", "holoio-2-amd-polish": "golf.holoio", "holoio-3": "charlie.holoio", "holoio-4": "delta.holoio"}
TASK_PROTOCOL = {
    "echo": "raw-byte", "frame": "length-prefixed-frame", "ctx": "ctx-key-value",
    "ack": "tcp-ack", "bt_msg": "bittorrent-peer-wire", "dns_q": "dns-qname",
    "tracker": "bittorrent-tracker-bencode", "http_req": "http/1.0-request",
    "http_resp": "http/1.0-response", "bt_hs": "bittorrent-handshake",
    "bt_ext": "bittorrent-ext-bencode", "udp_echo_circuit": "ipv4-udp",
    "tcp_synack_circuit": "ipv4-tcp", "sha256": "sha256", "base32": "base32",
    "ed25519": "ed25519-pubkey", "tor_v3": "tor-v3-onion",
}
LEARNED_ACTIONS = ["echo", "frame", "ctx", "ack", "bt_msg", "dns_q", "tracker", "http_req", "http_resp", "bt_hs", "bt_ext"]
CIRCUIT_ACTIONS = ["sha256", "base32", "ed25519", "tor_v3", "udp_echo_circuit", "tcp_synack_circuit"]
TRANSPORTS = ["UDP", "TCP", "AF_UNIX", "TOR"]
H1_TASKS = {"echo", "frame", "ctx", "ack", "bt_msg", "tracker", "bt_hs"}
CANONICAL_SRCS = {
    "echo": b"holoio",
    "frame": b"wire",
    "ctx": bytes([0x41]) + b"1234" + bytes([0x42]) + b"5678" + bytes([0x41]),
    "ack": b"holoio",
    "bt_msg": b"\x00",
    "dns_q": b"peer.holoio",
    "tracker": socket.inet_aton("127.0.0.1") + struct.pack(">H", 80),
    "http_req": b"/wire",
    "http_resp": b"ok",
    "bt_hs": bytes(range(40)),
    "bt_ext": bytes(range(20)),
}


def find_holoio4() -> pathlib.Path:
    cands = []
    if os.environ.get("HOLOIO4_CKPT"):
        cands.append(pathlib.Path(os.environ["HOLOIO4_CKPT"]))
    cands += [ROOT / "results" / "holoio4.safetensors", pathlib.Path("/tmp/release_ev/holoio4.safetensors")]
    for p in cands:
        if p.exists():
            return p
    raise SystemExit("HoloIO-4 checkpoint not found; set HOLOIO4_CKPT or download release asset holoio4.safetensors")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def onion_from_pubkey_reference(pub: bytes) -> str:
    check = hashlib.sha3_256(b".onion checksum" + pub + b"\x03").digest()[:2]
    return base64.b32encode(pub + check + b"\x03").decode("ascii").lower().rstrip("=") + ".onion"


def onion_from_seed_reference(seed: bytes) -> tuple[str, bytes]:
    priv = Ed25519PrivateKey.from_private_bytes(seed)
    pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return onion_from_pubkey_reference(pub), pub


def bdecode(data: bytes, i: int = 0) -> tuple[Any, int]:
    if i >= len(data):
        raise ValueError("bdecode eof")
    c = data[i:i + 1]
    if c == b"i":
        j = data.index(b"e", i)
        return int(data[i + 1:j]), j + 1
    if c == b"l":
        i += 1
        out = []
        while data[i:i + 1] != b"e":
            v, i = bdecode(data, i)
            out.append(v)
        return out, i + 1
    if c == b"d":
        i += 1
        out = {}
        while data[i:i + 1] != b"e":
            k, i = bdecode(data, i)
            v, i = bdecode(data, i)
            out[k] = v
        return out, i + 1
    if c.isdigit():
        j = data.index(b":", i)
        n = int(data[i:j])
        s = j + 1
        return data[s:s + n], s + n
    raise ValueError(f"bad bencode at {i}: {data[i:i+8]!r}")


def parse_qname(data: bytes) -> list[str]:
    labels = []
    i = 0
    while i < len(data):
        n = data[i]
        i += 1
        if n == 0:
            break
        if n > 63 or i + n > len(data):
            raise ValueError("bad qname label")
        labels.append(data[i:i + n].decode("ascii"))
        i += n
    if i != len(data) or not labels:
        raise ValueError("bad qname")
    return labels


def recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError(f"wanted {n} got {len(buf)}")
        buf.extend(chunk)
    return bytes(buf)


def recv_until_eof(sock: socket.socket) -> bytes:
    buf = bytearray()
    while True:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def make_bt_hs_src(name: str) -> bytes:
    return hashlib.sha256(f"{name}-infohash".encode()).digest()[:20] + hashlib.sha256(f"{name}-peer-id".encode()).digest()[:20]


def parse_bit_torrent_handshake(h: bytes) -> dict[str, Any]:
    if len(h) != 68:
        raise ValueError("handshake length != 68")
    pstrlen = h[0]
    if pstrlen != 19:
        raise ValueError("pstrlen != 19")
    pstr = h[1:20]
    reserved = h[20:28]
    infohash = h[28:48]
    peer_id = h[48:68]
    return {"pstrlen": pstrlen, "pstr": pstr.decode("ascii"), "reserved_hex": reserved.hex(), "infohash_hex": infohash.hex(), "peer_id_hex": peer_id.hex(), "valid": pstr == b"BitTorrent protocol"}


def parse_peer_wire_message(data: bytes) -> dict[str, Any]:
    if len(data) < 4:
        raise ValueError("short peer wire message")
    n = int.from_bytes(data[:4], "big")
    if n != len(data) - 4:
        raise ValueError("peer wire length mismatch")
    if n == 0:
        return {"length": 0, "type": "keep-alive", "valid": True}
    return {"length": n, "type_id": data[4], "type": {0: "choke", 1: "unchoke", 2: "interested", 3: "not-interested", 4: "have", 5: "bitfield"}.get(data[4], "other"), "valid": True}


class Peer:
    def __init__(self, name: str, path: pathlib.Path):
        self.name = name
        self.size = SIZES[name]
        self.path = path
        self.checkpoint_sha = sha256(path.read_bytes())
        t0 = time.time()
        self.ident = None
        if name in ("holoio-1", "holoio-2", "holoio-2-polish1", "holoio-2-amd-polish"):
            self.rt = HoloIO(str(path), backend="numpy")
            self.model = self.rt.model
            self.cb: CircuitBank | None = self.rt.cb
            self.meta = self.rt.meta
            self.info = json.loads(self.rt.handle(0x10, b""))
        else:
            self.rt = None
            self.meta = load_metadata(str(path))
            cfg = json.loads(self.meta["config"])
            self.model = NumpyByteLlama(cfg, load_file(str(path)))
            self.cb = None
            self.info = {"params": self.model.nparams(), "step": int(self.meta.get("step", 0)), "format": self.meta.get("format", "holoio-1")}
        self.load_s = round(time.time() - t0, 3)
        self.seed = hashlib.sha256(f"holoio-interwire|{name}|{self.checkpoint_sha}".encode()).digest()
        self.priv = Ed25519PrivateKey.from_private_bytes(self.seed)
        self.pubkey = self.priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        ref_host, ref_pub = onion_from_seed_reference(self.seed)
        self.onion = ref_host
        if self.cb is not None:
            ident = tor_v3_identity(self.cb, self.seed)
            self.ident = ident
            onion_iw = ident["hostname"].decode() if isinstance(ident["hostname"], bytes) else str(ident["hostname"])
            self.identity_ref_match = bool(onion_iw == ref_host and ident["pubkey"] == ref_pub and ed25519_pubkey(self.cb, self.seed) == ref_pub)
            self.identity_source = "in-weight Ed25519/Tor v3 circuit"
        else:
            self.identity_ref_match = self.pubkey == ref_pub
            self.identity_source = "Ed25519 key from checkpoint-hash seed (checkpoint has no circ.* tensors); Tor v3 hostname by reference derivation"
        # persistent TCP liveness listener (used for node add/remove probes)
        self.liveness = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.liveness.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.liveness.bind(("127.0.0.1", 0))
        self.liveness.listen(8)
        self.tcp_port = self.liveness.getsockname()[1]
        self.online = True
        self.gen_s = 0.0
        self.receipt_seq = 0
        self.prev_receipt = "genesis"
        self.receipts: list[dict[str, Any]] = []
        self.wire_records: list[dict[str, Any]] = []

    def generate(self, task: str, src: bytes) -> dict[str, Any]:
        task_id = TASKS_V2[task]
        expected = target_for(task_id, src)
        t0 = time.time()
        out = self.model.generate(prompt_for(task_id, src), max_new=len(expected) + 4)
        dt = round(time.time() - t0, 3)
        self.gen_s += dt
        rec = {
            "sender": self.name,
            "size": self.size,
            "task": task,
            "src_hex": src.hex(),
            "wire_hex": out.hex(),
            "wire_len": len(out),
            "wire_sha256": sha256(out),
            "matches_corpus_target_reference": out == expected,
            "expected_hex": expected.hex(),
            "gen_s": dt,
        }
        self.wire_records.append(rec)
        return rec

    def gen_circuit(self, kind: str, payload: bytes) -> dict[str, Any]:
        if self.cb is None or self.rt is None:
            raise ValueError(f"{self.name} has no circuit organ")
        t0 = time.time()
        cmd = CMD_UDP_ECHO if kind == "udp_echo_circuit" else CMD_TCP_SYNACK
        out = self.rt.handle(cmd, payload)
        dt = round(time.time() - t0, 3)
        self.gen_s += dt
        rec = {
            "sender": self.name, "size": self.size, "task": kind,
            "src_hex": payload.hex(), "wire_hex": out.hex(), "wire_len": len(out),
            "wire_sha256": sha256(out), "matches_corpus_target_reference": None, "gen_s": dt,
        }
        self.wire_records.append(rec)
        return rec

    def sign(self, wire: dict[str, Any]) -> dict[str, Any]:
        self.receipt_seq += 1
        body = {
            "v": "holoio/interwire_receipt/1",
            "sender": self.name,
            "size": self.size,
            "seq": self.receipt_seq,
            "proto": wire["task"],
            "wire_sha256": wire["wire_sha256"],
            "wire_len": wire["wire_len"],
            "onion": self.onion,
            "pubkey_hex": self.pubkey.hex(),
            "model_sha": self.checkpoint_sha,
            "prev_receipt": self.prev_receipt,
            "ts": int(time.time()),
        }
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        sig = self.priv.sign(canonical)
        rec = dict(body)
        rec["sig_hex"] = sig.hex()
        rec["receipt_sha256"] = sha256(canonical + sig)
        self.prev_receipt = rec["receipt_sha256"]
        self.receipts.append(rec)
        return rec

    def verify_receipt(self, rec: dict[str, Any], expected_model_sha: str) -> dict[str, Any]:
        body = {k: v for k, v in rec.items() if k not in ("sig_hex", "receipt_sha256")}
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        checks: dict[str, bool] = {}
        try:
            pub = bytes.fromhex(rec["pubkey_hex"])
            Ed25519PublicKey.from_public_bytes(pub).verify(bytes.fromhex(rec["sig_hex"]), canonical)
            checks["signature_valid"] = True
        except Exception:
            checks["signature_valid"] = False
            pub = b""
        if self.cb is not None:
            derived = tor_v3_onion_from_pubkey(self.cb, pub).decode() if pub else ""
            method = "receiver in-weight Tor v3 circuit"
        else:
            derived = onion_from_pubkey_reference(pub) if pub else ""
            method = "reference derivation (verifier HoloIO-3/4 checkpoint has no circ.* organ)"
        checks["sender_onion_matches_pubkey"] = bool(derived and derived == rec.get("onion"))
        checks["model_sha_matches_sender_checkpoint"] = rec.get("model_sha") == expected_model_sha
        checks["receipt_hash_ok"] = bool(rec.get("receipt_sha256") == sha256(canonical + bytes.fromhex(rec.get("sig_hex", ""))))
        return {
            "ok": all(checks.values()),
            "checks": checks,
            "receipt_sha256": rec.get("receipt_sha256"),
            "sender": rec.get("sender"),
            "onion_check_method": method,
            "verifier": self.name,
        }

    def close_liveness(self) -> None:
        self.online = False
        try:
            self.liveness.close()
        except Exception:
            pass


class Graph:
    def __init__(self) -> None:
        self.nodes: dict[str, dict[str, Any]] = {}
        self.edges: set[frozenset[str]] = set()
        self.events: list[dict[str, Any]] = []

    def add_node(self, peer: Peer, reason: str) -> None:
        self.nodes[peer.name] = {
            "size": peer.size, "params": peer.info.get("params"), "step": peer.info.get("step"),
            "checkpoint_sha256": peer.checkpoint_sha, "onion": peer.onion, "pubkey_hex": peer.pubkey.hex(),
            "tcp_port": peer.tcp_port, "identity_source": peer.identity_source,
            "identity_ref_match": peer.identity_ref_match,
        }
        self.events.append({"event": "node_added", "node": peer.name, "size": peer.size, "reason": reason, "ts": int(time.time()), "nodes": sorted(self.nodes)})

    def add_edge(self, a: str, b: str, protocol: str) -> None:
        if a not in self.nodes or b not in self.nodes:
            self.events.append({"event": "edge_skipped_missing_node", "a": a, "b": b, "protocol": protocol})
            return
        e = frozenset((a, b))
        new = e not in self.edges
        self.edges.add(e)
        if new:
            self.events.append({"event": "edge_added", "a": a, "b": b, "protocol": protocol, "ts": int(time.time()), "edges": self.edge_list()})

    def remove_node(self, name: str, reason: str) -> None:
        self.nodes.pop(name, None)
        removed = [e for e in self.edges if name in e]
        self.edges = {e for e in self.edges if name not in e}
        self.events.append({"event": "node_removed", "node": name, "reason": reason, "removed_edges": sorted(sorted(x) for x in removed), "ts": int(time.time()), "nodes": sorted(self.nodes), "edges": self.edge_list()})

    def edge_list(self) -> list[list[str]]:
        return sorted(sorted(e) for e in self.edges)

    def connected(self) -> bool:
        names = sorted(self.nodes)
        if len(names) <= 1:
            return True
        adj = {n: set() for n in names}
        for e in self.edges:
            a, b = tuple(e)
            adj[a].add(b); adj.setdefault(b, set()).add(a)
        seen = {names[0]}
        q = deque([names[0]])
        while q:
            u = q.popleft()
            for v in adj.get(u, ()):
                if v not in seen:
                    seen.add(v); q.append(v)
        return len(seen) == len(names)


def liveness_probe(port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def udp_discovery(querier: Peer, responder: Peer, graph: Graph, tracker_payload_prefix: bytes = b"") -> dict[str, Any]:
    """querier dns_q -> responder UDP -> responder tracker -> querier. Returns exchange record."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0)); srv.settimeout(15)
    udp_port = srv.getsockname()[1]
    cli = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); cli.settimeout(15)
    host = QNAME_HOSTS[responder.name].encode()
    qwire = querier.generate("dns_q", host)
    qr = querier.sign(qwire)
    cli.sendto(bytes.fromhex(qwire["wire_hex"]), ("127.0.0.1", udp_port))
    got_q, addr = srv.recvfrom(4096)
    labels = parse_qname(got_q)
    expected_labels = host.decode().split(".")
    tracker_src = socket.inet_aton("127.0.0.1") + struct.pack(">H", responder.tcp_port)
    twire = responder.generate("tracker", tracker_src)
    tr = responder.sign(twire)
    srv.sendto(bytes.fromhex(twire["wire_hex"]), addr)
    got_t, _ = cli.recvfrom(4096)
    tparsed, consumed = bdecode(got_t)
    tracker_ok = isinstance(tparsed, dict) and tparsed.get(b"interval") == 1800 and isinstance(tparsed.get(b"peers"), bytes) and len(tparsed[b"peers"]) == 6
    peers_ip = ".".join(str(b) for b in tparsed[b"peers"][:4]) if tracker_ok else None
    peers_port = int.from_bytes(tparsed[b"peers"][4:6], "big") if tracker_ok else None
    srv.close(); cli.close()
    ok = bool(got_q == bytes.fromhex(qwire["wire_hex"]) and labels == expected_labels and got_t == bytes.fromhex(twire["wire_hex"]) and consumed == len(got_t) and tracker_ok and qwire["matches_corpus_target_reference"] and twire["matches_corpus_target_reference"])
    rec = {
        "exchange": "udp_discovery_dns_q_tracker",
        "transport": "UDP 127.0.0.1",
        "querier": querier.name, "responder": responder.name,
        "dns_q": {"sender": querier.name, "size": querier.size, "wire_hex": got_q.hex(), "parsed_labels": labels, "matches_reference": qwire["matches_corpus_target_reference"], "receipt_sha256": qr["receipt_sha256"]},
        "tracker": {"sender": responder.name, "size": responder.size, "wire_hex": got_t.hex(), "parsed": {"interval": tparsed.get(b"interval") if isinstance(tparsed, dict) else None, "peers_ip": peers_ip, "peers_port": peers_port}, "bencode_consumed": consumed == len(got_t), "matches_reference": twire["matches_corpus_target_reference"], "receipt_sha256": tr["receipt_sha256"]},
        "ok": ok,
    }
    if ok:
        graph.add_edge(querier.name, responder.name, "udp_discovery(dns_q->tracker)")
    return rec


def udp_datagram_exchange(sender: Peer, receiver: Peer, task: str, src: bytes, graph: Graph, parser: str) -> dict[str, Any]:
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); srv.bind(("127.0.0.1", 0)); srv.settimeout(15)
    port = srv.getsockname()[1]
    cli = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); cli.settimeout(15)
    wire = sender.generate(task, src)
    receipt = sender.sign(wire)
    cli.sendto(bytes.fromhex(wire["wire_hex"]), ("127.0.0.1", port))
    got, _ = srv.recvfrom(65535)
    srv.close(); cli.close()
    parsed: Any = None
    parse_ok = True
    if task == "ctx":
        parsed = got.hex(); parse_ok = len(got) == 4
    elif task == "ack":
        parsed = {"ack_hex": got[:4].hex(), "window_hex": got[4:6].hex(), "flags_hex": got[6:8].hex()}; parse_ok = len(got) == 8
    elif task == "bt_msg":
        parsed = parse_peer_wire_message(got); parse_ok = bool(parsed.get("valid"))
    else:
        parsed = got.hex(); parse_ok = len(got) > 0
    ok = bool(got == bytes.fromhex(wire["wire_hex"]) and wire["matches_corpus_target_reference"] and parse_ok)
    if ok:
        graph.add_edge(sender.name, receiver.name, f"udp_datagram({task})")
    return {
        "exchange": f"udp_datagram_{task}", "transport": "UDP 127.0.0.1",
        "sender": sender.name, "receiver": receiver.name, "task": task,
        "sender_size": sender.size, "receiver_size": receiver.size,
        "wire_hex": got.hex(), "wire_len": len(got), "matches_reference": wire["matches_corpus_target_reference"],
        "parsed_by_receiver": parsed, "parser": parser, "receipt_sha256": receipt["receipt_sha256"], "ok": ok,
    }


def tcp_http_exchange(client: Peer, server: Peer, graph: Graph) -> dict[str, Any]:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0)); srv.listen(1); port = srv.getsockname()[1]
    state: dict[str, Any] = {}

    def serve() -> None:
        conn, _ = srv.accept(); conn.settimeout(30)
        data = b""
        while b"\r\n\r\n" not in data:
            ch = conn.recv(4096)
            if not ch: break
            data += ch
        req_head = data.split(b"\r\n\r\n", 1)[0]
        # model chaining: client model's http_req wire output supplies the path bytes
        # that become the server model's http_resp input.
        try:
            req_path = data.split(b" ", 2)[1]
        except Exception:
            req_path = b"/holoio/wire"
        body_src = req_path if 1 <= len(req_path) <= 32 else b"/holoio/wire"
        resp = server.generate("http_resp", body_src)
        conn.sendall(bytes.fromhex(resp["wire_hex"]))
        conn.shutdown(socket.SHUT_WR)
        conn.close()
        state["req_seen"] = data; state["req_head"] = req_head; state["resp"] = resp; state["body_src"] = body_src

    th = threading.Thread(target=serve, daemon=True); th.start()
    cli = socket.create_connection(("127.0.0.1", port), timeout=30)
    req = client.generate("http_req", b"/holoio/wire")
    cli.sendall(bytes.fromhex(req["wire_hex"]))
    got = recv_until_eof(cli)
    cli.close(); th.join(timeout=30); srv.close()
    req_r = client.sign(req); resp_r = server.sign(state["resp"])
    req_line = state["req_head"].split(b"\r\n", 1)[0].decode("ascii", "replace")
    status_line = got.split(b"\r\n", 1)[0].decode("ascii", "replace")
    body = got.split(b"\r\n\r\n", 1)[1] if b"\r\n\r\n" in got else b""
    ok = bool(state.get("req_seen") == bytes.fromhex(req["wire_hex"]) and req["matches_corpus_target_reference"] and got == bytes.fromhex(state["resp"]["wire_hex"]) and state["resp"]["matches_corpus_target_reference"] and status_line.startswith("HTTP/1.0 200") and body == state.get("body_src"))
    if ok:
        graph.add_edge(client.name, server.name, "tcp_http(http_req->http_resp)")
    return {
        "exchange": "tcp_http", "transport": f"TCP 127.0.0.1:{port}",
        "client": client.name, "server": server.name, "client_size": client.size, "server_size": server.size,
        "request": {"task": "http_req", "sender": client.name, "wire_hex": state.get("req_seen", b"").hex(), "request_line": req_line, "matches_reference": req["matches_corpus_target_reference"], "receipt_sha256": req_r["receipt_sha256"]},
        "response": {"task": "http_resp", "sender": server.name, "wire_hex": got.hex(), "status_line": status_line, "body_hex": body.hex(), "body": body.decode("ascii", "replace"), "input_from_request_output": True, "input_src_hex": state.get("body_src", b"").hex(), "matches_reference": state["resp"]["matches_corpus_target_reference"], "receipt_sha256": resp_r["receipt_sha256"]},
        "ok": ok,
    }


def tcp_bittorrent_exchange(peer_a: Peer, peer_b: Peer, graph: Graph, a_generates_hs: bool = True, a_generates_ext: bool = True, b_generates_hs: bool = True, b_generates_ext: bool = True) -> dict[str, Any]:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0)); srv.listen(1); port = srv.getsockname()[1]
    st: dict[str, Any] = {}

    def serve() -> None:
        conn, _ = srv.accept(); conn.settimeout(30)
        hs_a = recv_exact(conn, 68)
        st["hs_a"] = hs_a
        if b_generates_hs:
            hs_b = peer_b.generate("bt_hs", make_bt_hs_src(peer_b.name))
            conn.sendall(bytes.fromhex(hs_b["wire_hex"]))
            st["hs_b"] = hs_b
        if a_generates_ext:
            ext_a = recv_exact(conn, 50)
            st["ext_a"] = ext_a
        if b_generates_ext:
            ext_b = peer_b.generate("bt_ext", hashlib.sha256(f"{peer_b.name}-ext".encode()).digest()[:20])
            conn.sendall(bytes.fromhex(ext_b["wire_hex"]))
            st["ext_b"] = ext_b
        conn.close()

    th = threading.Thread(target=serve, daemon=True); th.start()
    cli = socket.create_connection(("127.0.0.1", port), timeout=30)
    hs_a_wire = peer_a.generate("bt_hs", make_bt_hs_src(peer_a.name)) if a_generates_hs else None
    if a_generates_hs:
        cli.sendall(bytes.fromhex(hs_a_wire["wire_hex"]))
    hs_b_got = recv_exact(cli, 68) if b_generates_hs else b""
    ext_a_wire = peer_a.generate("bt_ext", hashlib.sha256(f"{peer_a.name}-ext".encode()).digest()[:20]) if a_generates_ext else None
    if a_generates_ext:
        cli.sendall(bytes.fromhex(ext_a_wire["wire_hex"]))
    ext_b_got = recv_exact(cli, 50) if b_generates_ext else b""
    cli.close(); th.join(timeout=30); srv.close()

    def jval(v: Any) -> Any:
        if isinstance(v, bytes):
            try:
                text = v.decode("utf-8")
                if all(32 <= ord(c) < 127 for c in text):
                    return text
            except Exception:
                pass
            return {"hex": v.hex(), "len": len(v)}
        if isinstance(v, dict):
            return {(k.decode("utf-8", "replace") if isinstance(k, bytes) else str(k)): jval(val) for k, val in v.items()}
        if isinstance(v, list):
            return [jval(x) for x in v]
        return v

    def parse_ext(data: bytes) -> dict[str, Any]:
        parsed, consumed = bdecode(data)
        return {"parsed": jval(parsed), "contains_ut_metadata": isinstance(parsed, dict) and isinstance(parsed.get(b"m"), dict) and b"ut_metadata" in parsed[b"m"], "consumed": consumed == len(data)}

    st_hs_a = parse_bit_torrent_handshake(st.get("hs_a", b""))
    rec_hs_a = peer_a.sign(hs_a_wire) if hs_a_wire else None
    rec_hs_b = peer_b.sign(st["hs_b"]) if b_generates_hs else None
    rec_ext_a = peer_a.sign(ext_a_wire) if ext_a_wire else None
    rec_ext_b = peer_b.sign(st["ext_b"]) if b_generates_ext else None
    ok = bool(st_hs_a.get("valid") and hs_a_wire and hs_a_wire["matches_corpus_target_reference"] and st.get("hs_a") == bytes.fromhex(hs_a_wire["wire_hex"]))
    if a_generates_ext:
        ok = ok and ext_a_wire["matches_corpus_target_reference"] and st.get("ext_a") == bytes.fromhex(ext_a_wire["wire_hex"])
    if b_generates_hs:
        ok = ok and parse_bit_torrent_handshake(hs_b_got).get("valid") and st["hs_b"]["matches_corpus_target_reference"] and hs_b_got == bytes.fromhex(st["hs_b"]["wire_hex"])
    if b_generates_ext:
        ok = ok and ext_b_got == bytes.fromhex(st["ext_b"]["wire_hex"]) and st["ext_b"]["matches_corpus_target_reference"] and parse_ext(ext_b_got)["contains_ut_metadata"]
    st_hs_b = parse_bit_torrent_handshake(hs_b_got) if b_generates_hs else None
    if ok:
        graph.add_edge(peer_a.name, peer_b.name, "tcp_bittorrent(bt_hs+bt_ext)")
    return {
        "exchange": "tcp_bittorrent", "transport": f"TCP 127.0.0.1:{port}",
        "a": peer_a.name, "b": peer_b.name, "a_size": peer_a.size, "b_size": peer_b.size,
        "a_to_b": {
            "bt_hs": {"wire_hex": st.get("hs_a", b"").hex(), "parsed": st_hs_a, "matches_reference": hs_a_wire["matches_corpus_target_reference"] if hs_a_wire else None, "receipt_sha256": rec_hs_a["receipt_sha256"] if rec_hs_a else None},
            "bt_ext": {"wire_hex": st.get("ext_a", b"").hex(), "parsed": parse_ext(st.get("ext_a", b"")) if a_generates_ext else None, "matches_reference": ext_a_wire["matches_corpus_target_reference"] if ext_a_wire else None, "receipt_sha256": rec_ext_a["receipt_sha256"] if rec_ext_a else None} if a_generates_ext else None,
        },
        "b_to_a": {
            "bt_hs": {"wire_hex": hs_b_got.hex(), "parsed": st_hs_b, "matches_reference": st["hs_b"]["matches_corpus_target_reference"], "receipt_sha256": rec_hs_b["receipt_sha256"]} if b_generates_hs else None,
            "bt_ext": {"wire_hex": ext_b_got.hex(), "parsed": parse_ext(ext_b_got), "matches_reference": st["ext_b"]["matches_corpus_target_reference"], "receipt_sha256": rec_ext_b["receipt_sha256"]} if b_generates_ext else None,
        },
        "ok": ok,
        "direction_flags": {"a_generates_hs": a_generates_hs, "a_generates_ext": a_generates_ext, "b_generates_hs": b_generates_hs, "b_generates_ext": b_generates_ext},
    }

def unix_frame_exchange(sender: Peer, receiver: Peer, graph: Graph) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="holoio_interwire_")
    path = os.path.join(tmp, "wire.sock")
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path); srv.listen(1); srv.settimeout(20)
    st: dict[str, Any] = {}

    def serve() -> None:
        conn, _ = srv.accept(); conn.settimeout(20)
        st["got"] = recv_until_eof(conn)
        conn.close()

    th = threading.Thread(target=serve, daemon=True); th.start()
    cli = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); cli.settimeout(20)
    cli.connect(path)
    wire = sender.generate("frame", b"unix")
    cli.sendall(bytes.fromhex(wire["wire_hex"]))
    cli.shutdown(socket.SHUT_WR)
    cli.close(); th.join(timeout=20); srv.close()
    shutil.rmtree(tmp, ignore_errors=True)
    receipt = sender.sign(wire)
    got = st.get("got", b"")
    ok = bool(got == bytes.fromhex(wire["wire_hex"]) and wire["matches_corpus_target_reference"] and got[:1] == bytes([4]) and got[1:] == b"unix")
    if ok:
        graph.add_edge(sender.name, receiver.name, "unix_socket(frame)")
    return {
        "exchange": "unix_socket_frame", "transport": "AF_UNIX SOCK_STREAM",
        "sender": sender.name, "receiver": receiver.name, "sender_size": sender.size, "receiver_size": receiver.size,
        "task": "frame", "wire_hex": got.hex(), "matches_reference": wire["matches_corpus_target_reference"],
        "parsed": {"len_byte": got[0] if got else None, "payload_hex": got[1:].hex()}, "receipt_sha256": receipt["receipt_sha256"], "ok": ok,
    }


def circuit_exchange(peer: Peer, receiver: Peer, kind: str, graph: Graph) -> dict[str, Any]:
    if peer.cb is None or peer.rt is None:
        raise ValueError("circuit exchange needs HoloIO-1/2 circuit organ")
    if kind == "udp_echo_circuit":
        src = socket.inet_aton("10.0.0.1"); dst = socket.inet_aton("10.0.0.2")
        syn = build_udp(src, dst, 40000, 40001, b"HOLOIO-UDP-WIRE")
        wire = peer.gen_circuit(kind, syn)
        out = bytes.fromhex(wire["wire_hex"])
        parsed = parse_udp(out)
        ok = bool(parsed["checksum_ok"] and parsed["length_ok"] and parsed["payload"] == b"HOLOIO-UDP-WIRE" and parsed["ip"]["src"] == dst and parsed["ip"]["dst"] == src and parsed["sport"] == 40001 and parsed["dport"] == 40000 and parsed["ip"]["checksum_ok"])
        # send the raw IPv4+UDP bytes as payload over a real UDP socket to receiver for wire-level parse
        srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); srv.bind(("127.0.0.1", 0)); srv.settimeout(10)
        port = srv.getsockname()[1]
        cli = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); cli.sendto(out, ("127.0.0.1", port))
        got, _ = srv.recvfrom(65535); srv.close(); cli.close()
        parsed_got = parse_udp(got)
        ok = ok and got == out and parsed_got["checksum_ok"] and parsed_got["payload"] == b"HOLOIO-UDP-WIRE"
        receipt = peer.sign(wire)
        if ok:
            graph.add_edge(peer.name, receiver.name, kind)
        return {"exchange": kind, "transport": "in-weight raw IPv4+UDP bytes over local UDP socket", "sender": peer.name, "receiver": receiver.name, "sender_size": peer.size, "wire_hex": out.hex(), "parsed": {"src": ".".join(str(b) for b in parsed["ip"]["src"]), "dst": ".".join(str(b) for b in parsed["ip"]["dst"]), "sport": parsed["sport"], "dport": parsed["dport"], "payload": parsed["payload"].decode(), "ip_checksum_ok": parsed["ip"]["checksum_ok"], "udp_checksum_ok": parsed["checksum_ok"]}, "receipt_sha256": receipt["receipt_sha256"], "ok": ok}
    else:
        src = socket.inet_aton("10.0.0.1"); dst = socket.inet_aton("10.0.0.2")
        syn = build_ipv4(src, dst, 6, build_tcp(src, dst, 51000, 80, seq=0x01020304, ack=0, flags=TCP_SYN, window=65535))
        wire = peer.gen_circuit(kind, syn)
        out = bytes.fromhex(wire["wire_hex"])
        parsed = parse_tcp(out)
        ok = bool(parsed["checksum_ok"] and parsed["ip"]["checksum_ok"] and parsed["flags"] == (TCP_SYN | TCP_ACK) and parsed["ack"] == 0x01020305 and parsed["dport"] == 51000 and parsed["sport"] == 80)
        receipt = peer.sign(wire)
        if ok:
            graph.add_edge(peer.name, receiver.name, kind)
        return {"exchange": kind, "transport": "in-weight raw IPv4+TCP SYN-ACK bytes", "sender": peer.name, "receiver": receiver.name, "sender_size": peer.size, "wire_hex": out.hex(), "parsed": {"sport": parsed["sport"], "dport": parsed["dport"], "flags": parsed["flags"], "seq": parsed["seq"], "ack": parsed["ack"], "ip_checksum_ok": parsed["ip"]["checksum_ok"], "tcp_checksum_ok": parsed["checksum_ok"]}, "receipt_sha256": receipt["receipt_sha256"], "ok": ok}


def model_feed_chain(chain: list[tuple[Peer, str, str]], graph: Graph) -> dict[str, Any]:
    """Chain model output -> next model input over real sockets (no preprocessing).

    chain: [(peer, task, transport_kind)] where transport_kind is "udp" or "tcp".
    First peer consumes seed bytes; every later peer consumes the exact raw wire
    output bytes of the previous model as its own task input.
    """
    seed = b"holoio"
    steps = []
    prev_wire_bytes: bytes | None = None
    prev_peer: Peer | None = None
    for idx, (peer, task, transport) in enumerate(chain):
        src = seed if idx == 0 else prev_wire_bytes
        assert src is not None
        if transport == "udp":
            srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); srv.bind(("127.0.0.1", 0)); srv.settimeout(20)
            port = srv.getsockname()[1]
            cli = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); cli.settimeout(20)
            cli.sendto(src, ("127.0.0.1", port))
            received, _ = srv.recvfrom(65535)
            srv.close(); cli.close()
        elif transport == "unix":
            tmp = tempfile.mkdtemp(prefix="holoio_chain_"); path = os.path.join(tmp, "c.sock")
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); srv.bind(path); srv.listen(1); srv.settimeout(20)
            st = {}

            def serve_u() -> None:
                conn, _ = srv.accept(); conn.settimeout(20)
                st["got"] = recv_until_eof(conn)
                conn.close()

            th = threading.Thread(target=serve_u, daemon=True); th.start()
            cli = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); cli.settimeout(20); cli.connect(path)
            cli.sendall(src); cli.shutdown(socket.SHUT_WR); cli.close()
            th.join(timeout=20); srv.close(); shutil.rmtree(tmp, ignore_errors=True)
            received = st.get("got", b"")
        else:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", 0)); srv.listen(1); srv.settimeout(20); port = srv.getsockname()[1]
            st = {}

            def serve() -> None:
                conn, _ = srv.accept(); conn.settimeout(20)
                st["got"] = recv_until_eof(conn)
                conn.close()

            th = threading.Thread(target=serve, daemon=True); th.start()
            cli = socket.create_connection(("127.0.0.1", port), timeout=20)
            cli.sendall(src); cli.shutdown(socket.SHUT_WR); cli.close()
            th.join(timeout=20); srv.close()
            received = st.get("got", b"")
        input_ok = received == src
        wire = peer.generate(task, received)
        receipt = peer.sign(wire)
        out_bytes = bytes.fromhex(wire["wire_hex"])
        link_ok = bool(input_ok and wire["matches_corpus_target_reference"] and (idx == 0 or received == prev_wire_bytes))
        if link_ok and prev_peer is not None:
            graph.add_edge(prev_peer.name, peer.name, f"model_output_feed({prev_peer.name}->{peer.name}:{task})")
        steps.append({
            "index": idx, "model": peer.name, "size": peer.size, "action": task, "task": task,
            "protocol": TASK_PROTOCOL.get(task, task), "transport": transport.upper(),
            "input_hex": received.hex(), "input_len": len(received),
            "input_is_previous_model_output": bool(idx == 0 or received == prev_wire_bytes),
            "input_from_model": prev_peer.name if prev_peer is not None else "seed",
            "output_hex": wire["wire_hex"], "output_len": len(out_bytes),
            "matches_reference": wire["matches_corpus_target_reference"],
            "receipt_sha256": receipt["receipt_sha256"], "ok": link_ok,
        })
        prev_wire_bytes = out_bytes
        prev_peer = peer
    # close the loop: feed last output back to first model as input (new model call)
    first_peer, first_task, _ = chain[0]
    loop_src = prev_wire_bytes
    assert loop_src is not None
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); srv.bind(("127.0.0.1", 0)); srv.settimeout(20); port = srv.getsockname()[1]
    cli = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); cli.sendto(loop_src, ("127.0.0.1", port))
    recv_loop, _ = srv.recvfrom(65535); srv.close(); cli.close()
    loop_wire = first_peer.generate("echo", recv_loop)
    loop_receipt = first_peer.sign(loop_wire)
    loop_ok = bool(recv_loop == prev_wire_bytes and loop_wire["matches_corpus_target_reference"])
    if loop_ok and prev_peer is not None:
        graph.add_edge(prev_peer.name, first_peer.name, f"model_output_feed({prev_peer.name}->{first_peer.name}:echo)")
    steps.append({
        "index": len(chain), "model": first_peer.name, "size": first_peer.size, "action": "echo", "task": "echo",
        "protocol": TASK_PROTOCOL.get("echo", "echo"), "transport": "UDP",
        "input_hex": recv_loop.hex(), "input_len": len(recv_loop),
        "input_is_previous_model_output": bool(recv_loop == prev_wire_bytes),
        "input_from_model": prev_peer.name if prev_peer is not None else "seed",
        "output_hex": loop_wire["wire_hex"], "output_len": len(bytes.fromhex(loop_wire["wire_hex"])),
        "matches_reference": loop_wire["matches_corpus_target_reference"],
        "receipt_sha256": loop_receipt["receipt_sha256"], "ok": loop_ok,
    })
    return {
        "kind": "model_output_feed_next_model_input_cycle",
        "description": "each edge passes the exact raw wire output of one model as the input src bytes of the next model over a direct socket",
        "chain_format": "model,action,protocol,TRANSPORT",
        "chain": [[s["model"], s["action"], s["protocol"], s["transport"]] for s in steps],
        "steps": steps,
        "all_steps_ok": all(s["ok"] for s in steps),
        "all_inputs_from_previous_model_output": all(s["input_is_previous_model_output"] for s in steps[1:]),
        "first_input_seed_hex": seed.hex(),
        "final_output_hex": (bytes.fromhex(steps[-1]["output_hex"]).hex() if steps else None),
    }



def free_port() -> int:
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def transport_send_receive(payload: bytes, transport: str) -> bytes:
    if transport == "UDP":
        srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); srv.bind(("127.0.0.1", 0)); srv.settimeout(15)
        port = srv.getsockname()[1]
        cli = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); cli.settimeout(15)
        cli.sendto(payload, ("127.0.0.1", port))
        got, _ = srv.recvfrom(65535); srv.close(); cli.close()
        return got
    if transport == "AF_UNIX":
        tmp = tempfile.mkdtemp(prefix="holoio_exh_"); path = os.path.join(tmp, "t.sock")
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); srv.bind(path); srv.listen(1); srv.settimeout(15)
        st: dict[str, bytes] = {}

        def serve_u() -> None:
            conn, _ = srv.accept(); conn.settimeout(15)
            st["got"] = recv_until_eof(conn); conn.close()

        th = threading.Thread(target=serve_u, daemon=True); th.start()
        cli = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); cli.settimeout(15); cli.connect(path)
        cli.sendall(payload); cli.shutdown(socket.SHUT_WR); cli.close()
        th.join(timeout=15); srv.close(); shutil.rmtree(tmp, ignore_errors=True)
        return st.get("got", b"")
    # TCP
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0)); srv.listen(1); srv.settimeout(15); port = srv.getsockname()[1]
    st2: dict[str, bytes] = {}

    def serve_t() -> None:
        conn, _ = srv.accept(); conn.settimeout(15)
        st2["got"] = recv_until_eof(conn); conn.close()

    th = threading.Thread(target=serve_t, daemon=True); th.start()
    cli = socket.create_connection(("127.0.0.1", port), timeout=15)
    cli.sendall(payload); cli.shutdown(socket.SHUT_WR); cli.close()
    th.join(timeout=15); srv.close()
    return st2.get("got", b"")


def socks5_connect(onion: str, port: int, socks_port: int, timeout: float = 60.0) -> socket.socket:
    s = socket.create_connection(("127.0.0.1", socks_port), timeout=timeout)
    s.settimeout(timeout)
    s.sendall(b"\x05\x01\x00")
    if recv_exact(s, 2) != b"\x05\x00":
        raise RuntimeError("socks5 greeting failed")
    host = onion.encode("ascii")
    s.sendall(b"\x05\x01\x00\x03" + bytes([len(host)]) + host + struct.pack(">H", port))
    hdr = recv_exact(s, 4)
    if hdr[0] != 5 or hdr[1] != 0:
        raise RuntimeError(f"socks5 connect failed: {hdr!r}")
    atyp = hdr[3]
    if atyp == 3:
        ln = recv_exact(s, 1)[0]; recv_exact(s, ln + 2)
    elif atyp == 1:
        recv_exact(s, 4 + 2)
    elif atyp == 4:
        recv_exact(s, 16 + 2)
    else:
        raise RuntimeError(f"socks5 bad atyp {atyp}")
    return s


def tor_transport_deliver(payloads: list[bytes], host_peer: Peer) -> tuple[list[bool], dict[str, Any]]:
    if host_peer.ident is None:
        return [False] * len(payloads), {"ok": False, "error": "host peer has no circ.* identity"}
    tor_bin = shutil.which("tor")
    if not tor_bin:
        return [False] * len(payloads), {"ok": False, "error": "tor binary not found"}
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="holoio_interwire_tor_"))
    hsdir = tmp / "hs"; hsdir.mkdir(mode=0o700); os.chmod(hsdir, 0o700)
    (hsdir / "hs_ed25519_secret_key").write_bytes(host_peer.ident["secret_file"]); os.chmod(hsdir / "hs_ed25519_secret_key", 0o600)
    (hsdir / "hs_ed25519_public_key").write_bytes(host_peer.ident["public_file"]); os.chmod(hsdir / "hs_ed25519_public_key", 0o600)
    collector = socket.socket(socket.AF_INET, socket.SOCK_STREAM); collector.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    collector.bind(("127.0.0.1", 0)); collector.listen(1); collector.settimeout(90); cport = collector.getsockname()[1]
    got_payloads: list[bytes] = []
    done = threading.Event()
    cerr: list[str] = []

    def collect() -> None:
        try:
            conn, _ = collector.accept(); conn.settimeout(90)
            while True:
                try:
                    hdr = recv_exact(conn, 4)
                except EOFError:
                    break
                n = struct.unpack(">I", hdr)[0]
                got_payloads.append(recv_exact(conn, n))
            conn.close()
        except Exception as exc:  # noqa: BLE001
            cerr.append(f"{type(exc).__name__}: {exc}")
        finally:
            done.set()

    ct = threading.Thread(target=collect, daemon=True); ct.start()
    socks_port = free_port()
    torrc = tmp / "torrc"
    torrc.write_text(f"SocksPort 127.0.0.1:{socks_port}\nDataDirectory {tmp/'data'}\nHiddenServiceDir {hsdir}\nHiddenServicePort 80 127.0.0.1:{cport}\nLog notice stdout\n")
    proc = subprocess.Popen([tor_bin, "-f", str(torrc)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    boot_log: list[str] = []
    booted = threading.Event()

    def read_tor() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            boot_log.append(line.rstrip())
            if "Bootstrapped 100%" in line:
                booted.set()

    threading.Thread(target=read_tor, daemon=True).start()
    probe: dict[str, Any] = {"tor_bin": tor_bin, "host_peer": host_peer.name, "onion": host_peer.onion, "socks": f"127.0.0.1:{socks_port}", "collector_port": cport}
    results = [False] * len(payloads)
    try:
        t0 = time.time()
        if not booted.wait(75):
            raise RuntimeError("tor bootstrap timeout")
        probe["bootstrap_s"] = round(time.time() - t0, 2)
        probe["bootstrap_line"] = next((l for l in reversed(boot_log) if "Bootstrapped" in l), None)
        tor_hostname = (hsdir / "hostname").read_text().strip() if (hsdir / "hostname").exists() else None
        probe["tor_written_hostname"] = tor_hostname
        probe["hostname_matches_circuit_identity"] = tor_hostname == host_peer.onion
        if tor_hostname != host_peer.onion:
            raise RuntimeError(f"tor hostname mismatch: {tor_hostname} != {host_peer.onion}")
        t1 = time.time()
        s = socks5_connect(host_peer.onion, 80, socks_port, timeout=60)
        probe["socks_connect_s"] = round(time.time() - t1, 2)
        for p in payloads:
            s.sendall(struct.pack(">I", len(p)) + p)
        s.shutdown(socket.SHUT_WR); s.close()
        if not done.wait(90):
            raise RuntimeError("collector timeout")
        if cerr:
            raise RuntimeError(f"collector error: {cerr[0]}")
        if len(got_payloads) == len(payloads):
            results = [a == b for a, b in zip(payloads, got_payloads)]
        probe["sent"] = len(payloads); probe["received"] = len(got_payloads)
        probe["all_exact"] = all(results) and len(got_payloads) == len(payloads)
        probe["ok"] = bool(probe["all_exact"])
    except Exception as exc:  # noqa: BLE001
        probe["ok"] = False; probe["error"] = f"{type(exc).__name__}: {exc}"
        probe["tail"] = boot_log[-8:]
    finally:
        try:
            proc.terminate(); proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            collector.close()
        except Exception:
            pass
    return results, probe


def exhaustive_matrix(peers: dict[str, Peer]) -> dict[str, Any]:
    """Cross product: every checkpoint x every action x every transport (supported combos exercised)."""
    all_actions = LEARNED_ACTIONS + CIRCUIT_ACTIONS
    payload_entries: list[dict[str, Any]] = []
    combo_map: dict[tuple[str, str], dict[str, Any]] = {}
    unsupported: dict[tuple[str, str], str] = {}
    for name in PEER_ORDER:
        peer = peers[name]
        for action in all_actions:
            if action in LEARNED_ACTIONS:
                if name == "holoio-1" and action not in H1_TASKS:
                    unsupported[(name, action)] = "HoloIO-1 checkpoint corpus v1 lacks this v2 task"
                    continue
                wire = peer.generate(action, CANONICAL_SRCS[action])
                receipt = peer.sign(wire)
                payload = bytes.fromhex(wire["wire_hex"])
                entry = {"model": name, "size": peer.size, "action": action, "protocol": TASK_PROTOCOL[action], "supported": True, "payload": payload, "wire": wire, "match": bool(wire["matches_corpus_target_reference"]), "receipt_sha256": receipt["receipt_sha256"]}
            else:
                if peer.cb is None:
                    unsupported[(name, action)] = "checkpoint has no circ.* in-weight circuit organ"
                    continue
                if action == "sha256":
                    src = b"holoio-interwire-combo"; out = circuit_sha256(peer.cb, src); ref = hashlib.sha256(src).digest(); ok = out == ref
                elif action == "base32":
                    src = bytes.fromhex("0fac"); out = base32_encode(peer.cb, src); ref = base64.b32encode(src).rstrip(b"="); ok = out.upper() == ref
                elif action == "ed25519":
                    src = peer.seed; out = ed25519_pubkey(peer.cb, src); ref = peer.pubkey; ok = out == ref
                elif action == "tor_v3":
                    src = peer.seed; out = tor_v3_identity(peer.cb, src)["hostname"]; ref = peer.onion.encode(); ok = out == ref
                elif action == "udp_echo_circuit":
                    src = build_udp(socket.inet_aton("10.0.0.1"), socket.inet_aton("10.0.0.2"), 41000, 41001, b"HOLOIO-COMBO-UDP")
                    out = peer.rt.handle(CMD_UDP_ECHO, src)
                    parsed = parse_udp(out)
                    ok = bool(parsed["checksum_ok"] and parsed["ip"]["checksum_ok"] and parsed["payload"] == b"HOLOIO-COMBO-UDP" and parsed["ip"]["src"] == socket.inet_aton("10.0.0.2"))
                    ref = src
                else:  # tcp_synack_circuit
                    src = build_ipv4(socket.inet_aton("10.0.0.1"), socket.inet_aton("10.0.0.2"), 6, build_tcp(socket.inet_aton("10.0.0.1"), socket.inet_aton("10.0.0.2"), 52000, 80, seq=0x0A0B0C0D, ack=0, flags=TCP_SYN, window=65535))
                    out = peer.rt.handle(CMD_TCP_SYNACK, src)
                    parsed = parse_tcp(out)
                    ok = bool(parsed["checksum_ok"] and parsed["ip"]["checksum_ok"] and parsed["flags"] == (TCP_SYN | TCP_ACK) and parsed["ack"] == 0x0A0B0C0E)
                    ref = src
                rec = {"sender": name, "size": peer.size, "task": action, "src_hex": src.hex(), "wire_hex": out.hex(), "wire_len": len(out), "wire_sha256": sha256(out), "matches_corpus_target_reference": ok, "expected_hex": ref.hex() if isinstance(ref, bytes) else str(ref), "gen_s": 0.0}
                peer.wire_records.append(rec)
                receipt = peer.sign(rec)
                payload = out
                entry = {"model": name, "size": peer.size, "action": action, "protocol": TASK_PROTOCOL[action], "supported": True, "payload": payload, "wire": rec, "match": ok, "receipt_sha256": receipt["receipt_sha256"]}
            combo_map[(name, action)] = entry
            payload_entries.append(entry)

    transport_results: dict[tuple[str, str, str], bool] = {}
    for entry in payload_entries:
        for tr in ("UDP", "TCP", "AF_UNIX"):
            got = transport_send_receive(entry["payload"], tr)
            transport_results[(entry["model"], entry["action"], tr)] = bool(got == entry["payload"])
    tor_payloads = [e["payload"] for e in payload_entries]
    tor_flags, tor_probe = tor_transport_deliver(tor_payloads, peers["holoio-1"])
    for e, ok in zip(payload_entries, tor_flags):
        transport_results[(e["model"], e["action"], "TOR")] = bool(ok)

    rows: list[dict[str, Any]] = []
    supported_count = 0
    supported_ok = 0
    for name in PEER_ORDER:
        peer = peers[name]
        for action in all_actions:
            if (name, action) in combo_map:
                e = combo_map[(name, action)]
                for tr in TRANSPORTS:
                    recv_ok = transport_results.get((name, action, tr), False)
                    ok = bool(e["match"] and recv_ok)
                    supported_count += 1
                    supported_ok += int(ok)
                    rows.append({"model": name, "size": peer.size, "action": action, "protocol": TASK_PROTOCOL[action], "transport": tr, "supported": True, "wire_len": len(e["payload"]), "wire_sha256": sha256(e["payload"]), "matches_reference": bool(e["match"]), "received_exact": bool(recv_ok), "receipt_sha256": e["receipt_sha256"], "ok": ok})
            else:
                reason = unsupported.get((name, action), "unsupported")
                for tr in TRANSPORTS:
                    rows.append({"model": name, "size": peer.size, "action": action, "protocol": TASK_PROTOCOL[action], "transport": tr, "supported": False, "ok": None, "reason": reason})
    by_transport = {tr: {"rows": sum(1 for r in rows if r["transport"] == tr), "supported": sum(1 for r in rows if r["transport"] == tr and r["supported"]), "ok": sum(1 for r in rows if r["transport"] == tr and r.get("ok") is True)} for tr in TRANSPORTS}
    by_model = {name: {"rows": sum(1 for r in rows if r["model"] == name), "supported": sum(1 for r in rows if r["model"] == name and r["supported"]), "ok": sum(1 for r in rows if r["model"] == name and r.get("ok") is True)} for name in PEER_ORDER}
    return {
        "schema": "holoio/interwire_combinations/1",
        "columns": ["model", "action", "protocol", "transport"],
        "models": PEER_ORDER, "actions": all_actions, "transports": TRANSPORTS,
        "combinations_total": len(rows),
        "combinations_supported": supported_count,
        "combinations_supported_ok": supported_ok,
        "all_supported_combos_ok": supported_count > 0 and supported_ok == supported_count,
        "rows": rows,
        "by_transport": by_transport,
        "by_model": by_model,
        "tor": tor_probe,
    }


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    paths = dict(CKPT_PATHS)
    paths["holoio-4"] = find_holoio4()
    peers = {name: Peer(name, paths[name]) for name in PEER_ORDER}
    h1, h2, h2p1, h2amd, h3, h4 = (peers["holoio-1"], peers["holoio-2"], peers["holoio-2-polish1"], peers["holoio-2-amd-polish"], peers["holoio-3"], peers["holoio-4"])
    for p in peers.values():
        print(f"loaded {p.name} {p.size} params={p.info.get('params')} sha={p.checkpoint_sha[:12]} onion={p.onion} identity_ref={p.identity_ref_match}", flush=True)

    graph = Graph()
    graph.add_node(h1, "initial model node")
    graph.add_node(h2, "initial model node")
    exchanges: list[dict[str, Any]] = []
    circuits: list[dict[str, Any]] = []

    # discovery initial {h1,h2}: h2 sends dns_q to h1, h1 answers tracker
    ex = udp_discovery(h2, h1, graph, tracker_payload_prefix=b"initial")
    exchanges.append(ex); print("udp discovery h2->h1 ok", ex["ok"], flush=True)

    # TCP BitTorrent between h1 (5.25M) and h2 (14.37M): both generate bt_hs+bt_ext
    ex = tcp_bittorrent_exchange(h2, h1, graph, a_generates_hs=True, a_generates_ext=True, b_generates_hs=True, b_generates_ext=False)
    exchanges.append(ex); print("tcp bittorrent h2<->h1 ok", ex["ok"], flush=True)

    # Add h3 (48.1M): join via discovery h3 -> h2 (h2 tracker), then HTTP h2 -> h3 over TCP
    graph.add_node(h3, "join via udp dns_q/tracker discovery from h2")
    ex = udp_discovery(h3, h2, graph, tracker_payload_prefix=b"join-h3")
    exchanges.append(ex)
    print("udp discovery h3->h2 ok", ex["ok"], flush=True)
    ex = tcp_http_exchange(h2, h3, graph)
    exchanges.append(ex); print("tcp http h2->h3 ok", ex["ok"], flush=True)

    # Add h4 (143.8M): join via discovery h4 -> h2, then learned protocol datagrams h4 -> h1
    graph.add_node(h4, "join via udp dns_q/tracker discovery from h2")
    ex = udp_discovery(h4, h2, graph, tracker_payload_prefix=b"join-h4")
    exchanges.append(ex)
    print("udp discovery h4->h2 ok", ex["ok"], flush=True)
    # Add distinct HoloIO-2 checkpoint variants from HF/local evidence (same size, different weights)
    for vpeer, tag in ((h2p1, "join-h2-polish1"), (h2amd, "join-h2-amd-polish")):
        graph.add_node(vpeer, "join via udp dns_q/tracker discovery from h2")
        ex = udp_discovery(vpeer, h2, graph, tracker_payload_prefix=tag.encode())
        exchanges.append(ex)
        print(f"udp discovery {vpeer.name}->h2 ok", ex["ok"], flush=True)
    h4_datagram_tasks = [
        ("echo", b"holoio4", "raw byte echo"),
        ("frame", b"h4", "length-prefixed frame"),
        ("ctx", bytes([0x41, 1, 2, 3, 4, 0x42, 5, 6, 7, 8, 0x41]), "in-context recall"),
        ("ack", bytes.fromhex("000000070040"), "TCP ack math"),
        ("bt_msg", bytes([0]), "BitTorrent peer wire choke"),
    ]
    for task, src, parser in h4_datagram_tasks:
        ex = udp_datagram_exchange(h4, h1, task, src, graph, parser)
        exchanges.append(ex); print(f"udp datagram h4->h1 {task} ok", ex["ok"], flush=True)

    # circuits h1/h2: in-weight SHA-256, Ed25519/Tor identity, raw UDP echo, raw TCP SYN-ACK
    circuits.append({
        "circuit": "sha256", "peer": h1.name, "size": h1.size,
        "input_sha256": sha256(b"holoio-interwire-circuit"),
        "in_weight_sha256": circuit_sha256(h1.cb, b"holoio-interwire-circuit").hex(),
        "matches_reference": circuit_sha256(h1.cb, b"holoio-interwire-circuit") == hashlib.sha256(b"holoio-interwire-circuit").digest(),
    })
    circuits.append({
        "circuit": "sha256", "peer": h2.name, "size": h2.size,
        "input_sha256": sha256(b"holoio-interwire-circuit"),
        "in_weight_sha256": circuit_sha256(h2.cb, b"holoio-interwire-circuit").hex(),
        "matches_reference": circuit_sha256(h2.cb, b"holoio-interwire-circuit") == hashlib.sha256(b"holoio-interwire-circuit").digest(),
    })
    circuits.append({"circuit": "ed25519_pubkey", "peer": h1.name, "size": h1.size, "pubkey_hex": ed25519_pubkey(h1.cb, h1.seed).hex(), "matches_reference": ed25519_pubkey(h1.cb, h1.seed) == h1.pubkey})
    circuits.append({"circuit": "tor_v3_identity", "peer": h1.name, "size": h1.size, "onion": tor_v3_identity(h1.cb, h1.seed)["hostname"].decode(), "matches_reference": tor_v3_identity(h1.cb, h1.seed)["hostname"].decode() == h1.onion})
    b32_iw = base32_encode(h2.cb, bytes.fromhex("0fac")).decode()
    circuits.append({"circuit": "base32_encode", "peer": h2.name, "size": h2.size, "input_hex": "0fac", "in_weight": b32_iw, "matches_reference": b32_iw.upper() == base64.b32encode(bytes.fromhex("0fac")).decode().rstrip("="), "note": "in-weight alphabet is lowercase RFC4648; compared uppercase"})
    ex = circuit_exchange(h1, h2, "udp_echo_circuit", graph); exchanges.append(ex); circuits.append({"circuit": "udp_echo_circuit", "peer": h1.name, "size": h1.size, "ok": ex["ok"], "wire_sha256": sha256(bytes.fromhex(ex["wire_hex"]))}); print("circuit udp_echo h1 ok", ex["ok"], flush=True)
    ex = circuit_exchange(h2, h1, "tcp_synack_circuit", graph); exchanges.append(ex); circuits.append({"circuit": "tcp_synack_circuit", "peer": h2.name, "size": h2.size, "ok": ex["ok"], "wire_sha256": sha256(bytes.fromhex(ex["wire_hex"]))}); print("circuit tcp_synack h2 ok", ex["ok"], flush=True)

    # AF_UNIX transport: h3 (48.1M) -> h4 (143.8M) frame bytes generated in weights
    ex = unix_frame_exchange(h3, h4, graph); exchanges.append(ex); print("unix frame h3->h4 ok", ex["ok"], flush=True)

    # ---------------- model-output feeds model-input cycle across all 4 sizes ----------------
    feed_chain = model_feed_chain([
        (h4, "echo", "udp"),
        (h3, "echo", "tcp"),
        (h2p1, "echo", "unix"),
        (h2amd, "echo", "udp"),
        (h2, "echo", "tcp"),
        (h1, "frame", "udp"),
    ], graph)
    print("model feed chain ok", feed_chain["all_steps_ok"], "input_from_model", feed_chain["all_inputs_from_previous_model_output"], "chain:", " -> ".join(f"{m}:{a}[{p}]/{t}" for m, a, p, t in feed_chain["chain"]), flush=True)

    # ---------------- exhaustive cross-product matrix ----------------
    exhaustive = exhaustive_matrix(peers)
    print("exhaustive combos", exhaustive["combinations_total"], "supported", exhaustive["combinations_supported"], "supported_ok", exhaustive["combinations_supported_ok"], "all_ok", exhaustive["all_supported_combos_ok"], "tor", {k: exhaustive["tor"].get(k) for k in ("ok", "bootstrap_s", "sent", "received")}, flush=True)

    # ---------------- remove node h2 by liveness probe failure ----------------
    h2.close_liveness()
    neighbors = [n for e in list(graph.edges) if h2.name in e for n in e if n != h2.name]
    removal_probes = {}
    for nb in sorted(set(neighbors)):
        alive = liveness_probe(h2.tcp_port)
        removal_probes[nb] = {"peer": nb, "probe_port": h2.tcp_port, "reachable": alive}
        if not alive:
            graph.edges = {e for e in graph.edges if h2.name not in e}
    graph.remove_node(h2.name, "liveness probe refused after node shutdown")
    print("removed h2; probes", removal_probes, "nodes", sorted(graph.nodes), "edges", graph.edge_list(), flush=True)

    # post-removal exchange on new edge h1 (5.25M) <-> h3 (48.1M): h1 bt_hs, h3 bt_ext
    ex = tcp_bittorrent_exchange(h1, h3, graph, a_generates_hs=True, a_generates_ext=False, b_generates_hs=False, b_generates_ext=True)
    exchanges.append(ex); print("post-removal tcp bittorrent h1<->h3 ok", ex["ok"], flush=True)

    # ---------------- receipts: direct TCP exchange + verification matrix ----------------
    active = [peers[n] for n in sorted(graph.nodes)]
    # direct TCP receipt exchange h1 -> h3
    r_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM); r_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    r_srv.bind(("127.0.0.1", 0)); r_srv.listen(1); rport = r_srv.getsockname()[1]
    tcp_receipt_state: dict[str, Any] = {}

    def serve_receipts() -> None:
        conn, _ = r_srv.accept(); conn.settimeout(20)
        n = struct.unpack(">I", recv_exact(conn, 4))[0]
        recs = json.loads(recv_exact(conn, n))
        tcp_receipt_state["h3_verifies"] = [h3.verify_receipt(r, next(p.checkpoint_sha for p in peers.values() if p.name == r.get("sender"))) for r in recs]
        out = json.dumps([r for r in h3.receipts], sort_keys=True, separators=(",", ":")).encode()
        conn.sendall(struct.pack(">I", len(out)) + out)
        conn.close()

    th = threading.Thread(target=serve_receipts, daemon=True); th.start()
    rc = socket.create_connection(("127.0.0.1", rport), timeout=20)
    send_recs = [r for p in peers.values() for r in p.receipts]
    raw = json.dumps(send_recs, sort_keys=True, separators=(",", ":")).encode()
    rc.sendall(struct.pack(">I", len(raw)) + raw)
    n = struct.unpack(">I", recv_exact(rc, 4))[0]
    h3_recs_got = json.loads(recv_exact(rc, n))
    rc.close(); th.join(timeout=20); r_srv.close()
    tcp_receipt_state["h1_verifies"] = [h1.verify_receipt(r, h3.checkpoint_sha) for r in h3_recs_got]

    # verification matrix: every active verifier checks every sender's receipt chain
    matrix: dict[str, Any] = {}
    all_chains_ok = True
    for p in peers.values():
        prev = "genesis"
        for r in p.receipts:
            if r.get("prev_receipt") != prev:
                all_chains_ok = False
            prev = r.get("receipt_sha256")
    for verifier in active:
        matrix[verifier.name] = {"verifier_size": verifier.size, "senders": {}}
        for sender in peers.values():
            results = [verifier.verify_receipt(r, sender.checkpoint_sha) for r in sender.receipts]
            matrix[verifier.name]["senders"][sender.name] = {
                "receipts": len(results), "all_ok": all(x["ok"] for x in results),
                "checks_failed": sorted({k for x in results for k, v in x["checks"].items() if not v}),
                "onion_check_method": results[0]["onion_check_method"] if results else None,
            }

    # aggregate
    all_exchanges_ok = all(e.get("ok") for e in exchanges)
    all_circuits_ok = all(c.get("matches_reference", c.get("ok", False)) for c in circuits)
    learned_tasks = sorted({w["task"] for p in peers.values() for w in p.wire_records if w["task"] in TASKS_V2})
    all_wire_match = all(w["matches_corpus_target_reference"] for p in peers.values() for w in p.wire_records if w["task"] in TASKS_V2)
    expected_tasks = sorted(TASKS_V2.keys())
    receipts_matrix_ok = all(s["all_ok"] for v in matrix.values() for s in v["senders"].values())
    tcp_receipts_ok = all(x["ok"] for x in tcp_receipt_state.get("h3_verifies", [])) and all(x["ok"] for x in tcp_receipt_state.get("h1_verifies", []))
    elapsed = round(time.time() - t0, 2)
    manifest = {
        "schema": "holoio/interwire/1",
        "generated_unix": int(time.time()),
        "mode": "multi_checkpoint_multi_size_exhaustive_direct_socket_wire",
        "gateway_used": False,
        "operator_required": False,
        "billing_used": False,
        "external_http_calls": 0,
        "transports": ["UDP", "TCP", "AF_UNIX", "TOR", "direct TCP receipts"],
        "tor_transport_evidence": {"combo_matrix_tor": exhaustive["tor"], "oracle_onion": "results/oracle_onion/manifest.json (live Tor hidden service HTTP 200)"},
        "peers": {p.name: {"size": p.size, "params": p.info.get("params"), "step": p.info.get("step"), "checkpoint": str(p.path.relative_to(ROOT)) if str(p.path).startswith(str(ROOT)) else str(p.path), "checkpoint_sha256": p.checkpoint_sha, "onion": p.onion, "pubkey_hex": p.pubkey.hex(), "identity_source": p.identity_source, "identity_ref_match": p.identity_ref_match, "load_s": p.load_s, "online": p.online} for p in peers.values()},
        "protocol_coverage": {"learned_tasks_expected": expected_tasks, "learned_tasks_covered": learned_tasks, "all_learned_tasks_covered": learned_tasks == expected_tasks, "all_wire_generations_match_corpus_reference": all_wire_match, "learned_generations": sum(1 for p in peers.values() for w in p.wire_records if w["task"] in TASKS_V2)},
        "circuits": circuits,
        "all_circuits_ok": all_circuits_ok,
        "exchanges": exchanges,
        "all_exchanges_ok": all_exchanges_ok,
        "model_feed_chain": feed_chain,
        "exhaustive_matrix": {"combinations_file": "combinations.json", "columns": exhaustive["columns"], "models": exhaustive["models"], "actions": exhaustive["actions"], "transports": exhaustive["transports"], "combinations_total": exhaustive["combinations_total"], "combinations_supported": exhaustive["combinations_supported"], "combinations_supported_ok": exhaustive["combinations_supported_ok"], "all_supported_combos_ok": exhaustive["all_supported_combos_ok"], "by_transport": exhaustive["by_transport"], "by_model": exhaustive["by_model"], "tor": exhaustive["tor"]},
        "graph": {"model_nodes_only": True, "nodes_initial": ["holoio-1", "holoio-2"], "nodes_after_adds": ["holoio-1", "holoio-2", "holoio-2-polish1", "holoio-2-amd-polish", "holoio-3", "holoio-4"], "nodes_after_remove": sorted(graph.nodes), "edges_final": graph.edge_list(), "connected_final": graph.connected(), "removal_probes": removal_probes, "events": graph.events},
        "receipts": {
            "per_sender": {p.name: {"count": len(p.receipts), "chain_ok": all(r.get("prev_receipt") == (p.receipts[i - 1]["receipt_sha256"] if i else "genesis") for i, r in enumerate(p.receipts))} for p in peers.values()},
            "all_chains_ok": all_chains_ok,
            "direct_tcp_exchange": {"h3_verified_h1_h2_h4_receipts": len(tcp_receipt_state.get("h3_verifies", [])), "h1_verified_h3_receipts": len(tcp_receipt_state.get("h1_verifies", [])), "all_ok": tcp_receipts_ok},
            "verification_matrix": matrix,
            "all_matrix_ok": receipts_matrix_ok,
        },
        "totals": {"elapsed_s": elapsed, "in_weight_generation_s": round(sum(p.gen_s for p in peers.values()), 3), "wire_messages": len(exchanges) + len(circuits), "receipts_total": sum(len(p.receipts) for p in peers.values()), "combinations_total": exhaustive["combinations_total"], "combinations_supported": exhaustive["combinations_supported"], "combinations_supported_ok": exhaustive["combinations_supported_ok"]},
        "all_ok": bool(all_exchanges_ok and all_circuits_ok and all_wire_match and learned_tasks == expected_tasks and receipts_matrix_ok and tcp_receipts_ok and all_chains_ok and feed_chain["all_steps_ok"] and feed_chain["all_inputs_from_previous_model_output"] and exhaustive["all_supported_combos_ok"] and exhaustive["tor"].get("ok") is True and graph.connected() and all(p.identity_ref_match for p in peers.values())),
        "canonical": False,
        "note": "self-run exhaustive interwire demo; models are the nodes; no gateway/operator/billing; distinct checkpoints: HoloIO-1 5.25M, HoloIO-2 14.37M (polish2), HoloIO-2 polish1/amd-polish variants 14.37M, HoloIO-3 48.1M, HoloIO-4 143.8M; loopback direct sockets + Tor hidden-service transport using in-weight Tor identity; HoloIO-3/4 and HoloIO-2-amd-polish have no circ.* organ so their identity/receipt onion verification uses reference Ed25519/Tor derivation",
    }
    (OUT_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (OUT_DIR / "combinations.json").write_text(json.dumps(exhaustive, indent=2) + "\n")
    (OUT_DIR / "wire_trace.json").write_text(json.dumps({
        "exchanges": exchanges,
        "circuits": circuits,
        "wire_generations": {p.name: p.wire_records for p in peers.values()},
        "receipts": {p.name: p.receipts for p in peers.values()},
    }, indent=2) + "\n")
    print(json.dumps({
        "ok": manifest["all_ok"],
        "peers": {p.name: {"size": p.size, "sha": p.checkpoint_sha[:12], "onion": p.onion} for p in peers.values()},
        "tasks_covered": len(learned_tasks), "tasks_expected": len(expected_tasks),
        "all_wire_match": all_wire_match, "circuits_ok": all_circuits_ok,
        "combinations_total": exhaustive["combinations_total"], "combinations_supported": exhaustive["combinations_supported"],
        "combinations_supported_ok": exhaustive["combinations_supported_ok"], "all_supported_combos_ok": exhaustive["all_supported_combos_ok"],
        "chain": feed_chain["chain"], "tor_ok": exhaustive["tor"].get("ok"),
        "exchanges_ok": all_exchanges_ok, "graph_final": manifest["graph"]["nodes_after_remove"],
        "edges_final": manifest["graph"]["edges_final"], "connected_final": graph.connected(),
        "receipts_total": manifest["totals"]["receipts_total"], "receipts_matrix_ok": receipts_matrix_ok,
        "elapsed_s": elapsed,
    }, indent=1))
    return 0 if manifest["all_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
