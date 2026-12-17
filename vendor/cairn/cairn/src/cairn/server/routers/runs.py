"""Recursive persistent Cairn runs: a server-side blackboard loop that keeps
working until the project is complete, charges the caller's HoloSol credits per
paid model step, grows a variable roster of worker agents, and returns the next
API calls to make in every response.

Routes (mounted under /cairn publicly):
  POST /runs                    create project + persistent run (caller X-Holosol-Session)
  GET  /runs                    list runs (public summaries)
  GET  /runs/next               keeper-only: next API call to execute (recursive continuation)
  GET  /runs/{run_id}           run state, workers, charges, next_calls
  POST /runs/{run_id}/step      execute one step (keeper or caller session)
  POST /runs/{run_id}/resume    top up/replace session key or budget and re-queue
  POST /runs/{run_id}/cancel    cancel an active run
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import pathlib
import re
import time
import urllib.error
import urllib.request
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from cairn.server.db import get_conn
from cairn.server.services import next_fact_id, next_hint_id, next_intent_id, next_project_id, utcnow

router = APIRouter(prefix="/runs", tags=["runs"])

PUBLIC_BASE = os.environ.get("CAIRN_PUBLIC_BASE", "https://rpc.holosol.xyz/cairn").rstrip("/")
LOCAL_BASE = os.environ.get("CAIRN_LOCAL_BASE", "http://127.0.0.1:17426").rstrip("/")
AICHAT_URL = os.environ.get("AICHAT_URL", "https://aichat.fyi/v1/chat/completions")
KEEPER_TOKEN_FILE = pathlib.Path(os.environ.get("CAIRN_KEEPER_TOKEN_FILE", "/etc/cairn/keeper.token"))
DEFAULT_MODEL = os.environ.get("CAIRN_RUN_DEFAULT_MODEL", "qwen3.5-0.8b/reasoning-decision")
SESSION_RE = re.compile(r"^hs_[A-Za-z0-9_-]{8,80}$")

RUNS_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    plan_json TEXT NOT NULL,
    plan_index INTEGER NOT NULL DEFAULT 0,
    step_count INTEGER NOT NULL DEFAULT 0,
    max_steps INTEGER NOT NULL DEFAULT 12,
    credit_budget INTEGER NOT NULL DEFAULT 100,
    credits_charged INTEGER NOT NULL DEFAULT 0,
    quote_micro_usd INTEGER NOT NULL DEFAULT 0,
    paid_calls INTEGER NOT NULL DEFAULT 0,
    session_token TEXT NOT NULL,
    workers_json TEXT NOT NULL DEFAULT '[]',
    max_agents INTEGER NOT NULL DEFAULT 4,
    last_event TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE TABLE IF NOT EXISTS run_charges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    step_no INTEGER,
    agent TEXT,
    purpose TEXT,
    model TEXT,
    resolved_model TEXT,
    credits_charged INTEGER NOT NULL DEFAULT 0,
    quote_micro_usd INTEGER NOT NULL DEFAULT 0,
    credit_remaining TEXT,
    receipt TEXT,
    receipt_sha256 TEXT,
    output TEXT,
    output_sha256 TEXT,
    http_status INTEGER,
    meta_json TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS run_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    step_no INTEGER,
    agent TEXT,
    kind TEXT,
    intent_id TEXT,
    fact_id TEXT,
    summary TEXT,
    created_at TEXT NOT NULL
);
"""


def ensure_schema() -> None:
    with get_conn() as conn:
        conn.executescript(RUNS_SCHEMA)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(run_charges)").fetchall()}
        if "raw_response" not in cols:
            conn.execute("ALTER TABLE run_charges ADD COLUMN raw_response TEXT")


def _keeper_token() -> Optional[str]:
    tok = os.environ.get("CAIRN_KEEPER_TOKEN", "").strip()
    if tok:
        return tok
    try:
        if KEEPER_TOKEN_FILE.exists():
            return KEEPER_TOKEN_FILE.read_text().strip()
    except Exception:
        pass
    return None


def _is_local(request: Request) -> bool:
    host = request.client.host if request.client else ""
    return host in ("127.0.0.1", "::1", "localhost", "testclient")


def _is_keeper(request: Request) -> bool:
    tok = _keeper_token()
    hdr = request.headers.get("x-cairn-keeper-token", "")
    return bool(tok and hdr and hmac.compare_digest(tok, hdr) and _is_local(request))


def _caller_session(request: Request) -> str:
    return (request.headers.get("x-holosol-session") or "").strip()


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------
class PlanStep(BaseModel):
    kind: str = Field(default="fact")  # "fact" | "complete"
    agent: str = "worker"
    role: Optional[str] = None
    from_: list[str] = Field(default_factory=lambda: ["origin"], alias="from")
    intent: str = ""
    fact: str = ""
    description: str = ""
    paid_call: bool = False
    model: Optional[str] = None
    prompt: Optional[str] = None
    purpose: Optional[str] = None

    model_config = {"populate_by_name": True}


class CreateRunRequest(BaseModel):
    title: str
    origin: str
    goal: str
    hints: list[str] = Field(default_factory=list)
    plan: Optional[list[PlanStep]] = None
    worker_prefix: str = "worker"
    max_agents: int = Field(default=4, ge=1, le=16)
    max_steps: int = Field(default=12, ge=2, le=100)
    credit_budget: int = Field(default=100, ge=1, le=1_000_000)
    model: Optional[str] = None
    prompt: Optional[str] = None


class ResumeRunRequest(BaseModel):
    credit_budget: Optional[int] = Field(default=None, ge=1, le=1_000_000)
    max_steps: Optional[int] = Field(default=None, ge=1, le=100)


class AddHintRequest(BaseModel):
    content: str
    creator: str = "caller"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _now() -> str:
    return utcnow()


