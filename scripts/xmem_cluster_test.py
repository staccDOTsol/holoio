"""xMemory daemon / persistence / state-sync end-to-end test.

Starts a real HOLOIO daemon subprocess in this worker directory using
model.safetensors on ports 17500 (UDP) / 17501 (TCP). Over TCP:
  * CMD_XMEM_ADD ingests a short evolving conversation (states, update,
    stale echo, details, preference)
  * CMD_XMEM_QUERY checks state / detail / abstention / top-down expansion
    answers, context and prompt tokens
  * CMD_XMEM_STATS checks the decoupled/aggregated hierarchy
Then the daemon's ``.xmem.json`` state file is copied to a second, freshly
constructed HoloIO runtime instance and every query must return the identical
JSON result (and byte-identical response body).

Evidence is written to results/e2e/xmem_cluster.json.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from holoio.client import tcp_request
from holoio.protocol import CMD_INFO, CMD_XMEM_ADD, CMD_XMEM_QUERY, CMD_XMEM_STATS
from holoio.runtime import HoloIO
from holoio.xmemory import approx_tokens
from holoio import xmem_receipt as xr

MODEL = ROOT / "model.safetensors"
UDP_PORT = 17500
TCP_PORT = 17501
HOST = "127.0.0.1"
STATE_DIR = ROOT / "results" / "e2e" / "xmem_cluster_state"
NODE_A_BASE = STATE_DIR / "node_a"          # xmem state -> node_a.xmem.json
NODE_B_BASE = STATE_DIR / "node_b"          # xmem state -> node_b.xmem.json
NODE_A_XMEM = pathlib.Path(str(NODE_A_BASE) + ".xmem.json")
NODE_B_XMEM = pathlib.Path(str(NODE_B_BASE) + ".xmem.json")
LOG = ROOT / "results" / "e2e" / "xmem_cluster_daemon.jsonl"
OUT = ROOT / "results" / "e2e" / "xmem_cluster.json"

CONVERSATION = [
    "Alice's coffee order is flat white.",
    "The weather in the office is sunny today.",
    "Alice's coffee order changed to oat latte.",
    "Alice's coffee order is flat white.",
    "Detail: Alice's passcode is 4821.",
    "Bob lives in Toronto.",
    "Alice prefers oat milk.",
    "Bob's project is Atlas.",
    "Detail: Bob's seat is 12B.",
]

QUERIES = [
    {"name": "state", "question": "What is Alice's current coffee order?",
     "expected_answer": "oat latte", "expected_tokens": 11,
     "expect_abstain": False, "expect_expanded": False, "min_confidence": 0.9,
     "context_exact": "current Alice's coffee order is oat latte",
     "forbid_context": ["flat white"]},
    {"name": "detail", "question": "What is Alice's passcode?",
     "expected_answer": "4821", "expected_tokens": 19,
     "expect_abstain": False, "expect_expanded": False, "min_confidence": 0.8,
     "context_contains": ["detail: Alice's passcode is 4821", "4821"],
     "forbid_context": ["flat white"]},
    {"name": "abstention", "question": "What is Alice's blood type?",
     "expected_answer": "UNKNOWN", "expected_tokens": 0,
     "expect_abstain": True, "expect_expanded": False, "max_confidence": 0.0,
     "context_exact": ""},
    {"name": "topdown_expansion", "question": "Where does Bob live now?",
     "expected_answer": "Toronto", "expected_tokens": 41,
     "expect_abstain": False, "expect_expanded": True, "min_confidence": 0.7,
     "context_contains": ["Toronto", "Bob lives in Toronto."],
     "min_expanded_messages": 1},
]


def extract_answer(name: str, context: str) -> str:
    """Deterministic extractive reader for the short cluster conversation."""
    if name == "state":
        m = re.search(r"current Alice's coffee order is ([^\n]+)", context)
        return m.group(1).strip() if m else "UNKNOWN"
    if name == "detail":
        m = re.search(r"Alice's passcode is (\d+)", context)
        return m.group(1).strip() if m else "UNKNOWN"
    if name == "abstention":
        return "UNKNOWN" if not context.strip() else context.strip()
    if name == "topdown_expansion":
        m = re.search(r"(?:current Bob's location is|Bob lives in) ([^\n.]+)", context)
        return m.group(1).strip() if m else "UNKNOWN"
    return "UNKNOWN"


def wait_for_daemon(proc: subprocess.Popen, timeout: float = 25.0) -> dict:
    deadline = time.time() + timeout
    last_err = None
    while time.time() < deadline:
        if proc.poll() is not None:
            out = ""
            try:
                out, _ = proc.communicate(timeout=2)
            except Exception:
                pass
            raise RuntimeError(f"daemon exited early rc={proc.returncode}: {out[-2000:]}")
        try:
            st, body = tcp_request(HOST, TCP_PORT, CMD_INFO, b"", timeout=1.0)
            if st == 0:
                return json.loads(body)
        except Exception as e:  # noqa: BLE001 - daemon not listening yet
            last_err = e
        time.sleep(0.15)
    raise RuntimeError(f"daemon did not become ready on {HOST}:{TCP_PORT}: {last_err}")


def check_query(rec: dict, q: dict) -> dict:
    ctx = rec["context"]
    answer = extract_answer(q["name"], ctx)
    checks = {
        "answer_matches": answer == q["expected_answer"],
        "tokens_match_expected": rec["tokens"] == q["expected_tokens"],
        "tokens_match_context": rec["tokens"] == (approx_tokens(ctx) if ctx else 0),
        "abstain_matches": bool(rec["abstain"]) == q["expect_abstain"],
        "expanded_matches": bool(rec["expanded"]) == q["expect_expanded"],
    }
    if "context_exact" in q:
        checks["context_exact"] = ctx == q["context_exact"]
    if "context_contains" in q:
        checks["context_contains"] = all(s in ctx for s in q["context_contains"])
    if "forbid_context" in q:
        checks["context_forbidden_absent"] = all(s not in ctx for s in q["forbid_context"])
    if "min_confidence" in q:
        checks["confidence_ok"] = rec["confidence"] >= q["min_confidence"]
    if "max_confidence" in q:
        checks["confidence_ok"] = rec["confidence"] <= q["max_confidence"]
    if "min_expanded_messages" in q:
        checks["expanded_messages_ok"] = len(rec.get("expanded_messages", [])) >= q["min_expanded_messages"]
    return {"answer_extracted": answer, "checks": checks, "all_ok": all(checks.values())}


def summarize_log(path: pathlib.Path) -> dict:
    if not path.exists():
        return {"exists": False}
    entries = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except Exception:
            pass
    cmds = {}
    for e in entries:
        cmds[e.get("cmd", "?")] = cmds.get(e.get("cmd", "?"), 0) + 1
    errors = [e for e in entries if e.get("status") != 0 or e.get("err")]
    return {"exists": True, "entries": len(entries), "errors": len(errors),
            "commands": cmds, "all_status_ok": len(errors) == 0}


def main() -> int:
    report = {
        "ts": time.time(),
        "ok": False,
        "host": HOST,
        "ports": {"udp": UDP_PORT, "tcp": TCP_PORT},
        "checkpoint": "model.safetensors",
        "transport": "tcp",
        "conversation": CONVERSATION,
        "state_files": {
            "node_a": str(NODE_A_XMEM.relative_to(ROOT)),
            "node_b": str(NODE_B_XMEM.relative_to(ROOT)),
        },
        "ingest": [],
        "stats": None,
        "queries": {},
        "persistence_copy": {},
        "second_runtime": {},
        "daemon_log": {},
    }
    # fresh run artifacts (idempotent re-runs)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    for p in (NODE_A_XMEM, NODE_B_XMEM, LOG):
        if p.exists():
            p.unlink()

    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    cmd = [
        sys.executable, "-m", "holoio.daemon",
        "--checkpoint", str(MODEL),
        "--persist", str(NODE_A_BASE),
        "--udp-port", str(UDP_PORT),
        "--tcp-port", str(TCP_PORT),
        "--name", "xmem_node_a",
        "--log", str(LOG),
    ]
    report["daemon_cmd"] = [str(MODEL.relative_to(ROOT)) if x == str(MODEL) else x for x in cmd]
    report["cwd"] = str(ROOT)
    proc = None
    daemon_stdout = ""
    try:
        proc = subprocess.Popen(
            cmd, cwd=str(ROOT), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        info = wait_for_daemon(proc)
        report["daemon_info"] = info
        assert info.get("name") == "xmem_node_a" and info.get("format") == "holoio-1", info

        # ---- ingest over TCP using CMD_XMEM_ADD ----
        for text in CONVERSATION:
            t0 = time.time()
            st, body = tcp_request(HOST, TCP_PORT, CMD_XMEM_ADD, text.encode("utf-8"))
            ms = round((time.time() - t0) * 1000.0, 2)
            assert st == 0, f"xmem_add failed for {text!r}: {body[:200]!r}"
            rec = json.loads(body)
            assert rec["message_id"] and rec["event_id"] and rec["components"], rec
            report["ingest"].append({
                "text": text, "status": st, "latency_ms": ms,
                "message_id": rec["message_id"], "event_id": rec["event_id"],
                "components": rec["components"], "stats": rec["stats"],
            })

        # ---- hierarchy stats over TCP ----
        st, body = tcp_request(HOST, TCP_PORT, CMD_XMEM_STATS, b"")
        assert st == 0, f"xmem_stats failed: {body[:200]!r}"
        stats = json.loads(body)
        assert stats["messages"] == 9 and stats["components_total"] == 9, stats
        assert stats["components_active"] == 7 and stats["components_superseded"] == 2, stats
        assert stats["by_kind"] == {"fact": 2, "update": 1, "preference": 1, "detail": 3}, stats
        assert stats["groups"] == 3 and stats["events"] >= 1, stats
        assert stats["persist_path"] == str(NODE_A_XMEM), stats
        report["stats"] = stats
        daemon_stats_core = {k: v for k, v in stats.items() if k != "persist_path"}

        # ---- queries over TCP: state / detail / abstention / top-down expansion ----
        query_bodies = {}
        query_records = {}
        for q in QUERIES:
            t0 = time.time()
            st, body = tcp_request(HOST, TCP_PORT, CMD_XMEM_QUERY, q["question"].encode("utf-8"))
            ms = round((time.time() - t0) * 1000.0, 2)
            assert st == 0, f"xmem_query failed for {q['question']!r}: {body[:200]!r}"
            rec = json.loads(body)
            verdict = check_query(rec, q)
            record = {
                "question": q["question"], "status": st, "latency_ms": ms,
                "answer_extracted": verdict["answer_extracted"],
                "checks": verdict["checks"], "all_ok": verdict["all_ok"],
                "result": rec,
            }
            report["queries"][q["name"]] = record
            query_bodies[q["question"]] = body
            query_records[q["question"]] = rec
            assert verdict["all_ok"], (
                f"query {q['name']!r} ({q['question']!r}) failed: "
                f"extracted={verdict['answer_extracted']!r} checks={verdict['checks']} "
                f"context={rec['context']!r} tokens={rec['tokens']} "
                f"confidence={rec['confidence']} abstain={rec['abstain']} expanded={rec['expanded']}"
            )

        # ---- SPEC receipt + qwg/cairn/1 bridge over the live daemon results ----
        SLOT = 350000123
        manifest = {"slot": SLOT, "f": "holo-f/1", "canonical": False,
                    "source": "local-daemon-xmem-cluster"}
        task = xr.derive_task_hash({"kind": "xmem_cluster_task", "conversation": CONVERSATION})
        prev = xr.sha256_hex(b"xmem-cluster-task-root")
        receipts = {}
        for q in QUERIES:
            qtext = q["question"]
            rec = query_records[qtext]
            expected = None if q["expect_abstain"] else q["expected_answer"]
            ver = xr.verify_xmem_result(rec, expected_answer=expected)
            receipt = xr.xmem_receipt(rec, slot=SLOT, payment={"method": "free"}, manifest=manifest)
            ev = xr.xmem_evidence(rec, task=task, prev=prev, slot=SLOT, score=1.0,
                                  eval_set=xr.XMEM_SCHEMA_EVAL_SET,
                                  worker_key="xmem_node_a", verifier_key="xmem_verifier",
                                  staked=True, payment={"method": "free"}, manifest=manifest)
            body_ok = receipt["body"] == xr.sha256_hex(xr.canonical_json(xr.result_payload(rec)))
            ok = bool(ver["status"] == "verified" and body_ok and receipt["slot"] == SLOT
                      and receipt["manifest"] == manifest and ev["all_checks"])
            receipts[q["name"]] = {
                "question": qtext, "verification": ver, "receipt": receipt,
                "result_cairn": ev["result_cairn"], "verify_cairn": ev["verify_cairn"],
                "cairn_checks": ev["checks"], "all_checks": ok,
            }
            assert ok, f"receipt/cairn bridge failed for {q['name']}: {ver} {ev['checks']}"
        report["manifest"] = manifest
        report["receipt_schema"] = {"version": xr.RECEIPT_VERSION,
                                    "fields": ["payment", "verification", "slot", "body", "f", "manifest"]}
        report["cairns"] = receipts
        report["receipts_all_ok"] = all(v["all_checks"] for v in receipts.values())

        # ---- copy the .xmem.json state file to a second runtime instance ----
        assert NODE_A_XMEM.exists(), f"missing state file {NODE_A_XMEM}"
        state_bytes = NODE_A_XMEM.read_bytes()
        sha_a = hashlib.sha256(state_bytes).hexdigest()
        shutil.copyfile(NODE_A_XMEM, NODE_B_XMEM)
        sha_b = hashlib.sha256(NODE_B_XMEM.read_bytes()).hexdigest()
        assert sha_a == sha_b and NODE_B_XMEM.stat().st_size == len(state_bytes)
        report["persistence_copy"] = {
            "source": str(NODE_A_XMEM.relative_to(ROOT)),
            "dest": str(NODE_B_XMEM.relative_to(ROOT)),
            "bytes": len(state_bytes), "sha256": sha_a,
            "copy_sha256_equal": sha_a == sha_b,
        }
        # Let the daemon thread flush the final request log line before terminate.
        expected_log = 1 + len(CONVERSATION) + 1 + len(QUERIES)
        report["expected_daemon_requests"] = expected_log
        deadline = time.time() + 3.0
        while time.time() < deadline:
            if LOG.exists() and len([l for l in LOG.read_text().splitlines() if l.strip()]) >= expected_log:
                break
            time.sleep(0.02)
    finally:
        if proc is not None:
            if proc.poll() is None:
                proc.terminate()
            try:
                daemon_stdout, _ = proc.communicate(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    daemon_stdout, _ = proc.communicate(timeout=2)
                except Exception:
                    daemon_stdout = ""
            report["daemon_returncode"] = proc.returncode
            report["daemon_stdout_tail"] = (daemon_stdout or "")[-2000:]
        report["daemon_log"] = summarize_log(LOG)
        report["daemon_log"]["expected_requests"] = report.get("expected_daemon_requests")
        report["daemon_log"]["all_requests_logged"] = (
            report["daemon_log"].get("entries", 0) >= (report.get("expected_daemon_requests") or 0)
        )

    # ---- second runtime instance loaded from the copied state (daemon stopped) ----
    if report["persistence_copy"].get("copy_sha256_equal"):
        rt_b = HoloIO(str(MODEL), persist_path=str(NODE_B_BASE), name="xmem_node_b")
        assert rt_b.xmem_path == str(NODE_B_XMEM), (rt_b.xmem_path, str(NODE_B_XMEM))
        stats_b = rt_b.xmem.stats()
        assert stats_b == daemon_stats_core, (stats_b, daemon_stats_core)
        rt_b_queries = {}
        for q in QUERIES:
            qtext = q["question"]
            body_b = rt_b.handle(CMD_XMEM_QUERY, qtext.encode("utf-8"))
            rec_b = json.loads(body_b)
            identical = bool(body_b == query_bodies[qtext] and rec_b == query_records[qtext])
            rt_b_queries[q["name"]] = {
                "question": qtext,
                "identical_response_bytes": body_b == query_bodies[qtext],
                "identical_json_result": rec_b == query_records[qtext],
                "context": rec_b["context"], "tokens": rec_b["tokens"],
                "confidence": rec_b["confidence"], "abstain": rec_b["abstain"],
                "expanded": rec_b["expanded"],
            }
            assert identical, f"second runtime query mismatch for {q['name']}: {rec_b}"
        report["second_runtime"] = {
            "checkpoint": "model.safetensors",
            "persist_path": str(NODE_B_XMEM.relative_to(ROOT)),
            "stats_match_daemon": True,
            "stats": stats_b,
            "queries": rt_b_queries,
            "all_queries_identical": all(v["identical_json_result"] for v in rt_b_queries.values()),
        }
        report["ok"] = bool(
            report["daemon_log"].get("all_status_ok")
            and report["daemon_log"].get("all_requests_logged")
            and report.get("daemon_returncode") is not None
            and report.get("receipts_all_ok")
        )

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2))
    print(f"daemon info: {report.get('daemon_info')}")
    print(f"ingest: {len(report['ingest'])} messages, stats messages={report['stats']['messages']} "
          f"active={report['stats']['components_active']} superseded={report['stats']['components_superseded']} "
          f"groups={report['stats']['groups']}")
    for name, qr in report["queries"].items():
        print(f"query {name:18s} answer={qr['answer_extracted']!r:12s} tokens={qr['result']['tokens']:3d} "
              f"conf={qr['result']['confidence']:.4f} abstain={qr['result']['abstain']} "
              f"expanded={qr['result']['expanded']} ok={qr['all_ok']}")
    print(f"state copy: {report['persistence_copy'].get('bytes')} bytes sha256={report['persistence_copy'].get('sha256')} "
          f"equal={report['persistence_copy'].get('copy_sha256_equal')}")
    print(f"second runtime identical={report.get('second_runtime', {}).get('all_queries_identical')} "
          f"stats_match={report.get('second_runtime', {}).get('stats_match_daemon')}")
    print(f"receipts/cairns: {len(report.get('cairns', {}))} queries, "
          f"schema={report.get('receipt_schema', {}).get('version')}, "
          f"qwg/cairn/1 checks all_ok={report.get('receipts_all_ok')}")
    print(f"daemon log: {report['daemon_log']}")
    print(f"OK={report['ok']} -> {OUT}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
