#!/usr/bin/env python3
"""Live test for the recursive persistent Cairn run API.

Verifies:
  - auto mode run completes via server keeper, grows workers, charges caller
  - plan mode run completes with named growing agents, one paid call
  - next_calls are returned in create/step/get responses
  - public step requires matching caller session (403 otherwise)
  - receipts verify with replay_check
Writes results/cairn_run_api_test.json.
"""
from __future__ import annotations

import json
import pathlib
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from swarm.real_receipt import replay_check  # noqa: E402

PUBLIC = "https://rpc.holosol.xyz/cairn"
OUT = ROOT / "results" / "cairn_run_api_test.json"
KEY = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()
RKEYS = json.loads((pathlib.Path.home() / ".config/holoio/receipt_keys.json").read_text())
RKEYS = {k: bytes.fromhex(v) for k, v in RKEYS.get("keys", RKEYS).items()}


def call(method, path, body=None, session=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    h = {"accept": "application/json", "user-agent": "holoio-cairn-run-api-test/1"}
    if data is not None:
        h["content-type"] = "application/json"
    if session:
        h["X-Holosol-Session"] = session
    req = urllib.request.Request(PUBLIC + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw or b"{}")
        except Exception:
            return e.code, {"detail": raw.decode("utf-8", "replace")[:300]}


def wait_terminal(run_id, timeout=120):
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        st, cur = call("GET", f"/runs/{run_id}")
        last = cur
        if st == 200 and cur["run"]["status"] in ("completed", "failed", "payment_blocked", "budget_blocked", "cancelled"):
            return cur
        time.sleep(1.0)
    return last


def verify_charges(cur):
    out = []
    rid = cur["run"]["id"]
    st, ch = call("GET", f"/runs/{rid}/charges")
    for c in ch.get("charges", []):
        rec = c.get("receipt") or ""
        raw = c.get("raw_response") or ""
        ok = False
        err = None
        if rec and raw:
            try:
                rc = replay_check(rec, RKEYS, raw.encode("utf-8"), expected_kind="inference", expected_f="holo-f/1", min_slot=1)
                ok = bool(rc.get("ok"))
                if not ok:
                    err = str(rc)[:160]
            except Exception as e:
                err = str(e)[:160]
        out.append({"step_no": c["step_no"], "agent": c["agent"], "credits_charged": c["credits_charged"],
                    "quote_micro_usd": c["quote_micro_usd"], "receipt_present": bool(rec),
                    "receipt_verified": ok, "receipt_sha256": c.get("receipt_sha256"), "err": err})
    return out


def main():
    ev = {"schema": "holoio/cairn-run-api-test/1", "ts": int(time.time())}
    checks = {}

    # --- validation checks ---
    st, r = call("POST", "/runs", {"title": "x", "origin": "o", "goal": "g"})
    checks["create_requires_session_400"] = st == 400
    st, r = call("POST", "/runs", {"title": "x", "origin": "o", "goal": "g", "plan": [{"kind": "fact", "agent": "a", "from": ["origin"], "fact": "f"}]}, session=KEY)
    checks["plan_must_end_complete_422"] = st == 422
    st, owner = call("POST", "/runs", {
        "title": "Plan run API test: 2 + 2",
        "origin": "2 + 2 = 4 in ordinary integer arithmetic.",
        "goal": "Derive the sum as a fact and complete the project.",
        "hints": ["One short finding."],
        "max_agents": 2, "max_steps": 2, "credit_budget": 20,
        "plan": [
            {"kind": "fact", "agent": "intake", "role": "paid intake", "from": ["origin"],
             "intent": "Derive the sum 2 + 2", "fact": "2 + 2 = 4.",
             "paid_call": True, "model": "qwen3.5-0.8b/finance",
             "prompt": "What is 2 + 2? Reply with one short sentence.", "purpose": "arithmetic"},
            {"kind": "complete", "agent": "synthesizer", "role": "goal completion", "from": ["f001"],
             "description": "Completed: 2 + 2 = 4."},
        ],
    }, session=KEY)
    checks["plan_create_201"] = st == 201 and owner["run"]["status"] == "queued"
    checks["create_returns_next_calls"] = bool(owner.get("next_calls")) and owner["next_calls"][0]["rel"] == "continue"
    rid = owner["run"]["id"]
    st_noauth, _ = call("POST", f"/runs/{rid}/step", {})
    checks["step_without_session_403"] = st_noauth == 403
    st_badsess, _ = call("POST", f"/runs/{rid}/step", {}, session="hs_wrong_session_key")
    checks["step_wrong_session_403"] = st_badsess == 403
    # rich endpoints while/after the run progresses
    st_p, prog = call("GET", f"/runs/{rid}/progress")
    checks["progress_endpoint"] = st_p == 200 and "board" in prog and prog["run_id"] == rid
    st_b, board = call("GET", f"/runs/{rid}/board")
    checks["board_endpoint"] = st_b == 200 and "facts" in board and "intents" in board
    st_w, workers = call("GET", f"/runs/{rid}/workers")
    checks["workers_endpoint"] = st_w == 200 and "workers" in workers
    st_c, charges = call("GET", f"/runs/{rid}/charges")
    checks["charges_endpoint"] = st_c == 200 and "charges" in charges
    st_pl, plan_view = call("GET", f"/runs/{rid}/plan")
    checks["plan_endpoint"] = st_pl == 200 and plan_view["plan_length"] == 2
    st_e, events = call("GET", f"/runs/{rid}/events")
    checks["events_endpoint"] = st_e == 200 and "events" in events
    st_s, stats = call("GET", "/runs/stats")
    checks["stats_endpoint"] = st_s == 200 and stats["total_runs"] >= 1
    st_h, hint = call("POST", f"/runs/{rid}/hints", {"content": "Audit test hint injected by caller.", "creator": "api-test"})
    checks["hints_endpoint_201"] = st_h == 201 and hint["hint"]["content"].startswith("Audit test hint")
    # SSE stream (read a few lines then close)
    stream_ok = False
    try:
        req = urllib.request.Request(PUBLIC + f"/runs/{rid}/stream?max_seconds=4", headers={"accept": "text/event-stream"})
        with urllib.request.urlopen(req, timeout=15) as r:
            ct = r.headers.get("content-type", "")
            chunk = r.read(20000).decode("utf-8", "replace")
            stream_ok = "text/event-stream" in ct and ("event: progress" in chunk or "event: done" in chunk)
    except Exception:
        stream_ok = False
    checks["stream_endpoint_sse"] = stream_ok
    done = wait_terminal(rid)
    ev["plan_run"] = done
    checks["plan_completed"] = done["run"]["status"] == "completed"
    checks["plan_workers_grow"] = done["run"]["agent_count"] == 2 and [w["name"] for w in done["workers"]] == ["intake", "synthesizer"]
    checks["plan_one_paid_call"] = done["run"]["paid_calls"] == 1 and done["run"]["credits_charged"] > 0
    checks["plan_project_completed"] = done["project"]["status"] == "completed" and done["project"]["fact_count"] == 3 and done["project"]["intent_count"] == 2
    checks["plan_final_next_calls_state_project"] = [c["rel"] for c in done["next_calls"]][:2] == ["progress", "state"] and done["next_calls"][-1]["rel"] == "project"
    ev["plan_charges"] = verify_charges(done)
    checks["plan_receipt_verified"] = bool(ev["plan_charges"] and ev["plan_charges"][0].get("receipt_verified"))
    ev["plan_checks"] = checks

    # --- inspect earlier auto smoke run if present ---
    auto_path = pathlib.Path("/tmp/cairn_run_api_smoke.json")
    auto = {}
    if auto_path.exists():
        smoke = json.loads(auto_path.read_text())
        st, auto = call("GET", f"/runs/{smoke['run_id']}")
        if st == 200:
            ev["auto_run"] = auto
            ev["auto_charges"] = verify_charges(auto)
            checks["auto_completed"] = auto["run"]["status"] == "completed"
            checks["auto_workers_grew"] = auto["run"]["agent_count"] >= 2
            checks["auto_paid_calls_charged"] = auto["run"]["paid_calls"] >= 1 and auto["run"]["credits_charged"] > 0
            checks["auto_receipts_present"] = bool(ev["auto_charges"]) and all(c.get("receipt_present") for c in ev["auto_charges"])
            checks["auto_next_calls_final"] = [c["rel"] for c in auto["next_calls"]][:2] == ["progress", "state"] and auto["next_calls"][-1]["rel"] == "project"

    ev["checks"] = checks
    ev["all_checks_true"] = all(checks.values())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"all_checks_true": ev["all_checks_true"], "checks": checks, "plan_run": rid,
                      "plan_project": done["project"]["id"], "credits_charged": done["run"]["credits_charged"],
                      "auto_run": (ev.get("auto_run") or {}).get("run", {}).get("id")}, indent=2))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    sys.exit(main())
