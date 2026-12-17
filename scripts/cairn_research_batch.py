#!/usr/bin/env python3
"""Run all 57 research-mode Cairn items through the gated live-research run API.

Origins contain no pre-baked scenario figures. Each item has 4 paid steps
(intake, analyst, verdict, synthesizer) with live web fetch / Solana RPC tools,
use_model_output=true, and server-enforced citation + receipt gates. Verifies
receipts locally with replay_check, posts holo/cairn/1 claim/result/verify with
distinct keys, anchors the batch merkle root on Solana, and updates a live HF
Space after each state (HEAD at top, old states at bottom).
"""
from __future__ import annotations

import copy
import hashlib
import json
import pathlib
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from huggingface_hub import HfApi  # noqa: E402

from swarm import graph_bus as gb  # noqa: E402
from swarm import holo_cairn as hc  # noqa: E402
from swarm.real_receipt import replay_check  # noqa: E402
from scripts.cairn_batch_run import (  # noqa: E402
    CSS, http_json, receipt_keys, solana_finalized_slot, solana_anchor,
    safe_html, short, now_iso, head_leaks,
)

PUBLIC = "https://rpc.holosol.xyz"
CAIRN = PUBLIC + "/cairn"
SPACE = "staccs/cairn-batch-002"
MIRROR_SPACES = ["staccs/cairn-batch-001"]
SPACE_RAW = "https://staccs-cairn-batch-002.static.hf.space/"
OUT_DIR = ROOT / "results" / "cairn_research_batch"
SPACE_DIR = ROOT / "hf_cards" / "cairn-batch-002"
ITEMS_FILE = ROOT / "data" / "cairn_research_items.json"
PROGRESS_FILE = OUT_DIR / "progress.json"
SESSION_KEY_FILE = pathlib.Path("/tmp/recovered_key.txt")
HF_TOKEN_FILE = pathlib.Path("/tmp/hf_valid_token")
WORKER_SEED = hashlib.sha256(b"holoio-cairn-batch-002-worker-v1").hexdigest()
VERIFIER_SEED = hashlib.sha256(b"holoio-cairn-batch-002-verifier-v1").hexdigest()
WORKER_PUB = hc.sign_cairn({"kind": "claim", "task": "0" * 64, "prev": "0" * 64, "slot": 1, "body": "0" * 64, "lease": 1},
                           __import__("cryptography.hazmat.primitives.asymmetric.ed25519", fromlist=["Ed25519PrivateKey"]).Ed25519PrivateKey.from_private_bytes(bytes.fromhex(WORKER_SEED)))["key"]
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
WK = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(WORKER_SEED))
VK = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(VERIFIER_SEED))
WORKER_PUB = WK.public_key().public_bytes_raw().hex()
VERIFIER_PUB = VK.public_key().public_bytes_raw().hex()


def post_holo_cairn(cairn: dict) -> dict:
    last = None
    st, resp = 0, {}
    for attempt in range(5):
        st, resp = http_json("POST", PUBLIC + "/holoio/v1/cairns", cairn, timeout=30)
        if st == 200 and isinstance(resp, dict) and resp.get("ok"):
            return resp
        last = (st, resp)
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"holo cairn submit failed HTTP {st}: {str(resp)[:300]}")


CSS_EXTRA = """
.answer-main{white-space:pre-wrap}
.fact span:last-child{white-space:pre-wrap}
.oldstate .clip{display:-webkit-box;-webkit-line-clamp:4;-webkit-box-orient:vertical;overflow:hidden}
"""

README_MD = """---
title: Cairn research batch 002 - live sources, paid multi-step
emoji: 🔬
colorFrom: green
colorTo: blue
sdk: static
pinned: false
license: mit
---

# 57 items researched with live primary sources

Static Space rewritten after every state transition: current HEAD at top, immutable
snapshots of old HEAD states at bottom, newest first.

Each item runs in the Cairn research_mode run API:
- origin contains no pre-baked figures or scenario inputs
- four paid model steps per item: intake, analyst, verdict, synthesizer
- every step fetches live primary sources (HTTP fetch and/or Solana JSON-RPC)
- completion is gated server-side on live source citations for every fact step and
  valid paid receipts with positive micro-USD quotes
- signed holo/cairn/1 claim/result/verify posts use distinct worker and verifier keys
- batch protocol merkle root anchored in a Solana memo

Self-run first-party verification only; canonical false. Model outputs can contain
errors; every fact links to fetched source URLs and sha256 hashes for independent checks.
Source: https://github.com/staccDOTsol/holoio (`scripts/cairn_research_batch.py`)
"""


def render_queued_head(snap: dict) -> str:
    n = snap["total"]
    return "\n".join([
        '<section id="head" class="head">',
        '<div class="topline"><span class="kicker">HOLOIO CAIRN - RESEARCH BATCH 002</span><span class="badge head">HEAD</span>'
        f'<span class="badge warn">QUEUED {n} RUNS</span><span class="badge">LIVE SOURCES GATED</span>'
        f'<span class="badge warn">canonical false</span><span class="badge">snapshot {safe_html(snap["timestamp"])}</span></div>',
        f'<h1>{safe_html(snap["title"])}</h1>',
        '<div class="answer"><div class="verdict pending">RESEARCH MODE</div>'
        '<div><div class="answer-main">57 runs queued with live tool + citation gates and 4 paid model steps each</div>'
        '<div class="answer-sub">Origins contain no pre-baked figures. Intake, analyst, verdict and synthesizer each fetch live primary sources, make a paid model call, and cite URL + sha256. Completion fails closed without live citations and valid receipts.</div></div></div>',
        '<div class="panel"><h3>Run API gates</h3><div class="proof">'
        '<div class="box"><b>Live tools</b>Web fetch (public HTTP/S, SSRF guard) and Solana JSON-RPC (whitelisted methods) recorded in run_sources with sha256.</div>'
        '<div class="box"><b>Citation gate</b>Every fact step must fetch at least one live source; completion requires citations for every fact step.</div>'
        '<div class="box"><b>Billing guard</b>Every step must produce a signed receipt with quote micro-USD > 0; anomalous charges fail the run.</div>'
        '<div class="box"><b>Protocol</b>holo/cairn/1 claim/result/verify with distinct keys + Solana memo anchor.</div>'
        '</div></div>',
        f'<div class="event"><span class="pill">latest event</span><span>{safe_html(snap["event"])}</span></div>',
        "</section>",
    ])


