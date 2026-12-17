"""HOLOIO-2 compiled-lane v2 protocol/runtime verification on the 14.37M snapshot.

Verifies the four new protocol commands / learned LM tasks:
  CMD_DNS_Q(0x14), CMD_HTTP_REQ(0x15), CMD_HTTP_RESP(0x16), CMD_BT_EXT(0x17)

The snapshot (holoio2_snapshot.safetensors, corpus v2, dim=384, 8 layers,
ff=1024) is a learned-only checkpoint (no circ.*/holo.* organ tensors), so the
runtime is exercised through its graceful learned-only path.

Exact-match rates on the snapshot are reported honestly. Some v2 tasks are weak
on the unpolished snapshot (dns_q label-length prefixes, ctx key recall); those
tasks assert only low regression floors plus structural invariants, while the
strong tasks assert exactness. Use scripts/polish_v2.py to train the weak ones.

Writes machine-readable evidence to results/v2_unit_tests.json.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import time

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from holoio.model import load_checkpoint  # noqa: E402
from holoio.protocol import (  # noqa: E402
    CMD_DNS_Q, CMD_HTTP_REQ, CMD_HTTP_RESP, CMD_BT_EXT, CMD_NAMES,
    CMD_CTX, CMD_FRAME, CMD_ONION, CMD_INFO,
)
from holoio.runtime import HoloIO  # noqa: E402
from holoio.vocab import (  # noqa: E402
    TASKS_V2, TASK_NAMES, T_DNS_Q, T_HTTP_REQ, T_HTTP_RESP, T_BT_EXT, T_CTX, T_FRAME,
    VOCAB_SIZE,
)
from holoio.corpus import fixed_eval_set, make_example, target_for  # noqa: E402

CKPT = os.environ.get("HOLOIO2_CKPT", str(ROOT / "holoio2_snapshot.safetensors"))
# Keep xmemory persistence out of the repo working tree.
PERSIST = os.environ.get("HOLOIO2_PERSIST", "/tmp/holoio2_snapshot_test.safetensors")

RESULTS = {}


def section(name, fn):
    t0 = time.time()
    try:
        info = fn() or {}
        RESULTS[name] = {"pass": True, "elapsed_s": round(time.time() - t0, 2), **info}
        print(f"PASS {name} ({RESULTS[name]['elapsed_s']}s)")
    except Exception as e:  # noqa: BLE001
        import traceback
        RESULTS[name] = {"pass": False, "error": f"{type(e).__name__}: {e}",
                         "elapsed_s": round(time.time() - t0, 2)}
        print(f"FAIL {name}: {e}")
        traceback.print_exc()


def test_protocol_and_vocab():
    assert CMD_DNS_Q == 0x14 and CMD_HTTP_REQ == 0x15
    assert CMD_HTTP_RESP == 0x16 and CMD_BT_EXT == 0x17
    assert CMD_NAMES[CMD_DNS_Q] == "dns_q"
    assert CMD_NAMES[CMD_HTTP_REQ] == "http_req"
    assert CMD_NAMES[CMD_HTTP_RESP] == "http_resp"
    assert CMD_NAMES[CMD_BT_EXT] == "bt_ext"
    # no command id collisions among named commands
    ids = [CMD_DNS_Q, CMD_HTTP_REQ, CMD_HTTP_RESP, CMD_BT_EXT]
    assert len(set(CMD_NAMES)) == len(CMD_NAMES)
    assert all(isinstance(CMD_NAMES[cid], str) for cid in ids)
    for name in ["dns_q", "http_req", "http_resp", "bt_ext"]:
        assert name in TASKS_V2
        assert TASK_NAMES[TASKS_V2[name]] == name
    # reference target_for matches make_example for the v2 tasks
    rng = np.random.default_rng(4242)
    checked = 0
    for name in ["dns_q", "http_req", "http_resp", "bt_ext", "ctx", "frame"]:
        task = TASKS_V2[name]
        for _ in range(8):
            src, tgt = make_example(rng, task)
            assert target_for(task, src) == tgt, name
            checked += 1
    return {"cmd_ids": {"dns_q": CMD_DNS_Q, "http_req": CMD_HTTP_REQ,
                        "http_resp": CMD_HTTP_RESP, "bt_ext": CMD_BT_EXT},
            "reference_targets_checked": checked}


def test_snapshot_load_checkpoint():
    model, tensors, meta = load_checkpoint(CKPT)
    assert meta.get("corpus") == "v2", f"snapshot corpus metadata is {meta.get('corpus')!r}"
    cfg = json.loads(meta["config"])
    assert cfg["dim"] == 384 and cfg["n_layers"] == 8 and cfg["n_heads"] == 6
    assert cfg["ff_dim"] == 1024 and cfg["max_len"] == 176
    assert cfg["vocab_size"] == VOCAB_SIZE == 272
    assert model.nparams() == 14_371_200, model.nparams()
    assert len(tensors) == 75
    assert "circ.sha256.h0" not in tensors and "holo.codebook.re" not in tensors
    # forward pass shape check (import mlx lazily so test still reports cleanly)
    import mlx.core as mx
    logits = model(mx.array(np.array([[256, T_DNS_Q, 97, 46, 98, 258]], dtype=np.int32)))
    mx.eval(logits)
    assert tuple(logits.shape) == (1, 6, VOCAB_SIZE)
    return {"params": model.nparams(), "tensors": len(tensors), "config": cfg,
            "corpus": meta.get("corpus"), "step": meta.get("step"),
            "max_len": meta.get("max_len")}


def test_runtime_init_and_validation():
    rt = HoloIO(CKPT, persist_path=PERSIST)
    info = json.loads(rt.handle(CMD_INFO, b""))
    assert info["params"] == 14_371_200
    assert info["corpus"] == "v2"
    assert info["has_circuits"] is False and info["has_holo"] is False
    assert info["backend"] in ("mlx", "numpy")
    assert info["ram_slots"] == 1024 and info["ram_width"] == 32
    # compiled-circuit commands raise a clear error on a learned-only snapshot
    try:
        rt.handle(CMD_ONION, bytes(32))
        raise AssertionError("onion should fail without circ.* tensors")
    except ValueError as e:
        assert "circ" in str(e)
    # payload validation for new commands
    bad = [
        (CMD_DNS_Q, b""),
        (CMD_DNS_Q, b"." + b"a" * 64),
        (CMD_HTTP_REQ, b""),
        (CMD_HTTP_REQ, b"/" + b"a" * 41),
        (CMD_HTTP_RESP, b""),
        (CMD_HTTP_RESP, b"x" * 33),
        (CMD_BT_EXT, b"short"),
    ]
    for cmd, payload in bad:
        try:
            rt.handle(cmd, payload)
            raise AssertionError(f"{CMD_NAMES[cmd]} accepted invalid payload len={len(payload)}")
        except ValueError:
            pass
    # short in-distribution reference calls produce the expected bytes
    assert rt.handle(CMD_DNS_Q, b"example.com") == b"\x07example\x03com\x00"
    assert rt.handle(CMD_BT_EXT, bytes(range(20))) == b"d1:md11:ut_metadatai1ee1:p20:" + bytes(range(20)) + b"e"
    return {"info": info, "invalid_payloads_rejected": len(bad),
            "sanity_dns_q": "example.com -> \\x07example\\x03com\\x00"}


def test_v2_commands_on_snapshot():
    rt = HoloIO(CKPT, persist_path=PERSIST)
    names = ["dns_q", "http_req", "http_resp", "bt_ext", "ctx", "frame"]
    tasks = [TASKS_V2[n] for n in names]
    items = fixed_eval_set(3003, per_task=40, tasks=tasks)
    cmd_for = {"dns_q": CMD_DNS_Q, "http_req": CMD_HTTP_REQ, "http_resp": CMD_HTTP_RESP,
               "bt_ext": CMD_BT_EXT, "ctx": CMD_CTX, "frame": CMD_FRAME}
    stats = {n: {"ok": 0, "n": 0, "structural_ok": 0} for n in names}
    samples = {}
    t0 = time.time()
    for task, src, tgt in items:
        name = TASK_NAMES[task]
        out = rt.handle(cmd_for[name], src)
        s = stats[name]
        s["n"] += 1
        s["ok"] += int(out == tgt)
        # structural invariants independent of exact match
        if name == "dns_q":
            good = out.endswith(b"\x00") and len(out) == len(tgt)
        elif name == "http_req":
            good = out == b"GET " + src + b" HTTP/1.0\r\nHost: holoio.local\r\nUser-Agent: holoio-1\r\n\r\n"
        elif name == "http_resp":
            good = out == (b"HTTP/1.0 200 OK\r\nServer: holoio\r\n"
                           b"Content-Type: application/octet-stream\r\n\r\n" + src)
        elif name == "bt_ext":
            good = out == b"d1:md11:ut_metadatai1ee1:p20:" + src + b"e"
        else:
            good = len(out) == len(tgt)
        s["structural_ok"] += int(good)
        if out != tgt and name not in samples:
            samples[name] = {"src": src.hex(), "want": tgt.hex(), "got": out.hex()}
    elapsed = round(time.time() - t0, 2)
    per_task = {}
    for n in names:
        s = stats[n]
        per_task[n] = {"ok": s["ok"], "n": s["n"],
                       "exact_rate": round(s["ok"] / max(1, s["n"]), 4),
                       "structural_ok": s["structural_ok"]}
    # Honest regression floors: strong v2 tasks are exact; weak tasks on the
    # raw snapshot (dns_q, ctx) only need to stay above low floors here and are
    # reported verbatim. scripts/polish_v2.py targets them.
    assert per_task["http_req"]["ok"] >= 39, per_task["http_req"]
    assert per_task["http_resp"]["ok"] >= 39, per_task["http_resp"]
    assert per_task["bt_ext"]["ok"] >= 39, per_task["bt_ext"]
    assert per_task["frame"]["ok"] >= 38, per_task["frame"]
    assert per_task["dns_q"]["structural_ok"] >= 30, per_task["dns_q"]
    assert per_task["dns_q"]["ok"] >= 14, per_task["dns_q"]
    assert per_task["ctx"]["structural_ok"] >= 38, per_task["ctx"]
    assert per_task["ctx"]["ok"] >= 8, per_task["ctx"]
    total_ok = sum(v["ok"] for v in stats.values())
    total_n = sum(v["n"] for v in stats.values())
    return {"per_task": per_task, "overall_ok": total_ok, "overall_n": total_n,
            "overall_exact_rate": round(total_ok / max(1, total_n), 4),
            "elapsed_s": elapsed, "first_misses": samples,
            "note": "exact rates are greedy exact-match on fixed_eval_set(seed=3003, per_task=40)"}


def test_backend_parity_v2():
    mlx_rt = HoloIO(CKPT, persist_path=PERSIST, backend="mlx")
    np_rt = HoloIO(CKPT, persist_path=PERSIST, backend="numpy")
    cases = [
        (CMD_DNS_Q, b"example.com"),
        (CMD_HTTP_REQ, b"/index.html"),
        (CMD_HTTP_RESP, b"hello"),
        (CMD_BT_EXT, bytes(range(20))),
    ]
    parity = 0
    outs = {}
    for cmd, payload in cases:
        a = mlx_rt.handle(cmd, payload)
        b = np_rt.handle(cmd, payload)
        outs[CMD_NAMES[cmd]] = {"len": len(a), "equal": a == b}
        parity += int(a == b)
    assert parity == len(cases), outs
    return {"parity": f"{parity}/{len(cases)}", "cases": outs}


def test_daemon_v2_dispatch():
    from holoio.daemon import HoloDaemon
    rt = HoloIO(CKPT, persist_path=PERSIST)
    logp = tempfile.mktemp(prefix="holoio2_daemon_", suffix=".jsonl")
    d = HoloDaemon(rt, name="v2test", log_path=logp)
    cases = [
        (CMD_DNS_Q, b"example.com", b"\x07example\x03com\x00"),
        (CMD_HTTP_REQ, b"/index.html",
         b"GET /index.html HTTP/1.0\r\nHost: holoio.local\r\nUser-Agent: holoio-1\r\n\r\n"),
        (CMD_HTTP_RESP, b"hello",
         b"HTTP/1.0 200 OK\r\nServer: holoio\r\n"
         b"Content-Type: application/octet-stream\r\n\r\nhello"),
        (CMD_BT_EXT, bytes(range(20)),
         b"d1:md11:ut_metadatai1ee1:p20:" + bytes(range(20)) + b"e"),
    ]
    dispatched = {}
    for cmd, payload, expected in cases:
        status, out, ms, err = d.process(cmd, payload)
        assert status == 0 and err is None, (CMD_NAMES[cmd], status, err)
        assert out == expected, (CMD_NAMES[cmd], out.hex(), expected.hex())
        # daemon request-log hashing must work on learned-only checkpoint (cb is None)
        assert len(d._hash(payload)) == 32 and len(d._hash(out)) == 32
        dispatched[CMD_NAMES[cmd]] = {"status": status, "out_len": len(out), "ms": ms}
    # invalid payload still becomes an error body, not an exception
    status, out, _ms, err = d.process(CMD_BT_EXT, b"short")
    assert status == 1 and err is not None and out.startswith(b"error:")
    d.logf.close()
    try:
        os.remove(logp)
    except OSError:
        pass
    return {"dispatched": dispatched, "invalid_payload_status": status}


def main():
    section("protocol_and_vocab", test_protocol_and_vocab)
    section("snapshot_load_checkpoint", test_snapshot_load_checkpoint)
    section("runtime_init_and_validation", test_runtime_init_and_validation)
    section("v2_commands_on_snapshot", test_v2_commands_on_snapshot)
    section("backend_parity_v2", test_backend_parity_v2)
    section("daemon_v2_dispatch", test_daemon_v2_dispatch)
    passed = sum(1 for v in RESULTS.values() if v["pass"])
    summary = {"checkpoint": CKPT, "passed": passed, "total": len(RESULTS), "sections": RESULTS}
    outp = ROOT / "results" / "v2_unit_tests.json"
    outp.parent.mkdir(parents=True, exist_ok=True)
    outp.write_text(json.dumps(summary, indent=2))
    print(f"\nSUMMARY {passed}/{len(RESULTS)} sections passed -> {outp}")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
