"""SPEC v0.9 §15 live deployment checklist (w34_deployment_checklist).

Produces results/deployment_checklist.json with honest boolean statuses and
evidence for each of the five §15 items:

  1. Both gateways (aichat.fyi/v1/models, rpc.holosol.xyz) return
     X-Holo-Receipt on a real request; cross-checked against
     results/rebuild_gates.json live_gateway_header_probe when present.
     Gate 5 depends on this.
  2. Receipts appear in an anchored cairn batch within one anchor window.
  3. Spot-check audits fire at the configured p_audit on live receipts.
  4. Offline simulations (w27/w28/w29/w30/w31/w32/w33 conformance/fitness/
     router) never count toward this list.
  5. Public record freshness: local git HEAD/status (if a git repo exists) +
     latest HF commits for staccs/HoloIO-1 and staccs/HoloIO-2; stale flag if
     the gate file is newer than HEAD.

`status.live_ready` is true ONLY when items 1, 2 and 3 are all true. Item 4 is
a non-gate invariant (true means offline sims are excluded from live_ready).
Item 5 is guidance/freshness and never gates live_ready.

Run:
  /Users/stacc/holoio/.venv/bin/python scripts/deployment_checklist.py
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import pathlib
import subprocess
import sys
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "results" / "deployment_checklist.json"
GATES = ROOT / "results" / "rebuild_gates.json"
# Optional read-only fallback to the main repo (never written) so the worker
# can cross-check the live gate file and git HEAD without touching the repo.
REPO_FALLBACK = pathlib.Path(os.environ.get("HOLOIO_REPO_ROOT", "/Users/stacc/holoio"))

GATEWAYS = [
    ("aichat", "https://aichat.fyi/v1/models"),
    ("rpc", "https://rpc.holosol.xyz/"),
]

RECEIPT_HEADER = "x-holo-receipt"

# Offline simulation / conformance workers named in SPEC_PLAN §11 and the
# §15 item 4 rule. Their evidence is NEVER counted as live or as a gate.
OFFLINE_SIM_WORKERS = [
    "w27_wan_router",
    "w28_fitness",
    "w29_first_test_ext",
    "w30_spec_v7_conformance",
    "w31_bribe_router",
    "w32_spec_v8_conformance",
    "w33_v09_tighten",
]

# Live-only evidence files (must be produced by a live probe, not a sim).
LIVE_ANCHORED_BATCH_EVIDENCE = "results/live_anchored_cairn_batch.json"
LIVE_AUDIT_EVIDENCE = "results/live_spotcheck_audits.json"

HF_REPOS = ["staccs/HoloIO-1", "staccs/HoloIO-2"]


def utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Live gateway probe
# ---------------------------------------------------------------------------
def _default_fetch(url: str, timeout: float = 20.0):
    """Real HTTP GET via stdlib. Returns (status, headers_items, body_bytes)."""
    req = urllib.request.Request(
        url,
        method="GET",
        headers={"User-Agent": "holoio-deployment-checklist/0.9", "Accept": "*/*"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), list(resp.headers.items()), resp.read(65536)
    except urllib.error.HTTPError as e:
        body = b""
        try:
            body = e.read(65536)
        except Exception:  # noqa: BLE001
            pass
        return int(e.code), list(e.headers.items()) if e.headers else [], body


def _header_present(headers_items, name: str = RECEIPT_HEADER):
    target = name.lower()
    for k, v in headers_items:
        if str(k).strip().lower() == target:
            return True, v
    return False, None


def probe_gateway(url: str, timeout: float = 20.0, fetcher=None, now: str | None = None) -> dict:
    """Probe a live gateway for X-Holo-Receipt on a real request.

    `fetcher` is injectable for tests: callable(url, timeout) ->
    (status, [(header_name, value), ...], body_bytes).
    """
    fetch = fetcher or _default_fetch
    rec = {
        "url": url,
        "method": "GET",
        "probed_at_utc": now or utc_now(),
        "http_status": None,
        "header_names": [],
        "x_holo_receipt_present": False,
        "x_holo_receipt_value": None,
        "body_bytes": 0,
        "body_head": "",
        "error": None,
    }
    try:
        status, headers_items, body = fetch(url, timeout)
        rec["http_status"] = int(status)
        rec["header_names"] = [str(k) for k, _ in headers_items]
        present, value = _header_present(headers_items)
        rec["x_holo_receipt_present"] = bool(present)
        rec["x_holo_receipt_value"] = value if present else None
        body = body or b""
        rec["body_bytes"] = len(body)
        rec["body_head"] = body[:200].decode("utf-8", errors="replace")
    except Exception as e:  # noqa: BLE001
        rec["error"] = f"{type(e).__name__}: {e}"
        rec["x_holo_receipt_present"] = False
    return rec


def gateway_ok(probe: dict) -> bool:
    """Live header counts only on a real successful (2xx/3xx) response."""
    status = probe.get("http_status")
    return bool(
        probe.get("x_holo_receipt_present")
        and isinstance(status, int)
        and 200 <= status < 400
        and not probe.get("error")
    )


def probe_all_gateways(fetcher=None, now: str | None = None, timeout: float = 20.0) -> dict:
    out = {}
    for name, url in GATEWAYS:
        out[name] = probe_gateway(url, timeout=timeout, fetcher=fetcher, now=now)
    out["both_live"] = all(gateway_ok(out[name]) for name, _ in GATEWAYS)
    return out


# Recorded probe key aliases per gateway used in results/rebuild_gates.json.
RECORDED_PROBE_KEYS = {
    "aichat": ["aichat", "aichat_v1_models", "aichat_fyi_v1_models"],
    "rpc": ["rpc", "holo_gw_rpc", "rpc_holosol_xyz", "holo_gw", "holosol_rpc"],
}


def resolve_gates_path(root: pathlib.Path, explicit: pathlib.Path | None = None) -> pathlib.Path:
    """Find the gate file: explicit, then worker results, then main repo (read-only)."""
    if explicit is not None:
        return explicit
    local = root / "results" / "rebuild_gates.json"
    if local.exists():
        return local
    fallback = REPO_FALLBACK / "results" / "rebuild_gates.json"
    if fallback.exists():
        return fallback
    return local


def _recorded_header_present(recorded) -> tuple[bool | None, list[str] | None, int | None]:
    """Extract (header_present, header_names, http_status) from a recorded probe."""
    if not isinstance(recorded, dict):
        return None, None, None
    present = None
    for key in ("x_holo_receipt_present", "x_holo_receipt", "header_present"):
        if key in recorded:
            present = bool(recorded[key])
            break
    names = recorded.get("header_names")
    if isinstance(names, str):
        # tolerates recorded repr of a list, e.g. "['x-holo-receipt']"
        names = [n.strip(" '\"[]") for n in names.split(",")]
    elif isinstance(names, list):
        names = [str(n) for n in names]
    else:
        names = None
    status = recorded.get("http", recorded.get("http_status"))
    status = int(status) if isinstance(status, int) or str(status).isdigit() else None
    return present, names, status


def crosscheck_rebuild_gates(gates_path: pathlib.Path, probes: dict) -> dict:
    """Cross-check results/rebuild_gates.json live_gateway_header_probe."""
    res = {
        "path": str(gates_path),
        "present": False,
        "live_gateway_header_probe": None,
        "per_gateway": {},
        "matches_live_probe": None,
        "detail": "",
    }
    if not gates_path.exists():
        res["detail"] = "rebuild_gates.json absent; no recorded live_gateway_header_probe to cross-check"
        return res
    try:
        data = json.loads(gates_path.read_text())
    except Exception as e:  # noqa: BLE001
        res["detail"] = f"unreadable rebuild_gates.json: {type(e).__name__}: {e}"
        return res
    probe = None
    for key in ("live_gateway_header_probe", "live_header_probe", "gateway_header_probe"):
        if isinstance(data.get(key), dict):
            probe = data[key]
            break
    if probe is None:
        res["detail"] = "rebuild_gates.json has no live_gateway_header_probe key"
        return res
    res["present"] = True
    res["live_gateway_header_probe"] = probe
    # Compare per-gateway header-present booleans if the recorded probe carries them.
    mismatches = []
    uncompared = []
    for name, _ in GATEWAYS:
        local = probes[name]["x_holo_receipt_present"]
        recorded = None
        recorded_key = None
        for alias in RECORDED_PROBE_KEYS[name]:
            if isinstance(probe.get(alias), dict):
                recorded = probe[alias]
                recorded_key = alias
                break
        r_present, r_names, r_status = _recorded_header_present(recorded)
        local_names = [str(n) for n in probes[name].get("header_names") or []]
        local_status = probes[name].get("http_status")
        header_names_agree = None
        if r_names is not None:
            header_names_agree = (RECEIPT_HEADER in [n.lower() for n in r_names]) == (
                RECEIPT_HEADER in [n.lower() for n in local_names]
            )
        status_agree = (r_status == local_status) if r_status is not None else None
        entry = {
            "recorded_key": recorded_key,
            "recorded_header_present": r_present,
            "local_header_present": bool(local),
            "header_present_agree": (r_present == bool(local)) if r_present is not None else None,
            "recorded_http": r_status,
            "local_http": local_status,
            "http_agree": status_agree,
            "header_names_agree": header_names_agree,
        }
        res["per_gateway"][name] = entry
        if r_present is None:
            uncompared.append(name)
        elif bool(r_present) != bool(local):
            mismatches.append(name)
    if len(uncompared) == len(GATEWAYS):
        res["matches_live_probe"] = None
        res["detail"] = "recorded probe present but not comparable per-gateway; see live_gateway_header_probe"
    else:
        res["matches_live_probe"] = len(mismatches) == 0 and not uncompared
        res["detail"] = (
            "recorded probe matches local live probe"
            if not mismatches and not uncompared
            else f"mismatch on gateways: {mismatches}; uncompared: {uncompared}"
        )
    res["recorded_live_header_deployed"] = probe.get("live_header_deployed")
    return res


# ---------------------------------------------------------------------------
# Local live-evidence readers (never read offline sim files for items 1-3)
# ---------------------------------------------------------------------------
def _read_live_evidence(path: pathlib.Path, required_field: str | None = None):
    """Read a live-only evidence file. Returns (ok, detail)."""
    if not path.exists():
        return False, f"missing live evidence file {path}"
    try:
        data = json.loads(path.read_text())
    except Exception as e:  # noqa: BLE001
        return False, f"unreadable {path}: {type(e).__name__}: {e}"
    if not isinstance(data, dict):
        return False, f"{path} is not a JSON object"
    if data.get("source") == "offline_simulation":
        return False, f"{path} marked offline_simulation; never counted as live"
    if required_field:
        if not bool(data.get(required_field)):
            return False, f"{path}: {required_field} is false"
    return True, f"{path}: {required_field or 'present'} is true"


def _find_live_evidence(root: pathlib.Path, rel: str) -> pathlib.Path:
    """Look for a live evidence file in the worker, then the main repo (read-only)."""
    local = root / rel
    if local.exists():
        return local
    fallback = REPO_FALLBACK / rel
    if fallback.exists():
        return fallback
    return local


def check_anchored_batch(probes: dict, root: pathlib.Path | None = None) -> tuple[bool, dict]:
    root = root or ROOT
    ok, detail = _read_live_evidence(
        _find_live_evidence(root, LIVE_ANCHORED_BATCH_EVIDENCE), "within_one_anchor_window"
    )
    status = bool(probes.get("both_live") and ok)
    return status, {
        "status": status,
        "requires": "live X-Holo-Receipt on both gateways AND live anchored cairn batch evidence within one anchor window",
        "gateway_both_live": bool(probes.get("both_live")),
        "evidence": detail,
        "note": "offline/local cairn sims never count; expected false today",
    }


def check_live_audits(probes: dict, root: pathlib.Path | None = None) -> tuple[bool, dict]:
    root = root or ROOT
    ok, detail = _read_live_evidence(
        _find_live_evidence(root, LIVE_AUDIT_EVIDENCE), "audits_fired_at_p_audit"
    )
    status = bool(probes.get("both_live") and ok)
    return status, {
        "status": status,
        "requires": "live X-Holo-Receipt on both gateways AND live spot-check audit evidence at configured p_audit",
        "gateway_both_live": bool(probes.get("both_live")),
        "evidence": detail,
        "note": "offline/local spot-check sims never count; expected false today",
    }


# ---------------------------------------------------------------------------
# Public record freshness (item 5, guidance only)
# ---------------------------------------------------------------------------
def git_state(repo_root: pathlib.Path) -> dict:
    out = {
        "repo_root": str(repo_root),
        "git_repo_present": False,
        "head_sha": None,
        "head_commit_time_utc": None,
        "head_timestamp": None,
        "dirty": None,
        "status_porcelain_lines": [],
        "error": None,
    }
    try:
        r = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=15,
        )
        if r.returncode != 0 or not r.stdout.strip():
            out["error"] = (r.stderr or "not a git repository").strip()
            return out
        top = r.stdout.strip()
        out["git_repo_present"] = True
        out["repo_root"] = top
        h = subprocess.run(
            ["git", "-C", top, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=15
        )
        out["head_sha"] = h.stdout.strip() if h.returncode == 0 else None
        t = subprocess.run(
            ["git", "-C", top, "show", "-s", "--format=%ct", "HEAD"],
            capture_output=True, text=True, timeout=15,
        )
        if t.returncode == 0 and t.stdout.strip().isdigit():
            ts = int(t.stdout.strip())
            out["head_timestamp"] = ts
            out["head_commit_time_utc"] = _dt.datetime.fromtimestamp(
                ts, _dt.timezone.utc
            ).isoformat(timespec="seconds")
        s = subprocess.run(
            ["git", "-C", top, "status", "--porcelain"],
            capture_output=True, text=True, timeout=15,
        )
        if s.returncode == 0:
            lines = [ln for ln in s.stdout.splitlines() if ln.strip()]
            out["status_porcelain_lines"] = lines[:50]
            out["dirty"] = len(lines) > 0
    except FileNotFoundError:
        out["error"] = "git binary not available"
    except Exception as e:  # noqa: BLE001
        out["error"] = f"{type(e).__name__}: {e}"
    return out


def hf_commit_state(repos=None) -> dict:
    repos = repos or HF_REPOS
    out = {"repos": {}, "all_resolved": False, "error": None}
    try:
        from huggingface_hub import HfApi  # local import: optional dep
    except Exception as e:  # noqa: BLE001
        out["error"] = f"huggingface_hub unavailable: {type(e).__name__}: {e}"
        return out
    api = HfApi()
    for repo in repos:
        rec = {"repo": repo, "latest_commit_sha": None, "last_modified_utc": None, "error": None}
        try:
            info = api.repo_info(repo_id=repo, repo_type="model")
            rec["latest_commit_sha"] = getattr(info, "sha", None)
            lm = getattr(info, "lastModified", None)
            rec["last_modified_utc"] = lm.isoformat() if hasattr(lm, "isoformat") else (str(lm) if lm else None)
        except Exception as e:  # noqa: BLE001
            rec["error"] = f"{type(e).__name__}: {e}"
        out["repos"][repo] = rec
    out["all_resolved"] = all(
        bool(r["latest_commit_sha"]) and not r["error"] for r in out["repos"].values()
    )
    return out


def freshness_check(
    repo_root: pathlib.Path,
    gates_path: pathlib.Path,
    hf_state: dict | None = None,
    git_override: dict | None = None,
) -> dict:
    git = git_override if git_override is not None else git_state(repo_root)
    hf = hf_state if hf_state is not None else hf_commit_state()
    gate_exists = gates_path.exists()
    gate_mtime = gates_path.stat().st_mtime if gate_exists else None
    gate_mtime_utc = (
        _dt.datetime.fromtimestamp(gate_mtime, _dt.timezone.utc).isoformat(timespec="seconds")
        if gate_mtime is not None
        else None
    )

    # Stale guidance: gate file newer than git HEAD commit time.
    gate_newer_than_head = None
    if gate_exists and git.get("git_repo_present") and git.get("head_timestamp"):
        gate_newer_than_head = bool(gate_mtime > float(git["head_timestamp"]))

    # Stale guidance: gate file newer than latest HF push across both repos.
    hf_times = []
    if gate_exists:
        for rec in (hf.get("repos") or {}).values():
            lm = rec.get("last_modified_utc")
            if lm:
                try:
                    hf_times.append(_dt.datetime.fromisoformat(lm).timestamp())
                except ValueError:
                    pass
    gate_newer_than_hf_push = bool(gate_mtime > max(hf_times)) if (gate_exists and hf_times) else None

    stale_flags = {
        "gate_file_newer_than_git_head": gate_newer_than_head,
        "gate_file_newer_than_hf_push": gate_newer_than_hf_push,
    }
    stale = bool(gate_newer_than_head is True or gate_newer_than_hf_push is True)

    guidance = []
    if not gate_exists:
        guidance.append("results/rebuild_gates.json not written yet; run rebuild gates before comparing public record")
    if not git.get("git_repo_present"):
        guidance.append("no local git repo found; push GitHub repo and record HEAD for freshness comparisons")
    if stale:
        guidance.append("STALE: gate file is newer than public record (HEAD/HF); push GitHub + HF cards after every gate change")
    if not guidance:
        guidance.append("public record consistent with gate file timestamps")

    # Item 5 truth: public record resolvable (HF commits present) and not stale.
    # Missing git repo is a guidance gap, not a live gate (item 5 never gates live_ready).
    status = bool(hf.get("all_resolved") and not stale)

    return {
        "status": status,
        "guidance_only": True,
        "gate_file": {
            "path": str(gates_path),
            "exists": gate_exists,
            "mtime_utc": gate_mtime_utc,
        },
        "local_git": git,
        "hf_latest_commits": hf,
        "stale_flags": stale_flags,
        "stale": stale,
        "guidance": guidance,
    }


# ---------------------------------------------------------------------------
# Offline-sim non-gate invariant (item 4)
# ---------------------------------------------------------------------------
def offline_sim_invariant(root: pathlib.Path) -> dict:
    """Item 4 is an invariant: offline sims are never counted as live/gates.

    Scans sibling worker result dirs (when present) only to *record* that they
    are classified offline and excluded; never feeds items 1-3 or live_ready.
    """
    workers_dir = root.parent if root.parent.name == "workers" else None
    found = []
    if workers_dir is not None and workers_dir.is_dir():
        for w in OFFLINE_SIM_WORKERS:
            d = workers_dir / w
            if d.is_dir():
                res_files = sorted(
                    str(p.relative_to(workers_dir))
                    for p in (d / "results").glob("*.json")
                ) if (d / "results").is_dir() else []
                found.append({"worker": w, "present": True, "result_files": res_files, "counted_as_live": False})
            else:
                found.append({"worker": w, "present": False, "result_files": [], "counted_as_live": False})
    else:
        found = [
            {"worker": w, "present": False, "result_files": [], "counted_as_live": False}
            for w in OFFLINE_SIM_WORKERS
        ]
    # The invariant is structurally enforced: live_ready is computed ONLY from
    # items 1-3, and items 2-3 require live-only evidence files that reject
    # source=="offline_simulation".
    invariant_holds = all(not f["counted_as_live"] for f in found)
    return {
        "status": bool(invariant_holds),
        "invariant": "offline simulations never count as live or as gates",
        "offline_sim_workers": OFFLINE_SIM_WORKERS,
        "detected": found,
        "enforcement": [
            "live_ready = item1 AND item2 AND item3 only",
            "items 2-3 read live-only evidence files and reject source==offline_simulation",
            "offline sim worker results are recorded as counted_as_live=false and excluded",
        ],
    }


# ---------------------------------------------------------------------------
# Report assembly
# ---------------------------------------------------------------------------
def build_report(
    root: pathlib.Path = ROOT,
    gates_path: pathlib.Path | None = None,
    fetcher=None,
    hf_state: dict | None = None,
    git_override: dict | None = None,
    now: str | None = None,
    timeout: float = 20.0,
) -> dict:
    gates_path = gates_path or resolve_gates_path(root)
    if git_override is None:
        git_override = git_state(root)
        if not git_override.get("git_repo_present") and REPO_FALLBACK.exists():
            repo_git = git_state(REPO_FALLBACK)
            if repo_git.get("git_repo_present"):
                repo_git["fallback_repo_root"] = str(REPO_FALLBACK)
                git_override = repo_git
    probes = probe_all_gateways(fetcher=fetcher, now=now, timeout=timeout)

    item1 = bool(probes["both_live"])
    item2, item2_detail = check_anchored_batch(probes, root=root)
    item3, item3_detail = check_live_audits(probes, root=root)
    item4 = offline_sim_invariant(root)
    item5 = freshness_check(root, gates_path, hf_state=hf_state, git_override=git_override)
    cross = crosscheck_rebuild_gates(gates_path, probes)

    live_ready = bool(item1 and item2 and item3)
    false_live = [name for name, ok in (("1_live_headers", item1), ("2_anchored_batch", item2), ("3_live_audits", item3)) if not ok]
    items = {
        "1_gateways_x_holo_receipt_live": {
            "status": item1,
            "expected_today": False,
            "gate5_depends": True,
            "probes": {name: probes[name] for name, _ in GATEWAYS},
            "both_live": probes["both_live"],
            "rule": "X-Holo-Receipt present AND HTTP 200-399 on both live gateways",
        },
        "2_receipts_in_anchored_cairn_batch_one_window": item2_detail,
        "3_spotcheck_audits_live_at_p_audit": item3_detail,
        "4_offline_sims_never_count": item4,
        "5_public_record_freshness": item5,
    }
    return {
        "schema": "holoio.deployment_checklist.v0.9",
        "spec": "SPEC v0.9 §15 live deployment checklist",
        "generated_at_utc": now or utc_now(),
        "worker": "w34_deployment_checklist",
        "status": {
            "live_ready": live_ready,
            "items_1_3_all_true": live_ready,
            "item_1_live_headers": item1,
            "item_2_anchored_batch": item2,
            "item_3_live_audits": item3,
            "item_4_offline_sims_excluded": item4["status"],
            "item_5_public_record_ok": item5["status"],
            "honest_note": (
                "All live items 1-3 observed true."
                if live_ready
                else (
                    "Live deployment not ready: "
                    + ", ".join(false_live)
                    + " false. Offline simulations never count."
                )
            ),
        },
        "gateways_probed": [url for _, url in GATEWAYS],
        "receipt_header": "X-Holo-Receipt",
        "rebuild_gates_crosscheck": cross,
        "items": items,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="SPEC v0.9 §15 live deployment checklist")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--gates", default=None,
                    help="path to rebuild_gates.json (default: worker results, then main repo read-only)")
    ap.add_argument("--timeout", type=float, default=20.0)
    ap.add_argument("--no-network", action="store_true",
                    help="skip live HTTP probe (marks gateways unreachable; for offline smoke only)")
    args = ap.parse_args(argv)

    out_path = pathlib.Path(args.out)
    fetcher = None
    if args.no_network:
        def fetcher(url, timeout):  # noqa: ARG001
            raise RuntimeError("network disabled via --no-network")

    report = build_report(
        root=ROOT,
        gates_path=pathlib.Path(args.gates) if args.gates else None,
        fetcher=fetcher,
        timeout=args.timeout,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2))
    st = report["status"]
    for name, _ in GATEWAYS:
        p = report["items"]["1_gateways_x_holo_receipt_live"]["probes"][name]
        print(f"PROBE {name:6s} status={p['http_status']} x-holo-receipt={p['x_holo_receipt_present']} headers={len(p['header_names'])} err={p['error']}")
    for k in ("1_gateways_x_holo_receipt_live", "2_receipts_in_anchored_cairn_batch_one_window",
              "3_spotcheck_audits_live_at_p_audit", "4_offline_sims_never_count",
              "5_public_record_freshness"):
        print(f"ITEM {k}: {report['items'][k]['status']}")
    print(f"live_ready={st['live_ready']} -> {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
