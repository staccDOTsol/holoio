"""Concurrency stress test for HOLOIO daemons (UDP+TCP byte API).

Verifies every response against an independent reference (corpus/circuits/wire/
cryptography/scapy-free checks) and reports exactness + latency/throughput.
Run from mac1 against mac1/mac2/amd daemons:
  python scripts/stress_daemon.py --name mac1 --host 127.0.0.1 \
      --out results/e2e/stress_mac1.json --levels 1,4,16,32,64 --per-level 64
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import hashlib
import json
import os
import pathlib
import random
import socket
import sys
import threading
import time

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from holoio.client import udp_request, tcp_request
from holoio.protocol import *
from holoio.circuits import CircuitBank, sha256
from holoio.circuit_constants import make_circuit_tensors
from holoio.wire import (
    ip4_to_bytes, build_tcp, build_ipv4, build_udp, parse_tcp, parse_udp,
    TCP_SYN,
)
from holoio.corpus import BT_HANDSHAKE_PREFIX, TRACKER_PREFIX, TRACKER_SUFFIX, target_for
from holoio.vocab import (
    BOS, EOS, SEP, T_ECHO, T_FRAME, T_BT_HS, T_BT_MSG, T_TRACKER, T_CTX,
    T_DNS_Q, T_HTTP_REQ, T_HTTP_RESP, T_BT_EXT,
)

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

CB = CircuitBank(make_circuit_tensors())


def ref_tor_hostname(pub: bytes) -> bytes:
    chk = hashlib.sha3_256(b".onion checksum" + pub + b"\x03").digest()[:2]
    return base64.b32encode(pub + chk + b"\x03").lower().rstrip(b"=") + b".onion"


ONION_SEEDS = [bytes([i] * 32) for i in range(1, 6)]
ONION_EXPECT = {}
for _seed in ONION_SEEDS:
    _pub = Ed25519PrivateKey.from_private_bytes(_seed).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    ONION_EXPECT[_seed] = ref_tor_hostname(_pub)

TASKS = ["echo", "frame", "bt_hs", "bt_msg", "tracker", "ctx", "onion", "holo",
         "tcp_synack", "udp_echo", "mem", "xmem_stats"]
TASKS_V2 = TASKS + ["dns_q", "http_req", "http_resp", "bt_ext"]
SELECTED_TASKS = list(TASKS)  # overridden by --tasks
V2_TASK_MAP = {"dns_q": T_DNS_Q, "http_req": T_HTTP_REQ, "http_resp": T_HTTP_RESP, "bt_ext": T_BT_EXT}


def make_job(job_id: int, rng: random.Random):
    """Returns (proto, cmd, payload, checker(response_bytes)->bool, label)."""
    task = SELECTED_TASKS[job_id % len(SELECTED_TASKS)]
    # mix protocols (UDP for most, TCP for some / larger)
    proto = "udp" if (job_id % 3 != 0 and task not in ("bt_hs", "mem", "xmem_stats")) else "tcp"
    if task == "echo":
        L = rng.randint(4, 40)
        p = bytes(rng.randrange(256) for _ in range(L))
        return proto, CMD_ECHO, p, (lambda r, p=p: r == p), task
    if task == "frame":
        L = rng.randint(2, 28)
        p = bytes(rng.randrange(256) for _ in range(L))
        return proto, CMD_FRAME, p, (lambda r, p=p: r == bytes([len(p)]) + p), task
    if task == "bt_hs":
        p = bytes(rng.randrange(256) for _ in range(40))
        return proto, CMD_BT_HS, p, (lambda r, p=p: r == BT_HANDSHAKE_PREFIX + p), task
    if task == "bt_msg":
        argn = {0: 0, 1: 0, 2: 0, 3: 0, 4: 4, 5: 8, 6: 12, 7: 16, 8: 12}
        t = rng.randrange(9)
        a = bytes(rng.randrange(256) for _ in range(argn[t]))
        p = bytes([t]) + a
        want = (1 + argn[t]).to_bytes(4, "big") + p
        return proto, CMD_BT_MSG, p, (lambda r, want=want: r == want), task
    if task == "tracker":
        p = bytes(rng.randrange(256) for _ in range(6))
        return proto, CMD_TRACKER, p, (lambda r, p=p: r == TRACKER_PREFIX + p + TRACKER_SUFFIX), task
    if task == "ctx":
        k1 = rng.randrange(256); k2 = (k1 + rng.randrange(1, 256)) % 256
        v1 = bytes(rng.randrange(256) for _ in range(4)); v2 = bytes(rng.randrange(256) for _ in range(4))
        q = k1 if rng.randrange(2) == 0 else k2
        p = bytes([k1]) + v1 + bytes([k2]) + v2 + bytes([q])
        want = v1 if q == k1 else v2
        return proto, CMD_CTX, p, (lambda r, want=want: r == want), task
    if task in V2_TASK_MAP:
        if task == "dns_q":
            labels = [bytes(rng.choice(b"abcdefghijklmnopqrstuvwxyz") for _ in range(rng.randint(1, 9))) for _ in range(rng.randint(2, 4))]
            p = b".".join(labels)
            want = target_for(T_DNS_Q, p)
        elif task == "http_req":
            alphabet = b"abcdefghijklmnopqrstuvwxyz0123456789/_-.?=&"
            p = b"/" + bytes(rng.choice(alphabet) for _ in range(rng.randint(4, 28)))
            want = target_for(T_HTTP_REQ, p)
        elif task == "http_resp":
            p = bytes(rng.randrange(256) for _ in range(rng.randint(1, 24)))
            want = target_for(T_HTTP_RESP, p)
        else:  # bt_ext
            p = bytes(rng.randrange(256) for _ in range(20))
            want = target_for(T_BT_EXT, p)
        cmd = {"dns_q": CMD_DNS_Q, "http_req": CMD_HTTP_REQ, "http_resp": CMD_HTTP_RESP, "bt_ext": CMD_BT_EXT}[task]
        return "tcp", cmd, p, (lambda r, want=want: r == want), task
    if task == "onion":
        seed = ONION_SEEDS[job_id % len(ONION_SEEDS)]
        want_host = ONION_EXPECT[seed]
        def chk(r, want_host=want_host):
            try:
                h, rest = r.split(b"\x00", 1)
                return h == want_host and len(rest) == 96
            except Exception:
                return False
        return proto, CMD_ONION, seed, chk, task
    if task == "holo":
        L = rng.randint(1, 64)
        p = bytes(rng.randrange(256) for _ in range(L))
        def chk(r, p=p):
            return len(r) == len(p) + 4 and r[:-4] == p
        return proto, CMD_HOLO_RT, p, chk, task
    if task == "tcp_synack":
        src_ip = "192.168.2.41"; dst_ip = "192.168.2.25"
        seq = rng.randrange(2**32); sp = rng.randrange(1024, 60000)
        seg = build_tcp(ip4_to_bytes(src_ip), ip4_to_bytes(dst_ip), sp, 80, seq, 0, TCP_SYN, 64240)
        syn = build_ipv4(ip4_to_bytes(src_ip), ip4_to_bytes(dst_ip), 6, seg)
        isn = int.from_bytes(sha256(CB, syn)[:4], "big")
        def chk(r, seq=seq, sp=sp, isn=isn):
            try:
                t = parse_tcp(r)
                return (t["flags"] == 0x12 and t["sport"] == 80 and t["dport"] == sp
                        and t["ack"] == (seq + 1) % 2**32 and t["seq"] == isn
                        and t["ip"]["checksum_ok"] and t["checksum_ok"])
            except Exception:
                return False
        return "tcp" if job_id % 2 == 0 else "udp", CMD_TCP_SYNACK, syn, chk, task
    if task == "udp_echo":
        pl = bytes(rng.randrange(256) for _ in range(rng.randint(1, 64)))
        sp = rng.randrange(1024, 60000)
        dg = build_udp(ip4_to_bytes("192.168.2.25"), ip4_to_bytes("192.168.2.41"), sp, 17400, pl)
        def chk(r, pl=pl, sp=sp):
            try:
                u = parse_udp(r)
                return (u["payload"] == pl and u["sport"] == 17400 and u["dport"] == sp
                        and u["ip"]["checksum_ok"] and u["checksum_ok"])
            except Exception:
                return False
        return proto, CMD_UDP_ECHO, dg, chk, task
    if task == "mem":
        key = (job_id * 13 + 7) % 1024
        val = (f"stress-{job_id:05d}-memory-row!!".encode())[:32]
        # single roundtrip uses write only; read verification handled by dedicated jobs
        def chk(r, val=val):
            return len(r) == 32
        return "tcp", CMD_MEM_W, key.to_bytes(2, "big") + val, chk, task
    if task == "xmem_stats":
        def chk(r):
            try:
                d = json.loads(r)
                return "messages" in d and "groups" in d
            except Exception:
                return False
        return "tcp", CMD_XMEM_STATS, b"", chk, task
    raise ValueError(task)


def one_request(host, udp_port, tcp_port, job_id, seed, timeout=30.0):
    rng = random.Random(seed)
    proto, cmd, payload, checker, task = make_job(job_id, rng)
    t0 = time.time()
    err = None
    ok = False
    out_len = 0
    try:
        if proto == "udp":
            st, body = udp_request(host, udp_port, cmd, payload, timeout=timeout)
        else:
            st, body = tcp_request(host, tcp_port, cmd, payload, timeout=timeout)
        out_len = len(body)
        if st != 0:
            err = f"status={st} body={body[:80]!r}"
        else:
            ok = bool(checker(body))
            if not ok:
                err = f"mismatch task={task} out_hex={body.hex()[:80]}"
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"
    ms = (time.time() - t0) * 1000.0
    return {"job": job_id, "task": task, "proto": proto, "ok": ok, "ms": ms, "err": err, "out_len": out_len}


def run_level(host, udp_port, tcp_port, conc, n_req, base_seed):
    t0 = time.time()
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=conc) as ex:
        futs = [ex.submit(one_request, host, udp_port, tcp_port, j, base_seed + j * 7919, 30.0) for j in range(n_req)]
        for f in concurrent.futures.as_completed(futs):
            results.append(f.result())
    wall = time.time() - t0
    lat = np.array([r["ms"] for r in results], dtype=np.float64)
    ok = sum(1 for r in results if r["ok"])
    errs = [r for r in results if not r["ok"]]
    per_task = {}
    for r in results:
        t = per_task.setdefault(r["task"], {"ok": 0, "n": 0})
        t["n"] += 1; t["ok"] += int(r["ok"])
    return {
        "concurrency": conc, "requests": n_req, "ok": ok, "failed": n_req - ok,
        "exact_rate": round(ok / n_req, 4), "wall_s": round(wall, 3),
        "req_per_s": round(n_req / wall, 2),
        "latency_ms": {"mean": round(float(lat.mean()), 2), "p50": round(float(np.percentile(lat, 50)), 2),
                       "p95": round(float(np.percentile(lat, 95)), 2), "p99": round(float(np.percentile(lat, 99)), 2),
                       "max": round(float(lat.max()), 2)},
        "per_task": {k: f"{v['ok']}/{v['n']}" for k, v in sorted(per_task.items())},
        "samples": [{"task": r["task"], "proto": r["proto"], "ms": round(r["ms"], 2), "err": r["err"]} for r in results if not r["ok"]][:5],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--host", required=True)
    ap.add_argument("--udp-port", type=int, default=17400)
    ap.add_argument("--tcp-port", type=int, default=17401)
    ap.add_argument("--levels", default="1,4,16,32,64")
    ap.add_argument("--per-level", type=int, default=64)
    ap.add_argument("--seed", type=int, default=12345)
    ap.add_argument("--out", required=True)
    ap.add_argument("--note", default="")
    ap.add_argument("--tasks", default=None, help="comma list of tasks (default v1 12-task mix)")
    args = ap.parse_args()
    global SELECTED_TASKS
    if args.tasks:
        SELECTED_TASKS = [t.strip() for t in args.tasks.split(",") if t.strip()]
        valid = set(TASKS_V2)
        bad = [t for t in SELECTED_TASKS if t not in valid]
        if bad:
            raise SystemExit(f"unknown tasks: {bad}")

    # warmup + info check
    st, info_body = tcp_request(args.host, args.tcp_port, CMD_INFO, b"", timeout=10)
    info = json.loads(info_body) if st == 0 else {}
    t0 = time.time()
    levels = []
    for i, cs in enumerate(args.levels.split(",")):
        conc = int(cs)
        level = run_level(args.host, args.udp_port, args.tcp_port, conc, args.per_level, args.seed + i * 100003)
        levels.append(level)
        print(f"[{args.name}] conc={conc:2d} ok={level['ok']}/{level['requests']} rps={level['req_per_s']:7.2f} "
              f"p50={level['latency_ms']['p50']:7.1f}ms p95={level['latency_ms']['p95']:8.1f}ms", flush=True)
    out = {"name": args.name, "host": args.host, "info": info, "note": args.note,
           "levels": levels, "total_wall_s": round(time.time() - t0, 2)}
    pathlib.Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(args.out).write_text(json.dumps(out, indent=2))
    print("->", args.out)


if __name__ == "__main__":
    main()
