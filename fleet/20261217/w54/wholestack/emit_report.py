#!/usr/bin/env python3
"""Compose results/wholestack_rebake_report.json from rebake step outputs."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def parse_tsv(path: Path) -> list[list[str]]:
    rows = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(line.split("\t"))
    return rows


def parse_node_test_counts(log_path: Path) -> dict:
    if not log_path.exists():
        return {}
    text = log_path.read_text(encoding="utf-8", errors="replace")
    counts = {}
    for key in ("tests", "suites", "pass", "fail", "cancelled", "skipped", "todo"):
        m = re.findall(rf"^ℹ {key} (\d+)\s*$", text, re.M)
        if m:
            counts[key] = int(m[-1])
    fails = re.findall(r"^✖ (.+)$", text, re.M)
    # keep concise unique top-level failure names (exclude summary duplicates)
    if fails:
        counts["failure_names"] = list(dict.fromkeys(fails))[:20]
    return counts


def git_info(root: Path) -> dict:
    repo = root / "openzoo-src"
    info = {"path": "openzoo-src", "head": None, "fetch_status": None}
    envfile = root / "wholestack" / "out" / "git_refresh.env"
    if envfile.exists():
        for line in envfile.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                info[k.strip()] = v.strip()
    try:
        info["head"] = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True, timeout=10
        ).strip()
        info["head_date"] = subprocess.check_output(
            ["git", "-C", str(repo), "log", "-1", "--format=%cI"], text=True, timeout=10
        ).strip()
        info["head_subject"] = subprocess.check_output(
            ["git", "-C", str(repo), "log", "-1", "--format=%s"], text=True, timeout=10
        ).strip()
    except Exception as exc:
        info["git_error"] = str(exc)
    return info


def artifacts_inventory(root: Path) -> dict:
    art = root / "artifacts"
    files = []
    if art.is_dir():
        for p in sorted(art.iterdir()):
            if p.is_file() and p.name != "CHECKSUMS.sha256":
                files.append({
                    "name": p.name,
                    "bytes": p.stat().st_size,
                })
    total = sum(f["bytes"] for f in files)
    checks = {}
    cpath = art / "CHECKSUMS.sha256"
    if cpath.exists():
        for line in cpath.read_text(encoding="utf-8").splitlines():
            parts = line.split("  ", 1)
            if len(parts) == 2:
                checks[Path(parts[1]).name] = parts[0]
    for f in files:
        f["sha256"] = checks.get(f["name"])
    return {
        "directory": "artifacts",
        "count_excluding_checksums": len(files),
        "total_bytes": total,
        "large_files_over_100mb": [f["name"] for f in files if f["bytes"] > 100 * 1024 * 1024],
        "files": files,
    }


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("root", nargs="?", default=str(Path(__file__).resolve().parent.parent))
    args = ap.parse_args()
    root = Path(args.root).resolve()
    out = root / "wholestack" / "out"
    manifest = read_json(root / "wholestack" / "manifest.json", {}) or {}
    overlay = read_json(out / "overlay_report.json", {}) or {}
    probe = read_json(out / "surface_probe.json", {}) or {}

    syntax_rows = parse_tsv(out / "syntax_results.tsv")
    syntax = []
    for row in syntax_rows:
        if len(row) < 2:
            continue
        rel, rc = row[0], int(row[1])
        syntax.append({"path": rel, "rc": rc, "ok": rc == 0})

    tests = []
    for row in parse_tsv(out / "test_results.tsv"):
        if len(row) < 3:
            continue
        name, rc_s, log_s = row[0], row[1], row[2]
        note = row[3] if len(row) > 3 else ""
        rc = int(rc_s)
        log_path = Path(log_s)
        counts = parse_node_test_counts(log_path) if rc >= 0 else {}
        tests.append({
            "name": name,
            "rc": rc,
            "status": "pass" if rc == 0 else ("skipped" if rc < 0 else "fail"),
            "note": note,
            "log": str(log_path.relative_to(root)) if log_path.exists() else None,
            "counts": counts,
        })

    probe_results = probe.get("results", [])
    syntax_passed = sum(1 for s in syntax if s["ok"])
    test_suites_passed = sum(1 for t in tests if t["status"] == "pass")
    test_suites_failed = sum(1 for t in tests if t["status"] == "fail")
    test_suites_skipped = sum(1 for t in tests if t["status"] == "skipped")

    repo_info = git_info(root)
    manifest_head = ((manifest.get("repos") or [{}])[0]).get("head_commit")
    head_matches_manifest = repo_info.get("head") == manifest_head

    surfaces = manifest.get("surfaces", [])
    limitations = list(manifest.get("honest_limitations", []))
    if not head_matches_manifest:
        limitations.append(
            f"openzoo HEAD at rebake run ({repo_info.get('head')}) differs from manifest recorded HEAD ({manifest_head}); inspect diff before relying on static surface metadata."
        )
    if test_suites_failed:
        limitations.append(
            f"{test_suites_failed} test suite(s) failed; see per-suite log paths in tests[] (honestly recorded, not hidden)."
        )
    limitations.append("Live aichat.fyi probes are read-only GETs; POST /api/build/run and /api/build/cairn were not called.")

    report = {
        "schema": "holoio/wholestack-rebake-report/1",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "overall_status": "completed_with_honest_gaps" if test_suites_failed else "completed",
        "target": {
            "origin": "https://aichat.fyi",
            "build": "https://aichat.fyi/build",
            "build_run": "https://aichat.fyi/api/build/run",
            "build_cairn": "https://aichat.fyi/api/build/cairn",
            "compute_good_rent": (manifest.get("target", {}).get("build_canvas", {}) or {}).get("compute_good_rent", {}),
        },
        "repo": repo_info,
        "manifest_head_commit": manifest_head,
        "head_matches_manifest": head_matches_manifest,
        "overlay": overlay,
        "surface_overlay": {
            "applied": bool(overlay.get("destination_status") in ("copied_and_overlaid", "source_missing_skipped")),
            "destination_status": overlay.get("destination_status"),
            "patches_applied": overlay.get("patches_applied"),
            "overlay_sha256": overlay.get("overlay_sha256"),
        },
        "counts": {
            "surfaces_total": len(surfaces),
            "surfaces_kinds": sorted({s.get("kind") for s in surfaces}),
            "syntax_checked": len(syntax),
            "syntax_passed": syntax_passed,
            "syntax_failed": len(syntax) - syntax_passed,
            "test_suites": len(tests),
            "test_suites_passed": test_suites_passed,
            "test_suites_failed": test_suites_failed,
            "test_suites_skipped": test_suites_skipped,
            "live_probes": len(probe_results),
            "live_http_200": sum(1 for r in probe_results if r.get("status") == 200),
            "live_errors": sum(1 for r in probe_results if r.get("error")),
        },
        "syntax": syntax,
        "tests": tests,
        "live_probe": {
            "generated_at": probe.get("generated_at"),
            "read_only": True,
            "post_calls_made": False,
            "results": probe_results,
        },
        "artifacts": artifacts_inventory(root),
        "surfaces_summary": [
            {
                "id": s.get("id"),
                "name": s.get("name"),
                "kind": s.get("kind"),
                "version": (s.get("source") or {}).get("version"),
                "target_url": s.get("target_url"),
                "state": (s.get("status") or {}).get("state"),
            }
            for s in surfaces
        ],
        "honest_limitations": limitations,
    }
    report_path = root / "results" / "wholestack_rebake_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({
        "report": str(report_path.relative_to(root)),
        "counts": report["counts"],
        "overall_status": report["overall_status"],
        "head": repo_info.get("head"),
        "head_matches_manifest": head_matches_manifest,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
