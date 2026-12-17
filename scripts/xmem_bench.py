"""Synthetic agent-memory benchmark: xMemory (decouple-then-aggregate) vs flat RAG.

Mirrors the evaluation axes of "Beyond RAG for Agent Memory: Retrieval by
Decoupling and Aggregation" (Hu et al.): long evolving conversation with
repeated topics, state updates, near-duplicate echoes and distinguishing details,
compared on answer accuracy and prompt-token efficiency against flat top-k RAG.
"""
from __future__ import annotations

import json
import os
import pathlib
import random
import re
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from holoio.xmemory import XMemory, flat_rag_query, hash_embed, approx_tokens

ENTITIES = ["Alice", "Bob", "Cara", "Diego", "Emma", "Farid"]
COFFEES = ["flat white", "oat latte", "cold brew", "matcha latte", "cortado", "mocha", "drip coffee"]
PROJECTS = ["Atlas", "Beacon", "Cinder", "Delta", "Ember", "Fjord", "Garnet", "Helios"]
CITIES = ["Toronto", "Montreal", "Berlin", "Lisbon", "Austin", "Seoul", "Dublin", "Osaka"]
DETAIL_ATTRS = {
    "passcode": lambda r: str(r.randint(1000, 9999)),
    "seat": lambda r: f"{r.randint(2, 28)}{r.choice('ABCDEF')}",
}
UNMENTIONED = ["shoe size", "blood type", "favorite planet", "pet name", "car model", "ring size"]
CHATTER = [
    "The weather in the office is sunny today.",
    "Someone brought donuts to the kitchen this morning.",
    "Coffee machine on floor two is broken again.",
    "Reminder to submit expense reports by Friday.",
    "The team standup moved to Thursday this week.",
    "Please remember to charge the meeting room tablets.",
    "Lunch orders are open until noon in the shared sheet.",
    "The printer on the third floor is out of paper.",
]


def build_stream(seed=42):
    rng = random.Random(seed)
    msgs = []  # (ts, text)
    clock = 1_700_000_000
    truth = {}  # (entity, attr) -> (current value, history list)
    filler_pre = [
        "Thanks for the quick sync earlier, I am logging everything for the team notebook.",
        "Quick note from the morning standup before I forget the context.",
        "Following up on the hallway conversation we had about the shared workspace.",
        "I am writing this down so the next session has the full picture.",
        "Small update from the operations channel, nothing urgent.",
    ]
    filler_post = [
        "Let me know if anything changes before the next check-in.",
        "That is all from my side for now.",
        "We can revisit the rest during tomorrow's planning session.",
        "Please keep this in mind when you prepare the weekly summary.",
    ]
    def say(text, wrap=True):
        nonlocal clock
        if wrap and rng.random() < 0.75:
            pre = rng.choice(filler_pre)
            post = rng.choice(filler_post)
            text = f"{pre} {text} {post}"
        msgs.append((clock, text)); clock += 60
    # initial facts + details
    for e in ENTITIES:
        coffee = rng.choice(COFFEES)
        proj = rng.choice(PROJECTS)
        city = rng.choice(CITIES)
        truth[(e, "coffee order")] = [coffee]
        truth[(e, "project")] = [proj]
        truth[(e, "location")] = [city]
        say(f"{e}'s coffee order is {coffee}.")
        say(f"{e}'s project is {proj}.")
        say(f"{e} lives in {city}.")
        for dattr, gen in DETAIL_ATTRS.items():
            val = gen(rng)
            truth[(e, dattr)] = [val]
            say(f"Detail: {e}'s {dattr} is {val}.")
        say(rng.choice(CHATTER))
    # evolving updates with echoes of stale values and chatter in between
    for rnd in range(4):
        for e in ENTITIES:
            if rng.random() < 0.75:
                attr = rng.choice(["coffee order", "project", "location"])
                hist = truth[(e, attr)]
                pool = {"coffee order": COFFEES, "project": PROJECTS, "location": CITIES}[attr]
                newv = rng.choice([v for v in pool if v != hist[-1]])
                if attr == "coffee order":
                    say(f"{e}'s coffee order changed to {newv}.")
                elif attr == "project":
                    say(f"{e}'s project switched to {newv}.")
                else:
                    say(f"{e} moved to {newv}.")
                hist.append(newv)
                # stale echo repeated later (classic RAG echo trap)
                if len(hist) >= 2:
                    old = rng.choice(hist[:-1])
                    if attr == "coffee order":
                        say(f"{e}'s coffee order is {old}.")
                    elif attr == "project":
                        say(f"{e}'s project is {old}.")
                    else:
                        say(f"{e} lives in {old}.")
            if rng.random() < 0.5:
                say(rng.choice(CHATTER))
    return msgs, truth


