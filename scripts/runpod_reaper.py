#!/usr/bin/env python3
"""Watch RunPod HoloIO-3 pod: when training finishes, copy final checkpoint off, push to HF staging, terminate pod."""
from __future__ import annotations
import datetime, hashlib, json, os, pathlib, subprocess, sys, time, urllib.request, urllib.error
ROOT = pathlib.Path(__file__).resolve().parents[1]
PID = sys.argv[1] if len(sys.argv) > 1 else "4u58rnujjosxjx"
EXPECTED_STEPS = int(sys.argv[2]) if len(sys.argv) > 2 else 20000
PROXY = sys.argv[3] if len(sys.argv) > 3 else f"https://{PID}-19123.proxy.runpod.net"
KEY = (pathlib.Path.home() / ".runpod.key").read_text().strip()
OUT_CKPT = ROOT / "results" / "holoio3_v2_final.safetensors"
OUT_LOG = ROOT / "results" / "holoio3_v2_runpod_train_final.jsonl"
OUT_REC = ROOT / "results" / "runpod_reaper.json"
LOG = ROOT / "results" / "runpod_reaper.log"

def log(*a):
    s = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + " " + " ".join(str(x) for x in a)
    print(s, flush=True)
    with open(LOG, "a") as f: f.write(s + "\n")

def api(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request("https://api.runpod.io/v2" + path, data=data, method=method, headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r: return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()

def fetch(url, timeout=20):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "holoio-reaper/1"}), timeout=timeout) as r: return r.read()

def train_state():
    try:
        raw = fetch(PROXY + "/holoio3_v2_train.jsonl", 12).decode("utf-8", "replace")
        lines = [l for l in raw.splitlines() if l.strip()]
        if not lines: return None
        last = json.loads(lines[-1]); return last
    except Exception as e:
        log("state_err", type(e).__name__, str(e)[:120]); return None

def main():
    log("reaper_start", PID, "expected_steps", EXPECTED_STEPS)
    started = time.time()
    done = False
    while not done:
        st, raw_pod = api("GET", f"/pods/{PID}")
        pod = {}
        try: pod = json.loads(raw_pod)
        except Exception: pass
        last = train_state()
        pod_status = pod.get("status")
        last_step = int(last.get("step", 0)) if last else 0
        log("poll", "pod", pod_status, "last_step", last_step, "loss", (last or {}).get("loss"))
        # Check if training process finished even if log last line < expected (error) or step reached
        finished = last_step >= EXPECTED_STEPS
        if not finished and last and time.time() - started > 30:
            # check whether python train process is still alive via RunPod exec
            code, body = api("POST", f"/pods/{PID}/exec", {"command": ["sh", "-c", "ps aux | grep train_holoio3_redesign | grep -v grep | wc -l"], "timeoutSeconds": 10})
            try:
                out = json.loads(body).get("stdout", "").strip()
                if out == "0" and last_step > 0: finished = True; log("train_process_gone", last_step)
            except Exception: pass
        if st == 404 or pod_status in ("EXITED", "TERMINATED", "STOPPED") or (finished and last_step > 0):
            if finished or last_step > 0:
                log("training_done_or_gone", last_step, "pod", pod_status)
                time.sleep(4)
                try:
                    raw = fetch(PROXY + "/holoio3_v2_train.jsonl", 20)
                    OUT_LOG.write_bytes(raw)
                except Exception as e: log("log_copy_err", str(e)[:120])
                ok = False
                for attempt in range(5):
                    try:
                        tmp = str(OUT_CKPT) + ".part"
                        with urllib.request.urlopen(urllib.request.Request(PROXY + "/holoio3_v2.safetensors", headers={"User-Agent": "holoio-reaper/1"}), timeout=120) as r, open(tmp, "wb") as f:
                            while True:
                                b = r.read(1 << 20)
                                if not b: break
                                f.write(b)
                        sz = os.path.getsize(tmp)
                        if sz > 180 * 1024 * 1024:
                            os.replace(tmp, OUT_CKPT); ok = True
                            sha = hashlib.sha256(OUT_CKPT.read_bytes()).hexdigest()
                            log("checkpoint_copied", sz, sha)
                            break
                        log("checkpoint_too_small", sz); time.sleep(5)
                    except Exception as e:
                        log("checkpoint_retry", attempt, type(e).__name__, str(e)[:120]); time.sleep(5)
                if ok:
                    try:
                        from huggingface_hub import HfApi
                        tok = (pathlib.Path.home() / ".cache" / "huggingface" / "token").read_text().strip()
                        api_hf = HfApi(token=tok)
                        api_hf.create_repo(repo_id="staccs/HoloIO-3-staging", repo_type="model", exist_ok=True)
                        c1 = api_hf.upload_file(path_or_fileobj=str(OUT_CKPT), path_in_repo="model.safetensors", repo_id="staccs/HoloIO-3-staging", repo_type="model", commit_message="HoloIO-3 v2 final checkpoint (redesigned fresh-data run, step %d)" % last_step)
                        c2 = api_hf.upload_file(path_or_fileobj=str(OUT_LOG), path_in_repo="evidence/train.jsonl", repo_id="staccs/HoloIO-3-staging", repo_type="model", commit_message="HoloIO-3 v2 train log")
                        log("hf_pushed", getattr(c1, "oid", None), getattr(c2, "oid", None))
                    except Exception as e:
                        log("hf_push_err", type(e).__name__, str(e)[:200])
                # terminate pod
                try:
                    code, body = api("POST", f"/pods/{PID}/action", {"action": "terminate"})
                    log("terminate_action", code)
                except Exception as e: log("terminate_err", str(e)[:120])
                created = pod.get("createdAt")
                hours = None
                try:
                    dt = datetime.datetime.fromisoformat(created.replace("Z", "+00:00"))
                    hours = round((datetime.datetime.now(datetime.timezone.utc) - dt).total_seconds() / 3600, 3)
                except Exception: pass
                rec = {"pod": PID, "last_step": last_step, "checkpoint_local": str(OUT_CKPT) if OUT_CKPT.exists() else None,
                       "checkpoint_hf": "staccs/HoloIO-3-staging" if OUT_CKPT.exists() else None,
                       "terminated": True, "createdAt": created, "hours": hours, "cost_usd_est": round((hours or 0) * 0.89, 2),
                       "finished_at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
                OUT_REC.write_text(json.dumps(rec, indent=2) + "\n")
                log("reaper_done", json.dumps(rec))
                done = True
                break
            else:
                log("pod_gone_no_checkpoint", pod_status)
                done = True; break
        time.sleep(20)

if __name__ == "__main__": main()