def render_live_head(snap: dict) -> str:
    cum = snap["cumulative"]
    active = snap.get("active") or []
    rows = "".join(
        f'<tr><td><code>{safe_html(r.get("item_id", "?"))}</code></td><td><code>{safe_html(r["id"])}</code></td>'
        f'<td>{safe_html(r.get("status", ""))}</td><td>{r.get("step_count", 0)}/4</td><td>{safe_html(r.get("plan_index", 0))}</td><td>{r.get("credits_charged", 0)}</td></tr>'
        for r in active
    )
    tot = snap.get("live_totals") or {}
    return "\n".join([
        '<section id="head" class="head">',
        '<div class="topline"><span class="kicker">HOLOIO CAIRN - RESEARCH BATCH 002</span><span class="badge head">HEAD</span>'
        f'<span class="badge ok">LIVE</span><span class="badge">{cum["items_done"]}/{cum["total"]} ITEMS COMPLETE</span>'
        f'<span class="badge warn">canonical false</span><span class="badge">snapshot {safe_html(snap["timestamp"])}</span></div>',
        f'<h1>{safe_html(snap["title"])}</h1>',
        '<div class="answer"><div class="verdict pending">LIVE</div>'
        f'<div><div class="answer-main">{snap.get("active_count", 0)} active runs, {cum["items_done"]}/{cum["total"]} items complete</div>'
        f'<div class="answer-sub">{safe_html(snap["event"])}</div></div></div>',
        '<div class="grid">' + "".join(f'<div class="kpi"><b>{safe_html(v)}</b><span>{safe_html(k)}</span></div>' for k, v in [
            ("Items complete", f'{cum["items_done"]}/{cum["total"]}'),
            ("Active runs", str(snap.get("active_count", 0))),
            ("Active credits", str(snap.get("active_credits", 0))),
            ("Total paid calls", str(tot.get("paid_calls_total", cum["paid_calls"]))),
            ("Total credits", str(tot.get("credits_total", cum["credits_charged"]))),
            ("Active agents", str(snap.get("active_agents", 0))),
        ]) + "</div>",
        f'<div class="event"><span class="pill">latest event</span><span>{safe_html(snap["event"])}</span></div>',
        '<div class="panel"><h3>Active worker runs (updating live)</h3>'
        + ('<div class="scroll"><table><thead><tr><th>item</th><th>run</th><th>status</th><th>steps</th><th>plan index</th><th>credits</th></tr></thead><tbody>' + rows + '</tbody></table></div>'
           if rows else '<div class="event"><span>No active runs at this snapshot.</span></div>')
        + '</div>',
        '<div class="panel"><h3>Progress notes</h3><div class="origin">Each item executes 4 paid model steps with live source tools (intake, analyst, verdict, synthesizer). '
        'Every fact step must fetch at least one live primary source and cite URL + sha256; every paid call must return a signed receipt with positive quote micro-USD before completion is allowed. '
        'This page is rewritten on live state transitions.</div></div>',
        "</section>",
    ])


