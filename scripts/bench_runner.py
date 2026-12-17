#!/usr/bin/env python3
"""HoloIO bench runner (chi-1 or lt-1): claims suites from shared leased queue on lt-1, calls public endpoint end-to-end, publishes per signed item."""
from __future__ import annotations
import json, os, pathlib, shlex, socket, subprocess, sys, time, urllib.request, urllib.error
ROOT=pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from holoio.corpus import fixed_eval_set
from holoio.vocab import TASKS_V2, TASK_NAMES
BOX=sys.argv[1] if len(sys.argv)>1 else ("lt-1" if socket.gethostname().startswith("holosol-lt") else "chi-1")
STATE_LOCAL=BOX=="lt-1"; SSH=["ssh","-i","/root/.ssh/bench_lt1","-o","IdentitiesOnly=yes","-o","StrictHostKeyChecking=no","-o","ControlMaster=auto","-o","ControlPath=/tmp/bench_ctl","-o","ControlPersist=60","root@84.32.151.122"]
ENDPOINT="https://rpc.holosol.xyz/holoio/v1/run"
HOURLY_EUR=0.2958; EURUSD=1.0704; SEED=8601
def state_call(args, data=None):
    if STATE_LOCAL:
        cmd=["python3","/opt/bench/bench_state.py"]+args
    else:
        cmd=SSH+["python3 /opt/bench/bench_state.py "+" ".join(shlex.quote(x) for x in args)]
    r=subprocess.run(cmd,input=(json.dumps(data).encode() if data is not None else None),capture_output=True)
    if r.returncode!=0: raise RuntimeError("state err: "+r.stderr.decode()[:200])
    out=r.stdout.decode().strip()
    try: return json.loads(out) if out else None
    except Exception: return out
def publish(it):
    return state_call(["publish"], it)
def run_protocol_suite(suite):
    task=TASKS_V2.get(suite)
    if task is None: raise RuntimeError(f"not a protocol suite {suite}")
    items=fixed_eval_set(SEED, per_task=40, tasks=[task]); last_pub=time.time(); published=0
    for i,(t,src,tgt) in enumerate(items):
        t0=time.perf_counter(); status=0; body=None; receipt=False
        url=f"{ENDPOINT}?task={suite}&src={src.hex()}"
        try:
            req=urllib.request.Request(url,headers={"User-Agent":"holoio-bench-runner/1"})
            with urllib.request.urlopen(req,timeout=20) as r:
                body=json.loads(r.read()); receipt=bool(r.headers.get("X-Holo-Receipt")); status=r.status
        except Exception as e: status=getattr(e,"code",0)
        ms=round((time.perf_counter()-t0)*1000,2)
        got=body.get("output_hex") if isinstance(body,dict) else None
        ok=bool(got==tgt.hex() and receipt and status==200)
        usd=round(ms/1000.0/3600.0*HOURLY_EUR*EURUSD,8)
        rec={"suite":suite,"i":i,"pass":ok,"ms":ms,"usd":usd,"tokens_in":len(src),"tokens_out":len(tgt),"runner":BOX}
        publish(rec); published+=1; last_pub=time.time()
        if time.time()-last_pub>600: raise SystemExit("watchdog: no publish for 10 minutes while items wait")
    state_call(["finish-suite",suite,BOX]); return published
def main():
    started=int(time.time())
    state_call(["register",BOX,str(started)])
    last_hb=time.time()
    while True:
        claimed=state_call(["claim",BOX,"protocol"])
        if not claimed or not claimed.get("suite"):
            if time.time()-last_hb>5:
                state_call(["heartbeat",BOX]); last_hb=time.time()
            time.sleep(2); continue
        suite=claimed["suite"]; meta=claimed.get("meta",{})
        if meta.get("harness","").startswith("HoloIO protocol"):
            print(json.dumps({"runner":BOX,"suite":suite,"started":int(time.time())}),flush=True)
            try: n=run_protocol_suite(suite); print(json.dumps({"runner":BOX,"suite":suite,"published":n}),flush=True)
            except SystemExit: raise
            except Exception as e:
                print(json.dumps({"runner":BOX,"suite":suite,"err":type(e).__name__+": "+str(e)[:150]}),flush=True); state_call(["finish-suite",suite,BOX])
        else:
            # lm-eval / other harnesses: defer so protocol suites run; lm-eval runner is added separately
            print(json.dumps({"runner":BOX,"suite":suite,"status":"deferred_until_lm_eval_runner"}),flush=True)
            try: state_call(["defer-suite",suite])
            except Exception as e: print("defer_err",str(e)[:120],flush=True)
            time.sleep(1)
if __name__=="__main__": main()
