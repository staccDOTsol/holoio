#!/usr/bin/env python3
"""Compute 13-gram training/item contamination for live bench suites and publish overlap counts on rows (G12).

Run on lt-1 (has lm_eval 0.4.13 + datasets + bench state). Training sets:
- specialist fleets seed 8401 and 8402 across all hfindex categories (deterministic gen_example)
- HoloIO byte-task corpus generator seed 9201 sample (byte 13-grams)
Suites: every live bench row with items; lm-eval suites load docs via TaskManager; protocol suites use fixed_eval_set(8601); adapter rows are conformance checks (no text items); pending rows marked pending no items.
Writes per-row overlap_13gram + overlap_detail under bench lock and prints JSON evidence.
"""
from __future__ import annotations

import fcntl
import json
import pathlib
import sys

sys.path.insert(0, "/opt/holoio-bench")
sys.path.insert(0, "/opt/holoio-bench/scripts")
sys.path.insert(0, "/opt/bench")
import numpy as np  # noqa: E402
import bench_state  # noqa: E402
import train_hfindex_specialists as T  # noqa: E402
from holoio.corpus import fixed_eval_set, make_example  # noqa: E402
from holoio.vocab import TASKS_V2  # noqa: E402
from holoio.eval_filter import EvalOverlapFilter  # noqa: E402

N = 13
PROTOCOL = set(["ack", "bt_ext", "bt_hs", "bt_msg", "ctx", "dns_q", "echo", "frame", "http_req", "http_resp", "tracker"])


def ngrams_tokens(text: str):
    toks = text.split()
    if len(toks) < N:
        return set()
    return {tuple(toks[i:i + N]) for i in range(len(toks) - N + 1)}


def ngrams_bytes(data: bytes):
    if len(data) < N:
        return set()
    return {data[i:i + N] for i in range(len(data) - N + 1)}