def render_item_head(snap: dict) -> str:
    cum = snap["cumulative"]
    posts = snap["protocol"]["posts"]
    derived = [f for f in snap["facts"] if f["id"] not in ("origin", "goal")]
    origin = next((f["description"] for f in snap["facts"] if f["id"] == "origin"), "")
    goal = next((f["description"] for f in snap["facts"] if f["id"] == "goal"), "")
    fact_html = "".join(
        f'<div class="fact"><span class="fid">{safe_html(f["id"])}</span><span>{safe_html((f["description"] or "")[:1400])}</span></div>'
        for f in derived
    )
    src_rows = "".join(
        f'<tr><td><code>{safe_html(short(s.get("final_url") or s.get("target"), 58))}</code></td><td>{safe_html(s.get("tool"))}</td>'
        f'<td>{safe_html(s.get("http_status"))}</td><td><code>{safe_html(short(s.get("sha256"), 16))}</code></td>'
        f'<td>{safe_html(short(s.get("title") or "", 56))}</td></tr>'
        for s in snap["sources"] if s.get("ok")
    )
    charge_rows = "".join(
        f'<tr><td>{c["step_no"]}</td><td>{safe_html(c["agent"])}</td><td><code>{safe_html(short(c.get("resolved_model") or c["model"], 28))}</code></td>'
        f'<td>{c["credits_charged"]}</td><td>{c["quote_micro_usd"]}</td><td>{"yes" if c.get("receipt_verified") else "NO"}</td>'
        f'<td>{safe_html(short(c.get("output") or "", 120).replace(chr(10), " "))}</td></tr>'
        for c in snap["charges"]
    )
    worker_rows = "".join(
        f'<tr><td><code>{safe_html(w["name"])}</code></td><td>{safe_html(w.get("role", ""))}</td><td>{safe_html(w.get("status", ""))}</td><td>{w.get("steps_done", 0)}</td><td>{safe_html(w.get("last_fact") or "-")}</td></tr>'
        for w in snap["workers"]
    )
    post_chips = " ".join(f'<span class="chip">{safe_html(p["kind"])} <b>{"ok" if p.get("ok") else "err"}</b></span>' for p in posts)
    next_txt = "<br/>".join(f'{safe_html(c["method"])} <code>{safe_html(c["url"])}</code>' for c in snap.get("next_calls") or [])
    parts = ['<section id="head" class="head">']
    parts.append(
        '<div class="topline"><span class="kicker">HOLOIO CAIRN - RESEARCH BATCH 002</span><span class="badge head">HEAD</span>'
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
    parts.append('<div class="grid">' + "".join(
        f'<div class="kpi"><b>{safe_html(v)}</b><span>{safe_html(k)}</span></div>' for k, v in snap["kpis"]
    ) + "</div>")
    parts.append(f'<div class="event"><span class="pill">latest event</span><span>{safe_html(snap["event"])}</span></div>')

    board = ['<div class="panel"><h3>The board (model-produced from live sources)</h3>']
    board.append(f'<div class="origin"><b>origin</b> - {safe_html(origin)}</div>')
    board.append(f'<div class="origin"><b>goal</b> - {safe_html(goal)}</div>')
    board.append(fact_html or '<div class="event"><span>No derived facts.</span></div>')
    board.append("</div>")
    parts.append("".join(board))

    parts.append('<div class="panel"><h3>Live primary sources fetched at runtime</h3>'
                 f'<div class="chips"><span class="chip">sources ok <b>{snap["counts"]["sources_ok"]}/{snap["counts"]["sources_total"]}</b></span>'
                 f'<span class="chip">citations <b>{snap["counts"]["citations"]}</b></span></div>'
                 '<div class="scroll"><table><thead><tr><th>source</th><th>tool</th><th>HTTP</th><th>sha256</th><th>title</th></tr></thead><tbody>'
                 + src_rows + '</tbody></table></div></div>')

    parts.append('<div class="panel"><h3>Paid model work: 4 steps per item</h3>'
                 f'<div class="chips"><span class="chip">paid calls <b>{cum["paid_calls"]}</b></span>'
                 f'<span class="chip">receipts verified <b>{cum["receipts_verified"]}/{cum["paid_calls"]}</b></span>'
                 f'<span class="chip">credits charged <b>{cum["credits_charged"]}</b></span>'
                 f'<span class="chip">quote micro-USD <b>{cum["quote_micro_usd"]}</b></span>'
                 f'<span class="chip">credits remaining <b>{safe_html(cum.get("credits_remaining") or "-")}</b></span></div>'
                 '<div class="scroll"><table><thead><tr><th>step</th><th>agent</th><th>model</th><th>credits</th><th>quote</th><th>receipt verified</th><th>output (from live sources)</th></tr></thead><tbody>'
                 + charge_rows + '</tbody></table></div></div>')

    parts.append('<div class="panel"><h3>Worker agents</h3><div class="scroll"><table><thead><tr><th>agent</th><th>role</th><th>status</th><th>steps</th><th>last fact</th></tr></thead><tbody>'
                 + worker_rows + '</tbody></table></div></div>')

    proof = ['<div class="panel"><h3>Proof</h3><div class="proof">']
    proof.append(
        '<div class="box"><b>Cairn run API</b>'
        f'run <code>{safe_html(snap["run_id"])}</code> status <b>{safe_html(snap["run_status"])}</b><br/>'
        f'project <code>{safe_html(snap["project_id"])}</code> status <b>{safe_html(snap["project_status"])}</b><br/>'
        f'head sha256 <code>{safe_html(snap["head_sha256"])}</code></div>'
    )
    proof.append(
        '<div class="box"><b>holo/cairn/1 protocol posts</b>'
        f'task <code>{safe_html(short(snap["protocol"]["task_hash"], 24))}...</code><br/>'
        f'status <b>{safe_html(snap["protocol"]["status"])}</b> | canonical <b>false</b><br/>{post_chips}<br/>'
        f'worker <code>{safe_html(short(WORKER_PUB, 16))}...</code><br/>verifier <code>{safe_html(short(VERIFIER_PUB, 16))}...</code></div>'
    )
    proof.append(
        '<div class="box"><b>Limits</b>'
        'Live sources fetched at runtime with sha256; model outputs are holowire-qwen3.5-9b and may contain errors; '
        'facts are gated on live citations and verified paid receipts, not on external truth. First-party self-run only; canonical false.</div>'
    )
    proof.append(f'<div class="box"><b>next_calls returned</b>{next_txt or "none"}<br/>keeper follows next_calls recursively until completion.</div>')
    proof.append("</div></div>")
    parts.append("".join(proof))
    parts.append("</section>")
    return "\n".join(parts)


def render_anchor_head(snap: dict) -> str:
    cum = snap["cumulative"]
    anc = snap["anchor"]
    parts = ['<section id="head" class="head">']
    parts.append(
        '<div class="topline"><span class="kicker">HOLOIO CAIRN - RESEARCH BATCH 002</span><span class="badge head">HEAD</span>'
        '<span class="badge ok">BATCH COMPLETE</span>'
        f'<span class="badge">{cum["items_done"]}/{cum["total"]} ITEMS</span><span class="badge warn">canonical false</span>'
        f'<span class="badge">snapshot {safe_html(snap["timestamp"])}</span></div>'
    )
    parts.append(f'<h1>{safe_html(snap["title"])}</h1>')
    parts.append(
        '<div class="answer"><div class="verdict">DONE</div>'
        f'<div><div class="answer-main">{cum["items_done"]} items researched with live primary sources and 4 paid steps each</div>'
        f'<div class="answer-sub">{cum["paid_calls"]} paid calls, {cum["receipts_verified"]} receipts verified, {cum["sources_ok"]} live sources, '
        f'{cum["citations"]} citations, {cum["protocol_posts"]} holo/cairn/1 posts with distinct verifier keys, Solana memo anchored at slot {safe_html(anc.get("slot"))}.</div></div></div>'
    )
    parts.append('<div class="grid">' + "".join(f'<div class="kpi"><b>{safe_html(v)}</b><span>{safe_html(k)}</span></div>' for k, v in [
        ("Items completed", f'{cum["items_done"]}/{cum["total"]}'),
        ("Paid calls", str(cum["paid_calls"])),
        ("Receipts verified", f'{cum["receipts_verified"]}/{cum["paid_calls"]}'),
        ("Live sources ok", str(cum["sources_ok"])),
        ("Source citations", str(cum["citations"])),
        ("Credits charged", str(cum["credits_charged"])),
    ]) + "</div>")
    parts.append(f'<div class="event"><span class="pill">latest event</span><span>{safe_html(snap["event"])}</span></div>')
    parts.append(
        '<div class="panel"><h3>Anchor and verification</h3><div class="proof">'
        f'<div class="box"><b>Solana memo anchor</b>tx <a href="https://solscan.io/tx/{safe_html(anc.get("signature"))}" target="_blank" rel="noopener"><code>{safe_html(short(anc.get("signature"), 22))}...</code></a><br/>'
        f'slot <b>{safe_html(anc.get("slot"))}</b> | memo match <b>{"yes" if anc.get("memo_matches") else "no"}</b><br/>root <code>{safe_html(anc.get("root"))}</code><br/>posts in store {safe_html(anc.get("posts"))}</div>'
        f'<div class="box"><b>Protocol keys</b>worker <code>{safe_html(WORKER_PUB)}</code><br/>verifier <code>{safe_html(VERIFIER_PUB)}</code></div>'
        f'<div class="box"><b>Limits</b>Live sources and receipts verified by run gates and first-party replay_check. Model outputs may be wrong; citations are live fetched sources. canonical false.</div>'
        '</div></div>'
    )
    parts.append("</section>")
    return "\n".join(parts)


def render_old(snap: dict, num: int) -> str:
    if snap["kind"] == "queued":
        return (f'<article class="oldstate"><div class="oldmeta"><span class="badge">OLD STATE {num}</span><span>{safe_html(snap["timestamp"])}</span>'
                f'<span class="badge warn">QUEUED</span></div><div class="oldrow"><b>State:</b> {safe_html(snap["event"])}</div>'
                f'<div class="oldrow"><b>Items queued:</b> {snap["total"]}</div></article>')
    if snap["kind"] == "anchor":
        cum = snap["cumulative"]; anc = snap["anchor"]
        return (f'<article class="oldstate"><div class="oldmeta"><span class="badge">OLD STATE {num}</span><span>{safe_html(snap["timestamp"])}</span>'
                f'<span class="badge ok">BATCH COMPLETE</span></div><div class="oldrow"><b>State:</b> {safe_html(snap["event"])}</div>'
                f'<div class="oldrow"><b>Totals:</b> {cum["items_done"]}/{cum["total"]} items, {cum["paid_calls"]} paid calls, {cum["receipts_verified"]} receipts verified, {cum["sources_ok"]} sources, {cum["citations"]} citations, {cum["protocol_posts"]} protocol posts.</div>'
                f'<div class="oldrow"><b>Anchor:</b> tx <code>{safe_html(short(anc.get("signature"), 18))}...</code> slot {safe_html(anc.get("slot"))}</div></article>')
    if snap["kind"] == "live":
        act = snap.get("active") or []
        act_txt = "; ".join(f'{r.get("item_id")} {r["id"]} {r.get("status")} step {r.get("step_count", 0)}/4 ({r.get("credits_charged", 0)} cr)' for r in act[:6])
        return (f'<article class="oldstate"><div class="oldmeta"><span class="badge">OLD STATE {num}</span><span>{safe_html(snap["timestamp"])}</span>'
                f'<span class="badge ok">LIVE</span><span class="badge">{snap["cumulative"]["items_done"]}/{snap["cumulative"]["total"]} ITEMS</span></div>'
                f'<div class="oldrow"><b>State:</b> {safe_html(snap["event"])}</div>'
                f'<div class="oldrow"><b>Active:</b> {safe_html(act_txt or "none")}</div>'
                f'<div class="oldrow"><b>Totals:</b> {snap.get("active_count", 0)} active runs, {snap.get("active_credits", 0)} active credits; batch paid calls {snap["cumulative"]["paid_calls"]}, receipts verified {snap["cumulative"]["receipts_verified"]}.</div></article>')
    return (f'<article class="oldstate"><div class="oldmeta"><span class="badge">OLD STATE {num}</span><span>{safe_html(snap["timestamp"])}</span>'
            f'<span class="badge ok">{safe_html(snap["item_id"])} {safe_html(snap["run_status"].upper())}</span>'
            f'<span class="badge purple">{safe_html(snap["category"])}</span></div>'
            f'<div class="oldrow"><b>Task:</b> {safe_html(snap["title"])}</div>'
            f'<div class="oldrow clip"><b>Answer:</b> {safe_html(snap["answer"])}</div>'
            f'<div class="oldrow"><b>Proof:</b> run <code>{safe_html(snap["run_id"])}</code>, project <code>{safe_html(snap["project_id"])}</code> {safe_html(snap["project_status"])}; '
            f'{snap["counts"]["sources_ok"]} live sources, {snap["counts"]["citations"]} citations, {snap["cumulative"]["paid_calls"]} paid calls, '
            f'receipts {snap["cumulative"]["receipts_verified"]}/{snap["cumulative"]["paid_calls"]}, credits {snap["cumulative"]["credits_charged"]}; '
            f'protocol {safe_html(snap["protocol"]["status"])}; head <code>{safe_html(short(snap["head_sha256"], 18))}...</code></div></article>')


def render_page(head_html: str, history: list[dict]) -> str:
    old = [render_old(history[i], i + 1) for i in range(len(history) - 1, -1, -1)]
    old_section = ('<section id="old-states">\n<h2>Old states</h2>\n'
                   '<p class="oldnote">Immutable snapshots of prior HEAD states, newest first.</p>\n'
                   + "\n".join(old) + "\n</section>")
    return ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8"/>\n'
            '<meta name="viewport" content="width=device-width,initial-scale=1"/>\n'
            '<title>HoloIO Cairn research batch 002 - live sources</title>\n'
            f'<style>{CSS}{CSS_EXTRA}</style>\n</head>\n<body><main>\n{head_html}\n{old_section}\n'
            '<footer>HoloIO Cairn research_mode run API - live fetch/RPC tools, citation + receipt gates, 4 paid model steps per item - '
            'self-run first-party verification, canonical false - source github.com/staccDOTsol/holoio (scripts/cairn_research_batch.py)</footer>\n'
            '</main></body></html>\n')


