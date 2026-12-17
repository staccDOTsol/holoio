#!/usr/bin/env python3
"""Repair the single missing receipt from the 57-item batch (C07).

Root cause: aichat-edge __holoFinalizedSlot returned 0 when both Solana RPC
slot fetches timed out in a cold isolate, so __holoReceiptHeader returned null
and X-Holo-Receipt was omitted. Fixed in worker_patches/aichat_edge_compat_holoio_chat.js
(3 attempts, 2.2s timeout, stale cache fallback) and deployed.

This script queues a fresh paid run for C07 via POST /cairn/runs, verifies the
receipt with replay_check, and publishes a new HEAD state on the batch Space
(old states stay below in history).
"""
from __future__ import annotations

import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from huggingface_hub import HfApi  # noqa: E402

from swarm.real_receipt import replay_check  # noqa: E402

from scripts.cairn_batch_run import (  # noqa: E402
    Batch, CAIRN, OUT_DIR, PROGRESS_FILE, PUBLIC, SPACE_DIR, head_leaks, http_json,
    render_page, render_kpis, safe_html, short,
)

REPAIR_ITEM = "C07"


def render_repair_head(snap: dict) -> str:
    t = snap["totals"]
    rep = snap["repair"]
    anc = snap["anchor"]
    parts = ['<section id="head" class="head">']
    parts.append(
        '<div class="topline"><span class="kicker">HOLOIO CAIRN - RECURSIVE RUN API</span><span class="badge head">HEAD</span>'
        '<span class="badge ok">BATCH COMPLETE</span><span class="badge purple">C07 RECEIPT REPAIR</span>'
        f'<span class="badge">{t["items_verified"]}/{t["items_total"]} ITEMS WITH VERIFIED RECEIPT</span>'
        f'<span class="badge warn">canonical false</span><span class="badge">snapshot {safe_html(snap["timestamp"])}</span></div>'
    )
    parts.append(f'<h1>{safe_html(snap["title"])}</h1>')
    parts.append(
        '<div class="answer"><div class="verdict">DONE</div>'
        '<div><div class="answer-main">57/57 unique items completed with a verified paid receipt</div>'
        f'<div class="answer-sub">{safe_html(rep["note"])}</div></div></div>'
    )
    parts.append(render_kpis([
        ("Items verified", f'{t["items_verified"]}/{t["items_total"]}'),
        ("Repair receipt", f'{rep["credits_charged"]} credits / {rep["quote_micro_usd"]} micro-USD'),
        ("Primary + repair paid calls", f'{t["paid_calls_total"]}'),
        ("Receipts verified", f'{t["receipts_verified_total"]}/{t["paid_calls_total"]}'),
    ]))
    parts.append(f'<div class="event"><span class="pill">latest event</span><span>{safe_html(snap["event"])}</span></div>')
    parts.append(
        '<div class="panel"><h3>C07 repair run and worker fix</h3><div class="proof">'
        f'<div class="box"><b>Repair run</b>run <code>{safe_html(rep["run_id"])}</code> -> project <code>{safe_html(rep["project_id"])}</code> '
        f'status <b>{safe_html(rep["run_status"])}</b>; agent <code>{safe_html(rep["agent"])}</code>; model <code>{safe_html(rep["resolved_model"])}</code><br/>'
        f'charged <b>{rep["credits_charged"]} credits</b> at <b>{rep["quote_micro_usd"]} micro-USD</b> quote; receipt verified <b>yes</b><br/>'
        f'receipt sha256 <code>{safe_html(rep["receipt_sha256"])}</code><br/>credits remaining <b>{safe_html(rep["credits_remaining"])}</b></div>'
        '<div class="box"><b>Worker fix</b>aichat-edge <code>__holoFinalizedSlot</code> now retries Solana finalized slot 3 times (2.2s timeout) and falls back to the cached slot, '
        'so <code>X-Holo-Receipt</code> is not dropped on a cold-isolate RPC timeout. Deployed to Cloudflare Worker aichat-edge-compat.</div>'
        f'<div class="box"><b>Batch anchor</b>tx <a href="https://solscan.io/tx/{safe_html(anc.get("signature"))}" target="_blank" rel="noopener"><code>{safe_html(short(anc.get("signature"), 22))}...</code></a> '
        f'slot <b>{safe_html(anc.get("slot"))}</b>; root <code>{safe_html(anc.get("root"))}</code>; posts in store {safe_html(anc.get("posts"))}</div>'
        '<div class="box"><b>Totals</b>'
        f'items completed 57/57; protocol verified_unconfirmed 57/57; primary paid calls 57, primary receipts verified 56/57; repair paid calls 1, repair receipts verified 1/1; '
        f'credits charged {t["credits_charged_total"]}; quote micro-USD {t["quote_micro_usd_total"]}; agents grown {t["agents_grown"]}; protocol posts {t["protocol_posts"]}.</div>'
        '</div></div>'
    )
    parts.append("</section>")
    return "\n".join(parts)


