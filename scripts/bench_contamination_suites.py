#!/usr/bin/env python3
"""Compute 13-gram overlap for remaining lm-eval suites on a node with cached datasets."""
import json, pathlib, sys, time
sys.path.insert(0, "/opt/holoio-bench"); sys.path.insert(0, "/opt/holoio-bench/scripts")
import train_hfindex_specialists as T
from bench_lm_eval_runner import TASK_MAP, iter_tasks
from lm_eval.tasks import TaskManager
N=13
def ngrams_tokens(text):
    toks=text.split()
    return {tuple(toks[i:i+N]) for i in range(len(toks)-N+1)} if len(toks)>=N else set()
def extract_texts(obj,out):
    if isinstance(obj,str): out.append(obj)
    elif isinstance(obj,dict):
        for v in obj.values(): extract_texts(v,out)
    elif isinstance(obj,(list,tuple)):
        for v in obj: extract_texts(v,out)
text_ng=set(); text_items=0
for seed,n_per in ((8401,260),(8402,260),(8403,260)):
    for cat in T.CATEGORIES:
        rng=__import__("random").Random(seed+(sum(map(ord,cat))*1009))
        for _ in range(n_per):
            p,a=T.gen_example(rng,cat); text_ng |= ngrams_tokens(str(p)+" "+str(a)); text_items+=1
suites=sys.argv[1].split(",")
tm=TaskManager(); out={}
for suite in suites:
    task_name=TASK_MAP.get(suite)
    if not task_name: out[suite]={"status":"no_mapping","count":0}; continue
    try:
        loaded=tm.load_task_or_group(task_name); tasks=iter_tasks(loaded)
        docs=0; hits=0; ngs=0
        for tname,task in tasks.items():
            try: task.download()
            except Exception: pass
            for doc in task.doc_iterator(rank=0,limit=None,world_size=1):
                texts=[]; extract_texts(doc,texts); ig=ngrams_tokens(" ".join(texts)); inter=ig & text_ng
                docs+=1
                if inter: hits+=1; ngs+=len(inter)
        out[suite]={"count":hits,"status":"checked","items_checked":docs,"overlap_items":hits,"overlap_ngrams":ngs,"gram":"word-13","training_set":f"specialist seed 8401+8402+8403 text prompts ({text_items} items)"}
        print(json.dumps({"suite":suite,**out[suite]}),flush=True)
    except Exception as e:
        out[suite]={"count":0,"status":"error","error":type(e).__name__+": "+str(e)[:160]}
        print(json.dumps({"suite":suite,**out[suite]}),flush=True)
print("__SUITES__"+json.dumps(out))
