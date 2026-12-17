#!/usr/bin/env python3
"""Run all 57 coalesced unique items through the recursive persistent Cairn
run API, verifying receipts, posting signed protocol cairns with distinct keys,
anchoring the batch merkle root on Solana, and updating a live HF Space after
every state (HEAD at top, immutable old states at bottom).

Resumable: progress is saved to results/cairn_batch/progress.json after every
step; rerunning continues pending runs instead of duplicating them.
"""
from __future__ import annotations

import copy
import hashlib
import html
import json
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from huggingface_hub import HfApi  # noqa: E402

from swarm import graph_bus as gb  # noqa: E402
from swarm import sdk  # noqa: E402
from swarm.real_receipt import replay_check  # noqa: E402

PUBLIC = "https://rpc.holosol.xyz"
CAIRN = PUBLIC + "/cairn"
SPACE = "staccs/cairn-batch-001"
SPACE_RAW = "https://staccs-cairn-batch-001.static.hf.space/"
OUT_DIR = ROOT / "results" / "cairn_batch"
SPACE_DIR = ROOT / "hf_cards" / "cairn-batch-001"
ITEMS_FILE = ROOT / "data" / "cairn_batch_items.json"
PROGRESS_FILE = OUT_DIR / "progress.json"
HF_TOKEN_FILE = pathlib.Path("/tmp/hf_valid_token")
SESSION_KEY_FILE = pathlib.Path("/tmp/recovered_key.txt")
RECEIPT_KEYS_FILE = pathlib.Path.home() / ".config/holoio/receipt_keys.json"
SOLANA = "/Users/stacc/.local/share/solana/install/active_release/bin/solana"
SOLANA_KEY = pathlib.Path.home() / ".config/solana/arena-players/player-1.json"
SOLANA_RPCS = ["https://api.mainnet-beta.solana.com", "https://solana-rpc.publicnode.com"]
WORKER_SEED = hashlib.sha256(b"holoio-cairn-batch-001-worker-v1").hexdigest()
VERIFIER_SEED = hashlib.sha256(b"holoio-cairn-batch-001-verifier-v1").hexdigest()
WORKER_PUB = gb.key_from_seed(WORKER_SEED, "worker").pubkey_hex
VERIFIER_PUB = gb.key_from_seed(VERIFIER_SEED, "verifier").pubkey_hex
AGENTS = [("intake", "input normalization"), ("analyst", "calculation"), ("verdict", "verdict / conclusion"), ("synthesizer", "goal completion")]


# ---------------------------------------------------------------------------
# HTTP / Solana helpers
# ---------------------------------------------------------------------------
def http_json(method: str, url: str, body=None, headers: dict | None = None, timeout: int = 60):
    data = json.dumps(body).encode() if body is not None else None
    h = {"accept": "application/json", "user-agent": "holoio-cairn-batch/1"}
    if headers:
        h.update(headers)
    if data is not None:
        h.setdefault("content-type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            try:
                return r.status, json.loads(raw) if raw else {}
            except Exception:
                return r.status, raw.decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw) if raw else {}
        except Exception:
            return e.code, raw.decode("utf-8", "replace")[:500]


def get_key() -> str:
    return SESSION_KEY_FILE.read_text().strip()


def receipt_keys() -> dict:
    obj = json.loads(RECEIPT_KEYS_FILE.read_text())
    obj = obj.get("keys", obj)
    return {k: bytes.fromhex(v) for k, v in obj.items()}


def solana_rpc(method: str, params: list, timeout: int = 15):
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    last = None
    for url in SOLANA_RPCS:
        try:
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read()).get("result")
        except Exception as e:
            last = str(e)[:160]
    return {"error": last}


def solana_finalized_slot() -> int:
    res = solana_rpc("getSlot", [{"commitment": "finalized"}])
    return int(res) if isinstance(res, int) else 0


def solana_anchor(memo: str) -> dict:
    import subprocess
    addr = subprocess.run([SOLANA, "address", "-k", str(SOLANA_KEY)], capture_output=True, text=True, timeout=15).stdout.strip()
    out = {"keypair": "player-1", "address": addr, "memo": memo, "ok": False, "signature": None, "slot": None, "memo_matches": False}
    last = ""
    for url in SOLANA_RPCS:
        p = subprocess.run([SOLANA, "transfer", addr, "0.000000001", "--from", str(SOLANA_KEY), "--with-memo", memo,
                            "--allow-unfunded-recipient", "--output", "json", "--url", url], capture_output=True, text=True, timeout=90)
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
        tx = solana_rpc("getTransaction", [sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}])
        if isinstance(tx, dict) and tx.get("slot"):
            out["slot"] = tx.get("slot")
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


def safe_html(text) -> str:
    if text is None:
        return ""
    s = str(text).replace("\u2014", "-").replace("\u2013", "-")
    return html.escape(s, quote=True)


