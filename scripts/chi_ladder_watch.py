#!/usr/bin/env python3
"""Run on chi-1: watch a RunPod ladder training pod; copy final checkpoint, terminate pod, run seed eval on chi-1 CPU."""
import datetime, hashlib, json, os, pathlib, subprocess, sys, time, urllib.request, urllib.error
ROOT = pathlib.Path('/opt/holoio-bench'); PID = sys.argv[1]; PREFIX = sys.argv[2]; SEED = int(sys.argv[3]); EXPECTED = int(sys.argv[4]) if len(sys.argv) > 4 else 20000
MATCH = sys.argv[5] if len(sys.argv) > 5 else 'train_holoio_ladder'
KEEP = os.environ.get('KEEP_POD') == '1'
PROXY = f'https://{PID}-19123.proxy.runpod.net'
KEY = None
for l in pathlib.Path('/etc/holoio/env').read_text().splitlines():
    if l.startswith('RUNPOD_API_KEY='):
        KEY = l.split('=', 1)[1].strip()
assert KEY
OUT = ROOT / 'results' / f'{PREFIX}_final.safetensors'
LOGF = ROOT / 'results' / f'{PREFIX}_train_final.jsonl'
REC = ROOT / 'results' / f'{PREFIX}_reaper.json'
LOG = ROOT / 'results' / f'{PREFIX}_reaper.log'


def log(*a):
    s = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()) + ' ' + ' '.join(str(x) for x in a)
    print(s, flush=True)
    open(LOG, 'a').write(s + '\n')


def api(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request('https://api.runpod.io/v2' + path, data=data, method=method, headers={'Authorization': 'Bearer ' + KEY, 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def fetch(url, timeout=20):
    with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'holoio-ladder-reaper/1'}), timeout=timeout) as r:
        return r.read()


def main():
    log('watch_start', PID, PREFIX, SEED, EXPECTED, MATCH)
    while True:
        st, raw = api('GET', f'/pods/{PID}')
        pod = {}
        try:
            pod = json.loads(raw)
        except Exception:
            pass
        last = None
        try:
            lines = [l for l in fetch(PROXY + f'/{PREFIX}_train.jsonl', 10).decode('utf-8', 'replace').splitlines() if l.strip()]
            if lines:
                last = json.loads(lines[-1])
        except Exception:
            pass
        step = int(last.get('step', 0)) if last else 0
        status = pod.get('status')
        log('poll', 'pod', status, 'step', step, 'loss', (last or {}).get('loss'), 'rejected', (last or {}).get('filtered_rejected'))
        finished = (step >= EXPECTED)
        if not finished and step > 0:
            try:
                code, body = api('POST', f'/pods/{PID}/exec', {'command': ['sh', '-c', f'ps aux | grep {MATCH} | grep -v grep | wc -l'], 'timeoutSeconds': 10})
                out = json.loads(body).get('stdout', '').strip()
                if out == '0':
                    finished = True
                    log('train_process_gone', step)
            except Exception:
                pass
        if st == 404 or status in ('EXITED', 'TERMINATED', 'STOPPED') or finished:
            if finished or step > 0:
                time.sleep(4)
                try:
                    LOGF.write_bytes(fetch(PROXY + f'/{PREFIX}_train.jsonl', 20))
                except Exception as e:
                    log('log_err', str(e)[:100])
                ok = False
                for attempt in range(5):
                    try:
                        tmp = str(OUT) + '.part'
                        with urllib.request.urlopen(urllib.request.Request(PROXY + f'/{PREFIX}.safetensors', headers={'User-Agent': 'holoio-ladder-reaper/1'}), timeout=180) as r, open(tmp, 'wb') as f:
                            while True:
                                b = r.read(1 << 20)
                                if not b:
                                    break
                                f.write(b)
                        if os.path.getsize(tmp) > 40 * 1024 * 1024:
                            os.replace(tmp, OUT)
                            ok = True
                            log('checkpoint_copied', os.path.getsize(OUT), hashlib.sha256(OUT.read_bytes()).hexdigest())
                            break
                    except Exception as e:
                        log('ckpt_retry', attempt, type(e).__name__, str(e)[:100]); time.sleep(5)
                if ok:
                    log('starting_eval', SEED)
                if KEEP:
                    code = 'kept'
                    log('keep_pod', PID)
                else:
                    code, _ = api('POST', f'/pods/{PID}/action', {'action': 'terminate'})
                    log('terminate_action', code)
                rec = {'pod': PID, 'prefix': PREFIX, 'last_step': step, 'checkpoint_local': str(OUT) if OUT.exists() else None, 'terminated': (not KEEP), 'kept_for_serving_fetch': KEEP, 'finished_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
                REC.write_text(json.dumps(rec, indent=2) + '\n')
                log('reaper_done', json.dumps(rec))
                if ok:
                    subprocess.run(['python3', '-u', str(ROOT / 'scripts' / 'torch_eval_fast.py'), '--checkpoint', str(OUT), '--corpus', 'v2', '--seed', str(SEED), '--per-task', '40', '--device', 'cpu', '--out', str(ROOT / 'results' / f'eval_{PREFIX}_seed{SEED}.json')], cwd=str(ROOT), timeout=3600)
                    log('eval_done', (ROOT / 'results' / f'eval_{PREFIX}_seed{SEED}.json').exists())
                return
            else:
                log('pod_gone'); return
        time.sleep(20)


if __name__ == '__main__':
    main()