def _next_run_id(conn) -> str:
    rows = conn.execute("SELECT id FROM runs").fetchall()
    n = 0
    for r in rows:
        m = re.match(r"^run_(\d+)$", r["id"])
        if m:
            n = max(n, int(m.group(1)))
    return f"run_{n + 1:03d}"


def _get_run(conn, run_id: str):
    row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Run not found")
    return row


def _plan_doc(row) -> dict:
    try:
        doc = json.loads(row["plan_json"])
    except Exception:
        doc = {}
    if isinstance(doc, list):
        doc = {"mode": "plan", "steps": doc}
    return doc


def _workers(row) -> list[dict]:
    try:
        return json.loads(row["workers_json"] or "[]")
    except Exception:
        return []


def _sync_agent(workers: list[dict], name: str, role: Optional[str], step_no: int, now: str) -> dict:
    for w in workers:
        if w.get("name") == name:
            return w
    w = {
        "name": name,
        "role": role or name,
        "status": "idle",
        "joined_step": step_no,
        "steps_done": 0,
        "current_intent": None,
        "last_active": now,
    }
    workers.append(w)
    return w


def do_paid_call(session_token: str, model: str, prompt: str, system: str = "You are a concise Cairn worker. Reply with one short useful finding.") -> dict:
    """Call aichat.fyi with the caller's HoloSol session so the caller is charged."""
    body = {
        "model": model or DEFAULT_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt[:4000]},
        ],
        "max_tokens": 140,
        "stream": False,
    }
    data = json.dumps(body).encode()
    hdrs = {
        "User-Agent": "Mozilla/5.0",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Holosol-Session": session_token,
    }
    last = None
    status, headers, raw = 0, {}, b""
    for attempt in range(3):
        req = urllib.request.Request(AICHAT_URL, data=data, method="POST", headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=75) as r:
                status = r.status
                headers = {k.lower(): v for k, v in r.headers.items()}
                raw = r.read()
                break
        except urllib.error.HTTPError as e:
            status = e.code
            headers = {k.lower(): v for k, v in e.headers.items()}
            raw = e.read()
            last = f"HTTP {status}: {raw.decode('utf-8', 'replace')[:240]}"
            if status in (400, 401, 402, 403):
                break
            time.sleep(1.5 * (attempt + 1))
        except Exception as e:
            last = f"{type(e).__name__}: {str(e)[:200]}"
            time.sleep(1.5 * (attempt + 1))
    if status != 200:
        return {"ok": False, "http_status": status, "error": last or f"HTTP {status}"}
    try:
        parsed = json.loads(raw)
    except Exception:
        parsed = {}
    output = ((parsed.get("choices") or [{}])[0].get("message") or {}).get("content", "") or ""
    receipt = headers.get("x-holo-receipt") or ""
    pricing = (parsed.get("holoio") or {}).get("pricing") or {}
    credits = int(headers.get("x-holosol-credits-charged") or 0)
    quote = int(headers.get("x-holoio-price-micro-usd") or pricing.get("effective_price_micro_usd") or 0)
    return {
        "ok": True,
        "http_status": status,
        "model": model or DEFAULT_MODEL,
        "resolved_model": headers.get("x-aichat-resolved-model") or parsed.get("model") or model,
        "credits_charged": credits,
        "quote_micro_usd": quote,
        "credits_remaining": headers.get("x-holosol-credits-remaining"),
        "price_credits_equiv": headers.get("x-holoio-price-credits") or str(pricing.get("credits_equiv", "")),
        "price_mode": headers.get("x-holoio-price-mode") or pricing.get("mode") or "",
        "route": headers.get("x-holoio-route-chosen") or headers.get("x-holoio-arrow-chosen") or "",
        "rail": headers.get("x-aichat-rail") or "",
        "receipt": receipt,
        "receipt_sha256": hashlib.sha256(receipt.encode()).hexdigest() if receipt else None,
        "output": output,
        "output_sha256": hashlib.sha256(output.encode()).hexdigest(),
        "raw_response": raw.decode("utf-8", "replace"),
        "meta": {"pricing": pricing, "holoio": parsed.get("holoio") or {}},
    }


def _insert_charge(conn, run_id: str, step_no: int, agent: str, purpose: str, call: dict) -> None:
    now = _now()
    conn.execute(
        "INSERT INTO run_charges (run_id, step_no, agent, purpose, model, resolved_model, credits_charged, quote_micro_usd, credit_remaining, receipt, receipt_sha256, output, output_sha256, http_status, meta_json, created_at, raw_response) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (run_id, step_no, agent, purpose, call.get("model"), call.get("resolved_model"), int(call.get("credits_charged") or 0),
         int(call.get("quote_micro_usd") or 0), call.get("credits_remaining"), call.get("receipt"), call.get("receipt_sha256"),
         call.get("output"), call.get("output_sha256"), call.get("http_status"), json.dumps({"pricing": call.get("meta", {}).get("pricing"), "route": call.get("route"), "rail": call.get("rail"), "price_credits_equiv": call.get("price_credits_equiv"), "price_mode": call.get("price_mode")}), now, call.get("raw_response")),
    )