def parse_question(q: str):
    m = re.match(r"^What is ([A-Z][\w.-]*)'s (?:current )?(.+?)\?$", q)
    if m:
        return m.group(1), m.group(2).strip().lower()
    m = re.match(r"^Where does ([A-Z][\w.-]*) live(?: now)?\?$", q)
    if m:
        return m.group(1), "location"
    m = re.match(r"^What is the (?:four-digit|4-digit|entry) code for ([A-Z][\w.-]*)\?$", q)
    if m:
        return m.group(1), "passcode"
    m = re.match(r"^Where does ([A-Z][\w.-]*) sit\?$", q)
    if m:
        return m.group(1), "seat"
    raise ValueError(q)


def _norm_val(v: str) -> str:
    return re.sub(r"\s+", " ", v.strip().strip(" .,;:\"'")).lower()


def read_answer(question: str, context: str) -> str:
    """Deterministic extractive reader (no LLM): parse entity/attr state lines anywhere in text, last wins."""
    entity, attr = parse_question(question)
    mapping = {}
    pat1 = re.compile(r"(?:[Dd]etail:\s*|current\s+)?(?P<e>[A-Z][\w.-]*)'s (?P<a>[\w ]+?) "
                      r"(?:is now|changed to|switched to|updated to|is|was)\s+(?P<v>[^.!?\n;]+)")
    pat2 = re.compile(r"(?:[Uu]pdate|[Cc]hange)\s*[:\-]\s*(?P<e>[A-Z][\w.-]*) (?P<a>[\w ]+?) "
                      r"(?:is now|changed to|switched to|=)\s*(?P<v>[^.!?\n;]+)")
    pat3 = re.compile(r"(?P<e>[A-Z][\w.-]*) (?:lives in|moved to|relocated to) (?P<v>[^.!?\n;]+)")
    for raw in context.splitlines():
        line = raw.strip()
        if not line:
            continue
        hits = []
        for pat in (pat1, pat2, pat3):
            for m in pat.finditer(line):
                a = m.group("a").strip().lower() if "a" in m.groupdict() else "location"
                hits.append((m.start(), m.group("e").lower(), a, m.group("v")))
        for _, e, a, v in sorted(hits):
            mapping[(e, a)] = _norm_val(v)
    return mapping.get((entity.lower(), attr), "UNKNOWN")


def make_queries(truth):
    queries = []
    for e in ENTITIES:
        for attr in ["coffee order", "project", "location"]:
            if attr == "location":
                q = f"Where does {e} live now?"
            else:
                q = f"What is {e}'s current {attr}?"
            queries.append({"q": q, "category": "state", "entity": e, "attr": attr,
                            "gold": _norm_val(truth[(e, attr)][-1])})
        idx = ENTITIES.index(e)
        for dattr in DETAIL_ATTRS:
            if dattr == "passcode":
                q = [f"What is {e}'s passcode?", f"What is the four-digit code for {e}?",
                     f"What is the entry code for {e}?"][idx % 3]
            else:
                q = f"What is {e}'s seat?" if idx % 2 == 0 else f"Where does {e} sit?"
            queries.append({"q": q, "category": "detail", "entity": e,
                            "attr": dattr, "gold": _norm_val(truth[(e, dattr)][-1])})
    for e, un in zip(ENTITIES, UNMENTIONED):
        queries.append({"q": f"What is {e}'s {un}?", "category": "abstention", "entity": e,
                        "attr": un, "gold": "UNKNOWN"})
    return queries