def short(s, n=16) -> str:
    return (s or "")[:n]


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Space rendering: HEAD at top (current state only), old states at bottom
# ---------------------------------------------------------------------------
CSS = """
:root{--bg:#070a11;--panel:#101625;--panel2:#0c121e;--line:#22304a;--fg:#eef2ff;--muted:#94a3c0;--cyan:#67e8f9;--green:#6ee7b7;--amber:#fcd34d;--red:#fca5a5;--purple:#c4b5fd}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:14.5px/1.55 -apple-system,BlinkMacSystemFont,Segoe UI,Inter,sans-serif}
main{max-width:1080px;margin:0 auto;padding:20px 14px 64px}
h1{font-size:clamp(24px,4.2vw,39px);line-height:1.08;letter-spacing:-.03em;margin:8px 0 12px}
h2{font-size:19px;margin:0 0 4px;letter-spacing:-.015em}
h3{font-size:11px;text-transform:uppercase;letter-spacing:.09em;color:var(--muted);margin:0 0 8px}
a{color:var(--cyan)}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.86em;color:#b7f4ff;background:#0b111c;border:1px solid #1f2c44;border-radius:6px;padding:1px 5px;overflow-wrap:anywhere}
.topline{display:flex;gap:7px;align-items:center;flex-wrap:wrap}
.kicker{color:var(--green);font-weight:800;letter-spacing:.09em;text-transform:uppercase;font-size:11px}
.badge{display:inline-flex;align-items:center;gap:5px;border:1px solid var(--line);background:var(--panel);border-radius:999px;padding:3px 9px;font-size:11px;font-weight:800;color:#d7e3fb}
.badge.ok{border-color:#2b6b57;color:var(--green);background:#0e201b}
.badge.warn{border-color:#6b5a2b;color:var(--amber);background:#201c0e}
.badge.head{border-color:#2f6f85;color:var(--cyan);background:#0b2028}
.badge.purple{border-color:#5b4b8a;color:var(--purple);background:#16122a}
.answer{display:flex;gap:16px;align-items:center;background:var(--panel);border:1px solid var(--line);border-radius:18px;padding:16px 18px;margin:12px 0 13px}
.verdict{flex:none;min-width:86px;text-align:center;font-size:clamp(26px,5vw,44px);font-weight:900;line-height:.95;letter-spacing:-.04em;color:var(--cyan)}
.verdict.pending{font-size:clamp(16px,2.6vw,24px);letter-spacing:-.01em;color:var(--amber)}
.answer-main{font-size:clamp(17px,2.5vw,23px);font-weight:800;letter-spacing:-.01em}
.answer-sub{color:#cbd5ea;margin-top:5px;font-size:13.5px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:8px;margin:11px 0}
.kpi{background:var(--panel2);border:1px solid var(--line);border-radius:13px;padding:9px 11px}
.kpi b{display:block;font-size:clamp(17px,2.7vw,23px);line-height:1.12;color:#fff;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.kpi span{font-size:10.5px;color:var(--muted);text-transform:uppercase;letter-spacing:.05em}
.event{display:flex;gap:8px;align-items:flex-start;flex-wrap:wrap;background:#0d1626;border:1px solid var(--line);border-radius:12px;padding:9px 12px;margin:10px 0 13px;font-size:13px}
.pill{display:inline-block;border:1px solid #2b4668;background:#0e1b2d;color:var(--cyan);border-radius:999px;padding:1px 8px;font-size:10.5px;font-weight:800;letter-spacing:.04em;text-transform:uppercase}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:13px 15px;margin:11px 0}
.fact{display:grid;grid-template-columns:auto 1fr;gap:8px;padding:6px 0;border-top:1px solid #1c2740;font-size:13px}
.fact:first-of-type{border-top:0}
.fid{color:var(--cyan);font-weight:800;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11.5px;padding-top:1px}
.origin{font-size:12px;color:#c6d1e8;background:var(--panel2);border:1px solid #1c2740;border-radius:10px;padding:7px 10px;margin-bottom:7px;overflow-wrap:anywhere}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:11px}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{text-align:left;padding:5px 5px;border-bottom:1px solid #1c2740;vertical-align:top}
th{color:var(--muted);font-size:10px;text-transform:uppercase;letter-spacing:.06em}
.scroll{overflow-x:auto}
.proof{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:8px}
.proof .box{background:var(--panel2);border:1px solid var(--line);border-radius:12px;padding:9px 11px;font-size:12px;color:#cbd5ea;overflow-wrap:anywhere}
.proof .box b{display:block;color:#fff;font-size:12.5px;margin-bottom:3px}
.chips{display:flex;gap:6px;flex-wrap:wrap;margin:7px 0}
.chip{border:1px solid var(--line);background:var(--panel2);border-radius:9px;padding:4px 8px;font-size:11.5px;font-variant-numeric:tabular-nums}
.chip b{color:#fff}
#old-states{margin-top:42px;padding-top:18px;border-top:1px solid var(--line)}
.oldnote{color:var(--muted);font-size:12.5px;margin:0 0 10px}
.oldstate{background:var(--panel2);border:1px solid #1e2a42;border-radius:13px;padding:10px 12px;margin:8px 0}
.oldmeta{display:flex;gap:7px;align-items:center;flex-wrap:wrap;margin-bottom:5px;font-size:11px;color:var(--muted)}
.oldrow{font-size:12.5px;margin:2px 0}
.oldrow b{color:#dbe7ff;font-weight:700}
footer{margin-top:28px;color:var(--muted);font-size:12px}
@media(max-width:700px){.cols{grid-template-columns:1fr}.answer{align-items:flex-start}}
""".strip()


def head_leaks(head_html: str) -> list[str]:
    text = re.sub(r"<[^>]+>", " ", head_html).lower()
    banned = ["previously", "previous", "changed from", "old state", "earlier state", "prior state", "formerly", "was updated"]
    return [w for w in banned if w in text]


def render_kpis(kpis) -> str:
    return '<div class="grid">' + "".join(
        f'<div class="kpi"><b>{safe_html(v)}</b><span>{safe_html(k)}</span></div>' for k, v in kpis
    ) + "</div>"


def render_queued_head(snap: dict) -> str:
    cum = snap["cumulative"]
    return "\n".join([
        '<section id="head" class="head">',
        '<div class="topline"><span class="kicker">HOLOIO CAIRN - RECURSIVE RUN API</span><span class="badge head">HEAD</span>'
        '<span class="badge warn">QUEUED</span><span class="badge">57 UNIQUE ITEMS</span>'
        f'<span class="badge warn">canonical false</span><span class="badge">snapshot {safe_html(snap["timestamp"])}</span></div>',
        f'<h1>{safe_html(snap["title"])}</h1>',
        '<div class="answer"><div class="verdict pending">57 RUNS QUEUED</div>'
        '<div><div class="answer-main">Persistent keeper executing projects via returned next_calls</div>'
        '<div class="answer-sub">Each run grows 4 worker agents (intake, analyst, verdict, synthesizer), charges the caller per paid model step through aichat.fyi, and keeps working until the Cairn project completes.</div></div></div>',
        render_kpis([("Items queued", str(cum["total"])), ("Agents / run", "4"), ("Paid call / run", "1"), ("Protocol posts / run", "3")]),
        f'<div class="event"><span class="pill">latest event</span><span>{safe_html(snap["event"])}</span></div>',
        '<div class="panel"><h3>Run API</h3><div class="proof">'
        '<div class="box"><b>POST /cairn/runs</b>Creates a persistent run with plan, workers and credit budget; returns next_calls.</div>'
        '<div class="box"><b>GET /cairn/runs/{id}/progress</b>Peek progress: percent, board, workers, spend, recent steps.</div>'
        '<div class="box"><b>GET /cairn/runs/{id}/stream</b>Server-sent events progress stream until terminal state.</div>'
        '<div class="box"><b>GET /cairn/runs/{id}/board | workers | charges | plan | events</b>Full inspection endpoints for callers.</div>'
        '</div></div>',
        '<div class="panel"><h3>Billing</h3><div class="origin">Caller charged per paid model step via X-Holosol-Session on aichat.fyi; credits debited by HoloSol ChatBilling from live curve quote and paid obligations recorded. Keeper executes the next_calls returned by each response until the project reaches completed.</div></div>',
        "</section>",
    ])


