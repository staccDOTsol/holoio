#!/usr/bin/env python3
"""Pull-replica sync for HoloIO Cairn state.

Control node (lt-1, public DNS target) is the single writer. Standby node
(chi-1) runs this script every minute (cron) to pull:
  - a consistent SQLite backup of ~/.local/share/cairn/cairn.db
  - /var/lib/holowire/cairns.json (signed qwg/cairn/1 post store)

Files are replaced atomically only when the sha256 changes; cairn-server is
restarted on DB change so no stale WAL handles remain. Single-writer replica,
not consensus: writes landing on the standby are overwritten on next sync.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time

SOURCE = os.environ.get("CAIRN_REPLICA_SOURCE", "root@84.32.151.122")
KEY = os.environ.get("CAIRN_REPLICA_KEY", "/root/.ssh/bench_lt1")
DB_LOCAL = pathlib.Path(os.environ.get("CAIRN_DB", "/root/.local/share/cairn/cairn.db"))
STORE_LOCAL = pathlib.Path(os.environ.get("CAIRN_STORE", "/var/lib/holowire/cairns.json"))
REMOTE_DB = os.environ.get("CAIRN_REMOTE_DB", "/root/.local/share/cairn/cairn.db")
REMOTE_STORE = os.environ.get("CAIRN_REMOTE_STORE", "/var/lib/holowire/cairns.json")
REMOTE_TMP_DB = "/tmp/cairn-replica.db"
SSH_OPTS = ["-i", KEY, "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "StrictHostKeyChecking=accept-new"]


def sha256(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def ssh(*args: str, timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(["ssh", *SSH_OPTS, SOURCE, *args], capture_output=True, text=True, timeout=timeout)


def scp(remote: str, local: pathlib.Path, timeout: int = 30) -> None:
    p = subprocess.run(["scp", *SSH_OPTS, f"{SOURCE}:{remote}", str(local)], capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(f"scp {remote} failed: {p.stderr.strip()[:200]}")


def atomic_replace(src: pathlib.Path, dst: pathlib.Path, mode: int = 0o600) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".sync-new")
    shutil.copyfile(src, tmp)
    os.chmod(tmp, mode)
    os.replace(tmp, dst)


def main() -> int:
    started = time.time()
    report: dict = {"schema": "holoio/cairn-replica-sync/1", "source": SOURCE, "unix": int(started), "ok": False}
    # 1. consistent backup on control node
    backup_cmd = (
        "python3 -c \"import sqlite3; s=sqlite3.connect('" + REMOTE_DB + "'); "
        "d=sqlite3.connect('" + REMOTE_TMP_DB + "'); s.backup(d); d.close(); s.close()\""
    )
    r = ssh(backup_cmd)
    if r.returncode != 0:
        report["error"] = "remote backup failed: " + (r.stderr.strip()[:200] or r.stdout.strip()[:200])
        print(json.dumps(report, sort_keys=True))
        return 1
    tmp_dir = pathlib.Path("/tmp/cairn-replica-sync")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    pull_db = tmp_dir / "cairn.db.pull"
    pull_store = tmp_dir / "cairns.json.pull"
    scp(REMOTE_TMP_DB, pull_db)
    try:
        scp(REMOTE_STORE, pull_store)
        have_store = True
    except Exception as e:
        have_store = False
        report["store_error"] = str(e)[:200]

    # 2. compare + replace DB
    remote_db_sha = sha256(pull_db)
    local_db_sha = sha256(DB_LOCAL) if DB_LOCAL.exists() else None
    db_changed = remote_db_sha != local_db_sha
    if db_changed:
        atomic_replace(pull_db, DB_LOCAL)
        for suffix in ("-wal", "-shm"):
            side = DB_LOCAL.with_name(DB_LOCAL.name + suffix)
            if side.exists():
                side.unlink()
        r = subprocess.run(["systemctl", "restart", "cairn-server"], capture_output=True, text=True, timeout=20)
        if r.returncode != 0:
            report["error"] = "cairn-server restart failed: " + r.stderr.strip()[:200]
            print(json.dumps(report, sort_keys=True))
            return 1
        active = subprocess.run(["systemctl", "is-active", "cairn-server"], capture_output=True, text=True, timeout=10).stdout.strip()
        report["cairn_server"] = active

    # 3. compare + replace protocol cairn store (registry reads it per request)
    store_changed = False
    if have_store:
        remote_store_sha = sha256(pull_store)
        local_store_sha = sha256(STORE_LOCAL) if STORE_LOCAL.exists() else None
        store_changed = remote_store_sha != local_store_sha
        if store_changed:
            atomic_replace(pull_store, STORE_LOCAL, mode=0o644)

    report.update({
        "ok": True,
        "db_changed": db_changed,
        "db_sha256": remote_db_sha[:16],
        "store_changed": store_changed,
        "store_sha256": sha256(STORE_LOCAL)[:16] if STORE_LOCAL.exists() else None,
        "elapsed_ms": int((time.time() - started) * 1000),
    })
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