def _next_calls_for(row, keeper: bool, note: str = "") -> list[dict]:
    status = row["status"]
    rid = row["id"]
    if keeper:
        if status in ("queued", "running"):
            return [{
                "rel": "continue",
                "method": "POST",
                "url": f"{LOCAL_BASE}/runs/{rid}/step",
                "headers": {"X-Cairn-Keeper-Token": "<keeper-token>", "Content-Type": "application/json"},
                "body": {},
            }]
        return []
    calls: list[dict] = []
    if status in ("queued", "running", "payment_blocked", "budget_blocked"):
        calls.append({
            "rel": "continue",
            "method": "POST",
            "url": f"{PUBLIC_BASE}/runs/{rid}/step",
            "headers": {"X-Holosol-Session": "<caller-session>", "Content-Type": "application/json"},
            "body": {},
            "note": note or "Server keeper also continues automatically while the run is funded and active.",
        })
    calls.append({
        "rel": "progress",
        "method": "GET",
        "url": f"{PUBLIC_BASE}/runs/{rid}/progress",
        "headers": {},
        "body": None,
    })
    if status in ("queued", "running"):
        calls.append({
            "rel": "stream",
            "method": "GET",
            "url": f"{PUBLIC_BASE}/runs/{rid}/stream",
            "headers": {"Accept": "text/event-stream"},
            "body": None,
        })
    calls.append({
        "rel": "state",
        "method": "GET",
        "url": f"{PUBLIC_BASE}/runs/{rid}",
        "headers": {},
        "body": None,
    })
    if status == "completed":
        calls.append({
            "rel": "project",
            "method": "GET",
            "url": f"{PUBLIC_BASE}/projects/{row['project_id']}",
            "headers": {},
            "body": None,
        })
    return calls


def serialize_run(row, keeper: bool = False) -> dict:
    with get_conn() as conn:
        charges = [dict(r) for r in conn.execute("SELECT * FROM run_charges WHERE run_id = ? ORDER BY id", (row["id"],)).fetchall()]
        steps = [dict(r) for r in conn.execute("SELECT * FROM run_steps WHERE run_id = ? ORDER BY id", (row["id"],)).fetchall()]
        proj = conn.execute("SELECT * FROM projects WHERE id = ?", (row["project_id"],)).fetchone()
        counts = {
            "fact_count": conn.execute("SELECT COUNT(*) AS n FROM facts WHERE project_id = ?", (row["project_id"],)).fetchone()["n"],
            "intent_count": conn.execute("SELECT COUNT(*) AS n FROM intents WHERE project_id = ?", (row["project_id"],)).fetchone()["n"],
            "hint_count": conn.execute("SELECT COUNT(*) AS n FROM hints WHERE project_id = ?", (row["project_id"],)).fetchone()["n"],
        }
    workers = _workers(row)
    plan = _plan_doc(row)
    steps_list = plan.get("steps") if isinstance(plan.get("steps"), list) else []
    charge_public = []
    for c in charges:
        charge_public.append({
            "id": c["id"], "step_no": c["step_no"], "agent": c["agent"], "purpose": c["purpose"], "model": c["model"],
            "resolved_model": c["resolved_model"], "credits_charged": c["credits_charged"], "quote_micro_usd": c["quote_micro_usd"],
            "credits_remaining": c["credit_remaining"], "receipt_sha256": c["receipt_sha256"], "receipt": c["receipt"],
            "output": c["output"], "output_sha256": c["output_sha256"], "http_status": c["http_status"],
            "meta": json.loads(c["meta_json"] or "{}"), "created_at": c["created_at"],
        })
    run_obj = {
        "id": row["id"], "project_id": row["project_id"], "title": row["title"], "status": row["status"],
        "mode": plan.get("mode", "plan"),
        "plan_index": row["plan_index"], "plan_length": len(steps_list),
        "step_count": row["step_count"], "max_steps": row["max_steps"],
        "credit_budget": row["credit_budget"], "credits_charged": row["credits_charged"],
        "quote_micro_usd": row["quote_micro_usd"], "paid_calls": row["paid_calls"],
        "credits_remaining": charges[-1]["credit_remaining"] if charges else None,
        "max_agents": row["max_agents"], "agent_count": len(workers),
        "active_agents": sum(1 for w in workers if w.get("status") == "working"),
        "last_event": row["last_event"], "last_error": row["last_error"],
        "created_at": row["created_at"], "updated_at": row["updated_at"], "completed_at": row["completed_at"],
    }
    return {
        "schema": "holoio/cairn-run/1",
        "run": run_obj,
        "project": {
            "id": row["project_id"], "status": (proj["status"] if proj else "missing"),
            **counts,
        },
        "workers": workers,
        "spend": {
            "paid_calls": row["paid_calls"], "credits_charged": row["credits_charged"],
            "quote_micro_usd": row["quote_micro_usd"], "credit_budget": row["credit_budget"],
            "credits_remaining": charges[-1]["credit_remaining"] if charges else None,
            "charges": charge_public,
        },
        "steps": steps,
        "next_calls": _next_calls_for(row, keeper, "Top up via /runs/{id}/resume if payment_blocked or budget_blocked." if row["status"] in ("payment_blocked", "budget_blocked") else ""),
        "billing": "per paid model step: aichat.fyi charges the caller's HoloSol prepaid key (X-Holosol-Session) and records paid obligations; credits are never returned in responses",
    }