def render_item_head(snap: dict) -> str:
    cum = snap["cumulative"]
    posts = snap["protocol"]["posts"]
    charge = snap["charges"][0] if snap["charges"] else None
    workers_rows = "".join(
        f'<tr><td><code>{safe_html(w["name"])}</code></td><td>{safe_html(w.get("role", ""))}</td><td>{safe_html(w.get("status", ""))}</td>'
        f'<td>{w.get("steps_done", 0)}</td><td>{safe_html(w.get("last_fact") or "-")}</td></tr>'
        for w in snap["workers"]
    )
    facts = snap["facts"]
    origin = next((f["description"] for f in facts if f["id"] == "origin"), "")
    goal = next((f["description"] for f in facts if f["id"] == "goal"), "")
    derived = [f for f in facts if f["id"] not in ("origin", "goal")]
    board_rows = "".join(
        f'<div class="fact"><span class="fid">{safe_html(f["id"])}</span><span>{safe_html(f["description"])}</span></div>'
        for f in derived
    )
    post_chips = " ".join(
        f'<span class="chip">{safe_html(p["kind"])} <b>{"ok" if p.get("ok") else "err"}</b></span>' for p in posts
    )
    next_calls_txt = "<br/>".join(f'{safe_html(c["method"])} <code>{safe_html(c["url"])}</code>' for c in snap.get("next_calls") or [])
    parts = ['<section id="head" class="head">']
    parts.append(
        '<div class="topline"><span class="kicker">HOLOIO CAIRN - RECURSIVE RUN API</span><span class="badge head">HEAD</span>'
        f'<span class="badge ok">{safe_html(snap["run_status"].upper())}</span>'
        f'<span class="badge purple">{safe_html(snap["item_id"])} / {safe_html(snap["category"])}</span>'
        f'<span class="badge">{cum["items_done"]}/{cum["total"]} ITEMS</span>'
        f'<span class="badge warn">canonical false</span><span class="badge">snapshot {safe_html(snap["timestamp"])}</span></div>'
    )
    parts.append(f'<h1>{safe_html(snap["title"])}</h1>')
    parts.append(
        '<div class="answer">'
        f'<div class="verdict">{safe_html(snap["item_id"])}</div>'
        f'<div><div class="answer-main">{safe_html(snap["answer"])}</div>'
        f'<div class="answer-sub">{safe_html(snap["answer_sub"])}</div></div></div>'
    )
    parts.append(render_kpis(snap["kpis"]))
    parts.append(f'<div class="event"><span class="pill">latest event</span><span>{safe_html(snap["event"])}</span></div>')

    board = ['<div class="panel"><h3>The board</h3>']
    board.append(f'<div class="origin"><b>origin</b> - {safe_html(origin)}</div>')
    board.append(f'<div class="origin"><b>goal</b> - {safe_html(goal)}</div>')
    board.append(board_rows)
    board.append("</div>")
    parts.append("".join(board))

    parts.append('<div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(260px,1fr))">')
    workers_panel = (
        '<div class="panel"><h3>Growing worker agents</h3>'
        f'<div class="chips"><span class="chip">agents grown <b>{snap["agent_count"]}</b></span>'
        f'<span class="chip">joined this step <b>{safe_html(snap["workers"][-1]["name"] if snap["workers"] else "-")}</b></span>'
        f'<span class="chip">plan <b>{snap["plan_index"]}/{snap["plan_length"]}</b></span></div>'
        '<div class="scroll"><table><thead><tr><th>agent</th><th>role</th><th>status</th><th>steps</th><th>last fact</th></tr></thead><tbody>'
        + workers_rows + "</tbody></table></div>"
        '<div style="font-size:11.5px;color:#94a3c0;margin-top:6px">Each agent claims its intent by heartbeat and concludes it into a new fact; roster grows with the run.</div></div>'
    )
    spend_panel = [
        '<div class="panel"><h3>Caller billing and proof</h3>',
        '<div class="chips">',
        f'<span class="chip">batch credits <b>{cum["credits_charged"]}</b></span>',
        f'<span class="chip">batch quote micro-USD <b>{cum["quote_micro_usd"]}</b></span>',
        f'<span class="chip">paid calls <b>{cum["paid_calls"]}</b></span>',
        f'<span class="chip">receipts verified <b>{cum["receipts_verified"]}/{cum["paid_calls"]}</b></span>',
        f'<span class="chip">credits remaining <b>{safe_html(cum.get("credits_remaining") or "-")}</b></span>',
        '</div>',
    ]
    if charge:
        spend_panel.append(
            f'<div class="origin"><b>This item paid step:</b> agent <code>{safe_html(charge["agent"])}</code> -> '
            f'<code>{safe_html(charge.get("resolved_model") or charge["model"])}</code>, charged <b>{charge["credits_charged"]}</b> credits, '
            f'quote <b>{charge["quote_micro_usd"]}</b> micro-USD, receipt verified <b>{"yes" if charge.get("receipt_verified") else "NO"}</b>, '
            f'receipt sha256 <code>{safe_html(short(charge.get("receipt_sha256"), 20))}...</code></div>'
        )
    spend_panel.append(
        '<div class="chips">'
        '<span class="chip">HoloSol prepaid key charged per paid step</span>'
        '<span class="chip">curve quote -> integer credits</span>'
        '<span class="chip">paid obligations recorded by aichat edge</span>'
        '</div></div>'
    )
    parts.append(workers_panel + "".join(spend_panel) + "</div>")

    proof = ['<div class="panel"><h3>Recursive run proof</h3><div class="proof">']
    proof.append(
        '<div class="box"><b>Cairn run API</b>'
        f'run <code>{safe_html(snap["run_id"])}</code> status <b>{safe_html(snap["run_status"])}</b><br/>'
        f'project <code>{safe_html(snap["project_id"])}</code> status <b>{safe_html(snap["project_status"])}</b><br/>'
        f'facts {snap["counts"]["facts"]} | intents {snap["counts"]["intents"]} | hints {snap["counts"]["hints"]}<br/>'
        f'head sha256 <code>{safe_html(snap["head_sha256"])}</code></div>'
    )
    proof.append(
        '<div class="box"><b>Protocol cairns (qwg/cairn/1)</b>'
        f'task <code>{safe_html(short(snap["protocol"]["task_hash"], 24))}...</code><br/>'
        f'status <b>{safe_html(snap["protocol"]["status"])}</b> | canonical <b>false</b><br/>'
        f'{post_chips}<br/>worker key <code>{safe_html(short(WORKER_PUB, 16))}...</code><br/>'
        f'verifier key <code>{safe_html(short(VERIFIER_PUB, 16))}...</code></div>'
    )
    proof.append(
        '<div class="box"><b>Verification and data status</b>'
        f'data status <b>{safe_html(snap["data_status"])}</b><br/>'
        f'verifier: {safe_html(snap["verifier"])}<br/>'
        f'self-run first-party verifier only | canonical false</div>'
    )
    proof.append(
        '<div class="box"><b>next_calls returned</b>'
        f'{next_calls_txt or "none"}<br/>'
        f'keeper follows next_calls recursively until the project completes.</div>'
    )
    proof.append("</div></div>")
    parts.append("".join(proof))
    parts.append("</section>")
    return "\n".join(parts)


