#!/usr/bin/env python3
"""End-to-end live audit of the HoloIO Cairn stack.

Covers:
  1. Cairn fact-graph engine (staccDOTsol/cairn v0.2.1): every route in the
     live OpenAPI surface - settings, project CRUD, hints, intents
     (create/heartbeat/release/conclude), project reason lease, complete,
     reopen, export (yaml+timeline), delete, and negative/error cases.
  2. Protocol cairns (qwg/cairn/1 signed Ed25519 + PoW posts) on
     /holoio/v1/cairns: claim -> result -> distinct-key verify, tamper
     rejection, API-derived state, merkle root and Solana memo anchor
     with transaction verification.
  3. holo CLI <-> Python SDK parity for cairn state, engine projects and
     post verification.
  4. Node consistency: public rpc.holosol.xyz vs lt-1 control and chi-1
     replica (after forcing a pull-replica sync).
  5. Deployed service inventory (records whether a Cairn dispatcher is
     running; the workers are external clients of the fact-graph API).

Writes results/cairn_audit_e2e.json and exits non-zero if any check fails.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from swarm import graph_bus as gb  # noqa: E402
from swarm import sdk  # noqa: E402

PUBLIC = "https://rpc.holosol.xyz"
ENGINE = PUBLIC + "/cairn"
OUT = ROOT / "results" / "cairn_audit_e2e.json"
SOLANA = "/Users/stacc/.local/share/solana/install/active_release/bin/solana"
SOLANA_KEY = pathlib.Path.home() / ".config/solana/arena-players/player-1.json"
SOLANA_RPCS = ["https://api.mainnet-beta.solana.com", "https://solana-rpc.publicnode.com"]
NODES = {"lt-1": "84.32.151.122", "chi-1": "185.8.107.229"}
REPLICA_SSH = "root@185.8.107.229"
CLI = [str(ROOT / ".venv/bin/python"), "-m", "swarm.cli"]

EXPECTED_ROUTES = {
    ("GET", "/projects"), ("POST", "/projects"),
    ("GET", "/projects/{project_id}"), ("DELETE", "/projects/{project_id}"),
    ("POST", "/projects/{project_id}/complete"), ("GET", "/projects/{project_id}/export"),
    ("POST", "/projects/{project_id}/hints"), ("POST", "/projects/{project_id}/intents"),
    ("POST", "/projects/{project_id}/intents/{intent_id}/conclude"),
    ("POST", "/projects/{project_id}/intents/{intent_id}/heartbeat"),
    ("POST", "/projects/{project_id}/intents/{intent_id}/release"),
    ("POST", "/projects/{project_id}/reason/claim"),
    ("POST", "/projects/{project_id}/reason/heartbeat"),
    ("POST", "/projects/{project_id}/reason/release"),
    ("POST", "/projects/{project_id}/reopen"), ("PUT", "/projects/{project_id}/status"),
    ("PUT", "/projects/{project_id}/title"), ("GET", "/settings"), ("PUT", "/settings"),
}


def http(method: str, url: str, body=None, timeout: int = 25):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"accept": "application/json", "user-agent": "holoio-cairn-audit/1"}
    if data is not None:
        headers["content-type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            try:
                return r.status, json.loads(raw)
            except Exception:
                return r.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw


def sh(cmd: list[str], timeout: int = 40) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def solana_finalized_slot() -> int:
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getSlot", "params": [{"commitment": "finalized"}]}).encode()
    for url in SOLANA_RPCS:
        try:
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=12) as r:
                return int(json.loads(r.read())["result"])
        except Exception:
            continue
    return 0


def solana_rpc(method: str, params: list, timeout: int = 15):
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    last = None
    for url in SOLANA_RPCS:
        try:
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read()).get("result"), url
        except Exception as e:
            last = str(e)[:160]
    return {"error": last}, None


def solana_anchor(memo: str) -> dict:
    """Send a 1-lamport self/memo transaction with player-1 and confirm + parse memo."""
    addr = sh([SOLANA, "address", "-k", str(SOLANA_KEY)], timeout=15).stdout.strip()
    out = {"keypair": "player-1", "address": addr, "memo": memo, "ok": False, "signature": None, "slot": None, "memo_on_chain": None}
    last = ""
    for url in SOLANA_RPCS:
        p = sh([SOLANA, "transfer", addr, "0.000000001", "--from", str(SOLANA_KEY), "--with-memo", memo,
                "--allow-unfunded-recipient", "--output", "json", "--url", url], timeout=90)
        last = (p.stdout + p.stderr).strip()
        if p.returncode == 0:
            try:
                js = json.loads(p.stdout[p.stdout.find("{"):])
                out["signature"] = js.get("signature")
                out["rpc"] = url
                out["ok"] = bool(out["signature"])
                break
            except Exception:
                out["error"] = "unparseable solana output: " + last[-200:]
        else:
            out["error"] = last[-240:]
    if not out["ok"]:
        return out
    sig = out["signature"]
    for _ in range(30):
        tx, _url = solana_rpc("getTransaction", [sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}])
        if isinstance(tx, dict) and tx.get("slot"):
            out["slot"] = tx.get("slot")
            out["confirmations"] = tx.get("confirmations")
            memo_seen = None
            for ix in (tx.get("transaction", {}).get("message", {}).get("instructions") or []):
                program = ix.get("program") or ix.get("programId") or ""
                if "Memo" in program or "memo" in program.lower():
                    parsed = ix.get("parsed")
                    memo_seen = parsed if isinstance(parsed, str) else (parsed or {}).get("info") if isinstance(parsed, dict) else None
                    if isinstance(memo_seen, dict):
                        memo_seen = memo_seen.get("memo") or memo_seen.get("data")
                    if memo_seen is None and isinstance(ix.get("data"), str):
                        memo_seen = ix["data"]
            out["memo_on_chain"] = memo_seen
            out["memo_matches"] = bool(memo_seen == memo)
            break
        time.sleep(1.0)
    return out


def engine_audit(checks: dict, ev: dict, scratch_title: str) -> None:
    # --- OpenAPI surface ---
    st, spec = http("GET", ENGINE + "/openapi.json")
    routes = {(m.upper(), p) for p, ops in (spec.get("paths") or {}).items() for m in ops}
    ev["openapi"] = {"status": st, "version": (spec.get("info") or {}).get("version"), "route_count": len(routes),
                     "missing_routes": sorted(f"{m} {p}" for m, p in EXPECTED_ROUTES - routes)}
    checks["openapi_live"] = st == 200 and ev["openapi"]["version"] == "0.2.1"
    checks["openapi_all_expected_routes"] = EXPECTED_ROUTES <= routes

    # --- UI shell ---
    st_ui, ui = http("GET", ENGINE + "/")
    checks["cairn_ui_html_served"] = st_ui == 200 and isinstance(ui, str) and "<title>Cairn</title>" in ui

    # --- settings ---
    st, orig = http("GET", ENGINE + "/settings")
    checks["settings_get"] = st == 200 and isinstance(orig, dict) and orig.get("intent_timeout", 0) >= 5 and orig.get("reason_timeout", 0) >= 5
    st_same, put_same = http("PUT", ENGINE + "/settings", orig)
    checks["settings_put_roundtrip"] = st_same == 200 and put_same == orig
    st_bad, _ = http("PUT", ENGINE + "/settings", {"intent_timeout": 1, "reason_timeout": 15})
    checks["settings_put_rejects_below_min"] = st_bad == 422
    http("PUT", ENGINE + "/settings", orig)  # restore

    project_id = None
    try:
        # --- create project with inline hint ---
        st, created = http("POST", ENGINE + "/projects", {
            "title": scratch_title,
            "origin": "Audit origin fact: scratch project for live API audit.",
            "goal": "Audit goal fact: every scratch route exercised then deleted.",
            "bootstrap_enabled": True,
            "hints": [{"content": "Inline hint at creation.", "creator": "auditor"}],
        })
        project_id = (created.get("project") or {}).get("id") if isinstance(created, dict) else None
        ev["project_id"] = project_id
        ev["create_project"] = {"status": st, "project": (created or {}).get("project") if isinstance(created, dict) else None,
                                "facts": (created or {}).get("facts") if isinstance(created, dict) else None,
                                "hints": (created or {}).get("hints") if isinstance(created, dict) else None}
        checks["project_create_201"] = st == 201 and isinstance(created, dict) and bool(project_id)
        checks["project_create_origin_goal_hint"] = (
            st == 201 and {f["id"] for f in created.get("facts", [])} == {"origin", "goal"}
            and len(created.get("hints", [])) == 1
        )

        # --- list + get ---
        st_list, listing = http("GET", ENGINE + "/projects")
        row = next((x for x in listing if x.get("id") == project_id), None) if isinstance(listing, list) else None
        checks["project_list_includes_new"] = st_list == 200 and row is not None and row.get("fact_count") == 2 and row.get("hint_count") == 1
        st_get, detail = http("GET", f"{ENGINE}/projects/{project_id}")
        checks["project_get_detail"] = st_get == 200 and detail.get("project", {}).get("id") == project_id and len(detail.get("facts", [])) == 2

        # --- hint ---
        st, hint = http("POST", f"{ENGINE}/projects/{project_id}/hints", {"content": "Second hint via hints route.", "creator": "auditor"})
        checks["hint_create_201"] = st == 201 and hint.get("id") == "h002" and hint.get("content") == "Second hint via hints route."
        st, detail = http("GET", f"{ENGINE}/projects/{project_id}")
        checks["project_detail_hints"] = st == 200 and len(detail.get("hints", [])) == 2

        # --- title ---
        renamed = scratch_title + " renamed"
        st, meta = http("PUT", f"{ENGINE}/projects/{project_id}/title", {"title": renamed})
        checks["project_title_update"] = st == 200 and meta.get("title") == renamed

        # --- status stop/active ---
        st, meta = http("PUT", f"{ENGINE}/projects/{project_id}/status", {"status": "stopped"})
        checks["project_status_stop"] = st == 200 and meta.get("status") == "stopped"
        st_stopped_intent, _ = http("POST", f"{ENGINE}/projects/{project_id}/intents",
                                    {"from": ["origin"], "description": "should be rejected while stopped", "creator": "worker-a"})
        checks["stopped_project_rejects_intent_403"] = st_stopped_intent == 403
        st, meta = http("PUT", f"{ENGINE}/projects/{project_id}/status", {"status": "active"})
        checks["project_status_active"] = st == 200 and meta.get("status") == "active"
        st_bad_status, _ = http("PUT", f"{ENGINE}/projects/{project_id}/status", {"status": "bogus"})
        checks["project_status_invalid_422"] = st_bad_status == 422

        # --- intent create / heartbeat / release / conclude ---
        st, intent = http("POST", f"{ENGINE}/projects/{project_id}/intents",
                          {"from": ["origin"], "description": "Derive first audited fact.", "creator": "worker-a"})
        intent_id = intent.get("id") if isinstance(intent, dict) else None
        ev["intent_1"] = {"status": st, "intent": intent}
        checks["intent_create_201"] = st == 201 and intent_id == "i001" and intent.get("worker") is None and intent.get("from") == ["origin"]
        st_hb, hb = http("POST", f"{ENGINE}/projects/{project_id}/intents/{intent_id}/heartbeat", {"worker": "worker-a"})
        checks["intent_heartbeat_claims"] = st_hb == 200 and hb.get("worker") == "worker-a" and hb.get("last_heartbeat_at")
        st_conf, _ = http("POST", f"{ENGINE}/projects/{project_id}/intents/{intent_id}/heartbeat", {"worker": "worker-b"})
        checks["intent_heartbeat_conflict_409"] = st_conf == 409
        st_rel_bad, _ = http("POST", f"{ENGINE}/projects/{project_id}/intents/{intent_id}/release", {"worker": "worker-b"})
        checks["intent_release_wrong_worker_409"] = st_rel_bad == 409
        st_rel, rel = http("POST", f"{ENGINE}/projects/{project_id}/intents/{intent_id}/release", {"worker": "worker-a"})
        checks["intent_release_clears_worker"] = st_rel == 200 and rel.get("worker") is None
        st_hb2, hb2 = http("POST", f"{ENGINE}/projects/{project_id}/intents/{intent_id}/heartbeat", {"worker": "worker-a"})
        checks["intent_reclaim_by_heartbeat"] = st_hb2 == 200 and hb2.get("worker") == "worker-a"
        st_con, con = http("POST", f"{ENGINE}/projects/{project_id}/intents/{intent_id}/conclude",
                           {"worker": "worker-a", "description": "Fact f001: first audited derived fact."})
        ev["conclude_1"] = {"status": st, "response": con}
        checks["intent_conclude_creates_fact"] = (
            st_con == 200 and con.get("fact", {}).get("id") == "f001"
            and con.get("intent", {}).get("to") == "f001" and con.get("intent", {}).get("concluded_at")
        )
        st_con2, _ = http("POST", f"{ENGINE}/projects/{project_id}/intents/{intent_id}/conclude",
                          {"worker": "worker-a", "description": "duplicate conclude should fail"})
        checks["intent_conclude_twice_409"] = st_con2 == 409
        st_rel_done, _ = http("POST", f"{ENGINE}/projects/{project_id}/intents/{intent_id}/release", {"worker": "worker-a"})
        checks["intent_release_concluded_409"] = st_rel_done == 409

        # --- intent created pre-claimed ---
        st, intent2 = http("POST", f"{ENGINE}/projects/{project_id}/intents",
                           {"from": ["f001"], "description": "Second audited step.", "creator": "worker-a", "worker": "worker-a"})
        checks["intent_create_preclaimed_201"] = st == 201 and intent2.get("id") == "i002" and intent2.get("worker") == "worker-a"
        st_c2, con2 = http("POST", f"{ENGINE}/projects/{project_id}/intents/i002/conclude",
                           {"worker": "worker-a", "description": "Fact f002: second audited derived fact."})
        checks["intent_conclude_preclaimed"] = st_c2 == 200 and con2.get("fact", {}).get("id") == "f002"

        # --- project reason lease ---
        st, meta = http("POST", f"{ENGINE}/projects/{project_id}/reason/claim", {"worker": "reason-a", "trigger": "audit"})
        checks["reason_claim"] = st == 200 and (meta.get("reason") or {}).get("worker") == "reason-a" and (meta.get("reason") or {}).get("trigger") == "audit"
        st, _ = http("POST", f"{ENGINE}/projects/{project_id}/reason/claim", {"worker": "reason-b", "trigger": "audit"})
        checks["reason_claim_conflict_409"] = st == 409
        st, meta = http("POST", f"{ENGINE}/projects/{project_id}/reason/heartbeat", {"worker": "reason-a"})
        checks["reason_heartbeat"] = st == 200 and (meta.get("reason") or {}).get("worker") == "reason-a"
        st_bad, _ = http("POST", f"{ENGINE}/projects/{project_id}/reason/heartbeat", {"worker": "reason-b"})
        checks["reason_heartbeat_wrong_worker_409"] = st_bad == 409
        st, meta = http("POST", f"{ENGINE}/projects/{project_id}/reason/release", {"worker": "reason-a"})
        checks["reason_release_clears"] = st == 200 and meta.get("reason") is None
        st_rel_idem, meta = http("POST", f"{ENGINE}/projects/{project_id}/reason/release", {"worker": "reason-a"})
        checks["reason_release_idempotent"] = st_rel_idem == 200 and meta.get("reason") is None

        # --- validation / error cases ---
        st, _ = http("POST", f"{ENGINE}/projects", {"title": "   ", "origin": "x", "goal": "y"})
        checks["validation_empty_title_422"] = st == 422
        st, _ = http("POST", f"{ENGINE}/projects", {"title": "missing goal", "origin": "x"})
        checks["validation_missing_goal_422"] = st == 422
        st, _ = http("POST", f"{ENGINE}/projects/nope_xyz/intents",
                     {"from": ["origin"], "description": "x", "creator": "w"})
        checks["error_unknown_project_404"] = st == 404
        st, _ = http("GET", f"{ENGINE}/projects/nope_xyz")
        checks["error_get_unknown_project_404"] = st == 404
        st, _ = http("POST", f"{ENGINE}/projects/{project_id}/intents",
                     {"from": ["goal"], "description": "goal as source", "creator": "w"})
        checks["error_intent_from_goal_400"] = st == 400
        st, _ = http("POST", f"{ENGINE}/projects/{project_id}/intents",
                     {"from": ["missing_fact"], "description": "missing source", "creator": "w"})
        checks["error_intent_missing_fact_404"] = st == 404
        st, _ = http("POST", f"{ENGINE}/projects/{project_id}/intents",
                     {"from": ["origin"], "description": "creator worker mismatch", "creator": "w1", "worker": "w2"})
        checks["error_intent_worker_mismatch_400"] = st == 400
        st, _ = http("POST", f"{ENGINE}/projects/{project_id}/intents",
                     {"from": ["origin"], "description": "", "creator": "w"})
        checks["validation_empty_intent_description_422"] = st == 422
        st, _ = http("POST", f"{ENGINE}/projects/{project_id}/intents/nope/heartbeat", {"worker": "w"})
        checks["error_unknown_intent_404"] = st == 404
        st, _ = http("POST", f"{ENGINE}/projects/{project_id}/hints", {"content": "x", "creator": "  "})
        checks["validation_empty_hint_creator_422"] = st == 422

        # --- export ---
        st_exp, exp_yaml = http("GET", f"{ENGINE}/projects/{project_id}/export")
        parsed_yaml = None
        try:
            import yaml
            parsed_yaml = yaml.safe_load(exp_yaml) if isinstance(exp_yaml, str) else None
        except Exception:
            parsed_yaml = None
        checks["export_yaml_valid"] = (
            st_exp == 200 and isinstance(parsed_yaml, dict)
            and parsed_yaml.get("project", {}).get("title") == renamed
            and len(parsed_yaml.get("facts", [])) >= 4 and len(parsed_yaml.get("intents", [])) == 2
        )
        st_tl, tl = http("GET", f"{ENGINE}/projects/{project_id}/export?format=timeline")
        checks["export_timeline"] = (
            st_tl == 200 and isinstance(tl, str)
            and "PROJECT CREATED" in tl and "INTENT DECLARED i001" in tl and "INTENT CONCLUDED i001" in tl
        )
        st_exp_bad, _ = http("GET", f"{ENGINE}/projects/{project_id}/export?format=bogus")
        checks["export_bad_format_400"] = st_exp_bad == 400

        # --- complete / completed behavior / reopen ---
        st, comp = http("POST", f"{ENGINE}/projects/{project_id}/complete",
                        {"from": ["f001", "f002"], "description": "Audit completion: goal reached.", "worker": "worker-a"})
        ev["complete"] = {"status": st, "response": comp}
        checks["project_complete"] = (
            st == 200 and comp.get("to") == "goal" and comp.get("id") == "i003" and comp.get("from") == ["f001", "f002"]
        )
        st, detail = http("GET", f"{ENGINE}/projects/{project_id}")
        checks["project_status_completed"] = st == 200 and detail.get("project", {}).get("status") == "completed"
        st, _ = http("PUT", f"{ENGINE}/projects/{project_id}/status", {"status": "active"})
        checks["completed_status_change_409"] = st == 409
        st, _ = http("POST", f"{ENGINE}/projects/{project_id}/intents",
                     {"from": ["f001"], "description": "rejected after completion", "creator": "worker-a"})
        checks["completed_project_rejects_intent_403"] = st == 403
        st, h_done = http("POST", f"{ENGINE}/projects/{project_id}/hints", {"content": "Hint allowed on completed project.", "creator": "auditor"})
        checks["completed_project_hint_allowed_201"] = st == 201 and h_done.get("id") == "h003"
        st, reopened = http("POST", f"{ENGINE}/projects/{project_id}/reopen", {"description": "External feedback fact.", "creator": "verifier-b"})
        ev["reopen"] = {"status": st, "response": reopened}
        checks["project_reopen"] = (
            st == 200 and reopened.get("project", {}).get("status") == "active"
            and reopened.get("fact", {}).get("id") == "f003"
            and reopened.get("intent", {}).get("from") == ["f001", "f002"]
            and reopened.get("intent", {}).get("description") == "external_feedback"
            and reopened.get("intent", {}).get("worker") == "verifier-b"
        )
        st, comp2 = http("POST", f"{ENGINE}/projects/{project_id}/complete",
                         {"from": ["f003"], "description": "Audit final completion.", "worker": "worker-a"})
        checks["project_recomplete"] = st == 200 and comp2.get("to") == "goal" and comp2.get("from") == ["f003"]

        # --- project exists in list after all writes ---
        st, detail = http("GET", f"{ENGINE}/projects/{project_id}")
        checks["final_project_detail_completed"] = (
            st == 200 and detail.get("project", {}).get("status") == "completed"
            and len(detail.get("intents", [])) == 4 and len(detail.get("hints", [])) == 3
        )

        # --- delete ---
        st, _ = http("DELETE", f"{ENGINE}/projects/{project_id}")
        checks["project_delete_204"] = st == 204
        st, _ = http("GET", f"{ENGINE}/projects/{project_id}")
        checks["project_deleted_404"] = st == 404
        st, _ = http("GET", f"{ENGINE}/projects/{project_id}/export")
        checks["project_deleted_export_404"] = st == 404
        if checks["project_deleted_404"]:
            project_id = None
    finally:
        if project_id:
            http("DELETE", f"{ENGINE}/projects/{project_id}")
        http("PUT", ENGINE + "/settings", orig)


def protocol_audit(checks: dict, ev: dict, ts: int) -> dict:
    run_tag = f"holoio-cairn-e2e-audit-{ts}"
    worker_seed = f"{run_tag}-worker-seed"
    verifier_seed = f"{run_tag}-verifier-seed"
    task_text = f"HoloIO Cairn E2E Audit task {ts}"
    task_hash = hashlib.sha256(task_text.encode()).hexdigest()
    body = hashlib.sha256(f"audit body {ts}".encode()).hexdigest()
    eval_set = hashlib.sha256(b"holoio-cairn-audit-eval-v1").hexdigest()
    slot = solana_finalized_slot()
    claim = sdk.cairn_make_post(worker_seed, "claim", task=task_hash, prev="genesis", slot=slot,
                                body=body, lease=150, bits=8, name="worker")
    result = sdk.cairn_make_post(worker_seed, "result", task=task_hash, prev=claim["cairn_hash"], slot=slot,
                                 body=body, score_value=0.99, eval_set=eval_set, bits=8, name="worker")
    verify = sdk.cairn_make_post(verifier_seed, "verify", task=task_hash, prev=result["cairn_hash"], slot=slot,
                                 body=body, score_value=0.99, eval_set=eval_set, bits=8, name="verifier")
    worker_pk = claim["author"]
    verifier_pk = verify["author"]
    checks["protocol_distinct_worker_verifier_keys"] = worker_pk != verifier_pk and claim["author"] == result["author"]

    st_before, state_before = http("GET", PUBLIC + "/holoio/v1/cairns/state")
    posts_before = state_before.get("post_count", 0) if isinstance(state_before, dict) else 0

    submissions = []
    for name, rec in (("claim", claim), ("result", result), ("verify", verify)):
        st, resp = http("POST", PUBLIC + "/holoio/v1/cairns", {"post": rec["post"], "bits": 8})
        submissions.append({"kind": name, "status": st, "ok": bool(isinstance(resp, dict) and resp.get("ok")),
                            "post_hash": resp.get("post_hash") if isinstance(resp, dict) else None,
                            "cairn_hash": resp.get("cairn_hash") if isinstance(resp, dict) else None,
                            "task_status": ((resp.get("task_state") or {}).get("status") if isinstance(resp, dict) else None),
                            "task_state": resp.get("task_state") if isinstance(resp, dict) else None})
    ev["protocol_submissions"] = submissions
    checks["protocol_claim_accepted"] = submissions[0]["status"] == 200 and submissions[0]["ok"] and submissions[0]["task_status"] == "claimed"
    checks["protocol_result_accepted"] = submissions[1]["status"] == 200 and submissions[1]["ok"] and submissions[1]["task_status"] == "result_submitted"
    checks["protocol_verify_accepted"] = submissions[2]["status"] == 200 and submissions[2]["ok"] and submissions[2]["task_status"] == "verified_unconfirmed"

    # tampered post rejected
    bad = json.loads(json.dumps(claim["post"]))
    parsed_text = json.loads(bad["text"])
    parsed_text["body"] = "0" * 64
    bad["text"] = gb.canonical_json(parsed_text).decode("utf-8")
    st_bad, resp_bad = http("POST", PUBLIC + "/holoio/v1/cairns", {"post": bad, "bits": 8})
    ev["protocol_tamper"] = {"status": st_bad, "response": resp_bad}
    checks["protocol_tamper_rejected_400"] = st_bad == 400 and isinstance(resp_bad, dict) and resp_bad.get("ok") is False

    # bad pow rejected
    low_pow = sdk.cairn_make_post(worker_seed, "claim", task=task_hash, prev="genesis", slot=slot,
                                  body=body, lease=150, bits=0, name="worker")
    st_pow, resp_pow = http("POST", PUBLIC + "/holoio/v1/cairns", {"post": low_pow["post"], "bits": 12})
    ev["protocol_pow_reject"] = {"status": st_pow, "response": resp_pow}
    checks["protocol_insufficient_pow_rejected_400"] = st_pow == 400

    # API-derived state
    st_state, state = http("GET", PUBLIC + "/holoio/v1/cairns/state")
    st_task, task_rows = http("GET", PUBLIC + f"/holoio/v1/cairns?task={task_hash}")
    t = (state.get("tasks") or {}).get(task_hash) if isinstance(state, dict) else None
    ev["protocol_task_state"] = t
    ev["protocol_task_posts"] = {"status": st_task, "count": task_rows.get("count") if isinstance(task_rows, dict) else None}
    checks["protocol_state_verified_unconfirmed"] = (
        st_state == 200 and isinstance(t, dict) and t.get("status") == "verified_unconfirmed"
        and t.get("claims") == 1 and t.get("results") == 1 and t.get("verifies") == 1
        and verifier_pk in t.get("verifiers", []) and worker_pk in t.get("authors", [])
        and t.get("canonical") is False
    )
    checks["protocol_task_filter_lists_three_posts"] = st_task == 200 and isinstance(task_rows, dict) and task_rows.get("count") == 3

    # anchor + merkle root recomputation over the whole store
    st_anchor, anchor = http("GET", PUBLIC + "/holoio/v1/cairns/anchor")
    st_all, all_posts = http("GET", PUBLIC + "/holoio/v1/cairns")
    hashes = sorted(p.get("post_hash") for p in (all_posts.get("posts") or [])) if isinstance(all_posts, dict) else []
    recomputed = hashlib.sha256((":".join(hashes) + ":qwg/cairn/1").encode()).hexdigest() if hashes else None
    full_store = isinstance(all_posts, dict) and all_posts.get("count") == len(hashes)
    checks["anchor_root_matches_store"] = (
        st_anchor == 200 and isinstance(anchor, dict) and full_store
        and anchor.get("merkle_root") == recomputed and anchor.get("posts") == len(hashes)
        and len(hashes) == posts_before + 3
    )
    ev["protocol_anchor"] = {
        "anchor_response": anchor if st_anchor == 200 else None,
        "store_post_count": all_posts.get("count") if isinstance(all_posts, dict) else None,
        "recomputed_root": recomputed,
        "full_store_hash_list": full_store,
    }

    # Solana memo anchor for this audit's merkle root
    memo = f"holoio-cairn-audit:v1:root:{recomputed}:task:{task_hash}:posts:{len(hashes)}"
    anc = solana_anchor(memo)
    ev["solana_anchor"] = anc
    checks["solana_memo_anchor_confirmed"] = bool(anc.get("ok") and anc.get("signature") and anc.get("slot") and anc.get("memo_matches"))

    # CLI <-> SDK parity
    p_state = sh(CLI + ["cairn", "state", "--api", PUBLIC, "--json"], timeout=30)
    cli_state = json.loads(p_state.stdout) if p_state.returncode == 0 else None
    sdk_state = sdk.cairn_state(PUBLIC)
    cli_task = ((cli_state or {}).get("tasks") or {}).get(task_hash)
    sdk_task = (sdk_state.get("tasks") or {}).get(task_hash)
    checks["cli_sdk_state_parity"] = (
        p_state.returncode == 0 and cli_state is not None
        and cli_state.get("post_count") == sdk_state.get("post_count")
        and cli_task is not None and sdk_task is not None and cli_task.get("status") == sdk_task.get("status") == "verified_unconfirmed"
    )
    p_proj = sh(CLI + ["cairn", "engine", "projects", "--json"], timeout=30)
    cli_projects = json.loads(p_proj.stdout) if p_proj.returncode == 0 else None
    sdk_projects = sdk.cairn_engine_projects(PUBLIC + "/cairn")
    cli_ids = sorted(x.get("id") for x in cli_projects) if isinstance(cli_projects, list) else None
    sdk_ids = sorted(x.get("id") for x in sdk_projects) if isinstance(sdk_projects, list) else None
    checks["cli_sdk_engine_projects_parity"] = p_proj.returncode == 0 and cli_ids is not None and cli_ids == sdk_ids

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(claim, f)
        claim_path = f.name
    p_ver = sh(CLI + ["cairn", "verify", "--post", claim_path, "--json"], timeout=30)
    ver_out = json.loads(p_ver.stdout) if p_ver.returncode == 0 else None
    checks["cli_verify_post_ok"] = bool(p_ver.returncode == 0 and ver_out and ver_out.get("ok") and ver_out.get("hash") == claim["cairn_hash"])
    pathlib.Path(claim_path).unlink(missing_ok=True)

    ev["protocol_keys"] = {"worker_pubkey": worker_pk, "verifier_pubkey": verifier_pk, "task_hash": task_hash,
                           "body_hash": body, "slot": slot,
                           "post_hashes": [claim["post_hash"], result["post_hash"], verify["post_hash"]],
                           "cairn_hashes": [claim["cairn_hash"], result["cairn_hash"], verify["cairn_hash"]]}
    return {"task_hash": task_hash, "post_hashes": [claim["post_hash"], result["post_hash"], verify["post_hash"]]}


def node_audit(checks: dict, ev: dict) -> None:
    nodes = {}
    for name, ip in NODES.items():
        entry = {"ip": ip, "role": "control (public DNS target)" if name == "lt-1" else "standby pull-replica"}
        try:
            entry["public_dns_match"] = ip == socket.gethostbyname("rpc.holosol.xyz")
        except Exception:
            entry["public_dns_match"] = False
        try:
            p = sh(["ssh", "-o", "ConnectTimeout=8", "-o", "BatchMode=yes", f"root@{ip}",
                    "curl -s -m 6 http://127.0.0.1:17426/projects; echo; curl -s -m 6 http://127.0.0.1:17423/holoio/v1/cairns/state; echo; curl -s -m 6 http://127.0.0.1:17423/holoio/v1/cairns/anchor; echo; systemctl list-units --type=service --state=running --no-legend | grep -iE 'cairn|holowire' | awk '{print $1}'"], timeout=25)
            lines = [ln for ln in p.stdout.splitlines() if ln.strip()]
            projects = json.loads(lines[0]) if lines else None
            state = json.loads(lines[1]) if len(lines) > 1 else None
            anchor = json.loads(lines[2]) if len(lines) > 2 else None
            entry["projects"] = sorted(x.get("id") for x in projects) if isinstance(projects, list) else None
            entry["project_counts"] = ({x.get("id"): [x.get("fact_count"), x.get("intent_count"), x.get("hint_count"), x.get("status")] for x in projects} if isinstance(projects, list) else None)
            entry["cairn_post_count"] = state.get("post_count") if isinstance(state, dict) else None
            entry["cairn_task_count"] = state.get("task_count") if isinstance(state, dict) else None
            entry["cairn_task_statuses"] = ({k: v.get("status") for k, v in (state.get("tasks") or {}).items()} if isinstance(state, dict) else None)
            entry["anchor_root"] = anchor.get("merkle_root") if isinstance(anchor, dict) else None
            entry["running_services"] = lines[3:]
            entry["dispatcher_running"] = any("dispatch" in s for s in entry["running_services"])
        except Exception as e:
            entry["error"] = type(e).__name__ + ": " + str(e)[:160]
        nodes[name] = entry

    # force standby replica sync then re-read chi-1 state
    try:
        p_sync = sh(["ssh", "-o", "ConnectTimeout=8", "-o", "BatchMode=yes", REPLICA_SSH,
                     "/usr/bin/python3 /usr/local/bin/cairn_replica_sync.py"], timeout=40)
        ev["replica_sync"] = json.loads(p_sync.stdout.strip().split("\n")[-1]) if p_sync.returncode == 0 and p_sync.stdout.strip() else {"error": (p_sync.stderr or p_sync.stdout)[-200:]}
    except Exception as e:
        ev["replica_sync"] = {"error": str(e)[:160]}
    try:
        p = sh(["ssh", "-o", "ConnectTimeout=8", "-o", "BatchMode=yes", f"root@{NODES['chi-1']}",
                "curl -s -m 6 http://127.0.0.1:17426/projects; echo; curl -s -m 6 http://127.0.0.1:17423/holoio/v1/cairns/state; echo; curl -s -m 6 http://127.0.0.1:17423/holoio/v1/cairns/anchor"], timeout=25)
        lines = [ln for ln in p.stdout.splitlines() if ln.strip()]
        projects = json.loads(lines[0]) if lines else None
        state = json.loads(lines[1]) if len(lines) > 1 else None
        anchor = json.loads(lines[2]) if len(lines) > 2 else None
        nodes["chi-1"]["projects"] = sorted(x.get("id") for x in projects) if isinstance(projects, list) else None
        nodes["chi-1"]["project_counts"] = ({x.get("id"): [x.get("fact_count"), x.get("intent_count"), x.get("hint_count"), x.get("status")] for x in projects} if isinstance(projects, list) else None)
        nodes["chi-1"]["cairn_post_count"] = state.get("post_count") if isinstance(state, dict) else None
        nodes["chi-1"]["cairn_task_count"] = state.get("task_count") if isinstance(state, dict) else None
        nodes["chi-1"]["cairn_task_statuses"] = ({k: v.get("status") for k, v in (state.get("tasks") or {}).items()} if isinstance(state, dict) else None)
        nodes["chi-1"]["anchor_root"] = anchor.get("merkle_root") if isinstance(anchor, dict) else None
    except Exception as e:
        nodes["chi-1"]["resync_error"] = str(e)[:160]

    # public view
    st_p, pub_projects = http("GET", ENGINE + "/projects")
    st_s, pub_state = http("GET", PUBLIC + "/holoio/v1/cairns/state")
    st_a, pub_anchor = http("GET", PUBLIC + "/holoio/v1/cairns/anchor")
    pub = {
        "projects": sorted(x.get("id") for x in pub_projects) if isinstance(pub_projects, list) else None,
        "project_counts": ({x.get("id"): [x.get("fact_count"), x.get("intent_count"), x.get("hint_count"), x.get("status")] for x in pub_projects} if isinstance(pub_projects, list) else None),
        "cairn_post_count": pub_state.get("post_count") if isinstance(pub_state, dict) else None,
        "cairn_task_count": pub_state.get("task_count") if isinstance(pub_state, dict) else None,
        "cairn_task_statuses": ({k: v.get("status") for k, v in (pub_state.get("tasks") or {}).items()} if isinstance(pub_state, dict) else None),
        "anchor_root": pub_anchor.get("merkle_root") if isinstance(pub_anchor, dict) else None,
    }
    ev["nodes"] = nodes
    ev["public_view"] = pub
    lt = nodes.get("lt-1", {})
    chi = nodes.get("chi-1", {})
    checks["public_matches_lt1_control"] = (
        pub["projects"] == lt.get("projects") and pub["project_counts"] == lt.get("project_counts")
        and pub["cairn_post_count"] == lt.get("cairn_post_count")
        and pub["cairn_task_statuses"] == lt.get("cairn_task_statuses")
        and pub["anchor_root"] == lt.get("anchor_root")
    )
    checks["chi1_replica_matches_lt1"] = (
        chi.get("projects") == lt.get("projects") and chi.get("project_counts") == lt.get("project_counts")
        and chi.get("cairn_post_count") == lt.get("cairn_post_count")
        and chi.get("cairn_task_statuses") == lt.get("cairn_task_statuses")
        and chi.get("anchor_root") == lt.get("anchor_root")
    )
    ev["dispatcher_running_anywhere"] = any((nodes.get(n, {}).get("dispatcher_running") for n in nodes))
    ev["findings"] = [
        "Engine write routes are public/unauthenticated by design (permissionless blackboard); no rate limit in front of /cairn.",
        "Single-writer deployment: public DNS points at lt-1; chi-1 is a standby pull-replica synced by cron (cairn_replica_sync.py); not consensus, standby writes are overwritten on next sync.",
        "No Cairn dispatcher/worker loop is deployed on lt-1 or chi-1; workers are external clients of the fact-graph API.",
    ]


def main() -> int:
    ts = int(time.time())
    checks: dict[str, bool] = {}
    ev: dict = {}
    scratch_title = f"HoloIO Cairn E2E Audit {ts}"
    engine_audit(checks, ev, scratch_title)
    protocol_audit(checks, ev, ts)
    node_audit(checks, ev)
    out = {
        "schema": "holoio/cairn-audit-e2e/1",
        "generated_at_unix": ts,
        "public": PUBLIC,
        "engine_version": ev.get("openapi", {}).get("version"),
        "checks": checks,
        "checks_true": sum(1 for v in checks.values() if v),
        "checks_total": len(checks),
        "all_checks_true": all(checks.values()),
        "evidence": ev,
        "honest_limits": [
            "Self-run first-party audit; canonical=false. Protocol cairn state is API-derived and not canonical until k distinct staked outside verifiers are configured.",
            "Scratch project is created and deleted inside this audit; live proj_001 is read-only untouched.",
        ],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=2, sort_keys=False) + "\n")
    failed = [k for k, v in checks.items() if not v]
    print(json.dumps({"all_checks_true": out["all_checks_true"], "checks_true": out["checks_true"], "checks_total": out["checks_total"],
                      "failed": failed, "evidence_path": str(OUT), "solana_sig": (ev.get("solana_anchor") or {}).get("signature"),
                      "solana_slot": (ev.get("solana_anchor") or {}).get("slot"),
                      "project_id": ev.get("project_id"), "protocol_task_hash": (ev.get("protocol_keys") or {}).get("task_hash")}, indent=2))
    return 0 if out["all_checks_true"] else 1


if __name__ == "__main__":
    sys.exit(main())
