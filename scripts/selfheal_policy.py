#!/usr/bin/env python3
"""HoloIO self-heal / disaster-recovery watchdog.

Runs every 60s on chi-1 (always-on replica). Policy:
  1. Probe rpc.holosol.xyz (/health, /holoio/v1/pricing) and SSH to lt-1.
  2. If lt-1 is reachable: restart any inactive critical unit (caddy, registries,
     cairn-server, cairn-keeper, holo-gw, holoio-openai-adapter, local chat models).
     If rpc is unhealthy, restart caddy + adapter/gw and re-probe.
  3. If lt-1 is UNREACHABLE and rpc is unhealthy for 2 consecutive runs (~1 min at 30s timer),
     call Cherry Servers API reboot for holosol-lt-1 (server 1091393), with a
     15 minute cooldown between reboots. Log and continue.
  4. Ensure chi-1 local critical units are active; restart if not.
  5. Write state JSON + append log. Never reports success without live checks.

Env: HOLOIO_SELFHEAL_STATE (default /var/lib/holoio-selfheal/state.json),
     HOLOIO_SELFHEAL_CHERRY_KEY (default /root/.cherry.key),
     HOLOIO_SELFHEAL_APPLY=0 for dry-run.
"""
from __future__ import annotations
import json, os, pathlib, subprocess, time, urllib.request, urllib.error

LT_IP = "84.32.151.122"
CHERRY_SERVER_ID = 1091393
CRITICAL = [
    "caddy", "holowire-registry", "holowire-compute-registry",
    "cairn-server", "cairn-keeper", "holo-gw", "holoio-openai-adapter",
    "holoio-local-chat-abliterated", "holoio-local-chat", "holoio-local-ladder", "holoio-chat-failover", "holoio-base-chat-failover",
]
LOCAL_UNITS = ["caddy", "holowire-registry", "holowire-compute-registry", "cairn-server"]
STATE_PATH = pathlib.Path(os.environ.get("HOLOIO_SELFHEAL_STATE", "/var/lib/holoio-selfheal/state.json"))
LOG_PATH = STATE_PATH.parent / "selfheal.log"
CHERRY_KEY_PATH = pathlib.Path(os.environ.get("HOLOIO_SELFHEAL_CHERRY_KEY", "/root/.cherry.key"))
APPLY = os.environ.get("HOLOIO_SELFHEAL_APPLY", "1") != "0"


def now() -> float:
    return time.time()


def log(msg: str) -> None:
    line = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + " " + msg
    print(line, flush=True)
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, "a") as f:
            f.write(line + "\n")
    except Exception:
        pass


def http(url: str, timeout: float = 7.0) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"user-agent": "holoio-selfheal/1", "accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(200000)
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:500]
    except Exception as e:
        return 0, str(e).encode()[:200]


def ssh_lt(cmd: str, timeout: float = 14.0) -> tuple[int, str]:
    try:
        p = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", "-o", "StrictHostKeyChecking=no",
             f"root@{LT_IP}", cmd],
            capture_output=True, text=True, timeout=timeout,
        )
        return p.returncode, (p.stdout + p.stderr).strip()
    except Exception as e:
        return -1, str(e)[:200]