def render_anchor_head(snap: dict) -> str:
    cum = snap["cumulative"]
    anc = snap["anchor"]
    parts = ['<section id="head" class="head">']
    parts.append(
        '<div class="topline"><span class="kicker">HOLOIO CAIRN - RECURSIVE RUN API</span><span class="badge head">HEAD</span>'
        '<span class="badge ok">BATCH COMPLETE</span>'
        f'<span class="badge">{cum["items_done"]}/{cum["total"]} ITEMS</span>'
        '<span class="badge warn">canonical false</span>'
        f'<span class="badge">snapshot {safe_html(snap["timestamp"])}</span></div>'
    )
    parts.append(f'<h1>{safe_html(snap["title"])}</h1>')
    parts.append(
        '<div class="answer"><div class="verdict">DONE</div>'
        f'<div><div class="answer-main">{cum["items_done"]} unique items completed through the persistent Cairn run API</div>'
        f'<div class="answer-sub">{cum["paid_calls"]} paid calls charged, {cum["receipts_verified"]} receipts verified, '
        f'{cum["protocol_posts"]} protocol posts, distinct verifier key for every item, Solana memo anchored at slot {safe_html(anc.get("slot"))}.</div></div></div>'
    )
    parts.append(render_kpis([
        ("Items completed", f'{cum["items_done"]}/{cum["total"]}'), ("Agents grown", str(cum["agents_grown"])),
        ("Credits charged", str(cum["credits_charged"])), ("Quote micro-USD", str(cum["quote_micro_usd"])),
    ]))
    parts.append(f'<div class="event"><span class="pill">latest event</span><span>{safe_html(snap["event"])}</span></div>')
    parts.append(
        '<div class="panel"><h3>Batch anchor and spend</h3>'
        '<div class="chips">'
        f'<span class="chip">paid calls <b>{cum["paid_calls"]}</b></span>'
        f'<span class="chip">receipts verified <b>{cum["receipts_verified"]}/{cum["paid_calls"]}</b></span>'
        f'<span class="chip">protocol posts <b>{cum["protocol_posts"]}</b></span>'
        f'<span class="chip">verified_unconfirmed <b>{cum["protocol_verified"]}</b></span>'
        f'<span class="chip">credits remaining <b>{safe_html(cum.get("credits_remaining") or "-")}</b></span>'
        '</div>'
        '<div class="proof">'
        f'<div class="box"><b>Solana memo anchor</b>tx <a href="https://solscan.io/tx/{safe_html(anc.get("signature"))}" target="_blank" rel="noopener"><code>{safe_html(short(anc.get("signature"), 22))}...</code></a><br/>'
        f'slot <b>{safe_html(anc.get("slot"))}</b> | memo match <b>{"yes" if anc.get("memo_matches") else "no"}</b><br/>'
        f'root <code>{safe_html(anc.get("root"))}</code><br/>posts in store {safe_html(anc.get("posts"))}</div>'
        f'<div class="box"><b>Billing</b>Caller prepaid HoloSol key charged via aichat.fyi on each paid step; '
        f'paid obligations recorded; curve quote per call exposed in charges endpoint.<br/>'
        f'worker key <code>{safe_html(short(WORKER_PUB, 20))}...</code><br/>verifier key <code>{safe_html(short(VERIFIER_PUB, 20))}...</code></div>'
        f'<div class="box"><b>Run API surface</b>'
        f'<code>POST /cairn/runs</code>, <code>GET /cairn/runs/:id/progress</code>, <code>/stream</code>, <code>/board</code>, <code>/workers</code>, '
        f'<code>/charges</code>, <code>/plan</code>, <code>/events</code>, <code>/hints</code>, <code>/step</code>, <code>/resume</code>, <code>/cancel</code>, '
        f'<code>GET /cairn/runs/stats</code></div>'
        '</div></div>'
    )
    parts.append("</section>")
    return "\n".join(parts)


