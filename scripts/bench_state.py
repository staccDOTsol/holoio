#!/usr/bin/env python3
"""Central HoloIO bench state + leased queue + per-item store on lt-1.
Commands: start-cycle, register, heartbeat, claim, publish, finish-suite, finish-cycle, status.
Writes /mnt/holosol/bench/cycles/<id>/{cycle.json,items.jsonl} and current.json for holo-gw API."""
from __future__ import annotations
import argparse, fcntl, hashlib, json, os, pathlib, sys, time
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
BENCH_DIR=pathlib.Path(os.environ.get("BENCH_STATE_DIR","/mnt/holosol/bench"))
INDEX=pathlib.Path(os.environ.get("BENCH_INDEX","/opt/bench/index.json"))
KEYFILE=pathlib.Path("/etc/holoio/keys/holoio1_ed25519.json")
TIME_BASIS="end-to-end wall-clock at caller to https://rpc.holosol.xyz/holoio/v1/run including DNS/TLS/HTTP"
HOURLY_EUR=0.2958; EURUSD=1.0704

def canon(o): return json.dumps(o,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
def sign_item(item):
    d=json.loads(KEYFILE.read_text()); key=Ed25519PrivateKey.from_private_bytes(bytes.fromhex(d["seed_hex"]))
    it=dict(item); it.pop("sig",None); it["sig"]=key.sign(canon(it)).hex(); return it
def load_index(): return json.loads(INDEX.read_text())["suites"]
def cdir(cid): return BENCH_DIR/"cycles"/cid
def load_state(cid):
    p=cdir(cid)/"state.json"
    if not p.exists(): raise SystemExit(f"no cycle {cid}")
    return json.loads(p.read_text())
def save_cycle(st):
    cid=st["cycle_id"]; c=st["cycle"]; d=cdir(cid); d.mkdir(parents=True,exist_ok=True)
    runners=st.get("runners",[])
    c["runners"]=runners
    # compute top-level derived fields
    rows=c["rows"]; labels={"outside":0,"holoio_only":0,"harness_pending":0,"not_matched":0}
    for r in rows.values(): labels[r["label"]]=labels.get(r["label"],0)+1
    c["counts"]=labels
    c["items_scored"]=sum(int(r["items"] or 0) for r in rows.values())
    c["suites_done"]=sum(1 for r in rows.values() if st["row_status"].get(r["suite"]) in ("done",))
    items_total=None; costs=[]; all_cost=True
    for r in rows.values():
        if r["items"] is not None:
            items_total=(items_total or 0)+int(r["items"]) if items_total is not None or True else None
        if r["row_cost_usd"] is None: all_cost=False
        else: costs.append(float(r["row_cost_usd"]))
    # items_total: sum known if no missing? use null if any row items null
    if any(r["items"] is None for r in rows.values()): items_total=None
    else: items_total=sum(int(r["items"]) for r in rows.values())
    c["items_total"]=items_total
    c["usd_so_far"]=round(sum(costs),8) if all_cost else None
    # summary protocol counts
    pok=0; pn=0
    for s,r in rows.items():
        if "protocol" in r["category"].lower() and r["passed"] is not None and r["items"] is not None:
            pok+=int(r["passed"]); pn+=int(r["items"])
    c["summary"]={"protocol_ok":pok,"protocol_n":pn,"protocol_score":round(pok/pn,4) if pn else None,"endpoint_calls":c["items_scored"]}
    tmp=d/"cycle.json.tmp"; tmp.write_text(json.dumps(c,indent=2)+"\n"); os.replace(tmp,d/"cycle.json")
    cur=BENCH_DIR/"current.json.tmp"; cur.write_text(json.dumps(c,indent=2)+"\n"); os.replace(cur,BENCH_DIR/"current.json")
    stp=d/"state.json.tmp"; stp.write_text(json.dumps(st)+"\n"); os.replace(stp,d/"state.json")

def label_for(row):
    os_=row.get("other_side")
    if isinstance(os_,(int,float)) or (isinstance(os_,dict) and "score" in os_): return "outside"
    if "protocol" in str(row.get("category","")).lower(): return "holoio_only"
    if row.get("harness_pending") or not row.get("harness"): return "harness_pending"
    return "not_matched"

def make_cycle(cid, model="HoloIO-1", model_sha="4cad764072a70523573cc0e312b7be039fb86ebbe98624ae59b049de2b5f5b9f", seed=8601):
    idx=load_index(); rows={}
    for s in idx:
        name=s["suite"]
        row={"suite":name,"category":s["category"],"description":s["description"],"passed":None,"items":None,"tokens_in":None,"tokens_out":None,
             "time_p50_ms":None,"time_p95_ms":None,"time_basis":TIME_BASIS,"harness":s["harness"],"shots":s.get("shots"),
             "usd_per_item":None,"row_cost_usd":None,"other_side":s.get("other_side","unmatched"),"partial":False,"overlap_13gram":None,"replay_mismatches":0,
             "harness_pending":bool(s.get("harness_pending"))}
        if not row["harness_pending"]: row["harness_pending"]=False
        if s.get("harness_commit"): row["harness_commit"]=s["harness_commit"]
        row["label"]=label_for(row); rows[name]=row
    now=int(time.time())
    cycle={"schema":"holoio/bench_cycle/1","cycle_id":cid,"status":"running","started_unix":now,"finished_unix":None,"model":model,"model_sha":model_sha,"seed":seed,"harness_box":"chi-1+lt-1",
           "self_run":True,"canonical":False,"not_a_win":True,"summary":None,"rows":rows,"index_suites":len(idx),"suites_done":0,"items_total":None,"items_scored":0,"usd_so_far":None,"counts":{},"runners":[]}
    edge=None
    for cap in ["Knowledge","Math","Code function","Code repo/agent","Reasoning","Instruction following","Long context","Tool use and agents","Contamination-resistant","Factuality","Multilingual","Commonsense","Domain","Multimodal","Games","Over-refusal","HoloIO protocol families"]:
        pass
    # cheapest-first queue: lm-eval suites sorted by expected_items (null last), protocol suites after lm-eval? v0.46 starting with lm-eval cheapest first then protocol
    runnable=[s for s in idx if s.get("harness_installed")]
    lm=[s for s in runnable if s["harness"].startswith("lm-evaluation")]+sorted([s for s in runnable if s["harness"].startswith("lm-evaluation")], key=lambda s:(s.get("expected_items") is None, s.get("expected_items") or 10**9))
    # build ordered list: lm-eval cheapest first, then protocol families
    lm=sorted([s for s in runnable if s["harness"].startswith("lm-evaluation")], key=lambda s:(s.get("expected_items") is None, s.get("expected_items") or 10**9))
    proto=sorted([s for s in runnable if "protocol" in s["category"].lower()], key=lambda s:s["suite"])
    order=[s["suite"] for s in lm+proto]
    st={"cycle_id":cid,"cycle":cycle,"row_status":{s["suite"]:"pending" for s in idx},"queue_order":order,"runners":[],"seen":{},"lat":{s["suite"]:[] for s in idx},"items":{s["suite"]:[] for s in idx}}
    # queue order stored in state; claim uses lm first then protocol (cheapest first)
    d=cdir(cid); d.mkdir(parents=True,exist_ok=True); save_cycle(st); return st

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("cmd"); ap.add_argument("args",nargs="*"); a=ap.parse_args()
    BENCH_DIR.mkdir(parents=True,exist_ok=True); (BENCH_DIR/"cycles").mkdir(exist_ok=True)
    lock=open(BENCH_DIR/"state.lock","w"); fcntl.flock(lock,fcntl.LOCK_EX)
    if a.cmd=="start-cycle":
        cid=a.args[0] if a.args else time.strftime("%Y%m%dT%H%M%SZ",time.gmtime()); st=make_cycle(cid); print(json.dumps({"cycle_id":cid,"index_suites":st["cycle"]["index_suites"],"queue_len":len(st["queue_order"])})); return
    if a.cmd=="status":
        p=BENCH_DIR/"current.json"; print(p.read_text() if p.exists() else "{}"); return
    cid=None
    cur=BENCH_DIR/"current.json"
    if cur.exists(): cid=json.loads(cur.read_text())["cycle_id"]
    if not cid: raise SystemExit("no current cycle")
    st=load_state(cid); c=st["cycle"]; now=int(time.time())
    if a.cmd=="register":
        box=a.args[0]; restarted=int(a.args[1]) if len(a.args)>1 else now
        rs=[r for r in st["runners"] if r["box"]!=box]; rs.append({"box":box,"last_item":None,"last_heartbeat_unix":now,"restarted_unix":restarted}); st["runners"]=rs; save_cycle(st); print(json.dumps({"box":box,"restarted_unix":restarted})); return
    if a.cmd=="heartbeat":
        box=a.args[0]
        for r in st["runners"]:
            if r["box"]==box: r["last_heartbeat_unix"]=now
        save_cycle(st); return
    if a.cmd=="claim":
        box=a.args[0]; kind=a.args[1] if len(a.args)>1 else None; idx={s["suite"]:s for s in load_index()}
        for r in st["runners"]:
            if r["box"]==box: r["last_heartbeat_unix"]=now
        for suite in st["queue_order"]:
            if st["row_status"].get(suite)=="pending":
                meta=idx.get(suite,{})
                if kind=="lm_eval" and not str(meta.get("harness","")).startswith("lm-evaluation"): continue
                if kind=="protocol" and "protocol" not in str(meta.get("category","")).lower(): continue
                st["row_status"][suite]="running"; c["rows"][suite]["runner"]=box; c["rows"][suite]["leased_until"]=now+600
                save_cycle(st); print(json.dumps({"suite":suite,"meta":meta})); return
        save_cycle(st); print(json.dumps(None)); return
    if a.cmd=="requeue-deferred":
        kind=a.args[0] if len(a.args)>0 else None; idx={s["suite"]:s for s in load_index()}; moved=[]
        for suite,rs in list(st["row_status"].items()):
            if rs!="deferred": continue
            meta=idx.get(suite,{})
            if kind=="lm_eval" and not str(meta.get("harness","")).startswith("lm-evaluation"): continue
            st["row_status"][suite]="pending"; c["rows"][suite].pop("runner",None); c["rows"][suite].pop("leased_until",None); moved.append(suite)
        save_cycle(st); print(json.dumps({"ok":True,"requeued":len(moved),"suites":moved})); return
    if a.cmd=="requeue-suite":
        suite=a.args[0]; st["row_status"][suite]="pending"; c["rows"][suite].pop("runner",None); c["rows"][suite].pop("leased_until",None); save_cycle(st); print(json.dumps({"ok":True,"requeued":suite})); return
    if a.cmd=="mark-harness-pending":
        suite=a.args[0]; st["row_status"][suite]="harness_pending"; r=c["rows"][suite]; r["harness_pending"]=True; r["label"]="harness_pending"; r["partial"]=True; r.pop("runner",None); r.pop("leased_until",None)
        save_cycle(st); print(json.dumps({"ok":True,"suite":suite,"status":"harness_pending"})); return
    if a.cmd=="publish":
        it=json.loads(sys.stdin.read()); suite=it["suite"]; box=it.get("runner",""); now=int(time.time())
        idx={s["suite"]:s for s in load_index()}
        r=c["rows"].get(suite)
        if r is None: raise SystemExit(f"unknown suite {suite}")
        item={"i":int(it["i"]),"suite":suite,"cycle_id":cid,"t_unix":now,"pass":it.get("pass"),"ms":it.get("ms"),"usd":it.get("usd"),"tokens_in":it.get("tokens_in"),"tokens_out":it.get("tokens_out"),"runner":box,"sig":None,"replay":it.get("replay")}
        # replay reconciliation with other runner before signing so signature covers final replay/suite/cycle_id
        key=f"{suite}:{item['i']}"; prev=st["seen"].get(key)
        if prev and prev.get("runner")!=box:
            rep="match" if prev.get("pass")==item.get("pass") else "mismatch"; item["replay"]=rep
            if prev.get("pass")==item.get("pass"): st["items"][suite]
            else:
                r["replay_mismatches"]=(r.get("replay_mismatches") or 0)+1
                # mark previous stored item replay mismatch too and re-sign final record
                for oi,old in enumerate(st["items"][suite]):
                    if old["i"]==item["i"] and old["runner"]!=box:
                        old["replay"]="mismatch"; st["items"][suite][oi]=sign_item(old)
        item=sign_item(item)
        st["seen"][key]={"runner":box,"pass":item.get("pass")}
        st["items"][suite].append(item); st["lat"][suite].append(float(item["ms"])) if item.get("ms") is not None else None
        # rewrite items file for this suite order maintained (items.jsonl global line includes suite)
        # keep global items file by scanning all suites in order of t_unix
        allitems=[]; 
        for s,its in st["items"].items():
            for x in its:
                y=dict(x); y["suite"]=s; y["cycle_id"]=cid; allitems.append(y)
        allitems.sort(key=lambda x:(x["t_unix"],x.get("i",0)))
        lines="".join(json.dumps(x)+"\n" for x in allitems); p=cdir(cid)/"items.jsonl.tmp"; p.write_text(lines); os.replace(p,cdir(cid)/"items.jsonl")
        # update row stats
        its=st["items"][suite]
        r["items"]=len(its); passed=[x for x in its if x.get("pass") is True]; r["passed"]=len(passed)
        r["tokens_in"]=sum(int(x.get("tokens_in") or 0) for x in its); r["tokens_out"]=sum(int(x.get("tokens_out") or 0) for x in its)
        costs=[float(x["usd"]) for x in its if x.get("usd") is not None]
        r["row_cost_usd"]=round(sum(costs),8) if len(costs)==len(its) else None
        r["usd_per_item"]=round(r["row_cost_usd"]/len(its),8) if r["row_cost_usd"] is not None and its else None
        lats=sorted(x for x in st["lat"][suite] if x is not None)
        if lats:
            def pct(p):
                k=min(len(lats)-1,max(0,int(round((len(lats)-1)*p)))); return round(lats[k],2)
            r["time_p50_ms"]=pct(.5); r["time_p95_ms"]=pct(.95)
        for rr in st["runners"]:
            if rr["box"]==box: rr["last_item"]=now; rr["last_heartbeat_unix"]=now
        save_cycle(st); print(json.dumps({"ok":True,"event_id":f"{cid}:{suite}:{item['i']}","replay":item.get("replay")})); return
    if a.cmd=="defer-suite":
        suite=a.args[0]; st["row_status"][suite]="deferred"; save_cycle(st); print(json.dumps({"ok":True,"deferred":suite})); return
    if a.cmd=="finish-suite":
        suite=a.args[0]; box=a.args[1] if len(a.args)>1 else ""; st["row_status"][suite]="done"; c["rows"][suite]["partial"]=False
        # check if all runnable suites done
        idx={s["suite"]:s for s in load_index()}
        runnable=[s for s,v in idx.items() if v.get("harness_installed")]
        if all(st["row_status"].get(s)=="done" for s in runnable):
            c["status"]="finished"; c["finished_unix"]=now
        save_cycle(st); print(json.dumps({"ok":True,"suite":suite,"cycle_status":c["status"]})); return
    if a.cmd=="finish-cycle":
        c["status"]="finished"; c["finished_unix"]=now; save_cycle(st); print(json.dumps({"ok":True})); return
    raise SystemExit("unknown cmd")
if __name__=="__main__": main()
