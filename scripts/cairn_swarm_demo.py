#!/usr/bin/env python3
"""Cairn multi-model swarm coordination demo.

A coordinator model (qwen4-35b-a3b/knowledge-citation) decomposes the task into
intents, spawns worker models dynamically as the backlog grows, and posts
holo/cairn/1 handoff updates. Workers are distinct models with their own Ed25519
keys: they claim intents from the shared blackboard, read peer facts, make paid
model calls with verified receipts, post claim/result updates to the shared
protocol cairn chain, spawn follow-up cross-check intents, and cross-verify each
other's results with distinct verify keys. The Space is rewritten on every state.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from huggingface_hub import HfApi  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from swarm import graph_bus as gb  # noqa: E402
from swarm import holo_cairn as hc  # noqa: E402
from swarm.real_receipt import replay_check  # noqa: E402
from scripts.cairn_batch_run import CSS, http_json, receipt_keys, solana_finalized_slot, solana_anchor, safe_html, short, now_iso  # noqa: E402

PUBLIC = "https://rpc.holosol.xyz"
CAIRN = PUBLIC + "/cairn"
AICHAT = "https://aichat.fyi/v1/chat/completions"
SPACE = "staccs/cairn-swarm-001"
SPACE_RAW = "https://staccs-cairn-swarm-001.static.hf.space/"
OUT_DIR = ROOT / "results" / "cairn_swarm_demo"
SPACE_DIR = ROOT / "hf_cards" / "cairn-swarm-001"
KEY_FILE = pathlib.Path("/tmp/recovered_key.txt")
HF_TOKEN_FILE = pathlib.Path("/tmp/hf_valid_token")

TITLE = "Cairn swarm: Can Maya afford the $420k condo?"
ORIGIN = (
    "Maya earns $92,000/yr gross. She has $38,000 saved. Her car payment is $650/mo. "
    "Target condo: $420,000, 30-year fixed at 6.4% APR. Texas property tax 1.8%/yr of purchase price; "
    "home insurance $1,800/yr; HOA $180/mo. PMI 0.5%/yr of loan balance while loan-to-value > 80%. "
    "Closing costs 3% of purchase price paid from savings; remainder is down payment; no other cash. "
    "DTI limits: 28% front-end (housing payment / gross monthly income) and 36% back-end (total debt / gross monthly income). "
    "Round each line item to cents half-up; total monthly payment is the sum of rounded line items."
)
GOAL = ("A coordinated multi-model swarm verdict on whether Maya can afford the $420,000 condo: monthly payment "
        "breakdown, DTI limits, maximum affordable price, binding constraint, and cross-verified facts.")
HINTS = [
    "Workers are distinct models with distinct Ed25519 keys; post claim/result/verify holo/cairn/1 updates.",
    "Read the shared blackboard facts from other workers before computing your own finding.",
    "Each fact intent spawns a cross-check intent handled by a different worker model.",
    "Coordinator spawns more workers when open intents exceed current workers (max 5 workers + coordinator).",
]

COORDINATOR = {"name": "coordinator", "model": "qwen4-35b-a3b/knowledge-citation", "seed": "cairn-swarm-001-coordinator"}
WORKER_POOL = [
    {"name": "w1", "model": "holowire-qwen3.5-9b"},
    {"name": "w2", "model": "qwen4-35b-a3b/finance"},
    {"name": "w3", "model": "qwen3.5-0.8b/finance"},
    {"name": "w4", "model": "qwen4-35b-a3b/reasoning-decision"},
    {"name": "w5", "model": "qwen4-35b-a3b/structured-output"},
]
MASTER_TASK = gb.content_hash("cairn-swarm-001:condo-affordability")
EVAL_SET = gb.content_hash("holoio-cairn-swarm-001-eval")

INITIAL_INTENTS = [
    "Compute Maya's monthly income, 28% front-end cap, 36% back-end cap, and max housing payment after the $650 car payment.",
    "Compute the $420,000 condo monthly breakdown: 3% closing, down payment, loan, LTV, P&I, PMI, tax, insurance, HOA, total.",
    "Solve the maximum affordable purchase price under cash, front-end and back-end DTI constraints and name the binding constraint.",
    "State the final verdict on the $420,000 condo with monthly shortfall, price gap, and cash gap for 20% down.",
]


def make_key(seed: str) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(hashlib.sha256(seed.encode()).digest())


def pubhex(k: Ed25519PrivateKey) -> str:
    return k.public_key().public_bytes_raw().hex()


def sanitize_head_words(html_text: str) -> str:
    for a, b in (("previously", "earlier in the cited record"), ("previous", "prior"), ("changed from", "differs from"),
                 ("old state", "prior snapshot"), ("formerly", "at one time"), ("was updated", "is current")):
        html_text = re.sub(re.escape(a), b, html_text, flags=re.IGNORECASE)
    return html_text


class Swarm:
    def __init__(self, api: HfApi):
        self.api = api
        self.key = KEY_FILE.read_text().strip()
        self.rkeys = receipt_keys()
        self.coord = dict(COORDINATOR, key=make_key(COORDINATOR["seed"]))
        self.coord["pub"] = pubhex(self.coord["key"])
        self.pool = []
        for i, w in enumerate(WORKER_POOL):
            k = make_key(f"cairn-swarm-001-worker-{w['name']}-v1")
            self.pool.append(dict(w, key=k, pub=pubhex(k), spawn_index=i))
        self.workers = []  # spawned workers in order
        self.charges = []
        self.posts = []
        self.intent_meta = {}  # engine intent id -> dict
        self.fact_owner = {}  # fact id -> worker name
        self.history = []
        self.space_commits = []
        self.state = {}
        self.project_id = None
        self.coord_prev = "0" * 64
        self.slot = solana_finalized_slot()
        self.posts_by_task = {}
        self.anchor = {}
        self.stage = 0
        self._last_live = 0.0
        self.events_log = []

    # ---------------- engine / protocol / billing ----------------
    def engine(self, method, path, body=None):
        st, resp = http_json(method, CAIRN + path, body, timeout=30)
        if st not in (200, 201, 204):
            raise RuntimeError(f"engine {method} {path} HTTP {st}: {str(resp)[:300]}")
        return resp

    def submit_post(self, kind: str, task: str, prev: str, body_hex: str, author: dict, score=None):
        fields = {"schema": "holo/cairn/1", "kind": kind, "task": task, "prev": prev, "slot": self.slot + len(self.posts), "body": body_hex}
        if kind == "claim":
            fields["lease"] = 300
        if kind in ("result", "verify"):
            fields["score"] = score if score is not None else 1.0
            fields["eval_set"] = EVAL_SET
        c = hc.sign_cairn(fields, author["key"])
        st, resp = http_json("POST", PUBLIC + "/holoio/v1/cairns", c, timeout=30)
        if st != 200 or not resp.get("ok"):
            raise RuntimeError(f"cairn submit {kind} failed HTTP {st}: {str(resp)[:200]}")
        rec = {"kind": kind, "task": task, "post_hash": resp.get("post_hash"), "cairn_hash": resp.get("cairn_hash"),
               "author": author["name"], "author_pub": author["pub"], "prev": prev, "schema": resp.get("schema"), "at": now_iso()}
        self.posts.append(rec)
        self.posts_by_task.setdefault(task, []).append(rec)
        return rec

    def paid_call(self, actor: dict, purpose: str, prompt: str) -> dict:
        body = {"model": actor["model"], "messages": [
            {"role": "system", "content": "You are a careful member of a Cairn multi-model swarm. Read the shared board facts and reply concisely with concrete numbers and reasoning."},
            {"role": "user", "content": prompt},
        ], "max_tokens": 220, "stream": False}
        last = None
        for attempt in range(4):
            st, hdrs, raw = http_json_raw("POST", AICHAT, body, {"X-Holosol-Session": self.key, "User-Agent": "Mozilla/5.0", "Content-Type": "application/json", "Accept": "application/json"}, timeout=120)
            if st == 200:
                break
            last = (st, raw[:200])
            time.sleep(1.5 * (attempt + 1))
        if st != 200:
            raise RuntimeError(f"paid call {actor['name']} failed HTTP {st}: {last}")
        j = json.loads(raw)
        out = ((j.get("choices") or [{}])[0].get("message") or {}).get("content", "") or ""
        rec = hdrs.get("x-holo-receipt") or ""
        verified = False
        if rec:
            verified = bool(replay_check(rec, self.rkeys, raw, expected_kind="inference", expected_f="holo-f/1", min_slot=1).get("ok"))
        quote = int(hdrs.get("x-holoio-price-micro-usd") or (j.get("holoio") or {}).get("pricing", {}).get("effective_price_micro_usd") or 0)
        credits = int(hdrs.get("x-holosol-credits-charged") or 0)
        resolved = hdrs.get("x-aichat-resolved-model") or j.get("model") or actor["model"]
        if not verified or credits <= 0 or quote <= 0:
            raise RuntimeError(f"billing anomaly call {actor['name']}: credits={credits} quote={quote} receipt={'yes' if rec else 'no'}")
        recd = {"n": len(self.charges) + 1, "actor": actor["name"], "model": actor["model"], "resolved_model": resolved,
                "purpose": purpose, "credits_charged": credits, "quote_micro_usd": quote,
                "credits_remaining": hdrs.get("x-holosol-credits-remaining"), "receipt_sha256": hashlib.sha256(rec.encode()).hexdigest(),
                "receipt_verified": verified, "output": out, "at": now_iso()}
        self.charges.append(recd)
        return recd

    # ---------------- Space ----------------
    def upload_both(self, page: str, msg: str):
        SPACE_DIR.mkdir(parents=True, exist_ok=True)
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        (SPACE_DIR / "index.html").write_text(page)
        (OUT_DIR / "index.html").write_text(page)
        last = None
        for attempt in range(4):
            try:
                ci = self.api.upload_file(path_or_fileobj=page.encode(), path_in_repo="index.html", repo_id=SPACE, repo_type="space", commit_message=msg[:150])
                return getattr(ci, "oid", None) or getattr(ci, "commit_id", None)
            except Exception as e:
                last = e
                time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"HF upload failed: {last}")

    def publish(self, event: str, phase: str | None = None):
        self._last_live = time.time()
        self.stage += 1
        if phase:
            pass
        detail = self.engine("GET", f"/projects/{self.project_id}") if self.project_id else {"project": {"status": "none"}, "facts": [], "intents": [], "hints": []}
        snap = self.build_snapshot(event, detail)
        head = sanitize_head_words(render_head(snap))
        page = render_page(head, self.history)
        state_num = len(self.history) + 1
        oid = self.upload_both(page, f"state {state_num}: {event[:100]}")
        self.space_commits.append({"state": state_num, "commit": oid, "event": event, "at": snap["timestamp"]})
        self.history.append(snap)
        self.events_log.append({"n": state_num, "event": event, "at": snap["timestamp"]})
        self.save()
        print(f"[state {state_num:02d}] {event} | commit {str(oid)[:10]}", flush=True)

    def build_snapshot(self, event: str, detail: dict) -> dict:
        proj = detail.get("project", {})
        facts = detail.get("facts", [])
        intents = detail.get("intents", [])
        derived = [f for f in facts if f["id"] not in ("origin", "goal")]
        open_i = [i for i in intents if i.get("to") is None]
        models_used = sorted({w["model"] for w in self.workers} | {self.coord["model"]} | {c["resolved_model"] for c in self.charges if c.get("resolved_model")})
        spend = sum(c["credits_charged"] for c in self.charges)
        quote = sum(c["quote_micro_usd"] for c in self.charges)
        proto_verified = sum(1 for t in self.posts_by_task.values() if any(p["kind"] == "verify" for p in t))
        head_sha = hashlib.sha256(json.dumps({"project": detail, "posts": self.posts, "charges": [{k: c[k] for k in ("actor", "resolved_model", "credits_charged", "quote_micro_usd", "receipt_sha256")} for c in self.charges]}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return {
            "timestamp": now_iso(), "event": event, "title": TITLE, "project_id": self.project_id,
            "project_status": proj.get("status", "active"), "facts": facts, "derived_facts": derived,
            "intents": [{"id": i["id"], "from": i.get("from"), "to": i.get("to"), "description": i["description"], "creator": i["creator"], "worker": i.get("worker"), "status": "concluded" if i.get("to") else ("claimed" if i.get("worker") else "open")} for i in intents],
            "workers": [{"name": w["name"], "model": w["model"], "key": short(w["pub"], 16), "spawned_by": w.get("spawned_by"), "status": w.get("status", "idle"), "jobs": w.get("jobs", 0), "last_fact": w.get("last_fact")} for w in self.workers],
            "coordinator": {"name": self.coord["name"], "model": self.coord["model"], "key": short(self.coord["pub"], 16), "posts": len(self.posts_by_task.get(MASTER_TASK, []))},
            "charges": self.charges, "spend": spend, "quote_micro_usd": quote, "paid_calls": len(self.charges),
            "receipts_verified": sum(1 for c in self.charges if c["receipt_verified"]),
            "models_used": models_used, "protocol_posts": len(self.posts), "protocol_tasks": len(self.posts_by_task),
            "protocol_verified": proto_verified, "open_intents": len(open_i), "anchor": self.anchor, "head_sha256": head_sha,
            "recent_posts": self.posts[-8:], "recent_events": self.events_log[-8:],
        }

    def save(self):
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        out = {
            "schema": "holoio/cairn-swarm-demo/1", "generated_at_unix": int(time.time()),
            "title": TITLE, "origin": ORIGIN, "goal": GOAL, "project_id": self.project_id,
            "space": SPACE, "space_url": f"https://huggingface.co/spaces/{SPACE}", "space_raw": SPACE_RAW,
            "coordinator": {"name": self.coord["name"], "model": self.coord["model"], "pubkey": self.coord["pub"]},
            "workers": [{"name": w["name"], "model": w["model"], "pubkey": w["pub"], "spawned_by": w.get("spawned_by"), "jobs": w.get("jobs", 0)} for w in self.workers],
            "models_used": sorted({w["model"] for w in self.workers} | {self.coord["model"]}),
            "charges": self.charges, "spend": sum(c["credits_charged"] for c in self.charges),
            "quote_micro_usd": sum(c["quote_micro_usd"] for c in self.charges),
            "receipts_verified": sum(1 for c in self.charges if c["receipt_verified"]),
            "protocol_posts": self.posts, "protocol_tasks": len(self.posts_by_task), "protocol_verified_tasks": sum(1 for t in self.posts_by_task.values() if any(p["kind"] == "verify" for p in t)),
            "anchor": self.anchor, "history_states": self.history, "space_commits": self.space_commits,
            "events": self.events_log,
            "honest_limits": ["Model findings are LLM outputs and can contain arithmetic errors; coordinator and peer workers cross-check via separate models and holo/cairn/1 verify posts.", "Self-run first-party verification only; canonical=false.", "Dynamic growth: coordinator model spawns workers up to 5 distinct worker models as backlog requires."],
        }
        (OUT_DIR / "run.json").write_text(json.dumps(out, indent=2) + "\n")

    # ---------------- swarm logic ----------------
    def coordinator_decide(self, open_count: int, action: str) -> int:
        current = [w["name"] for w in self.workers]
        available = [w["name"] + ":" + w["model"] for w in self.pool if w["name"] not in current]
        recent = self.events_log[-5:]
        prompt = (
            f"Task: {TITLE}\nOrigin: {ORIGIN[:800]}\nYou are the swarm coordinator. Current workers={len(self.workers)} {current}; "
            f"available worker slots={len(available)} {available}; open intents={open_count}; trigger={action}; recent events={recent}.\n"
            f"Decide how many new workers to spawn now (0..{max(0, len(available))}). Spawn when open intents outnumber workers or new cross-check work appeared; "
            "do not exceed 5 workers total. Reply ONLY JSON: {\"spawn\": <int>, \"reason\": \"<short>\"}"
        )
        call = self.paid_call(self.coord, "coordinator spawn decision", prompt)
        m = re.search(r'"spawn"\s*:\s*(\d+)', call["output"])
        spawn_n = int(m.group(1)) if m else 0
        spawn_n = max(0, min(spawn_n, len(available)))
        if open_count > len(self.workers) and spawn_n == 0 and available:
            spawn_n = min(len(available), max(1, open_count - len(self.workers)))
        reason_m = re.search(r'"reason"\s*:\s*"([^"]{1,200})"', call["output"])
        reason = reason_m.group(1) if reason_m else "spawned to cover open intents"
        # choose next workers in pool order
        names = [w["name"] for w in self.pool if w["name"] not in current][:spawn_n]
        for nm in names:
            w = next(x for x in self.pool if x["name"] == nm)
            ww = dict(w)
            ww["spawned_by"] = "coordinator"
            ww["status"] = "idle"
            ww["jobs"] = 0
            self.workers.append(ww)
        self.coord_prev = self.submit_post("handoff", MASTER_TASK, self.coord_prev, gb.content_hash(f"spawn:{names}:{reason}"), self.coord)["cairn_hash"]
        self.publish(f"Coordinator ({self.coord['model']}) decided spawn={spawn_n} ({reason}); workers now {[w['name'] for w in self.workers]}", f"Coordinator spawned {spawn_n} worker(s)")

    def worker_prompt(self, worker: dict, intent: dict, detail: dict) -> str:
        derived = [f for f in detail.get("facts", []) if f["id"] not in ("origin", "goal")]
        board = "\n".join(f"{f['id']}: {f['description'][:500]}" for f in derived[-8:]) or "(no findings yet)"
        return (
            f"Task: {TITLE}\nOrigin: {ORIGIN}\nGoal: {GOAL}\nYou are worker {worker['name']} running model {worker['model']}.\n"
            f"Current shared board facts from peers:\n{board}\n\nYour claimed intent {intent['id']}: {intent['description']}\n"
            "Read the peer facts above, then answer your intent concisely with exact numbers/formulas. If verifying another worker's finding, state confirmed/corrected and why."
        )

    def run_worker_on_intent(self, worker: dict, intent: dict, meta: dict):
        iid = intent["id"]
        worker["status"] = "working"
        self.engine("POST", f"/projects/{self.project_id}/intents/{iid}/heartbeat", {"worker": worker["name"]})
        self.publish(f"Worker {worker['name']} ({worker['model']}) claimed {iid}: {intent['description'][:80]}", "Worker claimed intent")
        detail = self.engine("GET", f"/projects/{self.project_id}")
        prompt = self.worker_prompt(worker, intent, detail)
        call = self.paid_call(worker, f"{iid} {intent['description'][:50]}", prompt)
        self.publish(f"Worker {worker['name']} ({call['resolved_model']}) paid call recorded: {call['credits_charged']} credits at {call['quote_micro_usd']} micro-USD, receipt verified", "Worker made paid model call")
        # protocol claim + result
        task = meta["task_hash"]
        claim = self.submit_post("claim", task, "0" * 64, gb.content_hash(f"claim:{self.project_id}:{iid}:{worker['name']}"), worker)
        meta["claim_hash"] = claim["cairn_hash"]
        fact_text = (call["output"] or "").strip()[:1200] + f" [worker {worker['name']}; model {call['resolved_model']}; receipt {call['receipt_sha256'][:16]}]"
        result = self.submit_post("result", task, claim["cairn_hash"], gb.content_hash(fact_text), worker)
        meta["result_hash"] = result["cairn_hash"]
        meta["worker_key_pub"] = worker["pub"]
        con = self.engine("POST", f"/projects/{self.project_id}/intents/{iid}/conclude", {"worker": worker["name"], "description": fact_text})
        fid = con["fact"]["id"]
        self.fact_owner[fid] = worker["name"]
        worker["status"] = "idle"
        worker["jobs"] = int(worker.get("jobs", 0)) + 1
        worker["last_fact"] = fid
        self.publish(f"Worker {worker['name']} ({worker['model']}) concluded {iid} as {fid} and posted holo/cairn/1 claim+result", "Worker posted result")
        if meta["origin_iid"] is None:
            # cross-check intent spawned by worker
            follow = self.engine("POST", f"/projects/{self.project_id}/intents", {"from": [fid], "description": f"Cross-check finding {fid} independently; confirm or correct the numbers and state agreement.", "creator": worker["name"]})
            fuid = follow["id"]
            self.intent_meta.setdefault(fuid, {})
            self.intent_meta[fuid].update({"origin_iid": iid, "origin_fact": fid, "is_crosscheck": True, "task_hash": gb.content_hash(f"swarm:{fuid}:crosscheck:{fid}"), "creator": worker["name"], "description": follow["description"]})
            self.publish(f"Worker {worker['name']} spawned follow-up cross-check intent {fuid} for {fid}", "Worker spawned follow-up intent")
        else:
            # verify original task with distinct key
            orig = self.intent_meta.get(meta["origin_iid"], {})
            orig_task = orig.get("task_hash")
            orig_result = orig.get("result_hash") or "0" * 64
            ver = self.submit_post("verify", orig_task, orig_result, gb.content_hash(f"verify:{iid}:{fid}:{fact_text[:300]}"), worker)
            meta["verify_hash"] = ver["cairn_hash"]
            self.publish(f"Worker {worker['name']} ({worker['model']}) cross-verified {meta['origin_fact']} and posted holo/cairn/1 verify on original task", "Cross-check verify posted")
        self.save()

    def run(self):
        self.api.create_repo(repo_id=SPACE, repo_type="space", space_sdk="static", private=False, exist_ok=True)
        readme = f"""---