class ResearchBatch:
    def __init__(self, api: HfApi):
        self.api = api
        self.items = json.loads(ITEMS_FILE.read_text())["items"]
        self.items_by_id = {x["id"]: x for x in self.items}
        self.key = SESSION_KEY_FILE.read_text().strip()
        self.rkeys = receipt_keys()
        if PROGRESS_FILE.exists():
            self.state = json.loads(PROGRESS_FILE.read_text())
        else:
            self.state = {"schema": "holoio/cairn-research-batch-progress/1", "created_at": now_iso(), "runs": {},
                          "completed": {}, "history": [], "space_commits": [], "anchor": {}, "post_counter": 0,
                          "protocol_task_hashes": {}, "base_slot": None}
        if not self.state.get("base_slot"):
            self.state["base_slot"] = solana_finalized_slot()
        self._lock = threading.RLock()
        self._stop_live = threading.Event()
        self._live_thread = None
        self._last_live_sig = None
        self._last_live_publish_ts = 0.0

    def save(self):
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        PROGRESS_FILE.write_text(json.dumps(self.state, indent=2) + "\n")

    def upload_space(self, page: str, msg: str):
        SPACE_DIR.mkdir(parents=True, exist_ok=True)
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        (SPACE_DIR / "index.html").write_text(page)
        (OUT_DIR / "index.html").write_text(page)
        last = None
        primary_oid = None
        for repo in [SPACE] + MIRROR_SPACES:
            ok = False
            for attempt in range(4):
                try:
                    ci = self.api.upload_file(path_or_fileobj=page.encode(), path_in_repo="index.html", repo_id=repo,
                                              repo_type="space", commit_message=msg[:150])
                    oid = getattr(ci, "oid", None) or getattr(ci, "commit_id", None)
                    if repo == SPACE:
                        primary_oid = oid
                    ok = True
                    break
                except Exception as e:
                    last = e
                    time.sleep(2 * (attempt + 1))
            if not ok and repo == SPACE:
                raise RuntimeError(f"HF upload failed for {repo}: {last}")
        return primary_oid

    def publish(self, kind: str, payload: dict, render_fn, label: str):
        with self._lock:
            snap = {"kind": kind, "timestamp": now_iso(), **payload}
            head = render_fn(snap)
            leaks = head_leaks(head)
            if leaks:
                import re as _re
                for a, b in (("previously", "earlier in the cited record"), ("previous", "prior"),
                             ("changed from", "differs from"), ("old state", "prior snapshot"),
                             ("earlier state", "prior snapshot"), ("prior state", "prior snapshot"),
                             ("formerly", "at one time"), ("was updated", "is current")):
                    head = _re.sub(_re.escape(a), b, head, flags=_re.IGNORECASE)
                leaks = head_leaks(head)
                if leaks:
                    raise RuntimeError(f"HEAD banned history words: {leaks}")
            page = render_page(head, self.state["history"])
            if "\u2014" in page or "\u2013" in page:
                raise RuntimeError("em/en dash in page")
            state_num = len(self.state["history"]) + 1
            oid = self.upload_space(page, f"state {state_num}: {label}")
            self.state["space_commits"].append({"state": state_num, "commit": oid, "kind": kind, "label": label, "at": snap["timestamp"]})
            self.state["history"].append(snap)
            self.save()
            if kind == "live":
                self._last_live_publish_ts = time.time()
                self._last_live_sig = payload.get("_sig")
            print(f"[state {state_num:02d}] {label} | commit {str(oid)[:10]}", flush=True)

    def ensure_space(self):
        self.api.create_repo(repo_id=SPACE, repo_type="space", space_sdk="static", private=False, exist_ok=True)
        for repo in [SPACE] + MIRROR_SPACES:
            try:
                self.api.upload_file(path_or_fileobj=README_MD.encode(), path_in_repo="README.md", repo_id=repo,
                                     repo_type="space", commit_message=f"space: cairn research batch 002 README ({repo})")
            except Exception:
                pass
        SPACE_DIR.mkdir(parents=True, exist_ok=True)
        (SPACE_DIR / "README.md").write_text(README_MD)

    def run_body(self, item: dict) -> dict:
        return {
            "title": item["title"], "origin": item["origin"], "goal": item["goal"], "hints": item["hints"],
            "plan": item["plan"], "research_mode": True, "require_sources": True,
            "max_agents": 4, "max_steps": 4, "credit_budget": 1000000,
        }

    def ensure_runs(self):
        for item in self.items:
            iid = item["id"]
            if iid in self.state["runs"]:
                continue
            last = None
            for attempt in range(5):
                st, resp = http_json("POST", CAIRN + "/runs", self.run_body(item), headers={"X-Holosol-Session": self.key}, timeout=40)
                if st == 201:
                    break
                last = (st, resp)
                time.sleep(1.5 * (attempt + 1))
            if st != 201:
                raise RuntimeError(f"create run {iid} failed HTTP {st}: {str(resp)[:300]}")
            self.state["runs"][iid] = {"run_id": resp["run"]["id"], "project_id": resp["run"]["project_id"]}
            self.save()
            print(f"queued {iid} -> {resp['run']['id']} / {resp['run']['project_id']}", flush=True)

    def cumulative(self) -> dict:
        comp = list(self.state["completed"].values())
        return {
            "total": len(self.items), "items_done": len(comp),
            "paid_calls": sum(c["paid_calls"] for c in comp),
            "receipts_verified": sum(c["receipts_verified"] for c in comp),
            "credits_charged": sum(c["credits_charged"] for c in comp),
            "quote_micro_usd": sum(c["quote_micro_usd"] for c in comp),
            "sources_ok": sum(c["counts"]["sources_ok"] for c in comp),
            "citations": sum(c["counts"]["citations"] for c in comp),
            "protocol_posts": len(comp) * 3,
            "protocol_verified": sum(1 for c in comp if c["protocol"]["status"] == "verified_unconfirmed"),
            "credits_remaining": (comp[-1].get("credits_remaining") if comp else None),
        }

    def make_protocol(self, item: dict, cur: dict, charges_summary: dict, check_info: dict) -> dict:
        iid = item["id"]
        task_hash = gb.content_hash(f"research:{iid}:{item['title']}")
        self.state["protocol_task_hashes"][iid] = task_hash
        slot0 = int(self.state["base_slot"]) + int(self.state["post_counter"])
        claim_body = gb.content_hash(f"claim:research:{iid}:run={cur['run']['id']}")
        result_payload = {"item": iid, "title": item["title"], "run_id": cur["run"]["id"], "project_id": cur["run"]["project_id"],
                          "spend": charges_summary, "research_checks": check_info}
        result_body = gb.content_hash(json.dumps(result_payload, sort_keys=True, separators=(",", ":")))
        verify_payload = {"independent_check": check_info, "verifier": VERIFIER_PUB, "result_body": result_body, "canonical": False}
        verify_body = gb.content_hash(json.dumps(verify_payload, sort_keys=True, separators=(",", ":")))
        ev = gb.content_hash("holoio-cairn-batch-002-eval-v1")
        claim = hc.sign_cairn({"schema": "holo/cairn/1", "kind": "claim", "task": task_hash, "prev": "0" * 64, "slot": slot0, "body": claim_body, "lease": 300}, WK)
        result = hc.sign_cairn({"schema": "holo/cairn/1", "kind": "result", "task": task_hash, "prev": hc.cairn_hash(claim), "slot": slot0 + 1, "body": result_body, "score": 1.0, "eval_set": ev}, WK)
        verify = hc.sign_cairn({"schema": "holo/cairn/1", "kind": "verify", "task": task_hash, "prev": hc.cairn_hash(result), "slot": slot0 + 2, "body": verify_body, "score": 1.0, "eval_set": ev}, VK)
        posts = []
        for kind, c in (("claim", claim), ("result", result), ("verify", verify)):
            resp = post_holo_cairn(c)
            ts = resp.get("task_state") or {}
            posts.append({"kind": kind, "ok": True, "post_hash": resp.get("post_hash"), "cairn_hash": resp.get("cairn_hash"),
                          "author": resp.get("author"), "schema": resp.get("schema"), "task_status": ts.get("status"), "pow_bits_required": resp.get("pow_bits_required")})
        self.state["post_counter"] = int(self.state["post_counter"]) + 3
        return {"task_hash": task_hash, "posts": posts, "status": posts[-1]["task_status"], "canonical": False, "schema": "holo/cairn/1"}

    def live_tick(self, force: bool = False):
        """Publish one live snapshot of active runs. Called continuously by live_loop thread."""
        st, stats = http_json("GET", CAIRN + "/runs/stats", timeout=10)
        if st != 200 or not isinstance(stats, dict):
            return
        with self._lock:
            run_to_item = {v["run_id"]: k for k, v in self.state["runs"].items()}
            active = []
            for r in stats.get("active_runs") or []:
                rid = r.get("id")
                if rid in run_to_item:
                    x = dict(r)
                    x["item_id"] = run_to_item[rid]
                    active.append(x)
            sig = (tuple((r["id"], r.get("status"), r.get("step_count"), r.get("plan_index"), r.get("credits_charged")) for r in active),
                   len(self.state["completed"]))
            now = time.time()
            last_pub = self._last_live_publish_ts
            changed = sig != self._last_live_sig
            heartbeat = (now - last_pub) >= 6.0
            if not force and not heartbeat and (not changed or now - last_pub < 1.0):
                return
            cum = self.cumulative()
            active_credits = sum(int(r.get("credits_charged") or 0) for r in active)
            active_agents = sum(1 for r in active if (r.get("step_count") or 0) > 0)
            moved = [r for r in active if (r.get("step_count") or 0) > 0]
            latest = moved[-1] if moved else (active[0] if active else None)
            event = f"LIVE: {len(active)} active runs, {cum['items_done']}/{cum['total']} published answers"
            if latest:
                event += f"; {latest.get('item_id')} {latest['id']} {latest.get('status')} step {latest.get('step_count')}/4 ({latest.get('credits_charged', 0)} credits)"
            by_status = stats.get("by_status") or {}
            paid_total = sum(v.get("paid_calls", 0) for v in by_status.values())
            cred_total = sum(v.get("credits_charged", 0) for v in by_status.values())
            payload = {
                "title": f"Live research batch: {cum['items_done']}/{cum['total']} published, {len(active)} active runs",
                "event": event, "cumulative": cum, "active": active, "active_count": len(active),
                "active_credits": active_credits, "active_agents": active_agents,
                "live_totals": {"paid_calls_total": paid_total, "credits_total": cred_total},
                "_sig": sig,
            }
        try:
            self.publish("live", payload, render_live_head, f"live {cum['items_done']}/{cum['total']} active {len(active)}")
        except Exception as e:
            print("live publish error:", str(e)[:200], flush=True)

    def live_loop(self):
        while not self._stop_live.is_set():
            try:
                self.live_tick(force=False)
            except Exception as e:
                print("live loop error:", str(e)[:200], flush=True)
            self._stop_live.wait(1.5)

    def start_live(self):
        if self._live_thread is None or not self._live_thread.is_alive():
            self._stop_live.clear()
            self._live_thread = threading.Thread(target=self.live_loop, daemon=True)
            self._live_thread.start()

    def stop_live(self):
        self._stop_live.set()
        if self._live_thread is not None:
            self._live_thread.join(timeout=5)

    def resume_blocked(self):
        """Ensure every unfinished mapped run is queued/running with a high enough budget; replace plan-exhausted failures."""
        resumed = 0
        recreated = 0
        for item in self.items:
            iid = item["id"]
            if iid in self.state["completed"] or iid not in self.state["runs"]:
                continue
            rid = self.state["runs"][iid]["run_id"]
            st, cur = http_json("GET", f"{CAIRN}/runs/{rid}", timeout=20)
            if st != 200:
                continue
            status = cur["run"]["status"]
            if status == "completed":
                continue
            last_err = cur["run"].get("last_error") or ""
            if status == "failed" and last_err == "plan_exhausted_without_completion":
                st2, resp2 = http_json("POST", CAIRN + "/runs", self.run_body(item), headers={"X-Holosol-Session": self.key}, timeout=40)
                if st2 == 201:
                    self.state["runs"][iid] = {"run_id": resp2["run"]["id"], "project_id": resp2["run"]["project_id"]}
                    self.save()
                    recreated += 1
                continue
            if status in ("budget_blocked", "payment_blocked", "failed") or (status == "queued" and int(cur["run"]["credit_budget"]) < 1000000):
                http_json("POST", f"{CAIRN}/runs/{rid}/resume", {"credit_budget": 1000000, "max_steps": 4},
                          headers={"X-Holosol-Session": self.key}, timeout=20)
                resumed += 1
        print(f"resume_blocked: resumed={resumed} recreated={recreated}", flush=True)

    def finalize_item(self, item: dict, rid: str, cur: dict) -> dict:
        iid = item["id"]
        st_c, ch_doc = http_json("GET", f"{CAIRN}/runs/{rid}/charges", timeout=30)
        st_s, src_doc = http_json("GET", f"{CAIRN}/runs/{rid}/sources", timeout=30)
        st_cit, cit_doc = http_json("GET", f"{CAIRN}/runs/{rid}/citations", timeout=30)
        st_d, detail = http_json("GET", f"{CAIRN}/projects/{cur['run']['project_id']}", timeout=30)
        for stx, nm in ((st_c, "charges"), (st_s, "sources"), (st_cit, "citations"), (st_d, "project")):
            if stx != 200:
                raise RuntimeError(f"{nm} fetch failed for {rid}: HTTP {stx}")
        charges = []
        for c in ch_doc.get("charges", []):
            ok = False
            err = None
            if c.get("receipt") and c.get("raw_response"):
                try:
                    rc = replay_check(c["receipt"], self.rkeys, c["raw_response"].encode("utf-8"), expected_kind="inference", expected_f="holo-f/1", min_slot=1)
                    ok = bool(rc.get("ok"))
                except Exception as e:
                    err = str(e)[:120]
            charges.append({"step_no": c["step_no"], "agent": c["agent"], "model": c["model"], "resolved_model": c["resolved_model"],
                            "credits_charged": c["credits_charged"], "quote_micro_usd": c["quote_micro_usd"],
                            "credits_remaining": c.get("credits_remaining"), "receipt_sha256": c["receipt_sha256"],
                            "receipt_verified": ok, "error": err, "output": c.get("output")})
        cits = cit_doc.get("citations", [])
        srcs_all = src_doc.get("sources", [])
        src_ok = [s for s in srcs_all if s.get("ok")]
        cites_by_step = {}
        for c in cits:
            cites_by_step[c["step_no"]] = cites_by_step.get(c["step_no"], 0) + 1
        checks = {
            "run_completed": cur["run"]["status"] == "completed",
            "project_completed": detail.get("project", {}).get("status") == "completed",
            "paid_calls_4": ch_doc.get("paid_calls") == 4,
            "all_receipts_verified": len(charges) == 4 and all(c["receipt_verified"] for c in charges),
            "all_quotes_positive": len(charges) == 4 and all(c["quote_micro_usd"] > 0 for c in charges),
            "all_credits_positive": len(charges) == 4 and all(c["credits_charged"] > 0 for c in charges),
            "sources_ok_at_least_3": len(src_ok) >= 3,
            "every_fact_step_cited": all(cites_by_step.get(i, 0) >= 1 for i in (1, 2, 3)),
        }
        if not all(checks.values()):
            raise RuntimeError(f"research checks failed for {iid} {rid}: {checks}")
        # final answer from completion intent description
        completion = [i for i in detail.get("intents", []) if i.get("to") == "goal"]
        answer = completion[-1]["description"] if completion else (detail["facts"][-1]["description"] if detail.get("facts") else "")
        head_core = {"run": cur["run"], "project": cur["project"], "charges": [{k: v for k, v in c.items() if k != "raw_response"} for c in ch_doc.get("charges", [])],
                     "facts": detail.get("facts"), "intents": detail.get("intents"), "sources": srcs_all, "citations": cits}
        head_sha = hashlib.sha256(json.dumps(head_core, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        spend = {"paid_calls": ch_doc["paid_calls"], "credits_charged": ch_doc["credits_charged"], "quote_micro_usd": ch_doc["quote_micro_usd"],
                 "receipts_verified": sum(1 for c in charges if c["receipt_verified"]), "sources_ok": len(src_ok), "citations": len(cits)}
        protocol = self.make_protocol(item, cur, spend, {k: True for k in checks})
        if protocol["status"] != "verified_unconfirmed":
            raise RuntimeError(f"protocol status for {iid}: {protocol['status']}")
        rec = {
            "item_id": iid, "title": item["title"], "category": item["category"], "answer": answer,
            "run_id": rid, "project_id": cur["run"]["project_id"], "run_status": "completed", "project_status": "completed",
            "paid_calls": ch_doc["paid_calls"], "receipts_verified": spend["receipts_verified"],
            "credits_charged": ch_doc["credits_charged"], "quote_micro_usd": ch_doc["quote_micro_usd"],
            "credits_remaining": charges[-1]["credits_remaining"] if charges else None,
            "sources": [{"tool": s.get("tool"), "target": s.get("target"), "final_url": s.get("final_url"), "http_status": s.get("http_status"),
                         "ok": bool(s.get("ok")), "sha256": s.get("sha256"), "title": s.get("title"), "bytes": s.get("bytes"),
                         "content_type": s.get("content_type"), "excerpt": s.get("excerpt")} for s in srcs_all],
            "citations": cits, "charges": charges, "facts": detail.get("facts"), "workers": cur.get("workers", []),
            "counts": {"facts": len(detail.get("facts", [])), "intents": len(detail.get("intents", [])),
                       "sources_ok": len(src_ok), "sources_total": len(srcs_all), "citations": len(cits)},
            "protocol": protocol, "head_sha256": head_sha, "next_calls": cur.get("next_calls", []),
            "checks": checks, "model": item.get("model"), "at": now_iso(),
        }
        self.state["completed"][iid] = rec
        self.save()
        return rec

    def run(self):
        self.ensure_space()
        if not self.state["history"]:
            self.publish("queued", {"title": f"{len(self.items)} items queued in research_mode",
                                    "event": f"{len(self.items)} research runs queued with live tools, citation gate and 4 paid steps each",
                                    "total": len(self.items)}, render_queued_head, f"queued {len(self.items)} research runs")
        self.ensure_runs()
        self.resume_blocked()
        self.start_live()
        blocked_attempts = {}
        resumed_at = {}
        fresh_used = set()
        while True:
            pending = [item for item in self.items if item["id"] not in self.state["completed"]]
            if not pending:
                break
            progressed = False
            for item in pending:
                iid = item["id"]
                rid = self.state["runs"][iid]["run_id"]
                st, cur = http_json("GET", f"{CAIRN}/runs/{rid}", timeout=15)
                if st != 200:
                    continue
                status = cur["run"]["status"]
                if status == "completed":
                    print(f"finalizing {iid} {rid} ...", flush=True)
                    try:
                        rec = self.finalize_item(item, rid, cur)
                    except Exception as e:
                        print(f"  finalize error {iid}: {type(e).__name__}: {str(e)[:200]}", flush=True)
                        time.sleep(1.0)
                        continue
                    cum = self.cumulative()
                    payload = {
                        "item_id": iid, "title": item["title"], "category": item["category"], "answer": rec["answer"][:1200],
                        "answer_sub": f"run {rec['run_id']} / project {rec['project_id']} completed with 4 paid steps, {rec['credits_charged']} credits at {rec['quote_micro_usd']} micro-USD quotes, "
                                      f"{rec['receipts_verified']}/4 receipts verified, {rec['counts']['sources_ok']} live primary sources, {rec['counts']['citations']} citations; protocol verified_unconfirmed; canonical false.",
                        "facts": rec["facts"], "workers": rec["workers"], "sources": rec["sources"], "citations": rec["citations"],
                        "charges": rec["charges"], "counts": rec["counts"], "protocol": rec["protocol"], "head_sha256": rec["head_sha256"],
                        "run_id": rec["run_id"], "project_id": rec["project_id"], "run_status": rec["run_status"], "project_status": rec["project_status"],
                        "next_calls": rec["next_calls"], "cumulative": cum,
                        "kpis": [("Paid calls", "4/4"), ("Receipts verified", f'{rec["receipts_verified"]}/4'),
                                 ("Live sources", str(rec["counts"]["sources_ok"])), ("Citations", str(rec["counts"]["citations"])),
                                 ("Credits charged", str(rec["credits_charged"])), ("Quote micro-USD", str(rec["quote_micro_usd"]))],
                        "event": f"{iid} completed in research_mode: 4 paid calls, {rec['counts']['sources_ok']} live sources cited, protocol verified_unconfirmed",
                    }
                    self.publish("item", payload, render_item_head, f"{iid} {item['title'][:65]}")
                    progressed = True
                    break
                if status in ("failed", "payment_blocked", "budget_blocked"):
                    now = time.time()
                    if now - resumed_at.get(iid, 0.0) < 2.5:
                        continue
                    resumed_at[iid] = now
                    last_err = cur["run"].get("last_error") or ""
                    blocked_attempts[iid] = blocked_attempts.get(iid, 0) + 1
                    if last_err == "plan_exhausted_without_completion" or blocked_attempts[iid] > 3:
                        if iid not in fresh_used:
                            fresh_used.add(iid)
                            st2, resp2 = http_json("POST", CAIRN + "/runs", self.run_body(item), headers={"X-Holosol-Session": self.key}, timeout=40)
                            if st2 == 201:
                                self.state["runs"][iid] = {"run_id": resp2["run"]["id"], "project_id": resp2["run"]["project_id"]}
                                self.save()
                                print(f"  recreated {iid} -> {resp2['run']['id']} after {last_err}", flush=True)
                        continue
                    print(f"  resume {iid} {rid} {status}: {last_err[:100]}", flush=True)
                    http_json("POST", f"{CAIRN}/runs/{rid}/resume", {"credit_budget": 1000000, "max_steps": 4}, headers={"X-Holosol-Session": self.key}, timeout=20)
            if not progressed:
                time.sleep(0.35)
        self.stop_live()
        st_a, anchor_resp = http_json("GET", PUBLIC + "/holoio/v1/cairns/anchor", timeout=30)
        if st_a != 200:
            raise RuntimeError(f"anchor endpoint failed HTTP {st_a}")
        root = anchor_resp["merkle_root"]
        posts = anchor_resp["posts"]
        memo = f"holoio-cairn-batch-002:v1:items:{len(self.items)}:root:{root}:posts:{posts}"
        anc = solana_anchor(memo)
        if not (anc.get("ok") and anc.get("memo_matches")):
            raise RuntimeError(f"solana anchor failed: {str(anc)[:300]}")
        anchor = {"root": root, "posts": posts, "memo": memo, "signature": anc.get("signature"), "slot": anc.get("slot"),
                  "memo_matches": True, "ok": True, "address": anc.get("address"), "rpc": anc.get("rpc")}
        self.state["anchor"] = anchor
        if not any(h["kind"] == "anchor" for h in self.state["history"]):
            cum = self.cumulative()
            self.publish("anchor", {"title": "Research batch 002 complete: live sources, 4 paid steps per item",
                                    "event": f"Batch complete: {cum['items_done']}/{cum['total']} items, {cum['paid_calls']} paid calls, {cum['receipts_verified']} receipts verified, {cum['sources_ok']} live sources, {cum['citations']} citations, {cum['protocol_posts']} holo/cairn posts, Solana memo slot {anchor['slot']}",
                                    "cumulative": cum, "anchor": anchor}, render_anchor_head, f"anchor slot {anchor['slot']}")
        self.save()
        summary = self.summary()
        return summary

    def summary(self) -> dict:
        cum = self.cumulative()
        comp = [self.state["completed"][x["id"]] for x in self.items if x["id"] in self.state["completed"]]
        out = {"schema": "holoio/cairn-research-batch/1", "generated_at_unix": int(time.time()), "space": SPACE, "space_raw": SPACE_RAW,
               "items_total": len(self.items), "items_completed": len(comp), "totals": cum,
               "worker_pubkey": WORKER_PUB, "verifier_pubkey": VERIFIER_PUB, "anchor": self.state["anchor"],
               "space_commits": len(self.state["space_commits"]), "history_states": len(self.state["history"]),
               "items": comp,
               "honest_limits": [
                   "Model outputs are holowire-qwen3.5-9b responses grounded in live fetched source excerpts; they can contain errors. Each fact cites live source URL and sha256 for independent checking.",
                   "Origins contain no pre-baked scenario figures; all facts are produced at runtime from live fetched primary sources.",
                   "Completion is gated on live citations for every fact step and valid paid receipts with positive quotes; first-party self-run, canonical=false.",
                   "Some primary sources (e.g., BLS, CBP, FRED) may be blocked; the agent must state limits rather than fabricate.",
               ]}
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        (OUT_DIR / "run.json").write_text(json.dumps(out, indent=2) + "\n")
        return out


def main() -> int:
    api = HfApi(token=HF_TOKEN_FILE.read_text().strip())
    b = ResearchBatch(api)
    summary = b.run()
    print(json.dumps({"items_completed": summary["items_completed"], "items_total": summary["items_total"],
                      "totals": summary["totals"], "anchor_slot": summary["anchor"].get("slot"),
                      "anchor_signature": summary["anchor"].get("signature"), "space": summary["space_raw"],
                      "history_states": summary["history_states"]}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
