#!/usr/bin/env python3
"""Pick specialist family by base model SCORE on a public exact benchmark, never by HF coverage.
Requires measured scores for the base on >=2 families; picks lowest accuracy family; writes evidence."""
from __future__ import annotations
import argparse, json, pathlib, sys
ROOT=pathlib.Path(__file__).resolve().parents[1]

def load_benchmark(path):
    rows=[]
    for line in pathlib.Path(path).read_text().splitlines():
        if line.strip(): rows.append(json.loads(line))
    return rows

def score_families(rows, generate) -> dict:
    stats={}
    for r in rows:
        fam=r['family']; pred=str(generate(r['prompt'])).strip(); ok=(pred==str(r['answer']).strip())
        s=stats.setdefault(fam,{"ok":0,"n":0}); s['n']+=1; s['ok']+=int(ok)
    return {f:{"ok":v['ok'],"n":v['n'],"accuracy":round(v['ok']/max(1,v['n']),4)} for f,v in sorted(stats.items())}

def pick_weakest(scores: dict) -> str:
    measured=[(f,v['accuracy']) for f,v in scores.items() if v.get('n',0)>0]
    if len(measured)<2: raise ValueError("need base scores on at least two public-benchmark families before picking")
    return sorted(measured, key=lambda x:(x[1], x[0]))[0][0]

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--benchmark",default=str(ROOT/"benchmarks"/"public_exact_v1.jsonl")); ap.add_argument("--base",default=""); ap.add_argument("--scores-json",default=""); ap.add_argument("--out",default=str(ROOT/"results"/"base_family_selection.json")); a=ap.parse_args()
    rows=load_benchmark(a.benchmark); families=sorted({r['family'] for r in rows})
    if a.scores_json and pathlib.Path(a.scores_json).exists():
        scores=json.loads(pathlib.Path(a.scores_json).read_text()); status="scored"; picked=pick_weakest(scores)
    else:
        scores={}; status="blocked_no_base_scores"; picked=None
    out={"schema":"holoio/family_selection/1","base":a.base or None,"benchmark":str(pathlib.Path(a.benchmark).relative_to(ROOT)),"benchmark_families":families,
         "scores":scores,"picked_family":picked,"method":"pick lowest base accuracy on a public exact benchmark; never pick by hfindex coverage",
         "status":status,"note":"HoloIO specialist claim withdrawn until base is scored on >=2 public benchmark families; Qwen3.5-0.8B training deps failed (transformers 5.27.1/peft 0.22 import error)"}
    pathlib.Path(a.out).write_text(json.dumps(out,indent=2)+"\n"); print(json.dumps(out,indent=2)); return 0 if picked else 2
if __name__=="__main__": sys.exit(main())