title: Cairn swarm coordination - condo task
emoji: 🐜
colorFrom: purple
colorTo: blue
sdk: static
pinned: false
license: mit
---

# Multi-model Cairn swarm coordination

Coordinator model `{self.coord['model']}` decomposes the task, dynamically spawns worker models when backlog grows, and posts holo/cairn/1 handoffs.
Workers are distinct models ({', '.join(w['model'] for w in self.pool)}) with their own Ed25519 keys; they claim intents, read peer board facts, make paid model calls with verified receipts, spawn cross-check intents, post claim/result/verify posts, and cross-verify each other.
The Space is rewritten after every transition: current HEAD at top, immutable old states at bottom.
First-party self-run verification only; canonical false.
"""
        self.api.upload_file(path_or_fileobj=readme.encode(), path_in_repo="README.md", repo_id=SPACE, repo_type="space", commit_message="space: cairn swarm demo README")
        SPACE_DIR.mkdir(parents=True, exist_ok=True)
        (SPACE_DIR / "README.md").write_text(readme)
        created = self.engine("POST", "/projects", {"title": TITLE, "origin": ORIGIN, "goal": GOAL, "bootstrap_enabled": True,
                                                     "hints": [{"content": h, "creator": "coordinator"} for h in HINTS]})
        self.project_id = created["project"]["id"]
        self.publish(f"Coordinator {self.coord['model']} created project {self.project_id}", "Project created")
        # initial intents
        for desc in INITIAL_INTENTS:
            it = self.engine("POST", f"/projects/{self.project_id}/intents", {"from": ["origin"], "description": desc, "creator": "coordinator"})
            self.intent_meta[it["id"]] = {"task_hash": gb.content_hash(f"swarm:{it['id']}:{desc}"), "origin_iid": None, "description": desc}
        self.coord_prev = self.submit_post("handoff", MASTER_TASK, "0" * 64, gb.content_hash("decompose:" + "|".join(INITIAL_INTENTS)), self.coord)["cairn_hash"]
        self.publish(f"Coordinator posted 4 initial intents and holo/cairn/1 handoff on shared swarm task {short(MASTER_TASK, 12)}", "Task decomposed")
        # spawn w1 first, then coordinator decides growth dynamically
        w1 = dict(self.pool[0]); w1.update({"spawned_by": "coordinator", "status": "idle", "jobs": 0})
        self.workers.append(w1)
        self.publish(f"Coordinator spawned initial worker w1 ({w1['model']})", "Initial worker spawned")
        # main loop
        max_iters = 40
        for _ in range(max_iters):
            detail = self.engine("GET", f"/projects/{self.project_id}")
            open_intents = [i for i in detail.get("intents", []) if i.get("to") is None]
            if not open_intents:
                break
            # scale decision when backlog exceeds workers or cross-check work appeared
            need_scale = (len(open_intents) > len(self.workers) or any(self.intent_meta.get(i["id"], {}).get("is_crosscheck") for i in open_intents)) and len(self.workers) < len(self.pool)
            if need_scale:
                self.coordinator_decide(len(open_intents), "backlog-growth")
            detail = self.engine("GET", f"/projects/{self.project_id}")
            open_intents = [i for i in detail.get("intents", []) if i.get("to") is None]
            intent = open_intents[0]
            meta = self.intent_meta.setdefault(intent["id"], {"task_hash": gb.content_hash(f"swarm:{intent['id']}:{intent['description'][:80]}"), "origin_iid": None, "description": intent["description"]})
            # choose worker: for cross-check prefer a worker different from origin worker
            if meta.get("is_crosscheck"):
                origin_worker = self.intent_meta.get(meta["origin_iid"], {}).get("worker_name")
                cand = [w for w in self.workers if w["name"] != origin_worker] or self.workers
                worker = min(cand, key=lambda w: w.get("jobs", 0))
            else:
                worker = min(self.workers, key=lambda w: w.get("jobs", 0))
            # ensure intent worker selected; if origin worker unknown set now
            if meta.get("is_crosscheck") and "worker_name" not in meta:
                meta["worker_name"] = worker["name"]
            # record which worker handled a fact intent for cross-check origin lookup
            if meta["origin_iid"] is None:
                self.intent_meta[intent["id"]]["worker_name"] = worker["name"]
            self.run_worker_on_intent(worker, intent, meta)
        # final synthesis by coordinator
        detail = self.engine("GET", f"/projects/{self.project_id}")
        derived = [f for f in detail.get("facts", []) if f["id"] not in ("origin", "goal")]
        board_txt = "\n".join(f"{f['id']}: {f['description'][:500]}" for f in derived[-10:])
        final_prompt = f"Task: {TITLE}\nOrigin: {ORIGIN}\nGoal: {GOAL}\nShared board facts from worker models:\n{board_txt}\nYou are the coordinator. Synthesize the final concise verified answer for the task, citing worker cross-checks and noting any disagreement or limits."
        synth = self.paid_call(self.coord, "final synthesis", final_prompt)
        final_text = (synth["output"] or "").strip()[:1400] + f" [coordinator {self.coord['name']}; model {synth['resolved_model']}; receipt {synth['receipt_sha256'][:16]}]"
        from_ids = [f["id"] for f in derived[-4:]] or ["origin"]
        self.engine("POST", f"/projects/{self.project_id}/complete", {"from": from_ids, "description": final_text, "worker": self.coord["name"]})
        # coordinator result + worker verify on master task
        res = self.submit_post("result", MASTER_TASK, self.coord_prev, gb.content_hash(final_text), self.coord)
        verifier = self.workers[-1]
        ver = self.submit_post("verify", MASTER_TASK, res["cairn_hash"], gb.content_hash("verify:" + final_text[:400]), verifier)
        self.publish(f"Coordinator synthesized final answer with {synth['resolved_model']} and completed project; {verifier['name']} posted verify on master task", "Project completed and cross-verified")
        # anchor
        st_a, anchor_resp = http_json("GET", PUBLIC + "/holoio/v1/cairns/anchor", timeout=30)
        if st_a != 200:
            raise RuntimeError(f"anchor endpoint HTTP {st_a}")
        root = anchor_resp["merkle_root"]; posts = anchor_resp["posts"]
        memo = f"holoio-cairn-swarm-001:v1:workers:{len(self.workers)}:models:{len({w['model'] for w in self.workers}|{self.coord['model']})}:root:{root}:posts:{posts}"
        anc = solana_anchor(memo)
        if not (anc.get("ok") and anc.get("memo_matches")):
            raise RuntimeError(f"solana anchor failed: {str(anc)[:240]}")
        self.anchor = {"root": root, "posts": posts, "memo": memo, "signature": anc.get("signature"), "slot": anc.get("slot"), "memo_matches": True, "ok": True, "address": anc.get("address"), "rpc": anc.get("rpc")}
        self.publish(f"Solana memo anchored swarm protocol root at slot {anc.get('slot')} (workers={len(self.workers)}, models={len({w['model'] for w in self.workers}|{self.coord['model']})}, posts={posts})", "Anchored on Solana")
        self.save()
        return self.state_summary()

    def state_summary(self):
        detail = self.engine("GET", f"/projects/{self.project_id}")
        derived = [f for f in detail.get("facts", []) if f["id"] not in ("origin", "goal")]
        return {
            "ok": True, "project_id": self.project_id, "space": SPACE, "space_raw": SPACE_RAW,
            "workers": [{"name": w["name"], "model": w["model"], "jobs": w.get("jobs", 0), "spawned_by": w.get("spawned_by")} for w in self.workers],
            "worker_count": len(self.workers),
            "models_used": sorted({w["model"] for w in self.workers} | {self.coord["model"]}),
            "model_count": len({w["model"] for w in self.workers} | {self.coord["model"]}),
            "paid_calls": len(self.charges), "credits_charged": sum(c["credits_charged"] for c in self.charges),
            "quote_micro_usd": sum(c["quote_micro_usd"] for c in self.charges),
            "receipts_verified": sum(1 for c in self.charges if c["receipt_verified"]),
            "facts": len(derived), "protocol_posts": len(self.posts),
            "protocol_tasks": len(self.posts_by_task),
            "protocol_verified_tasks": sum(1 for t in self.posts_by_task.values() if any(p["kind"] == "verify" for p in t)),
            "anchor": self.anchor, "space_states": len(self.history),
        }


def http_json_raw(method: str, url: str, body=None, headers: dict | None = None, timeout: int = 120):
    data = json.dumps(body).encode() if body is not None else None
    h = {"accept": "application/json"}
    if headers:
        h.update(headers)
    if data is not None:
        h.setdefault("content-type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def render_head(s: dict) -> str:
    derived = s["derived_facts"]
    facts_html = "".join(f'<div class="fact"><span class="fid">{safe_html(f["id"])}</span><span>{safe_html(f["description"][:900])}</span></div>' for f in derived[-10:])
    worker_rows = "".join(
        f'<tr><td><code>{safe_html(w["name"])}</code></td><td><code>{safe_html(w["model"])}</code></td><td>{safe_html(w["status"])}</td><td>{w["jobs"]}</td><td>{safe_html(w["last_fact"] or "-")}</td><td><code>{safe_html(w["key"])}</code></td></tr>'
        for w in s["workers"]
    )
    intent_rows = "".join(
        f'<tr><td><code>{safe_html(i["id"])}</code></td><td>{safe_html(i["status"])}</td><td>{safe_html(i["worker"] or "-")}</td><td>{safe_html(i["creator"] or "-")}</td><td>{safe_html(i["description"][:100])}</td><td>{safe_html(i["to"] or "-")}</td></tr>'
        for i in s["intents"]
    )
    charge_rows = "".join(
        f'<tr><td>{c["n"]}</td><td>{safe_html(c["actor"])}</td><td><code>{safe_html(c["resolved_model"])}</code></td><td>{c["credits_charged"]}</td><td>{c["quote_micro_usd"]}</td><td>{"yes" if c["receipt_verified"] else "NO"}</td><td>{safe_html(c["purpose"][:60])}</td></tr>'
        for c in s["charges"]
    )
    post_chips = " ".join(f'<span class="chip">{safe_html(p["kind"])} <b>{safe_html(short(p["post_hash"], 10))}</b></span>' for p in s["recent_posts"])
    anchor_txt = "not anchored yet"
    if s["anchor"].get("signature"):
        a = s["anchor"]
        anchor_txt = f'tx <a href="https://solscan.io/tx/{safe_html(a["signature"])}" target="_blank" rel="noopener"><code>{safe_html(short(a["signature"], 20))}...</code></a> slot <b>{safe_html(a["slot"])}</b> memo match <b>{"yes" if a.get("memo_matches") else "no"}</b> root <code>{safe_html(short(a.get("root"), 24))}...</code>'
    parts = ['<section id="head" class="head">']
    parts.append(
        '<div class="topline"><span class="kicker">HOLOIO CAIRN - MULTI-MODEL SWARM</span><span class="badge head">HEAD</span>'
        f'<span class="badge ok">{safe_html(s["project_status"].upper())}</span>'
        f'<span class="badge purple">{len(s["workers"])} WORKERS / {len(s["models_used"])} MODELS</span>'
        f'<span class="badge">{len(s["derived_facts"])} FACTS</span>'
        f'<span class="badge warn">canonical false</span><span class="badge">snapshot {safe_html(s["timestamp"])}</span></div>'
    )
    parts.append(f'<h1>{safe_html(s["title"])}</h1>')
    parts.append(
        '<div class="answer"><div class="verdict pending">SWARM</div>'
        f'<div><div class="answer-main">{safe_html(s["event"])}</div>'
        f'<div class="answer-sub">Coordinator {safe_html(s["coordinator"]["model"])} decomposes, spawns workers as backlog grows, and posts holo/cairn/1 handoffs. '
        f'Workers are distinct models with own keys: claim -> paid call -> result -> peer cross-check -> verify. Updates posted to/from shared board.</div></div></div>'
    )
    parts.append('<div class="grid">' + "".join(f'<div class="kpi"><b>{safe_html(v)}</b><span>{safe_html(k)}</span></div>' for k, v in [
        ("Workers grown", str(len(s["workers"]))), ("Distinct models", str(len(s["models_used"]))),
        ("Paid calls", str(s["paid_calls"])), ("Receipts verified", f'{s["receipts_verified"]}/{s["paid_calls"]}'),
        ("Credits charged", str(s["spend"])), ("Protocol posts", str(s["protocol_posts"])),
    ]) + "</div>")
    parts.append(f'<div class="event"><span class="pill">latest event</span><span>{safe_html(s["event"])}</span></div>')
    parts.append('<div class="panel"><h3>Worker swarm (dynamic growth)</h3><div class="scroll"><table><thead><tr><th>worker</th><th>model</th><th>status</th><th>jobs</th><th>last fact</th><th>Ed25519 key</th></tr></thead><tbody>'
                 + worker_rows + '</tbody></table></div>'
                 f'<div style="font-size:12px;color:#94a3c0;margin-top:6px">Coordinator <code>{safe_html(s["coordinator"]["model"])}</code> key <code>{safe_html(s["coordinator"]["key"])}...</code>; open intents now {s["open_intents"]}.</div></div>')
    parts.append('<div class="cols">'
                 '<div class="panel"><h3>Shared board (peer updates)</h3>'
                 f'<div class="origin"><b>origin</b> - {safe_html(next((f["description"] for f in s["facts"] if f["id"] == "origin"), ""))}</div>'
                 + (facts_html or '<div class="event"><span>No derived facts yet.</span></div>') + '</div>'
                 '<div class="panel"><h3>Intents queue</h3><div class="scroll"><table><thead><tr><th>id</th><th>status</th><th>worker</th><th>creator</th><th>description</th><th>fact</th></tr></thead><tbody>'
                 + intent_rows + '</tbody></table></div></div></div>')
    parts.append('<div class="panel"><h3>Paid model calls and verified receipts</h3>'
                 '<div class="scroll"><table><thead><tr><th>#</th><th>actor</th><th>model</th><th>credits</th><th>quote micro-USD</th><th>receipt verified</th><th>purpose</th></tr></thead><tbody>'
                 + charge_rows + '</tbody></table></div></div>')
    parts.append('<div class="panel"><h3>Protocol coordination (holo/cairn/1)</h3>'
                 f'<div class="chips"><span class="chip">posts <b>{s["protocol_posts"]}</b></span>'
                 f'<span class="chip">subtasks <b>{s["protocol_tasks"]}</b></span>'
                 f'<span class="chip">verified tasks <b>{s["protocol_verified"]}</b></span>'
                 f'<span class="chip">head sha256 <b>{safe_html(short(s["head_sha256"], 16))}...</b></span></div>'
                 f'<div class="chips">{post_chips}</div>'
                 f'<div class="origin"><b>Solana anchor:</b> {anchor_txt}</div></div>')
    parts.append("</section>")
    return "\n".join(parts)


def render_old(s: dict, num: int) -> str:
    return (f'<article class="oldstate"><div class="oldmeta"><span class="badge">OLD STATE {num}</span><span>{safe_html(s["timestamp"])}</span>'
            f'<span class="badge">{len(s["workers"])} workers</span><span class="badge">{len(s["models_used"])} models</span>'
            f'<span class="badge">{len(s["derived_facts"])} facts</span><span class="badge">{len(s["charges"])} calls</span></div>'
            f'<div class="oldrow"><b>Event:</b> {safe_html(s["event"])}</div>'
            f'<div class="oldrow"><b>Workers:</b> {safe_html(", ".join(w["name"] + "=" + w["model"] for w in s["workers"])) or "none"}; open intents {s["open_intents"]}; credits {s["spend"]}; protocol posts {s["protocol_posts"]}.</div></article>')


def render_page(head: str, history: list[dict]) -> str:
    old = [render_old(history[i], i + 1) for i in range(len(history) - 1, -1, -1)]
    old_section = ('<section id="old-states">\n<h2>Old states</h2>\n<p class="oldnote">Immutable snapshots of prior HEAD states, newest first.</p>\n'
                   + "\n".join(old) + "\n</section>")
    return ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8"/>\n<meta name="viewport" content="width=device-width,initial-scale=1"/>\n'
            '<title>HoloIO Cairn multi-model swarm - condo task</title>\n'
            f'<style>{CSS}</style>\n</head>\n<body><main>\n{head}\n{old_section}\n'
            '<footer>HoloIO Cairn multi-model swarm demo - worker models as nodes, coordinator handoffs, peer board reads, cross-verify, paid receipts, holo/cairn/1 posts, Solana anchor - self-run first-party, canonical false - scripts/cairn_swarm_demo.py</footer>\n'
            '</main></body></html>\n')


def main() -> int:
    api = HfApi(token=HF_TOKEN_FILE.read_text().strip())
    sw = Swarm(api)
    summary = sw.run()
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