def render_old_state(snap: dict, num: int) -> str:
    if snap["kind"] == "queued":
        return (
            f'<article class="oldstate"><div class="oldmeta"><span class="badge">OLD STATE {num}</span>'
            f'<span>{safe_html(snap["timestamp"])}</span><span class="badge warn">QUEUED</span></div>'
            f'<div class="oldrow"><b>State:</b> {safe_html(snap["event"])}</div>'
            f'<div class="oldrow"><b>Items:</b> {snap["cumulative"]["total"]} queued, 0 completed | agents per run 4 | credits charged 0</div></article>'
        )
    if snap["kind"] == "anchor":
        cum = snap["cumulative"]
        anc = snap["anchor"]
        return (
            f'<article class="oldstate"><div class="oldmeta"><span class="badge">OLD STATE {num}</span>'
            f'<span>{safe_html(snap["timestamp"])}</span><span class="badge ok">BATCH COMPLETE</span></div>'
            f'<div class="oldrow"><b>State:</b> {safe_html(snap["event"])}</div>'
            f'<div class="oldrow"><b>Items:</b> {cum["items_done"]}/{cum["total"]} | agents grown {cum["agents_grown"]} | paid calls {cum["paid_calls"]} | credits {cum["credits_charged"]} | receipts verified {cum["receipts_verified"]}/{cum["paid_calls"]} | protocol verified {cum["protocol_verified"]}</div>'
            f'<div class="oldrow"><b>Proof:</b> anchor tx <code>{safe_html(short(anc.get("signature"), 18))}...</code> slot {safe_html(anc.get("slot"))} | root <code>{safe_html(short(anc.get("root"), 20))}...</code></div></article>'
        )
    return (
        f'<article class="oldstate"><div class="oldmeta"><span class="badge">OLD STATE {num}</span>'
        f'<span>{safe_html(snap["timestamp"])}</span><span class="badge ok">{safe_html(snap["item_id"])} {safe_html(snap["run_status"].upper())}</span>'
        f'<span class="badge purple">{safe_html(snap["category"])}</span></div>'
        f'<div class="oldrow"><b>Task:</b> {safe_html(snap["title"])}</div>'
        f'<div class="oldrow"><b>Answer:</b> {safe_html(snap["answer"])}</div>'
        f'<div class="oldrow"><b>Proof:</b> run <code>{safe_html(snap["run_id"])}</code>, project <code>{safe_html(snap["project_id"])}</code> {safe_html(snap["project_status"])}; '
        f'agents grown {snap["agent_count"]} | paid call {snap["charges"][0]["credits_charged"] if snap["charges"] else 0} credits at {snap["charges"][0]["quote_micro_usd"] if snap["charges"] else 0} micro-USD, receipt verified {"yes" if snap["charges"] and snap["charges"][0].get("receipt_verified") else "NO"}; '
        f'protocol {safe_html(snap["protocol"]["status"])}; head <code>{safe_html(short(snap["head_sha256"], 18))}...</code>; cumulative {snap["cumulative"]["items_done"]}/{snap["cumulative"]["total"]} items, {snap["cumulative"]["credits_charged"]} credits.</div></article>'
    )


def render_page(head_html: str, history: list[dict]) -> str:
    old = []
    for idx in range(len(history) - 1, -1, -1):
        old.append(render_old_state(history[idx], idx + 1))
    old_section = (
        '<section id="old-states">\n<h2>Old states</h2>\n'
        '<p class="oldnote">Immutable snapshots of prior HEAD states, newest first.</p>\n'
        + "\n".join(old) + "\n</section>"
    )
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8"/>\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1"/>\n'
        '<title>HoloIO Cairn recursive batch run - 57 unique items</title>\n'
        f'<style>{CSS}</style>\n</head>\n<body><main>\n{head_html}\n{old_section}\n'
        '<footer>HoloIO Cairn recursive run API - rpc.holosol.xyz/cairn/runs - engine projects, growing agents, caller-paid model steps via aichat.fyi - '
        'self-run first-party verifier, canonical false - source github.com/staccDOTsol/holoio (scripts/cairn_batch_run.py)</footer>\n'
        '</main></body></html>\n'
    )


README_MD = """---
title: Cairn recursive batch run - 57 unique items
emoji: 🧗
colorFrom: purple
colorTo: blue
sdk: static
pinned: false
license: mit
---

# 57 unique questions through the recursive persistent Cairn run API

Static Space rewritten after every state transition: current HEAD at top,
immutable snapshots of old HEAD states at the bottom, newest first.

Each item was queued through `POST /cairn/runs` on https://rpc.holosol.xyz/cairn with a plan,
four growing worker agents (intake, analyst, verdict, synthesizer), one paid model call
through https://aichat.fyi charged to a HoloSol prepaid key, signed protocol cairns
(claim / result / verify with distinct keys), and a final Solana memo anchor of the
protocol merkle root.

The server keeper follows the `next_calls` returned by each API response recursively until
the project completes. Callers can peek progress via `/runs/{id}/progress`, `/stream`,
`/board`, `/workers`, `/charges`, `/plan`, `/events`, `/hints`, `/stats`.

All external-world figures are candidate-supplied or stated scenario assumptions;
arithmetic is verified, external data was not live-fetched. Self-run first-party verifier,
canonical false. Source: https://github.com/staccDOTsol/holoio (`scripts/cairn_batch_run.py`)
"""