# ---------------------------------------------------------------------------
# Background step executor
# ---------------------------------------------------------------------------
def _execute_step(conn, row, keeper: bool) -> None:
    rid = row["id"]
    pid = row["project_id"]
    plan = _plan_doc(row)
    now = _now()
    step_no = int(row["step_count"] or 0)
    workers = _workers(row)
    session_token = row["session_token"]

    def fail_step(error: str, status: str = "failed") -> None:
        conn.execute("UPDATE runs SET status = ?, last_error = ?, last_event = ?, updated_at = ? WHERE id = ?",
                     (status, error[:500], f"Step blocked: {error[:180]}", _now(), rid))

    def paid(purpose: str, model: str, prompt: str) -> Optional[dict]:
        if int(row["credits_charged"]) >= int(row["credit_budget"]):
            fail_step("credit_budget_exceeded", "budget_blocked")
            return None
        call = do_paid_call(session_token, model, prompt)
        if not call.get("ok"):
            err = call.get("error") or f"HTTP {call.get('http_status')}"
            st = "payment_blocked" if call.get("http_status") in (401, 402) else "failed"
            fail_step(err, st)
            return None
        _insert_charge(conn, rid, step_no + 1, purpose["agent"], purpose["purpose"], call)
        conn.execute(
            "UPDATE runs SET credits_charged = credits_charged + ?, quote_micro_usd = quote_micro_usd + ?, paid_calls = paid_calls + 1, last_error = NULL WHERE id = ?",
            (int(call.get("credits_charged") or 0), int(call.get("quote_micro_usd") or 0), rid),
        )
        return call

    def claim_and_create_intent(agent: str, from_ids: list[str], description: str) -> str:
        for fid in from_ids:
            f = conn.execute("SELECT 1 FROM facts WHERE id = ? AND project_id = ?", (fid, pid)).fetchone()
            if f is None:
                raise HTTPException(409, f"Fact {fid} not found")
        if "goal" in from_ids:
            raise HTTPException(409, "goal cannot be used in from")
        iid = next_intent_id(conn, pid)
        conn.execute(
            "INSERT INTO intents (id, project_id, to_fact_id, description, creator, worker, last_heartbeat_at, created_at, concluded_at) VALUES (?, ?, NULL, ?, ?, ?, ?, ?, NULL)",
            (iid, pid, description[:4000], agent, agent, now, now),
        )
        for fid in from_ids:
            conn.execute("INSERT INTO intent_sources (intent_id, project_id, fact_id) VALUES (?, ?, ?)", (iid, pid, fid))
        return iid

    def conclude_intent(agent: str, iid: str, description: str) -> str:
        fid = next_fact_id(conn, pid)
        conn.execute("INSERT INTO facts (id, project_id, description) VALUES (?, ?, ?)", (fid, pid, description[:8000]))
        conn.execute("UPDATE intents SET to_fact_id = ?, worker = ?, last_heartbeat_at = ?, concluded_at = ? WHERE id = ? AND project_id = ?",
                     (fid, agent, now, now, iid, pid))
        return fid

    def record_step(agent: str, kind: str, iid: Optional[str], fid: Optional[str], summary: str) -> None:
        conn.execute("INSERT INTO run_steps (run_id, step_no, agent, kind, intent_id, fact_id, summary, created_at) VALUES (?,?,?,?,?,?,?,?)",
                     (rid, step_no + 1, agent, kind, iid, fid, summary[:800], now))

    def complete_project(agent: str, from_ids: list[str], description: str) -> str:
        for fid in from_ids:
            f = conn.execute("SELECT 1 FROM facts WHERE id = ? AND project_id = ?", (fid, pid)).fetchone()
            if f is None:
                raise HTTPException(409, f"Fact {fid} not found")
        if "goal" in from_ids:
            raise HTTPException(409, "goal cannot be used in from")
        iid = next_intent_id(conn, pid)
        conn.execute(
            "INSERT INTO intents (id, project_id, to_fact_id, description, creator, worker, last_heartbeat_at, created_at, concluded_at) VALUES (?, ?, 'goal', ?, ?, ?, ?, ?, ?)",
            (iid, pid, description[:4000], agent, agent, now, now, now),
        )
        for fid in from_ids:
            conn.execute("INSERT INTO intent_sources (intent_id, project_id, fact_id) VALUES (?, ?, ?)", (iid, pid, fid))
        conn.execute(
            "UPDATE projects SET status = 'completed', reason_worker = NULL, reason_trigger = NULL, reason_started_at = NULL, reason_last_heartbeat_at = NULL WHERE id = ?",
            (pid,),
        )
        return iid

    try:
        if plan.get("mode") == "auto":
            max_steps = int(row["max_steps"])
            max_agents = int(row["max_agents"])
            # Spawn a fresh agent per step until max_agents, then reuse the last agent.
            agent_n = min(step_no + 1, max_agents)
            agent = f"{plan.get('worker_prefix', 'worker')}-{agent_n}"
            _sync_agent(workers, agent, f"worker-{agent_n}", step_no + 1, now)
            for w in workers:
                if w["name"] == agent:
                    w["status"] = "working"
            facts_rows = conn.execute("SELECT id, description FROM facts WHERE project_id = ? AND id NOT LIKE 'origin' AND id NOT LIKE 'goal' ORDER BY rowid", (pid,)).fetchall()
            last_fid = facts_rows[-1]["id"] if facts_rows else "origin"
            model = plan.get("model") or DEFAULT_MODEL
            base_prompt = plan.get("prompt") or f"Task: {row['title']}\nGoal: {plan.get('goal', '')}\n"
            max_facts = min(max_steps - 1, int(plan.get("max_facts", 3)))
            if step_no == 0:
                action = "fact"
                prompt = base_prompt + " Derive the first concrete fact from the origin. Reply with one concise factual finding."
            elif step_no < max_facts:
                action = "fact"
                prompt = base_prompt + f" Latest fact {last_fid}: {facts_rows[-1]['description']}\nDerive the next concrete fact. Reply with one concise finding."
            else:
                action = "complete"
                prompt = base_prompt + f" Latest facts: {'; '.join(f['id'] + ': ' + f['description'][:200] for f in facts_rows[-2:])}\nState the final goal verdict/answer in one concise sentence."
            call = paid({"agent": agent, "purpose": f"auto-{action}"}, model, prompt)
            if call is None:
                return
            out_text = (call.get("output") or "").strip()[:1500] or f"model finding {step_no + 1}"
            if action == "fact":
                iid = claim_and_create_intent(agent, [last_fid], f"Auto step {step_no + 1}: derive fact from {last_fid}")
                fid = conclude_intent(agent, iid, out_text)
                record_step(agent, "fact", iid, fid, f"{agent} derived {fid}: {out_text[:160]}")
                last_event = f"{agent} recorded {fid} via paid call ({call.get('credits_charged', 0)} credits)"
                for w in workers:
                    if w["name"] == agent:
                        w.update({"status": "idle", "steps_done": int(w.get("steps_done", 0)) + 1, "current_intent": None, "last_active": now, "last_fact": fid})
                conn.execute("UPDATE runs SET plan_index = plan_index + 1, step_count = step_count + 1, status = 'running', workers_json = ?, last_event = ?, last_error = NULL, updated_at = ? WHERE id = ?",
                             (json.dumps(workers), last_event, _now(), rid))
            else:
                iid = complete_project(agent, [last_fid], out_text)
                record_step(agent, "complete", iid, None, f"{agent} completed project: {out_text[:160]}")
                for w in workers:
                    if w["name"] == agent:
                        w.update({"status": "idle", "steps_done": int(w.get("steps_done", 0)) + 1, "current_intent": None, "last_active": now})
                conn.execute("UPDATE runs SET plan_index = plan_index + 1, step_count = step_count + 1, status = 'completed', completed_at = ?, workers_json = ?, last_event = ?, last_error = NULL, updated_at = ? WHERE id = ?",
                             (_now(), json.dumps(workers), f"Project {pid} completed toward goal by {agent}", _now(), rid))
            return

        steps = plan.get("steps") or []
        idx = int(row["plan_index"] or 0)
        if idx >= len(steps):
            fail_step("plan_exhausted_without_completion")
            return
        entry = steps[idx]
        kind = entry.get("kind", "fact")
        agent = entry.get("agent") or "worker"
        role = entry.get("role") or agent
        _sync_agent(workers, agent, role, step_no + 1, now)
        for w in workers:
            if w["name"] == agent:
                w["status"] = "working"
                w["last_active"] = now
        from_ids = entry.get("from") or ["origin"]
        if kind == "complete":
            desc = entry.get("description") or "Goal reached."
            iid = complete_project(agent, from_ids, desc)
            record_step(agent, "complete", iid, None, f"{agent} completed project {pid} from {','.join(from_ids)}")
            for w in workers:
                if w["name"] == agent:
                    w.update({"status": "idle", "steps_done": int(w.get("steps_done", 0)) + 1, "current_intent": None, "last_active": now})
            conn.execute("UPDATE runs SET plan_index = plan_index + 1, step_count = step_count + 1, status = 'completed', completed_at = ?, workers_json = ?, last_event = ?, last_error = NULL, updated_at = ? WHERE id = ?",
                         (_now(), json.dumps(workers), f"Project {pid} completed toward goal by {agent}", _now(), rid))
            return

        # fact step
        call = None
        if entry.get("paid_call"):
            call = paid({"agent": agent, "purpose": entry.get("purpose") or entry.get("intent", "")[:60]},
                        entry.get("model") or plan.get("model") or DEFAULT_MODEL,
                        entry.get("prompt") or f"Task: {row['title']}\n{entry.get('intent', '')}")
            if call is None:
                return
        iid = claim_and_create_intent(agent, from_ids, entry.get("intent") or f"Derive fact {entry.get('fact', '')}")
        fid = conclude_intent(agent, iid, entry.get("fact") or "")
        summary = f"{agent} concluded {iid} as {fid}" + (f" via paid call ({call.get('credits_charged', 0)} credits)" if call else "")
        record_step(agent, "fact", iid, fid, summary)
        for w in workers:
            if w["name"] == agent:
                w.update({"status": "idle", "steps_done": int(w.get("steps_done", 0)) + 1, "current_intent": None, "last_active": now, "last_fact": fid})
        conn.execute("UPDATE runs SET plan_index = plan_index + 1, step_count = step_count + 1, status = 'running', workers_json = ?, last_event = ?, last_error = NULL, updated_at = ? WHERE id = ?",
                     (json.dumps(workers), summary, _now(), rid))
    except HTTPException as e:
        fail_step(f"HTTP {e.status_code}: {e.detail}")
    except Exception as e:
        fail_step(f"{type(e).__name__}: {str(e)[:300]}")


