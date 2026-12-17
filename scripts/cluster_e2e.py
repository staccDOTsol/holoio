"""HOLOIO cluster end-to-end verifier (run on mac1; talks to daemons on all nodes).

Subcommands:
  main            full per-node protocol/byte/circuit/memory suite over real UDP/TCP
  persist-write   MEM_WP on one node (and hash local checkpoint before/after)
  mem-write       MEM_W (temp) or MEM_WP (persist) to one node
  mem-read        MEM_R/MEM_RP on listed nodes, check expected prefix
  tor-remote      fetch Tor v3 identity from a remote daemon, validate with real tor locally
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import pathlib
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from holoio.client import udp_request, tcp_request
from holoio.protocol import *
from holoio.circuits import CircuitBank, sha256
from holoio.circuit_constants import make_circuit_tensors
from holoio.wire import ip4_to_bytes, build_tcp, build_ipv4, build_udp, TCP_SYN

DEFAULT_HOSTS = "mac1=100.108.126.3,mac2=192.168.2.25,amd=100.116.59.23"


def load_hosts(s: str) -> dict:
    out = {}
    for item in s.split(","):
        k, v = item.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def ref_tor_hostname(pub: bytes) -> bytes:
    chk = hashlib.sha3_256(b".onion checksum" + pub + b"\x03").digest()[:2]
    return base64.b32encode(pub + chk + b"\x03").lower().rstrip(b"=") + b".onion"


def req(host, proto, cmd, payload, udp_port=17400, tcp_port=17401):
    t0 = time.time()
    if proto == "udp":
        st, body = udp_request(host, udp_port, cmd, payload)
    else:
        st, body = tcp_request(host, tcp_port, cmd, payload)
    return st, body, round((time.time() - t0) * 1000.0, 2)


def scapy_checksum_ok(raw_pkt: bytes, layers) -> bool:
    from scapy.all import IP, raw as scapy_raw
    p = IP(raw_pkt)
    for lyr in layers:
        if lyr in p:
            del p[lyr].chksum
    del p.chksum
    return bytes(p) == raw_pkt


def cmd_main(args):
    hosts = load_hosts(args.hosts)
    cb = CircuitBank(make_circuit_tensors())
    rng = random.Random(args.seed)
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    from scapy.all import IP, TCP, UDP

    report = {"ts": time.time(), "hosts": hosts, "nodes": {}, "latency_ms": {}}
    onion_by_seed = {}
    onion_seeds = [bytes(range(32)), bytes([(i * 17 + 3) % 256 for i in range(32)])]
    for idx, (name, host) in enumerate(hosts.items()):
        nrec = {"host": host, "checks": {}, "latency_ms": {}, "samples": {}}
        lat = nrec["latency_ms"]
        def do(proto, cmd, payload, key):
            st, body, ms = req(host, proto, cmd, payload)
            lat[key] = ms
            return st, body
        # info over UDP + TCP
        st, body = do("udp", CMD_INFO, b"", "udp_info")
        info_u = json.loads(body) if st == 0 else {}
        st, body = do("tcp", CMD_INFO, b"", "tcp_info")
        info_t = json.loads(body) if st == 0 else {}
        nrec["info"] = info_u
        nrec["checks"]["info_udp_tcp"] = (st == 0 and info_u.get("format") == "holoio-1" and info_t.get("name") == name)
        nrec["checks"]["backend_named"] = info_u.get("backend") in ("mlx", "numpy")
        # byte echo over UDP and TCP (learned base)
        echo_payloads = [b"holoio-bytes", bytes([0, 1, 2, 253, 254, 255]), b"bits n bytes 1234567890", b"A" * 24, bytes(range(32))]
        e_ok = 0
        for i, p in enumerate(echo_payloads):
            st, body = do("udp" if i % 2 == 0 else "tcp", CMD_ECHO, p, f"echo_{i}")
            e_ok += int(st == 0 and body == p)
        nrec["checks"]["echo_bytes"] = e_ok == len(echo_payloads)
        nrec["samples"]["echo"] = f"{e_ok}/{len(echo_payloads)}"
        # frame (length-prefixed)
        f_ok = 0
        for i, p in enumerate([b"abc123", bytes(range(16)), bytes(range(250, 256))]):
            st, body = do("tcp", CMD_FRAME, p, f"frame_{i}")
            f_ok += int(st == 0 and body == bytes([len(p)]) + p)
        nrec["checks"]["frame"] = f_ok == 3
        # BitTorrent handshake (learned) over TCP and UDP
        bt_ok = 0
        for i in range(2):
            ih = bytes(rng.randrange(256) for _ in range(40))
            st, body = do("tcp" if i == 0 else "udp", CMD_BT_HS, ih, f"bt_hs_{i}")
            bt_ok += int(st == 0 and body == b"\x13BitTorrent protocol" + b"\x00" * 8 + ih)
            if i == 0:
                nrec["samples"]["bt_handshake_hex"] = body.hex()
        nrec["checks"]["bittorrent_handshake"] = bt_ok == 2
        # BitTorrent peer wire messages (all 9 types)
        m_ok = 0; m_n = 0
        argn = {0: 0, 1: 0, 2: 0, 3: 0, 4: 4, 5: 8, 6: 12, 7: 16, 8: 12}
        for t in range(9):
            for k in range(2):
                a = bytes(rng.randrange(256) for _ in range(argn[t]))
                st, body = do("udp" if k == 0 else "tcp", CMD_BT_MSG, bytes([t]) + a, f"bt_msg_{t}_{k}")
                m_ok += int(st == 0 and body == (1 + argn[t]).to_bytes(4, "big") + bytes([t]) + a)
                m_n += 1
        nrec["checks"]["bittorrent_wire_messages"] = m_ok == m_n
        nrec["samples"]["bt_msg"] = f"{m_ok}/{m_n}"
        # bencoded tracker response
        t_ok = 0
        for i in range(2):
            peer = bytes(rng.randrange(256) for _ in range(6))
            st, body = do("tcp", CMD_TRACKER, peer, f"tracker_{i}")
            t_ok += int(st == 0 and body == b"d8:intervali1800e5:peers6:" + peer + b"e")
        nrec["checks"]["bencode_tracker"] = t_ok == 2
        # in-context temporary recall
        c_ok = 0
        for i in range(4):
            k1 = rng.randrange(256); k2 = (k1 + rng.randrange(1, 256)) % 256
            v1 = bytes(rng.randrange(256) for _ in range(4)); v2 = bytes(rng.randrange(256) for _ in range(4))
            q = k1 if i % 2 == 0 else k2
            st, body = do("udp", CMD_CTX, bytes([k1]) + v1 + bytes([k2]) + v2 + bytes([q]), f"ctx_{i}")
            c_ok += int(st == 0 and body == (v1 if q == k1 else v2))
        nrec["checks"]["ctx_temporary_recall"] = c_ok == 4
        # wire IPv4+TCP SYN -> SYN-ACK through model circuits, verified by scapy
        s_ok = 0
        for i in range(3):
            src_ip = "192.168.2.41"; dst_ip = "192.168.2.25"
            seq = rng.randrange(2**32); sp = rng.randrange(1024, 60000)
            seg = build_tcp(ip4_to_bytes(src_ip), ip4_to_bytes(dst_ip), sp, 80, seq, 0, TCP_SYN, 64240)
            syn = build_ipv4(ip4_to_bytes(src_ip), ip4_to_bytes(dst_ip), 6, seg)
            isn = int.from_bytes(sha256(cb, syn)[:4], "big")
            st, body = do("tcp" if i % 2 == 0 else "udp", CMD_TCP_SYNACK, syn, f"synack_{i}")
            try:
                a = IP(body)
                ok = (st == 0 and a[TCP].flags == "SA" and a[TCP].sport == 80 and a[TCP].dport == sp
                      and a[TCP].ack == (seq + 1) % 2**32 and a[TCP].seq == isn
                      and a.src == dst_ip and a.dst == src_ip
                      and scapy_checksum_ok(body, [TCP]))
            except Exception:
                ok = False
            s_ok += int(bool(ok))
            if i == 0:
                nrec["samples"]["tcp_synack_hex"] = body.hex()
        nrec["checks"]["tcp_synack_wire_scapy"] = s_ok == 3
        # wire IPv4+UDP echo through model circuits, verified by scapy
        u_ok = 0
        for i in range(3):
            pl = bytes(rng.randrange(256) for _ in range(rng.randrange(1, 60)))
            sp = rng.randrange(1024, 60000)
            dg = build_udp(ip4_to_bytes("192.168.2.25"), ip4_to_bytes("192.168.2.41"), sp, 17400, pl)
            st, body = do("tcp" if i % 2 == 0 else "udp", CMD_UDP_ECHO, dg, f"udp_echo_{i}")
            try:
                u = IP(body)
                ok = (st == 0 and bytes(u[UDP].payload) == pl and u[UDP].sport == 17400
                      and u[UDP].dport == sp and u.src == "192.168.2.41" and u.dst == "192.168.2.25"
                      and scapy_checksum_ok(body, [UDP]))
            except Exception:
                ok = False
            u_ok += int(bool(ok))
            if i == 0:
                nrec["samples"]["udp_echo_wire_hex"] = body.hex()
        nrec["checks"]["udp_echo_wire_scapy"] = u_ok == 3
        # Tor v3 onion identity derived by model circuits, verified by reference crypto
        o_ok = 0
        for i in range(2):
            seed = onion_seeds[i]
            st, body = do("tcp" if i == 0 else "udp", CMD_ONION, seed, f"onion_{i}")
            try:
                host_out, rest = body.split(b"\x00", 1)
                pub, expanded = rest[:32], rest[32:]
                ref_pub = Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
                ok = (st == 0 and pub == ref_pub and host_out == ref_tor_hostname(ref_pub)
                      and len(host_out) == 62 and expanded == bytes.fromhex("")) or None
                ok = (st == 0 and pub == ref_pub and host_out == ref_tor_hostname(ref_pub) and len(host_out) == 62 and len(expanded) == 64)
                st2, pub_host = do("udp", CMD_ONION_PUB, ref_pub, f"onion_pub_{i}")
                ok = ok and st2 == 0 and pub_host == host_out
                onion_by_seed.setdefault(seed.hex(), {})[name] = host_out.decode()
            except Exception:
                ok = False
            o_ok += int(bool(ok))
            if i == 0:
                nrec["samples"]["onion_hostname"] = (host_out.decode() if st == 0 else "")
                nrec["samples"]["onion_seed_hex"] = seed.hex()
        nrec["checks"]["tor_v3_onion_circuit"] = o_ok == 2
        # FHRR hologram exact byte roundtrip over UDP and TCP
        h_ok = 0; scores = []
        for L in [1, 8, 16, 32, 48, 64]:
            d = bytes(rng.randrange(256) for _ in range(L))
            st, body = do("udp" if L % 16 else "tcp", CMD_HOLO_RT, d, f"holo_{L}")
            ok = st == 0 and body[:-4] == d
            if st == 0 and len(body) >= 4:
                scores.append(struct.unpack(">f", body[-4:])[0])
            h_ok += int(ok)
        nrec["checks"]["holo_roundtrip_udp_tcp"] = h_ok == 6
        nrec["samples"]["holo_min_score"] = round(min(scores), 4) if scores else None
        # temporary DeltaRAM write/read/overwrite on this node
        key = 200 + idx; key2 = 300 + idx
        val = f"temp-{name}-value-000000000000".encode()[:32]
        val2 = f"OVER-{name}-new-value-0000000000".encode()[:32]
        v2 = f"neighbor-{name}-000000000000000000".encode()[:32]
        st, prev = do("tcp", CMD_MEM_W, key.to_bytes(2, "big") + val, "mem_w")
        st, got = do("tcp", CMD_MEM_R, key.to_bytes(2, "big"), "mem_r")
        st, prev2 = do("tcp", CMD_MEM_W, key.to_bytes(2, "big") + val2, "mem_overwrite")
        st, got2 = do("tcp", CMD_MEM_R, key.to_bytes(2, "big"), "mem_r2")
        do("tcp", CMD_MEM_W, key2.to_bytes(2, "big") + v2, "mem_w_neighbor")
        st, neigh = do("tcp", CMD_MEM_R, key2.to_bytes(2, "big"), "mem_r_neighbor")
        pad = lambda b: b + b"\x00" * (32 - len(b))
        nrec["checks"]["delta_ram_temp_rw_overwrite"] = (got == pad(val) and prev2 == pad(val) and got2 == pad(val2) and neigh == pad(v2))
        nrec["mem_temp"] = {"key": key, "key2": key2}
        nrec["checks_passed"] = f"{sum(1 for v in nrec['checks'].values() if v)}/{len(nrec['checks'])}"
        nrec["all_ok"] = all(nrec["checks"].values())
        report["nodes"][name] = nrec
        report["latency_ms"][name] = lat
    # cross-node consistency: onion hostnames identical across all nodes
    consistent = all(len(v) == len(hosts) and len(set(v.values())) == 1 for v in onion_by_seed.values())
    report["cross_node_onion_consistent"] = consistent
    report["all_nodes_ok"] = all(n["all_ok"] for n in report["nodes"].values()) and consistent
    outp = pathlib.Path(args.out)
    outp.parent.mkdir(parents=True, exist_ok=True)
    outp.write_text(json.dumps(report, indent=2))
    for name, nrec in report["nodes"].items():
        print(f"{name:5s} {nrec['checks_passed']} all_ok={nrec['all_ok']} backend={nrec['info'].get('backend')} step={nrec['info'].get('step')}")
        for k, v in nrec["checks"].items():
            if not v:
                print("   FAIL", k)
    print("cross_node_onion_consistent:", consistent, "| ALL_OK:", report["all_nodes_ok"], "->", outp)
    return 0 if report["all_nodes_ok"] else 1


def cmd_mem(args):
    hosts = load_hosts(args.hosts)
    cmd = {"mem_w": CMD_MEM_W, "mem_r": CMD_MEM_R, "mem_wp": CMD_MEM_WP, "mem_rp": CMD_MEM_RP}[args.action]
    out = {"ts": time.time(), "action": args.action, "key": args.key, "checks": {}, "results": {}}
    if args.action in ("mem_w", "mem_wp"):
        host = hosts[args.node]
        if args.action == "mem_wp" and args.local_checkpoint and os.path.exists(args.local_checkpoint):
            out["checkpoint_sha256_before"] = hashlib.sha256(pathlib.Path(args.local_checkpoint).read_bytes()).hexdigest()
        st, body, ms = req(host, args.proto, cmd, args.key.to_bytes(2, "big") + args.value.encode())
        out["results"]["write"] = {"status": st, "prev_hex": body.hex(), "ms": ms}
        if args.action == "mem_wp" and args.local_checkpoint and os.path.exists(args.local_checkpoint):
            out["checkpoint_sha256_after"] = hashlib.sha256(pathlib.Path(args.local_checkpoint).read_bytes()).hexdigest()
            out["checkpoint_changed"] = out["checkpoint_sha256_before"] != out["checkpoint_sha256_after"]
        if args.verify_read:
            read_cmd = CMD_MEM_R if args.action == "mem_w" else CMD_MEM_RP
            st, body, ms = req(host, args.proto, read_cmd, args.key.to_bytes(2, "big"))
            pad = args.value.encode() + b"\x00" * (32 - len(args.value))
            out["results"]["read_after"] = {"status": st, "value_hex": body.hex(), "ms": ms,
                                            "matches": body[:len(args.value)] == args.value.encode()}
            out["checks"]["write_read_matches"] = out["results"]["read_after"]["matches"]
    else:
        for name in args.nodes.split(","):
            host = hosts[name.strip()]
            st, body, ms = req(host, args.proto, cmd, args.key.to_bytes(2, "big"))
            expect = args.expect.encode() if args.expect is not None else None
            matches = (body[:len(expect)] == expect) if expect is not None else None
            out["results"][name.strip()] = {"status": st, "value_hex": body.hex(), "value_text": body.rstrip(b"\x00").decode(errors="replace"),
                                            "ms": ms, "matches_expect": matches}
            if expect is not None:
                out["checks"][name.strip()] = matches
    outp = pathlib.Path(args.out); outp.parent.mkdir(parents=True, exist_ok=True)
    outp.write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))
    return 0


def cmd_tor_remote(args):
    hosts = load_hosts(args.hosts)
    seed = bytes.fromhex(args.seed)
    st, body, ms = req(hosts[args.source], "tcp", CMD_ONION, seed)
    assert st == 0, f"CMD_ONION failed status {st}: {body[:200]}"
    hostname, rest = body.split(b"\x00", 1)
    pub, expanded = rest[:32], rest[32:]
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="holoio_remote_tor_"))
    hsdir = tmp / "hs"; hsdir.mkdir(mode=0o700); os.chmod(hsdir, 0o700)
    (hsdir / "hs_ed25519_secret_key").write_bytes(b"== ed25519v1-secret: type0 ==\x00\x00\x00" + expanded)
    (hsdir / "hs_ed25519_public_key").write_bytes(b"== ed25519v1-public: type0 ==\x00\x00\x00" + pub)
    os.chmod(hsdir / "hs_ed25519_secret_key", 0o600); os.chmod(hsdir / "hs_ed25519_public_key", 0o600)
    rc = tmp / "torrc"
    rc.write_text(f"SocksPort 0\nDisableNetwork 1\nDataDirectory {tmp/'data'}\nHiddenServiceDir {hsdir}\nHiddenServicePort 80 127.0.0.1:{args.hidden_port}\nLog notice stdout\n")
    tor_bin = shutil.which("tor")
    p = subprocess.Popen([tor_bin, "-f", str(rc)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    tor_hostname = None
    deadline = time.time() + 10
    while time.time() < deadline:
        if (hsdir / "hostname").exists():
            tor_hostname = (hsdir / "hostname").read_text().strip().encode()
            break
        time.sleep(0.25)
    p.terminate()
    try:
        out_log, _ = p.communicate(timeout=4)
    except Exception:
        p.kill(); out_log, _ = p.communicate()
    accepted = tor_hostname == hostname
    res = {"ts": time.time(), "source_node": args.source, "source_host": hosts[args.source],
           "seed_hex": args.seed, "circuit_hostname": hostname.decode(), "pubkey_hex": pub.hex(),
           "tor_written_hostname": tor_hostname.decode() if tor_hostname else None,
           "accepted_by_real_tor": accepted, "node_ms": ms, "tor_log_tail": out_log.splitlines()[-4:]}
    outp = pathlib.Path(args.out); outp.parent.mkdir(parents=True, exist_ok=True)
    outp.write_text(json.dumps(res, indent=2))
    print(json.dumps(res, indent=2))
    return 0 if accepted else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hosts", default=DEFAULT_HOSTS)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("main"); p.add_argument("--out", default="results/e2e/cluster_main.json"); p.add_argument("--seed", type=int, default=20261216)
    for act in ["mem_w", "mem_wp", "mem_r", "mem_rp"]:
        p = sub.add_parser(act.split("_")[0] + "-" + act.split("_")[1] + ("-write" if act.endswith("_w") or act.endswith("_wp") else "-read") if False else "mem-" + act)
    # explicit subcommands for clarity
    p = sub.add_parser("persist-write")
    p.add_argument("--node", default="mac1"); p.add_argument("--key", type=int, default=42)
    p.add_argument("--value", required=True); p.add_argument("--proto", default="tcp")
    p.add_argument("--local-checkpoint", default=str(ROOT / "results" / "holoio-1.safetensors"))
    p.add_argument("--out", default="results/e2e/persist_write.json"); p.add_argument("--verify-read", action="store_true", default=True)
    p = sub.add_parser("temp-write")
    p.add_argument("--node", default="mac2"); p.add_argument("--key", type=int, default=51)
    p.add_argument("--value", required=True); p.add_argument("--proto", default="tcp")
    p.add_argument("--out", default="results/e2e/temp_write.json"); p.add_argument("--verify-read", action="store_true", default=True)
    p = sub.add_parser("mem-read")
    p.add_argument("--cmd", dest="mem_cmd", choices=["mem_r", "mem_rp"], default="mem_rp")
    p.add_argument("--nodes", default="mac1,mac2,amd"); p.add_argument("--key", type=int, required=True)
    p.add_argument("--expect", default=None); p.add_argument("--proto", default="tcp")
    p.add_argument("--out", default="results/e2e/mem_read.json")
    p = sub.add_parser("tor-remote")
    p.add_argument("--source", default="amd"); p.add_argument("--seed", default="00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff")
    p.add_argument("--hidden-port", type=int, default=17401)
    p.add_argument("--out", default="results/e2e/tor_remote.json")
    args = ap.parse_args()
    if args.cmd == "main":
        return cmd_main(args)
    if args.cmd == "persist-write":
        args.action = "mem_wp"; return cmd_mem(args)
    if args.cmd == "temp-write":
        args.action = "mem_w"; args.local_checkpoint = None; return cmd_mem(args)
    if args.cmd == "mem-read":
        args.action = args.mem_cmd; return cmd_mem(args)
    if args.cmd == "tor-remote":
        return cmd_tor_remote(args)
    ap.error("unknown command")


if __name__ == "__main__":
    sys.exit(main())