def cherry_reboot() -> tuple[bool, str]:
    try:
        tok = CHERRY_KEY_PATH.read_text().strip()
    except Exception as e:
        return False, "cherry_key_unreadable: " + str(e)[:120]
    body = json.dumps({"type": "reboot"}).encode()
    req = urllib.request.Request(
        f"https://api.cherryservers.com/v1/servers/{CHERRY_SERVER_ID}/actions",
        data=body, method="POST",
        headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json",
                 "Accept": "application/json", "User-Agent": "curl/8.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return 200 <= r.status < 300, f"cherry_reboot_http_{r.status}"
    except urllib.error.HTTPError as e:
        return False, f"cherry_reboot_http_{e.code}:{e.read()[:120].decode('utf-8','replace')}"
    except Exception as e:
        return False, "cherry_reboot_err:" + str(e)[:140]


def local_unit_active(u: str) -> bool:
    try:
        p = subprocess.run(["systemctl", "is-active", "--quiet", u], timeout=4)
        return p.returncode == 0
    except Exception:
        return True  # can't determine (non-systemd dev box); do not fail


def local_restart(u: str) -> None:
    try:
        subprocess.run(["systemctl", "reset-failed", u], timeout=6, capture_output=True)
        subprocess.run(["systemctl", "start", u], timeout=12, capture_output=True)
    except Exception:
        pass


def main() -> int:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    try:
        state = json.loads(STATE_PATH.read_text())
    except Exception:
        state = {}
    t = now()
    actions: list[str] = []

    # --- public rpc health ---
    hst, hraw = http("https://rpc.holosol.xyz/health")
    pst, _ = http("https://rpc.holosol.xyz/holoio/v1/pricing", timeout=9)
    mst, mraw = http("https://rpc.holosol.xyz/v1/models", timeout=9)
    rpc_ok = (hst == 200 and pst == 200 and mst == 200 and b'"data"' in mraw)
    detail = f"health={hst} pricing={pst} models={mst}"

    # --- lt-1 ssh ---
    rc, out = ssh_lt("echo LT_OK", timeout=10)
    ssh_ok = (rc == 0 and "LT_OK" in out)
    detail += f" ssh={'ok' if ssh_ok else 'fail'}"

    if ssh_ok and APPLY:
        # start any inactive critical units on lt-1
        units = " ".join(CRITICAL)
        cmd = (
            f"for u in {units}; do "
            "if ! systemctl is-active --quiet $u; then "
            "systemctl reset-failed $u 2>/dev/null; systemctl start $u 2>/dev/null && echo restarted:$u; "
            "fi; done; "
            "code=$(curl -s -m 4 -o /dev/null -w '%{http_code}' http://127.0.0.1:19126/health); "
            "if [ \"$code\" != \"200\" ]; then systemctl restart holoio-local-chat-abliterated && echo restarted:holoio-local-chat-abliterated-health; fi"
        )
        rc2, out2 = ssh_lt(cmd, timeout=35)
        for line in out2.splitlines():
            if line.startswith("restarted:"):
                actions.append(line.strip())
        if actions and not rpc_ok:
            # give services a moment and allow caddy reload if still unhealthy
            time.sleep(2)
            hst2, _ = http("https://rpc.holosol.xyz/health", timeout=6)
            if hst2 != 200:
                rc3, out3 = ssh_lt("systemctl reload caddy 2>/dev/null || systemctl restart caddy; sleep 2; curl -s -m 4 -o /dev/null -w '%{http_code}' http://127.0.0.1:17423/health", timeout=25)
                actions.append("reloaded:caddy")
                log(f"rpc still unhealthy after unit restarts -> caddy reload result rc={rc3} out={out3[:60]}")
            time.sleep(2)
            hst, hraw = http("https://rpc.holosol.xyz/health")
            pst, _ = http("https://rpc.holosol.xyz/holoio/v1/pricing", timeout=9)
            mst, mraw = http("https://rpc.holosol.xyz/v1/models", timeout=9)
            rpc_ok = (hst == 200 and pst == 200 and mst == 200 and b'"data"' in mraw)
            detail = f"health={hst} pricing={pst} models={mst} ssh=ok"

    # --- chi-1 local critical units ---
    if APPLY:
        for u in LOCAL_UNITS:
            if not local_unit_active(u):
                local_restart(u)
                actions.append(f"local_restarted:{u}")

    # --- escalate to Cherry reboot when lt-1 unreachable + rpc down ---
    fail_count = int(state.get("consecutive_fail", 0))
    last_reboot = float(state.get("last_reboot_unix", 0) or 0)
    escalated = False
    if rpc_ok:
        fail_count = 0
        state["last_ok_unix"] = t
    elif ssh_ok:
        # reachable host but public rpc broken after repair attempt: count but do not reboot immediately
        fail_count += 1
    else:
        fail_count += 1
        if fail_count >= 2 and (t - last_reboot) >= 900:
            if APPLY:
                ok, msg = cherry_reboot()
                actions.append("cherry_reboot:" + ("ok" if ok else msg))
                log(f"ESCALATE cherry reboot ok={ok} msg={msg} (lt-1 unreachable, rpc down, fails={fail_count})")
                if ok:
                    state["last_reboot_unix"] = t
                    state["last_reboot_ok"] = True
                    fail_count = 0
                    escalated = True
            else:
                actions.append("dryrun_would_cherry_reboot")
            # if reboot failed keep fail_count so next tick retries after cooldown? cooldown unchanged (last_reboot old)
    state["consecutive_fail"] = fail_count
    state["last_check_unix"] = int(t)
    state["last_check_iso"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
    state["rpc_ok"] = bool(rpc_ok)
    state["ssh_ok"] = bool(ssh_ok)
    state["detail"] = detail
    state["actions_this_run"] = actions
    hist = state.get("history") or []
    hist.append({"ts": int(t), "rpc_ok": bool(rpc_ok), "ssh_ok": bool(ssh_ok), "actions": actions})
    state["history"] = hist[-30:]

    if not rpc_ok and not ssh_ok:
        log(f"WARN lt-1 unreachable ({detail}) fails={fail_count} actions={actions}")
    elif actions:
        log(f"HEAL actions={actions} detail={detail}")
    else:
        # quiet success log every 10 runs
        if int(t) // 60 % 10 == 0:
            log(f"OK {detail}")

    STATE_PATH.write_text(json.dumps(state, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