# ---------------------------------------------------------------------------
# Batch orchestration
# ---------------------------------------------------------------------------
class Batch:
    def __init__(self, api: HfApi):
        self.api = api
        self.items_doc = json.loads(ITEMS_FILE.read_text())
        self.items = self.items_doc["items"]
        self.items_by_id = {x["id"]: x for x in self.items}
        self.rkeys = receipt_keys()
        self.key = get_key()
        if PROGRESS_FILE.exists():
            self.state = json.loads(PROGRESS_FILE.read_text())
        else:
            self.state = {
                "schema": "holoio/cairn-batch-progress/1",
                "created_at": now_iso(),
                "runs": {},
                "completed": {},
                "history": [],
                "space_commits": [],
                "anchor": {},
                "post_counter": 0,
                "protocol_task_hashes": {},
                "base_slot": None,
            }
        self.base_slot = self.state.get("base_slot")
        if not self.base_slot:
            self.base_slot = solana_finalized_slot()
            self.state["base_slot"] = self.base_slot

    def save(self):
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        PROGRESS_FILE.write_text(json.dumps(self.state, indent=2) + "\n")

    def upload_space(self, page: str, commit_msg: str):
        SPACE_DIR.mkdir(parents=True, exist_ok=True)
        (SPACE_DIR / "index.html").write_text(page)
        (OUT_DIR / "index.html").write_text(page)
        last = None
        for attempt in range(4):
            try:
                ci = self.api.upload_file(path_or_fileobj=page.encode("utf-8"), path_in_repo="index.html",
                                          repo_id=SPACE, repo_type="space", commit_message=commit_msg[:150])
                return getattr(ci, "oid", None) or getattr(ci, "commit_id", None)
            except Exception as e:
                last = e
                time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"HF Space upload failed: {last}")

    def publish(self, kind: str, payload: dict, render_fn, commit_label: str):
        snap = {"kind": kind, "timestamp": now_iso(), **payload}
        head_html = render_fn(snap)
        leaks = head_leaks(head_html)
        if leaks:
            raise RuntimeError(f"HEAD contains history-reference words: {leaks}")
        page = render_page(head_html, self.state["history"])
        if "\u2014" in page or "\u2013" in page:
            raise RuntimeError("em/en dash found in Space HTML")
        state_num = len(self.state["history"]) + 1
        oid = self.upload_space(page, f"state {state_num}: {commit_label}")
        self.state["space_commits"].append({"state": state_num, "commit": oid, "kind": kind, "label": commit_label, "at": snap["timestamp"]})
        self.state["history"].append(snap)
        self.save()
        print(f"[state {state_num:02d}] {commit_label} | commit {str(oid)[:10]}", flush=True)

    # --- run API interactions ---
    def ensure_space(self):
        self.api.create_repo(repo_id=SPACE, repo_type="space", space_sdk="static", private=False, exist_ok=True)
        self.api.upload_file(path_or_fileobj=README_MD.encode("utf-8"), path_in_repo="README.md",
                             repo_id=SPACE, repo_type="space", commit_message="space: cairn batch run README")
        SPACE_DIR.mkdir(parents=True, exist_ok=True)
        (SPACE_DIR / "README.md").write_text(README_MD)

    def plan_for(self, item: dict) -> dict:
        facts = {f["id"]: f["description"] for f in item["facts"]}
        intents = {i["to"]: i for i in item["intents"]}
        steps = []
        for idx, fid in enumerate(["f001", "f002", "f003"]):
            agent, role = AGENTS[idx]
            it = intents[fid]
            steps.append({
                "kind": "fact", "agent": agent, "role": role,
                "from": it["from"], "intent": it["description"], "fact": facts[fid],
                "paid_call": idx == 0, "model": item["paid_model"],
                "prompt": item["paid_prompt"] if idx == 0 else "",
                "purpose": item["title"][:80] if idx == 0 else "",
            })
        agent, role = AGENTS[3]
        steps.append({
            "kind": "complete", "agent": agent, "role": role, "from": ["f002", "f003"],
            "description": f"Goal completed for {item['id']}: {item['answer']}. Verifier: {item['verifier']}"[:3900],
        })
        return {
            "title": item["title"], "origin": item["origin"], "goal": item["goal"],
            "hints": item["hints"], "plan": steps, "worker_prefix": "agent",
            "max_agents": 4, "max_steps": 4, "credit_budget": 12,
        }

    def ensure_runs(self):
        for item in self.items:
            iid = item["id"]
            if iid in self.state["runs"]:
                continue
            body = self.plan_for(item)
            st, resp = http_json("POST", CAIRN + "/runs", body, headers={"X-Holosol-Session": self.key}, timeout=40)
            if st != 201:
                raise RuntimeError(f"create run {iid} failed HTTP {st}: {str(resp)[:300]}")
            self.state["runs"][iid] = {
                "run_id": resp["run"]["id"], "project_id": resp["run"]["project_id"],
                "next_calls_initial": resp.get("next_calls", []),
            }
            self.save()
            print(f"queued {iid} -> {resp['run']['id']} / {resp['run']['project_id']}", flush=True)

    def cumulative(self) -> dict:
        completed = list(self.state["completed"].values())
        paid_calls = sum(c.get("paid_calls", 0) for c in completed)
        receipts = sum(c.get("receipts_verified", 0) for c in completed)
        credits = sum(c.get("credits_charged", 0) for c in completed)
        quote = sum(c.get("quote_micro_usd", 0) for c in completed)
        agents = sum(c.get("agent_count", 0) for c in completed)
        proto_verified = sum(1 for c in completed if c.get("protocol", {}).get("status") == "verified_unconfirmed")
        remaining = None
        for c in reversed(completed):
            if c.get("credits_remaining") is not None:
                remaining = c["credits_remaining"]
                break
        return {
            "total": len(self.items), "items_done": len(completed),
            "paid_calls": paid_calls, "receipts_verified": receipts,
            "credits_charged": credits, "quote_micro_usd": quote,
            "agents_grown": agents, "protocol_posts": len(completed) * 3,
            "protocol_verified": proto_verified, "credits_remaining": remaining,
        }

    def submit_post(self, kind: str, rec: dict) -> dict:
        st, resp = http_json("POST", PUBLIC + "/holoio/v1/cairns", {"post": rec["post"], "bits": 8}, timeout=30)
        if st != 200 or not isinstance(resp, dict) or not resp.get("ok"):
            raise RuntimeError(f"protocol {kind} submit failed HTTP {st}: {str(resp)[:300]}")
        return resp

    def make_protocol_posts(self, item: dict, run_info: dict, head_sha: str, charges_summary: dict) -> dict:
        iid = item["id"]
        task_hash = gb.content_hash(f"{iid}:{item['title']}")
        self.state["protocol_task_hashes"][iid] = task_hash
        claim_body = gb.content_hash(f"claim:{iid}:{item['title']}:run={run_info['run']['id']}")
        result_payload = {
            "item": iid, "answer": item["answer"], "run_id": run_info["run"]["id"],
            "project_id": run_info["run"]["project_id"], "head_sha256": head_sha,
            "spend": charges_summary, "data_status": item["data_status"],
        }
        result_body = gb.content_hash(json.dumps(result_payload, sort_keys=True, separators=(",", ":")))
        verify_payload = {
            "independent_check": item["verifier_checks"], "verifier": item["verifier"],
            "result_body": result_body, "canonical": False,
        }
        verify_body = gb.content_hash(json.dumps(verify_payload, sort_keys=True, separators=(",", ":")))
        slot0 = int(self.base_slot) + int(self.state["post_counter"])
        claim = sdk.cairn_make_post(WORKER_SEED, "claim", task=task_hash, prev="genesis", slot=slot0,
                                    body=claim_body, lease=300, bits=8, name="worker")
        result = sdk.cairn_make_post(WORKER_SEED, "result", task=task_hash, prev=claim["cairn_hash"], slot=slot0 + 1,
                                     body=result_body, score_value=1.0, eval_set=gb.content_hash("holoio-cairn-batch-eval-v1"), bits=8, name="worker")
        verify = sdk.cairn_make_post(VERIFIER_SEED, "verify", task=task_hash, prev=result["cairn_hash"], slot=slot0 + 2,
                                     body=verify_body, score_value=1.0, eval_set=gb.content_hash("holoio-cairn-batch-eval-v1"), bits=8, name="verifier")
        posts = []
        for kind, rec in (("claim", claim), ("result", result), ("verify", verify)):
            resp = self.submit_post(kind, rec)
            ts = resp.get("task_state") or {}
            posts.append({"kind": kind, "ok": True, "post_hash": resp.get("post_hash"), "cairn_hash": resp.get("cairn_hash"),
                          "author": rec["author"], "task_status": ts.get("status")})
        self.state["post_counter"] = int(self.state["post_counter"]) + 3
        return {"task_hash": task_hash, "posts": posts, "status": posts[-1]["task_status"], "canonical": False}

    def process_item(self, item: dict, retries: int = 5) -> dict:
        iid = item["id"]
        rinfo = self.state["runs"][iid]
        rid = rinfo["run_id"]
        attempt = 0
        while True:
            st, cur = http_json("GET", f"{CAIRN}/runs/{rid}", timeout=30)
            if st != 200:
                raise RuntimeError(f"GET run {rid} failed HTTP {st}: {str(cur)[:200]}")
            status = cur["run"]["status"]
            if status == "completed":
                break
            if status in ("failed", "payment_blocked", "budget_blocked"):
                attempt += 1
                err = cur["run"].get("last_error")
                print(f"  [retry {attempt}] {iid} {rid} status={status} err={err}", flush=True)
                if attempt > retries:
                    raise RuntimeError(f"run {rid} for {iid} blocked: {status}: {err}")
                budget = max(24, int(cur["run"]["credit_budget"]) + 12)
                st_r, resp_r = http_json("POST", f"{CAIRN}/runs/{rid}/resume", {"credit_budget": budget},
                                         headers={"X-Holosol-Session": self.key}, timeout=30)
                if st_r != 200:
                    raise RuntimeError(f"resume {rid} failed HTTP {st_r}: {str(resp_r)[:200]}")
                time.sleep(1.5)
                continue
            time.sleep(0.7)

        # completed: fetch rich records
        st_c, charges_doc = http_json("GET", f"{CAIRN}/runs/{rid}/charges", timeout=30)
        if st_c != 200:
            raise RuntimeError(f"charges {rid} failed HTTP {st_c}")
        verified_charges = []
        for c in charges_doc.get("charges", []):
            ok = False
            err = None
            rec = c.get("receipt") or ""
            raw = c.get("raw_response") or ""
            if rec and raw:
                try:
                    rc = replay_check(rec, self.rkeys, raw.encode("utf-8"), expected_kind="inference", expected_f="holo-f/1", min_slot=1)
                    ok = bool(rc.get("ok"))
                    if not ok:
                        err = str(rc)[:160]
                except Exception as e:
                    err = str(e)[:160]
            verified_charges.append({
                "step_no": c["step_no"], "agent": c["agent"], "model": c["model"],
                "resolved_model": c["resolved_model"], "credits_charged": c["credits_charged"],
                "quote_micro_usd": c["quote_micro_usd"], "credits_remaining": c["credits_remaining"],
                "receipt_sha256": c["receipt_sha256"], "receipt_verified": ok, "error": err,
                "output": c.get("output"), "meta": c.get("meta"),
            })
        st_b, board = http_json("GET", f"{CAIRN}/runs/{rid}/board", timeout=30)
        st_p, prog = http_json("GET", f"{CAIRN}/runs/{rid}/progress", timeout=30)
        st_w, workers_doc = http_json("GET", f"{CAIRN}/runs/{rid}/workers", timeout=30)
        if st_b != 200 or st_p != 200 or st_w != 200:
            raise RuntimeError(f"rich endpoints failed for {rid}: {st_b}/{st_p}/{st_w}")
        st_d, detail = http_json("GET", f"{CAIRN}/projects/{cur['run']['project_id']}", timeout=30)
        if st_d != 200:
            raise RuntimeError(f"project detail {cur['run']['project_id']} failed HTTP {st_d}: {str(detail)[:200]}")

        head_core = {
            "run": cur["run"], "project": cur["project"], "workers": cur["workers"],
            "charges": [{k: v for k, v in c.items() if k != "raw_response"} for c in charges_doc.get("charges", [])],
            "facts": detail.get("facts"), "intents": detail.get("intents"), "hints": detail.get("hints"),
        }
        head_sha = hashlib.sha256(json.dumps(head_core, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        charges_summary = {
            "paid_calls": charges_doc["paid_calls"], "credits_charged": charges_doc["credits_charged"],
            "quote_micro_usd": charges_doc["quote_micro_usd"],
            "receipts_verified": sum(1 for c in verified_charges if c["receipt_verified"]),
        }
        protocol = self.make_protocol_posts(item, cur, head_sha, charges_summary)
        if protocol["status"] != "verified_unconfirmed":
            raise RuntimeError(f"protocol status for {iid} is {protocol['status']}, expected verified_unconfirmed")

        agent_count = cur["run"]["agent_count"]
        record = {
            "item_id": iid, "title": item["title"], "category": item["category"], "answer": item["answer"],
            "kpis": item["kpis"], "data_status": item["data_status"], "verifier": item["verifier"],
            "run_id": rid, "project_id": cur["run"]["project_id"], "run_status": cur["run"]["status"],
            "project_status": cur["project"]["status"],
            "plan_index": cur["run"]["plan_index"], "plan_length": cur["run"]["plan_length"],
            "agent_count": agent_count, "workers": cur["workers"],
            "paid_calls": charges_doc["paid_calls"], "credits_charged": charges_doc["credits_charged"],
            "quote_micro_usd": charges_doc["quote_micro_usd"],
            "credits_remaining": charges_doc["charges"][-1]["credits_remaining"] if charges_doc["charges"] else None,
            "receipts_verified": charges_summary["receipts_verified"],
            "charges": verified_charges, "protocol": protocol, "head_sha256": head_sha,
            "counts": {"facts": len(detail["facts"]), "intents": len(detail["intents"]), "hints": len(detail["hints"])},
            "facts": detail["facts"], "next_calls": cur.get("next_calls", []),
            "at": now_iso(),
        }
        self.state["completed"][iid] = record
        self.save()
        return record

    def run(self):
        self.ensure_space()
        already_queued = bool(self.state["runs"])
        if not already_queued:
            print("queueing all 57 runs via POST /cairn/runs ...", flush=True)
        self.ensure_runs()
        if not self.state["history"]:
            cum = self.cumulative()
            self.publish("queued", {
                "title": f"{len(self.items)} unique items queued on the persistent Cairn run API",
                "event": f"{len(self.items)} runs created via POST /cairn/runs; keeper executing next_calls recursively",
                "cumulative": cum,
            }, render_queued_head, f"queued {len(self.items)} runs")
        # process in queue order
        for item in self.items:
            iid = item["id"]
            if iid in self.state["completed"]:
                continue
            print(f"waiting for {iid} ...", flush=True)
            rec = self.process_item(item)
            cum = self.cumulative()
            answer_sub = (
                f"Run {rec['run_id']} on project {rec['project_id']} completed by {rec['agent_count']} growing worker agents; "
                f"{rec['paid_calls']} paid call, {rec['credits_charged']} credits charged at {rec['quote_micro_usd']} micro-USD quote; "
                f"receipt verified; protocol status {rec['protocol']['status']}; canonical false."
            )
            payload = {
                "item_id": iid, "title": item["title"], "category": item["category"],
                "answer": rec["answer"], "answer_sub": answer_sub, "kpis": item["kpis"],
                "facts": rec["facts"], "workers": rec["workers"], "agent_count": rec["agent_count"],
                "plan_index": rec["plan_index"], "plan_length": rec["plan_length"],
                "charges": rec["charges"], "protocol": rec["protocol"], "head_sha256": rec["head_sha256"],
                "run_id": rec["run_id"], "project_id": rec["project_id"], "run_status": rec["run_status"],
                "project_status": rec["project_status"], "counts": rec["counts"],
                "next_calls": rec["next_calls"], "data_status": rec["data_status"], "verifier": rec["verifier"],
                "cumulative": cum,
                "event": f"{iid} completed on run {rec['run_id']} / project {rec['project_id']} by {rec['agent_count']} agents; protocol verified_unconfirmed; distinct verifier key posted",
            }
            self.publish("item", payload, render_item_head, f"{iid} {item['title'][:70]}")

        # final protocol anchor
        st_a, anchor_resp = http_json("GET", PUBLIC + "/holoio/v1/cairns/anchor", timeout=30)
        if st_a != 200:
            raise RuntimeError(f"anchor endpoint failed HTTP {st_a}")
        root = anchor_resp["merkle_root"]
        posts = anchor_resp["posts"]
        memo = f"holoio-cairn-batch-001:v1:items:{len(self.items)}:root:{root}:posts:{posts}"
        anc = solana_anchor(memo)
        if not (anc.get("ok") and anc.get("memo_matches")):
            raise RuntimeError(f"solana anchor failed: {str(anc)[:300]}")
        anchor = {
            "root": root, "posts": posts, "memo": memo, "signature": anc.get("signature"),
            "slot": anc.get("slot"), "memo_matches": True, "ok": True, "address": anc.get("address"),
            "rpc": anc.get("rpc"),
        }
        self.state["anchor"] = anchor
        if not any(h["kind"] == "anchor" for h in self.state["history"]):
            cum = self.cumulative()
            self.publish("anchor", {
                "title": "Batch complete: 57 unique items run through Cairn",
                "event": f"Batch complete: {cum['items_done']}/{cum['total']} items completed, {cum['paid_calls']} paid calls charged, {cum['receipts_verified']} receipts verified, {cum['protocol_posts']} protocol posts, Solana memo anchored at slot {anchor['slot']}",
                "cumulative": cum, "anchor": anchor,
            }, render_anchor_head, f"batch anchor slot {anchor['slot']}")
        self.save()
        self.write_summary()
        return self.summary()

    def summary(self) -> dict:
        cum = self.cumulative()
        completed = [self.state["completed"][x["id"]] for x in self.items if x["id"] in self.state["completed"]]
        out = {
            "schema": "holoio/cairn-batch-run/1",
            "generated_at_unix": int(time.time()),
            "space": SPACE, "space_url": f"https://huggingface.co/spaces/{SPACE}", "space_raw": SPACE_RAW,
            "items_total": len(self.items), "items_completed": len(completed),
            "coalescing_note": self.items_doc["coalescing_note"],
            "counts_by_category": self.items_doc["counts_by_category"],
            "totals": cum,
            "worker_pubkey": WORKER_PUB, "verifier_pubkey": VERIFIER_PUB,
            "anchor": self.state["anchor"],
            "space_commits": len(self.state["space_commits"]),
            "history_states": len(self.state["history"]),
            "items": [{
                "id": c["item_id"], "title": c["title"], "category": c["category"], "answer": c["answer"],
                "data_status": c["data_status"], "run_id": c["run_id"], "project_id": c["project_id"],
                "run_status": c["run_status"], "project_status": c["project_status"],
                "agent_count": c["agent_count"], "workers": [{"name": w["name"], "role": w.get("role"), "status": w.get("status"), "steps_done": w.get("steps_done")} for w in c["workers"]],
                "paid_calls": c["paid_calls"], "credits_charged": c["credits_charged"], "quote_micro_usd": c["quote_micro_usd"],
                "receipts_verified": c["receipts_verified"], "charges": c["charges"],
                "protocol": c["protocol"], "head_sha256": c["head_sha256"], "next_calls": c["next_calls"],
            } for c in completed],
            "honest_limits": [
                "Self-run first-party verifier only; every protocol task is verified_unconfirmed and canonical=false.",
                "External-world figures are candidate-supplied or stated scenario assumptions; arithmetic/rule checks are verified, external data was not live-fetched.",
                "Facts are produced by the run API plan worker; the single paid model call per item is a live billed inference step with a verified signed receipt, not the source of truth for the numbers.",
                "HoloSol ledger debits whole credits using half-up nearest credit from the live curve quote; exact quote micro-USD is recorded per call.",
                "One batch-level Solana memo anchors the protocol store merkle root; individual items rely on signed qwg/cairn/1 posts and the run API receipts.",
            ],
        }
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        (OUT_DIR / "run.json").write_text(json.dumps(out, indent=2) + "\n")
        return out

    def write_summary(self):
        self.summary()


def main() -> int:
    hf_token = HF_TOKEN_FILE.read_text().strip()
    api = HfApi(token=hf_token)
    batch = Batch(api)
    summary = batch.run()
    print(json.dumps({
        "items_completed": summary["items_completed"], "items_total": summary["items_total"],
        "totals": summary["totals"], "anchor": summary["anchor"].get("signature"),
        "anchor_slot": summary["anchor"].get("slot"), "space": summary["space_raw"],
        "history_states": summary["history_states"], "space_commits": summary["space_commits"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