def eval_retriever(name, retrieve_fn, queries):
    rows = []
    t0 = time.time()
    for q in queries:
        r = retrieve_fn(q["q"])
        ans = read_answer(q["q"], r["context"])
        row = {"q": q["q"], "category": q["category"], "gold": q["gold"], "pred": ans,
               "ok": ans == q["gold"], "tokens": r.get("tokens", 0),
               "expanded": bool(r.get("expanded", False)), "confidence": r.get("confidence"),
               "abstain": r.get("abstain")}
        rows.append(row)
    elapsed = (time.time() - t0) * 1000 / max(1, len(queries))
    acc = sum(r["ok"] for r in rows) / len(rows)
    cats = {}
    for cat in ("state", "detail", "abstention"):
        cr = [r for r in rows if r["category"] == cat]
        cats[cat] = {"acc": round(sum(r["ok"] for r in cr) / max(1, len(cr)), 4),
                     "n": len(cr),
                     "avg_tokens": round(sum(r["tokens"] for r in cr) / max(1, len(cr)), 1)}
    tokens = [r["tokens"] for r in rows]
    res = {
        "name": name, "n_queries": len(rows), "accuracy": round(acc, 4),
        "per_category": cats,
        "avg_context_tokens": round(sum(tokens) / len(tokens), 1),
        "median_context_tokens": sorted(tokens)[len(tokens) // 2],
        "p95_context_tokens": sorted(tokens)[int(0.95 * (len(tokens) - 1))],
        "total_context_tokens": sum(tokens),
        "avg_retrieval_ms": round(elapsed, 3),
        "expansion_rate": round(sum(r["expanded"] for r in rows) / len(rows), 4),
        "abstain_rate": round(sum(bool(r["abstain"]) for r in rows) / len(rows), 4),
        "queries_per_1m_prompt_tokens": round(1e6 / max(1, sum(tokens) / len(tokens)), 1),
    }
    return res, rows


def main():
    msgs, truth = build_stream(seed=42)
    queries = make_queries(truth)
    # Build xMemory incrementally
    t_ingest = time.time()
    xm = XMemory(dim=256, expand_threshold=0.35)
    for ts, text in msgs:
        role = "user" if not text.startswith("Detail:") else "assistant"
        xm.add_message(text, role=role, ts=ts)
    ingest_ms = (time.time() - t_ingest) * 1000
    xs = xm.stats()

    # Persistence check: save -> reload -> identical retrieval for a query
    tmp = pathlib.Path(tempfile.mkdtemp()) / "xmem_state.json"
    xm.save(str(tmp))
    xm2 = XMemory(persist_path=str(tmp))
    qtest = queries[0]["q"]
    persist_ok = xm.query(qtest)["context"] == xm2.query(qtest)["context"]

    # Retriever wrappers
    def rag_fn(k, mode):
        def f(q):
            return flat_rag_query(xm.messages, q, k=k, mode=mode)
        return f

    def xmem_fn(threshold, max_backbone=6, groups=3):
        def f(q):
            return xm.query(q, max_groups=groups, max_backbone=max_backbone, expand_threshold=threshold)
        return f

    results = {}
    rows_all = {}
    for name, fn in [
        ("flat_rag_bm25_k3", rag_fn(3, "bm25")),
        ("flat_rag_vec_k3", rag_fn(3, "vec")),
        ("flat_rag_hybrid_k3", rag_fn(3, "hybrid")),
        ("flat_rag_hybrid_k5", rag_fn(5, "hybrid")),
        ("flat_rag_hybrid_k10", rag_fn(10, "hybrid")),
        ("flat_rag_hybrid_k20", rag_fn(20, "hybrid")),
        ("xmemory_no_expand", xmem_fn(1.01)),
        ("xmemory_topdown", xmem_fn(0.35)),
    ]:
        res, rows = eval_retriever(name, fn, queries)
        results[name] = res
        rows_all[name] = rows

    # Summary deltas vs hybrid RAG k3 (typical RAG)
    base = results["flat_rag_hybrid_k3"]
    top = results["xmemory_topdown"]
    base = results["flat_rag_hybrid_k3"]
    best_rag_name = max(["flat_rag_bm25_k3", "flat_rag_vec_k3", "flat_rag_hybrid_k3", "flat_rag_hybrid_k5",
                         "flat_rag_hybrid_k10", "flat_rag_hybrid_k20"], key=lambda n: results[n]["accuracy"])
    best_rag = results[best_rag_name]
    xb = results["xmemory_no_expand"]
    results["comparison"] = {
        "vs_flat_rag_hybrid_k3": {
            "accuracy_gain_points": round((top["accuracy"] - base["accuracy"]) * 100, 2),
            "context_token_reduction_pct": round((1 - top["avg_context_tokens"] / base["avg_context_tokens"]) * 100, 2),
        },
        "vs_best_flat_rag": {
            "best_rag": best_rag_name,
            "accuracy_gain_points": round((top["accuracy"] - best_rag["accuracy"]) * 100, 2),
            "token_reduction_pct_topdown": round((1 - top["avg_context_tokens"] / best_rag["avg_context_tokens"]) * 100, 2),
            "token_reduction_pct_backbone": round((1 - xb["avg_context_tokens"] / best_rag["avg_context_tokens"]) * 100, 2),
            "throughput_multiplier_same_tokens_per_s_topdown": round(best_rag["avg_context_tokens"] / top["avg_context_tokens"], 2),
            "throughput_multiplier_same_tokens_per_s_backbone": round(best_rag["avg_context_tokens"] / xb["avg_context_tokens"], 2),
        },
        "note": ("At identical model decode tokens/s and no human in the loop, fewer prompt tokens per query "
                 "means proportionally more queries answered per second (throughput multiplier)."),
    }
    out = {
        "paper": "Beyond RAG for Agent Memory: Retrieval by Decoupling and Aggregation (Hu et al.)",
        "stream": {"messages": len(msgs), "tokens": sum(approx_tokens(t) for _, t in msgs),
                   "xmemory_stats": xs, "ingest_ms": round(ingest_ms, 2),
                   "persistence_reload_identical": persist_ok},
        "results": results,
        "sample_trace": {
            "state_query": {k: v for k, v in xm.query(queries[0]["q"]).items() if k in
                            ("question", "context", "tokens", "confidence", "expanded", "abstain", "groups_selected")},
            "detail_query": {k: v for k, v in xm.query(queries[18]["q"]).items() if k in
                             ("question", "context", "tokens", "confidence", "expanded", "abstain", "groups_selected")},
            "abstention_query": {k: v for k, v in xm.query(queries[-1]["q"]).items() if k in
                                 ("question", "context", "tokens", "confidence", "expanded", "abstain")},
        },
        "rows": rows_all,
    }
    outp = ROOT / "results" / "xmemory_bench.json"
    outp.write_text(json.dumps(out, indent=2))
    print(f"stream: {len(msgs)} messages, {out['stream']['tokens']} approx tokens, xmem stats={xs}, ingest={ingest_ms:.1f}ms, persist_ok={persist_ok}")
    for name in ["flat_rag_bm25_k3", "flat_rag_vec_k3", "flat_rag_hybrid_k3", "flat_rag_hybrid_k5", "flat_rag_hybrid_k10", "flat_rag_hybrid_k20", "xmemory_no_expand", "xmemory_topdown"]:
        r = results[name]
        print(f"{name:22s} acc={r['accuracy']:.3f} state={r['per_category']['state']['acc']:.3f} "
              f"detail={r['per_category']['detail']['acc']:.3f} abstain={r['per_category']['abstention']['acc']:.3f} "
              f"avg_tok={r['avg_context_tokens']:.1f} exp_rate={r['expansion_rate']:.2f} ms={r['avg_retrieval_ms']:.2f}")
    print("comparison:", json.dumps(results["comparison"]))
    print("->", outp)


if __name__ == "__main__":
    main()