def extract_texts(obj, out):
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            extract_texts(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            extract_texts(v, out)


def build_train_ngrams():
    text_ng = set(); text_items = 0
    for seed, n_per in ((8401, 260), (8402, 260), (8403, 260)):
        for cat in T.CATEGORIES:
            rng = __import__("random").Random(seed + (sum(map(ord, cat)) * 1009))
            for _ in range(n_per):
                p, a = T.gen_example(rng, cat)
                text_ng |= ngrams_tokens(str(p) + " " + str(a))
                text_items += 1
    # HoloIO byte-task generator sample; variable n-grams mask fixed protocol template constants
    flt = EvalOverlapFilter()
    tasks = list(TASKS_V2.values())
    byte_var = {int(t): set() for t in tasks}; byte_raw = {int(t): set() for t in tasks}; byte_items = 0
    for step in range(60):
        rng = np.random.default_rng(9201 + step * 1000003)
        for _ in range(32):
            t = int(rng.choice(tasks))
            src, tgt = make_example(rng, t)
            byte_var[t] |= flt.variable_ngrams(t, bytes(src)) | flt.variable_ngrams(t, bytes(tgt))
            byte_raw[t] |= ngrams_bytes(bytes(src) + bytes(tgt))
            byte_items += 1
    return {"text_ngrams": len(text_ng), "text_train_items": text_items,
            "byte_variable_ngrams": sum(len(v) for v in byte_var.values()), "byte_train_items": byte_items,
            "template_masked": True}, text_ng, (byte_var, byte_raw)


def main():
    summary, text_ng, (byte_var, byte_raw) = build_train_ngrams()
    flt = EvalOverlapFilter()
    cur = json.loads(pathlib.Path("/mnt/holosol/bench/current.json").read_text())
    cycle_id = cur["cycle_id"]
    lock = open("/mnt/holosol/bench/state.lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    st = bench_state.load_state(cycle_id)
    rows = st["cycle"]["rows"]
    from bench_lm_eval_runner import TASK_MAP, iter_tasks
    from lm_eval.tasks import TaskManager
    tm = TaskManager()
    out_rows = {}
    for suite, row in sorted(rows.items()):
        rec = {"suite": suite}
        if suite in PROTOCOL:
            task = TASKS_V2[suite]
            items = fixed_eval_set(8601, per_task=40, tasks=[task])
            item_hits = 0; ng_hits = 0; raw_hits = 0; raw_ng = 0
            for _, src, tgt in items:
                vg = flt.variable_ngrams(task, bytes(src)) | flt.variable_ngrams(task, bytes(tgt))
                inter = vg & byte_var[int(task)]
                if inter:
                    item_hits += 1; ng_hits += len(inter)
                rg = ngrams_bytes(bytes(src) + bytes(tgt)) & byte_raw[int(task)]
                if rg:
                    raw_hits += 1; raw_ng += len(rg)
            rec.update({"count": item_hits, "status": "checked", "items_checked": len(items),
                        "overlap_items": item_hits, "overlap_ngrams": ng_hits, "gram": "byte-13",
                        "raw_overlap_items": raw_hits, "raw_overlap_ngrams": raw_ng, "template_masked": True,
                        "training_set": "holoio ladder byte generator sample seed 9201 (1920 items); fixed template constants masked per holoio/eval_filter.py"})
        elif str(row.get("harness", "")).startswith("HoloIO adapter conformance"):
            rec.update({"count": 0, "status": "adapter_conformance_no_text_items", "items_checked": int(row.get("items") or 0),
                        "overlap_items": 0, "overlap_ngrams": 0, "gram": "word-13",
                        "training_set": "specialist seed 8401+8402 text prompts"})
        elif str(row.get("harness", "")).startswith("lm-evaluation-harness") and row.get("items"):
            task_name = TASK_MAP.get(suite)
            if not task_name:
                rec.update({"count": 0, "status": "no_lm_eval_task_mapping", "items_checked": 0, "overlap_items": 0, "overlap_ngrams": 0})
            else:
                try:
                    loaded = tm.load_task_or_group(task_name)
                    tasks = iter_tasks(loaded)
                    docs_checked = 0; item_hits = 0; ng_hits = 0
                    for tname, task in tasks.items():
                        try:
                            task.download()
                        except Exception:
                            pass
                        for doc in task.doc_iterator(rank=0, limit=None, world_size=1):
                            texts = []
                            extract_texts(doc, texts)
                            text = " ".join(texts)
                            ig = ngrams_tokens(text)
                            inter = ig & text_ng
                            docs_checked += 1
                            if inter:
                                item_hits += 1; ng_hits += len(inter)
                    rec.update({"count": item_hits, "status": "checked", "items_checked": docs_checked,
                                "overlap_items": item_hits, "overlap_ngrams": ng_hits, "gram": "word-13",
                                "training_set": f"specialist seed 8401+8402+8403 text prompts ({summary['text_train_items']} items)"})
                except Exception as e:
                    rec.update({"count": 0, "status": "unchecked_dataset_unavailable_offline", "error": type(e).__name__ + ": " + str(e)[:120],
                                "items_checked": 0, "overlap_items": 0, "overlap_ngrams": 0})
        else:
            rec.update({"count": 0, "status": "suite_pending_no_items_yet", "items_checked": 0,
                        "overlap_items": 0, "overlap_ngrams": 0, "gram": "word-13",
                        "training_set": "specialist seed 8401+8402 + ladder byte generator"})
        prev = row.get("overlap_detail") or {}
        if rec.get("status") != "checked" and prev.get("status") == "checked":
            rec = prev
        elif prev.get("status") == "checked" and rec.get("status") == "checked" and prev.get("items_checked", 0) > rec.get("items_checked", 0):
            rec = prev
        row["overlap_13gram"] = rec["count"]
        row["overlap_detail"] = rec
        out_rows[suite] = rec
        print(json.dumps({"suite": suite, **rec}), flush=True)
    summary.update({"cycle_id": cycle_id, "n": N, "rows": len(rows), "checked_rows": sum(1 for r in out_rows.values() if r["status"] == "checked"),
                    "rows_by_status": {k: sum(1 for r in out_rows.values() if r["status"] == k) for k in sorted(set(r["status"] for r in out_rows.values()))},
                    "total_overlap_items": sum(r["overlap_items"] for r in out_rows.values()),
                    "total_overlap_ngrams": sum(r["overlap_ngrams"] for r in out_rows.values()),
                    "per_suite": out_rows})
    bench_state.save_cycle(st)
    print("__SUMMARY__" + json.dumps(summary))


if __name__ == "__main__":
    main()