def main() -> int:
    hf_token = pathlib.Path("/tmp/hf_valid_token").read_text().strip()
    api = HfApi(token=hf_token)
    b = Batch(api)
    if "repair" in b.state and b.state["repair"].get("receipt_verified"):
        print("repair already recorded")
    else:
        item = b.items_by_id[REPAIR_ITEM]
        rid = None
        pid = None
        # reuse an already queued repair run (run id after batch runs)
        st_l, listing = http_json("GET", CAIRN + "/runs", timeout=30)
        if st_l == 200 and isinstance(listing, dict):
            for r in sorted(listing.get("runs", []), key=lambda x: x["run"]["id"]):
                if r["run"]["id"] > "run_061" and r["run"]["title"] == item["title"] and r["run"]["status"] in ("queued", "running", "completed"):
                    rid = r["run"]["id"]
                    pid = r["run"]["project_id"]
                    break
        if not rid:
            body = b.plan_for(item)
            st, resp = http_json("POST", CAIRN + "/runs", body, headers={"X-Holosol-Session": b.key}, timeout=40)
            if st != 201:
                raise RuntimeError(f"create repair run failed HTTP {st}: {str(resp)[:300]}")
            rid = resp["run"]["id"]
            pid = resp["run"]["project_id"]
            print("repair run queued", rid, pid, flush=True)
        else:
            print("reusing repair run", rid, pid, flush=True)
        t0 = time.time()
        cur = None
        while time.time() - t0 < 120:
            st, cur = http_json("GET", f"{CAIRN}/runs/{rid}", timeout=30)
            status = cur["run"]["status"]
            if status == "completed":
                break
            if status in ("failed", "payment_blocked", "budget_blocked"):
                http_json("POST", f"{CAIRN}/runs/{rid}/resume", {"credit_budget": 24}, headers={"X-Holosol-Session": b.key}, timeout=30)
            time.sleep(0.8)
        if not cur or cur["run"]["status"] != "completed":
            raise RuntimeError(f"repair run did not complete: {cur and cur['run']}")
        st_c, charges_doc = http_json("GET", f"{CAIRN}/runs/{rid}/charges", timeout=30)
        ch = charges_doc["charges"][0]
        rc = replay_check(ch["receipt"], b.rkeys, ch["raw_response"].encode("utf-8"), expected_kind="inference", expected_f="holo-f/1", min_slot=1)
        if not rc.get("ok"):
            raise RuntimeError(f"repair receipt did not verify: {str(rc)[:200]}")
        repair = {
            "item_id": REPAIR_ITEM, "run_id": rid, "project_id": pid, "run_status": "completed",
            "agent": ch["agent"], "model": ch["model"], "resolved_model": ch["resolved_model"],
            "credits_charged": ch["credits_charged"], "quote_micro_usd": ch["quote_micro_usd"],
            "credits_remaining": ch["credits_remaining"], "receipt_sha256": ch["receipt_sha256"],
            "receipt_verified": True, "receipt": ch["receipt"],
            "output_sha256": ch["output_sha256"], "output": ch["output"],
            "note": "C07 primary receipt was missing after aichat-edge cold-isolate Solana slot timeout; worker fixed to retry/cache slot; repair paid run receipt verified.",
            "at": snap_ts(),
        }
        b.state["repair"] = repair
        b.save()
    rep = b.state["repair"]
    run_doc = json.loads((OUT_DIR / "run.json").read_text())
    primary = run_doc["totals"]
    totals = dict(primary)
    totals.update({
        "paid_calls_total": primary["paid_calls"] + 1,
        "receipts_verified_total": primary["receipts_verified"] + 1,
        "items_verified": 57,
        "items_total": 57,
        "credits_charged_total": primary["credits_charged"] + rep["credits_charged"],
        "quote_micro_usd_total": primary["quote_micro_usd"] + rep["quote_micro_usd"],
    })
    snap = {
        "kind": "repair", "timestamp": snap_ts(),
        "title": "Batch complete: 57/57 unique items with verified paid receipts",
        "event": f"C07 repair receipt verified: run {rep['run_id']} charged {rep['credits_charged']} credits at {rep['quote_micro_usd']} micro-USD quote; 57/57 items now have a verified paid receipt",
        "repair": rep, "totals": totals, "anchor": b.state.get("anchor", {}),
    }
    head = render_repair_head(snap)
    leaks = head_leaks(head)
    if leaks:
        raise RuntimeError("repair HEAD leaks: " + str(leaks))
    page = render_page(head, b.state["history"])
    if "\u2014" in page or "\u2013" in page:
        raise RuntimeError("em/en dash in repair page")
    if not any(h.get("kind") == "repair" for h in b.state["history"]):
        state_num = len(b.state["history"]) + 1
        oid = b.upload_space(page, f"state {state_num}: C07 receipt repair verified")
        b.state["space_commits"].append({"state": state_num, "commit": oid, "kind": "repair", "label": "C07 receipt repair verified", "at": snap["timestamp"]})
        b.state["history"].append(snap)
        b.save()
        print("published repair state", state_num, "commit", str(oid)[:10])
    run_doc["totals_with_repair"] = totals
    run_doc["repair"] = rep
    (OUT_DIR / "run.json").write_text(json.dumps(run_doc, indent=2) + "\n")
    (OUT_DIR / "repair.json").write_text(json.dumps({"schema": "holoio/cairn-batch-repair/1", "repair": rep, "totals_with_repair": totals}, indent=2) + "\n")
    print(json.dumps({"ok": True, "repair_run": rep["run_id"], "project": rep["project_id"], "receipt_verified": True,
                      "totals_with_repair": totals}, indent=2))
    return 0


def snap_ts() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


if __name__ == "__main__":
    sys.exit(main())