def _board(conn, project_id: str) -> dict:
    facts = [dict(r) for r in conn.execute("SELECT id, description FROM facts WHERE project_id = ? ORDER BY rowid", (project_id,)).fetchall()]
    intents = []
    for r in conn.execute("SELECT * FROM intents WHERE project_id = ? ORDER BY rowid", (project_id,)).fetchall():
        src = [x["fact_id"] for x in conn.execute("SELECT fact_id FROM intent_sources WHERE intent_id = ? AND project_id = ? ORDER BY rowid", (r["id"], project_id)).fetchall()]
        intents.append({
            "id": r["id"], "from": src, "to": r["to_fact_id"], "description": r["description"], "creator": r["creator"],
            "worker": r["worker"], "status": "concluded" if r["to_fact_id"] else ("claimed" if r["worker"] else "open"),
            "created_at": r["created_at"], "concluded_at": r["concluded_at"],
        })
    hints = [dict(r) for r in conn.execute("SELECT id, content, creator, created_at FROM hints WHERE project_id = ? ORDER BY rowid", (project_id,)).fetchall()]
    return {"facts": facts, "intents": intents, "hints": hints}


def _progress_payload(run_id: str) -> dict:
    with get_conn() as conn:
        row = _get_run(conn, run_id)
        board = _board(conn, row["project_id"])
        proj = conn.execute("SELECT status FROM projects WHERE id = ?", (row["project_id"],)).fetchone()
        charges = conn.execute("SELECT * FROM run_charges WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
        steps = conn.execute("SELECT * FROM run_steps WHERE run_id = ? ORDER BY id DESC LIMIT 8", (run_id,)).fetchall()
    plan = _plan_doc(row)
    steps_list = plan.get("steps") if isinstance(plan.get("steps"), list) else []
    plan_len = len(steps_list)
    workers = _workers(row)
    pct = None
    if plan_len:
        pct = round(min(100, int(row["plan_index"]) / plan_len * 100), 1)
    return {
        "schema": "holoio/cairn-run-progress/1",
        "run_id": run_id, "project_id": row["project_id"], "title": row["title"], "status": row["status"],
        "mode": plan.get("mode", "plan"), "project_status": proj["status"] if proj else "missing",
        "progress": {
            "plan_index": row["plan_index"], "plan_length": plan_len, "percent": pct,
            "step_count": row["step_count"], "max_steps": row["max_steps"],
        },
        "current": {
            "active_agents": sum(1 for w in workers if w.get("status") == "working"),
            "agent_count": len(workers), "last_event": row["last_event"], "last_error": row["last_error"],
            "updated_at": row["updated_at"], "completed_at": row["completed_at"],
        },
        "board": {
            "fact_count": len(board["facts"]),
            "derived_facts": [f for f in board["facts"] if f["id"] not in ("origin", "goal")],
            "open_intents": [i for i in board["intents"] if i["status"] != "concluded"],
            "counts": {"facts": len(board["facts"]), "intents": len(board["intents"]), "hints": len(board["hints"])},
        },
        "workers": workers,
        "spend": {
            "paid_calls": row["paid_calls"], "credits_charged": row["credits_charged"],
            "quote_micro_usd": row["quote_micro_usd"], "credit_budget": row["credit_budget"],
            "credits_remaining": charges[-1]["credit_remaining"] if charges else None,
            "latest_receipt_sha256": charges[-1]["receipt_sha256"] if charges else None,
        },
        "recent_steps": [dict(x) for x in reversed(steps)],
        "next_calls": _next_calls_for(row, keeper=False),
    }


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@router.post("", status_code=201)
def create_run(body: CreateRunRequest, request: Request):
    session = _caller_session(request)
    if not SESSION_RE.match(session):
        raise HTTPException(400, "X-Holosol-Session header with a valid hs_ prepaid key is required")
    title, origin, goal = body.title.strip(), body.origin.strip(), body.goal.strip()
    if not title or not origin or not goal:
        raise HTTPException(422, "title, origin and goal must be non-empty")
    if len(title) > 300 or len(origin) > 8000 or len(goal) > 8000:
        raise HTTPException(422, "title/origin/goal too long")
    if len(body.hints) > 40:
        raise HTTPException(422, "too many hints (max 40)")
    if body.plan is None:
        plan_doc: dict[str, Any] = {
            "mode": "auto", "goal": goal, "model": body.model or DEFAULT_MODEL,
            "prompt": body.prompt or f"Task: {title}\nOrigin: {origin[:1500]}\nGoal: {goal[:1500]}\n",
            "worker_prefix": body.worker_prefix or "worker", "max_facts": min(3, body.max_steps - 1),
        }
        plan_len = 0
    else:
        if not body.plan:
            raise HTTPException(422, "plan must not be empty when provided")
        if len(body.plan) > 60:
            raise HTTPException(422, "plan too long (max 60 steps)")
        if body.plan[-1].kind != "complete":
            raise HTTPException(422, "plan must end with a complete step")
        agents = []
        steps_json = []
        for st in body.plan:
            if st.kind not in ("fact", "complete"):
                raise HTTPException(422, f"unknown plan step kind {st.kind}")
            if not st.agent.strip():
                raise HTTPException(422, "plan step agent must be non-empty")
            if st.agent not in agents:
                agents.append(st.agent)
            if st.kind == "fact" and not st.fact.strip():
                raise HTTPException(422, "fact step requires fact text")
            if st.kind == "complete" and not st.description.strip():
                raise HTTPException(422, "complete step requires description")
            steps_json.append({
                "kind": st.kind, "agent": st.agent.strip(), "role": st.role or st.agent.strip(),
                "from": list(st.from_), "intent": st.intent, "fact": st.fact, "description": st.description,
                "paid_call": bool(st.paid_call), "model": st.model or body.model or DEFAULT_MODEL,
                "prompt": st.prompt or "", "purpose": st.purpose or "",
            })
        if len(agents) > body.max_agents:
            raise HTTPException(422, f"plan names {len(agents)} agents but max_agents is {body.max_agents}")
        plan_doc = {"mode": "plan", "steps": steps_json, "worker_prefix": body.worker_prefix}
        plan_len = len(steps_json)

    with get_conn() as conn:
        pid = next_project_id(conn)
        now = _now()
        conn.execute("INSERT INTO projects (id, title, status, bootstrap_enabled, created_at) VALUES (?, ?, 'active', 1, ?)", (pid, title, now))
        conn.execute("INSERT INTO facts (id, project_id, description) VALUES ('origin', ?, ?)", (pid, origin))
        conn.execute("INSERT INTO facts (id, project_id, description) VALUES ('goal', ?, ?)", (pid, goal))
        for h in body.hints:
            content = h.strip()
            if not content:
                continue
            hid = next_hint_id(conn, pid)
            conn.execute("INSERT INTO hints (id, project_id, content, creator, created_at) VALUES (?, ?, ?, ?, ?)", (hid, pid, content[:2000], "run-api", now))
        rid = _next_run_id(conn)
        conn.execute(
            "INSERT INTO runs (id, project_id, title, status, plan_json, plan_index, step_count, max_steps, credit_budget, session_token, workers_json, max_agents, last_event, created_at, updated_at) VALUES (?,?,?,'queued',?,0,0,?,?,?,'[]',?,?,?,?)",
            (rid, pid, title, json.dumps(plan_doc), body.max_steps, body.credit_budget, session, body.max_agents,
             f"Run {rid} queued for project {pid}", now, now),
        )
        row = _get_run(conn, rid)
    return serialize_run(row)


@router.get("")
def list_runs(status: Optional[str] = None, limit: int = 100):
    limit = max(1, min(500, int(limit)))
    with get_conn() as conn:
        if status:
            rows = conn.execute("SELECT * FROM runs WHERE status = ? ORDER BY created_at, id LIMIT ?", (status, limit)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM runs ORDER BY created_at, id LIMIT ?", (limit,)).fetchall()
        return {"schema": "holoio/cairn-run-list/1", "count": len(rows), "runs": [serialize_run(r) for r in rows]}


@router.get("/next")
def next_call(request: Request):
    if not _is_keeper(request):
        raise HTTPException(403, "keeper token required from loopback")
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM runs WHERE status IN ('queued','running') ORDER BY created_at, id LIMIT 1").fetchone()
        if row is None:
            return {"next_calls": [], "active": 0}
        if row["status"] == "queued":
            conn.execute("UPDATE runs SET status = 'running', updated_at = ? WHERE id = ?", (_now(), row["id"]))
            row = _get_run(conn, row["id"])
        return {"run_id": row["id"], "next_calls": _next_calls_for(row, keeper=True)}


@router.get("/stats")
def run_stats():
    with get_conn() as conn:
        rows = conn.execute("SELECT status, COUNT(*) AS n, COALESCE(SUM(credits_charged),0) AS cr, COALESCE(SUM(paid_calls),0) AS calls, COALESCE(SUM(quote_micro_usd),0) AS quote FROM runs GROUP BY status").fetchall()
        by_status = {r["status"]: {"runs": r["n"], "credits_charged": r["cr"], "paid_calls": r["calls"], "quote_micro_usd": r["quote"]} for r in rows}
        active = conn.execute("SELECT id, project_id, title, status, plan_index, step_count, credits_charged, updated_at FROM runs WHERE status IN ('queued','running') ORDER BY created_at, id LIMIT 50").fetchall()
        total = conn.execute("SELECT COUNT(*) AS n, COALESCE(SUM(credits_charged),0) AS cr, COALESCE(SUM(paid_calls),0) AS calls FROM runs").fetchone()
    return {
        "schema": "holoio/cairn-run-stats/1",
        "total_runs": total["n"], "total_credits_charged": total["cr"], "total_paid_calls": total["calls"],
        "by_status": by_status,
        "active_runs": [dict(r) for r in active],
        "active_count": len(active),
    }


@router.get("/{run_id}")
def get_run(run_id: str):
    with get_conn() as conn:
        row = _get_run(conn, run_id)
    return serialize_run(row, keeper=False)


@router.get("/{run_id}/progress")
def get_run_progress(run_id: str):
    return _progress_payload(run_id)


@router.get("/{run_id}/board")
def get_run_board(run_id: str):
    with get_conn() as conn:
        row = _get_run(conn, run_id)
        board = _board(conn, row["project_id"])
        proj = conn.execute("SELECT status FROM projects WHERE id = ?", (row["project_id"],)).fetchone()
    return {"schema": "holoio/cairn-run-board/1", "run_id": run_id, "project_id": row["project_id"],
            "project_status": proj["status"] if proj else "missing", **board}


@router.get("/{run_id}/workers")
def get_run_workers(run_id: str):
    with get_conn() as conn:
        row = _get_run(conn, run_id)
    workers = _workers(row)
    return {"schema": "holoio/cairn-run-workers/1", "run_id": run_id, "agent_count": len(workers),
            "active_agents": sum(1 for w in workers if w.get("status") == "working"), "workers": workers}


@router.get("/{run_id}/charges")
def get_run_charges(run_id: str):
    with get_conn() as conn:
        row = _get_run(conn, run_id)
        charges = [dict(r) for r in conn.execute("SELECT * FROM run_charges WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()]
    out = []
    for c in charges:
        out.append({"id": c["id"], "step_no": c["step_no"], "agent": c["agent"], "purpose": c["purpose"], "model": c["model"],
                    "resolved_model": c["resolved_model"], "credits_charged": c["credits_charged"], "quote_micro_usd": c["quote_micro_usd"],
                    "credits_remaining": c["credit_remaining"], "receipt": c["receipt"], "receipt_sha256": c["receipt_sha256"],
                    "output": c["output"], "output_sha256": c["output_sha256"], "http_status": c["http_status"],
                    "meta": json.loads(c["meta_json"] or "{}"), "created_at": c["created_at"], "raw_response": c.get("raw_response")})
    return {"schema": "holoio/cairn-run-charges/1", "run_id": run_id, "paid_calls": row["paid_calls"],
            "credits_charged": row["credits_charged"], "quote_micro_usd": row["quote_micro_usd"],
            "credit_budget": row["credit_budget"], "charges": out}


@router.get("/{run_id}/plan")
def get_run_plan(run_id: str):
    with get_conn() as conn:
        row = _get_run(conn, run_id)
    plan = _plan_doc(row)
    idx = int(row["plan_index"] or 0)
    if plan.get("mode") == "auto":
        return {"schema": "holoio/cairn-run-plan/1", "run_id": run_id, "mode": "auto",
                "max_steps": row["max_steps"], "step_count": row["step_count"],
                "config": {k: v for k, v in plan.items() if k != "steps"}}
    steps = []
    for i, st in enumerate(plan.get("steps") or []):
        status = "done" if i < idx else ("active" if i == idx and row["status"] in ("running",) else "pending")
        steps.append({"index": i, "kind": st.get("kind"), "agent": st.get("agent"), "role": st.get("role"),
                      "from": st.get("from"), "paid_call": st.get("paid_call"), "model": st.get("model"),
                      "intent": st.get("intent"), "fact_preview": (st.get("fact") or st.get("description") or "")[:240],
                      "status": status})
    return {"schema": "holoio/cairn-run-plan/1", "run_id": run_id, "mode": "plan", "plan_index": idx,
            "plan_length": len(steps), "steps": steps}


@router.get("/{run_id}/events")
def get_run_events(run_id: str, after: int = 0, limit: int = 200):
    limit = max(1, min(500, int(limit)))
    with get_conn() as conn:
        _get_run(conn, run_id)
        steps = [dict(r) for r in conn.execute("SELECT * FROM run_steps WHERE run_id = ? AND id > ? ORDER BY id LIMIT ?", (run_id, int(after), limit)).fetchall()]
    return {"schema": "holoio/cairn-run-events/1", "run_id": run_id, "after": after, "count": len(steps), "events": steps}


@router.post("/{run_id}/hints", status_code=201)
def add_run_hint(run_id: str, body: AddHintRequest, request: Request):
    content = body.content.strip()
    if not content:
        raise HTTPException(422, "hint content must be non-empty")
    with get_conn() as conn:
        row = _get_run(conn, run_id)
        proj = conn.execute("SELECT status FROM projects WHERE id = ?", (row["project_id"],)).fetchone()
        if proj is None:
            raise HTTPException(404, "Project not found")
        now = _now()
        hid = next_hint_id(conn, row["project_id"])
        conn.execute("INSERT INTO hints (id, project_id, content, creator, created_at) VALUES (?, ?, ?, ?, ?)",
                     (hid, row["project_id"], content[:2000], (body.creator or "caller").strip()[:80], now))
        conn.execute("UPDATE runs SET last_event = ?, updated_at = ? WHERE id = ?", (f"Hint {hid} added by {body.creator or 'caller'}", now, run_id))
    return {"schema": "holoio/cairn-run-hint/1", "run_id": run_id, "hint": {"id": hid, "content": content[:2000], "creator": body.creator, "created_at": now}}


@router.get("/{run_id}/stream")
def stream_run_progress(run_id: str, max_seconds: int = 90):
    max_seconds = max(1, min(300, int(max_seconds)))

    def gen():
        last_sig = None
        t0 = time.time()
        while True:
            try:
                payload = _progress_payload(run_id)
            except HTTPException as e:
                yield f"event: error\ndata: {json.dumps({'error': e.detail})}\n\n"
                return
            sig = (payload["status"], payload["progress"]["step_count"], payload["progress"]["plan_index"],
                   payload["spend"]["credits_charged"], payload["current"]["updated_at"])
            if sig != last_sig:
                last_sig = sig
                yield "event: progress\ndata: " + json.dumps(payload) + "\n\n"
            else:
                yield ": keepalive\n\n"
            if payload["status"] in ("completed", "failed", "payment_blocked", "budget_blocked", "cancelled"):
                yield "event: done\ndata: " + json.dumps({"run_id": run_id, "status": payload["status"]}) + "\n\n"
                return
            if time.time() - t0 > max_seconds:
                return
            time.sleep(0.6)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/{run_id}/step")
def step_run(run_id: str, request: Request):
    keeper = _is_keeper(request)
    with get_conn() as conn:
        row = _get_run(conn, run_id)
        if not keeper:
            session = _caller_session(request)
            if not session or not hmac.compare_digest(session, row["session_token"]):
                raise HTTPException(403, "provide matching X-Holosol-Session or call via keeper")
        if row["status"] in ("completed", "cancelled"):
            return serialize_run(row, keeper=keeper)
        if row["status"] in ("payment_blocked", "budget_blocked", "failed"):
            # allow public step to retry payment_blocked with session; keep others stopped
            if row["status"] in ("payment_blocked",) and not keeper:
                conn.execute("UPDATE runs SET status = 'running', last_error = NULL WHERE id = ?", (run_id,))
                row = _get_run(conn, run_id)
            else:
                return serialize_run(row, keeper=keeper)
        _execute_step(conn, row, keeper=keeper)
        # serialize inside a fresh read after commit happens when context exits? Need commit before read.
    with get_conn() as conn:
        row = _get_run(conn, run_id)
    return serialize_run(row, keeper=keeper)


@router.post("/{run_id}/resume")
def resume_run(run_id: str, body: ResumeRunRequest, request: Request):
    session = _caller_session(request)
    if not SESSION_RE.match(session):
        raise HTTPException(400, "X-Holosol-Session required to resume")
    with get_conn() as conn:
        row = _get_run(conn, run_id)
        if row["status"] in ("completed", "cancelled"):
            raise HTTPException(409, f"Run is {row['status']}")
        budget = body.credit_budget if body.credit_budget is not None else row["credit_budget"]
        max_steps = body.max_steps if body.max_steps is not None else row["max_steps"]
        conn.execute("UPDATE runs SET session_token = ?, credit_budget = ?, max_steps = ?, status = 'queued', last_error = NULL, updated_at = ? WHERE id = ?",
                     (session, budget, max_steps, _now(), run_id))
        row = _get_run(conn, run_id)
    return serialize_run(row)


@router.post("/{run_id}/cancel")
def cancel_run(run_id: str, request: Request):
    keeper = _is_keeper(request)
    with get_conn() as conn:
        row = _get_run(conn, run_id)
        if not keeper:
            session = _caller_session(request)
            if not session or not hmac.compare_digest(session, row["session_token"]):
                raise HTTPException(403, "provide matching X-Holosol-Session or call via keeper")
        if row["status"] == "completed":
            raise HTTPException(409, "Run already completed")
        conn.execute("UPDATE runs SET status = 'cancelled', last_event = 'Run cancelled', updated_at = ? WHERE id = ?", (_now(), run_id))
        row = _get_run(conn, run_id)
    return serialize_run(row)
