#!/usr/bin/env python3
"""Detached pi worker runner with hard timeout (works without GNU timeout, e.g. mac2).

Usage: pi_runner.py <prompt_file> <cwd> <log_file> <pid_file> [timeout_seconds]
"""
import os
import signal
import subprocess
import sys
import time

prompt_file, cwd, log_file, pid_file = sys.argv[1:5]
timeout = int(sys.argv[5]) if len(sys.argv) > 5 else 1214
prompt_text = open(prompt_file).read()
cmd = [
    "pi", "-p", "--provider", "deepseek", "--model", "deepseek-flash",
    "--thinking", "high", "--no-session", "--approve", prompt_text,
]
with open(log_file, "ab") as lf:
    lf.write(f"\n=== runner start {time.strftime('%Y-%m-%d %H:%M:%S')} cwd={cwd} timeout={timeout}s ===\n".encode())
    lf.flush()
    env = dict(os.environ)
    env["PATH"] = "/Users/stacc/.nvm/versions/node/v24.11.1/bin:" + env.get("PATH", "")
    p = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=lf, stderr=subprocess.STDOUT,
                         start_new_session=True, env=env)
    with open(pid_file, "w") as f:
        f.write(str(p.pid))
    try:
        rc = p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        lf.write(f"\n=== timeout after {timeout}s, killing {p.pid} ===\n".encode())
        lf.flush()
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except Exception:
            p.kill()
        rc = -9
    lf.write(f"\n=== runner end {time.strftime('%Y-%m-%d %H:%M:%S')} rc={rc} ===\n".encode())
    lf.flush()
