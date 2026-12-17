#!/usr/bin/env python3
"""Apply the aichat.fyi surface overlay without touching openzoo-src.

- writes grokbot-desktop/surface.json from wholestack/overlay/aichat-surface.json
- copies openzoo-src -> wholestack/out/openzoo and patches the copied default
  API base + adds AICHAT_SURFACE.md documentation
- writes wholestack/out/overlay_report.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def ignored(src: str, names: list[str]) -> set[str]:
    skip = {".git", "node_modules", "dist", "__pycache__"}
    return {n for n in names if n in skip}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    args = ap.parse_args()
    root = Path(args.root).resolve()
    overlay_path = root / "wholestack" / "overlay" / "aichat-surface.json"
    overlay = json.loads(overlay_path.read_text(encoding="utf-8"))
    overlay_sha = sha256_file(overlay_path)
    target_url = overlay["default_url"]
    if target_url != "https://aichat.fyi":
        raise SystemExit(f"refusing unexpected default_url: {target_url}")

    out_dir = root / "wholestack" / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    files: list[dict] = []

    # 1) grokbot-desktop/surface.json
    desktop_surface = {
        "schema": "holoio/aichat-surface/1",
        "surface": "grokbot-desktop-alt",
        "targetUrl": target_url,
        "routes": overlay["routes"],
        "overlay_sha256": overlay_sha,
    }
    gp = root / "grokbot-desktop" / "surface.json"
    write_json(gp, desktop_surface)
    files.append({
        "path": str(gp.relative_to(root)),
        "action": "written",
        "sha256": sha256_file(gp),
    })

    # 2) copy openzoo-src -> wholestack/out/openzoo and patch the copy
    src_repo = root / "openzoo-src"
    dest_repo = out_dir / "openzoo"
    patches: list[dict] = []
    if src_repo.is_dir():
        if dest_repo.exists():
            shutil.rmtree(dest_repo)
        shutil.copytree(src_repo, dest_repo, ignore=ignored)
        cfg = dest_repo / "lib" / "config.js"
        if not cfg.exists():
            raise SystemExit(f"missing copied config: {cfg}")
        text = cfg.read_text(encoding="utf-8")
        old = overlay["openzoo_overlay"]["from_default_api_base"]
        new = overlay["openzoo_overlay"]["to_default_api_base"]
        occurrences = text.count(old)
        if occurrences != 1:
            raise SystemExit(f"expected 1 occurrence of {old!r} in lib/config.js, found {occurrences}")
        text = text.replace(old, new)
        cfg.write_text(text, encoding="utf-8")
        files.append({
            "path": str(cfg.relative_to(root)),
            "action": "patched_default_api_base",
            "from": old,
            "to": new,
            "sha256": sha256_file(cfg),
        })
        patches.append({
            "file": str(cfg.relative_to(root)),
            "from": old,
            "to": new,
            "occurrences": occurrences,
        })
        docs = dest_repo / "AICHAT_SURFACE.md"
        docs_text = f"""# AICHAT surface overlay (generated copy)

This tree is a **copy** under `wholestack/out/openzoo`; the upstream clone
`openzoo-src` is untouched. It was produced by `wholestack/apply_overlay.py`
from `wholestack/overlay/aichat-surface.json` (sha256 `{overlay_sha}`).

- Default target origin: `{target_url}`
- Build canvas: `{overlay['routes']['build']}`
- Build run API (POST): `{overlay['routes']['buildRun']}`
- Build cairn API (POST): `{overlay['routes']['buildCairn']}`
- MCP Streamable HTTP: `{overlay['routes']['mcp']}`
- A2A JSON-RPC: `{overlay['routes']['a2a']}`
- Models: `{overlay['routes']['models']}`
- Chat: `{overlay['routes']['chat']}`
- Docs: {overlay['routes']['llms']} · {overlay['routes']['openapi']} · {overlay['routes']['pricing']}

Patch applied: `lib/config.js` default `apiBase` changed from
`{overlay['openzoo_overlay']['from_default_api_base']}` to
`{overlay['openzoo_overlay']['to_default_api_base']}`. The override remains
`OPENZOO_API_BASE` when set.

Honest limits: no paid inference call was made and x402 payment compatibility
between the upstream openzoo payer and aichat.fyi was not live-tested.
`compute_good_rent` is unverified (GET /api/build/run is 404 and POST was not
executed because it charges curve-priced credits).
"""
        docs.write_text(docs_text, encoding="utf-8")
        files.append({
            "path": str(docs.relative_to(root)),
            "action": "added_docs",
            "sha256": sha256_file(docs),
        })
        dest_status = "copied_and_overlaid"
        patch_count = len(patches)
    else:
        dest_status = "source_missing_skipped"
        patch_count = 0

    report = {
        "schema": "holoio/wholestack-overlay-report/1",
        "applied_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "overlay_path": str(overlay_path.relative_to(root)),
        "overlay_sha256": overlay_sha,
        "target_url": target_url,
        "destination_status": dest_status,
        "patches_applied": patch_count,
        "patches": patches,
        "files": files,
    }
    report_path = out_dir / "overlay_report.json"
    write_json(report_path, report)
    print(json.dumps({
        "overlay": str(report_path.relative_to(root)),
        "target_url": target_url,
        "destination_status": dest_status,
        "patches_applied": patch_count,
        "files": len(files),
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
