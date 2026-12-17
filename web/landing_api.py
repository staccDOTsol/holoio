#!/usr/bin/env python3
"""HoloIO Lab web door — clean Python/CLI API for the swarm stack.

Exposes the landing page's structured content, offline static checks, and the
Node smoke test as machine-readable JSON so the main agent can wire this
worker into the single swarm stack without scraping prose.

Usage:
    python web/landing_api.py --manifest
    python web/landing_api.py --check
    python web/landing_api.py --emit-evidence
    python web/landing_api.py --emit-evidence web/evidence/web_demo.json

Stdlib only. The smoke test requires Node (auto-detects the nvm path used on
this workstation, then falls back to `node` on PATH).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
INDEX_HTML = HERE / "index.html"
TEST_MJS = HERE / "test.mjs"
LAUNCH_COPY = HERE / "LAUNCH_COPY.md"
DEFAULT_EVIDENCE = HERE / "evidence" / "web_demo.json"

COLLECTION_URL = "https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e"
GITHUB_URL = "https://github.com/staccDOTsol/holoio"
LIVE_CALL_URL = "https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040"
NODE_FALLBACK = "/Users/stacc/.nvm/versions/node/v24.11.1/bin/node"

COMPONENT = "w18_web_demo"
CAIRN_SCHEMA = "qwg/cairn/1"
CAIRN_SCHEMA_SPEC_V022 = "holo/cairn/1"
RECEIPT_FIELDS = ["payment", "verification", "slot"]
CAIRN_KINDS = ["claim", "result", "verify", "handoff", "retract"]
LANES = [
    {"name": "Compiled", "status": "seed", "note": "HoloIO-1 5.25M exact codec + in-weight circuits"},
    {"name": "Specialist", "status": "not_built_on_verified_traffic", "note": "adapters from verified Holosol examples"},
    {"name": "Personal", "status": "later", "note": "per-user private adapters"},
    {"name": "Router", "status": "local_sim_only", "note": "Arrow over same-base adapters + GenKnowSub"},
]
SPEC_TERMS = [
    "receipt", "payment", "verification", "slot", "cairn", "qwg/cairn/1",
    "holo/cairn/1", "manifest(S)", "verify", "claim", "result", "handoff",
    "retract", "X-Holo-Receipt", "f", "lineage", "trust", "fitness",
]
PROOF_BULLETS = [
    {
        "k": "276/276",
        "t": "HoloIO-1 held-out exact across 7 byte tasks; byte loss 0.00194 nats",
        "source": "results/eval_final.json",
    },
    {
        "k": "HTTP 200 in 4.17 s",
        "t": "live Tor v3 onion served by a circuit-generated key; 3 live BitTorrent peer handshakes; 1,074 tok/s AMD Vulkan",
        "source": "results/e2e/tor_live_onion_http.json, results/e2e/live_bittorrent_swarm.json, results/e2e/amd_vulkan_bench.json",
    },
    {
        "k": "4.49x / +36.1 pts",
        "t": "xMemory backbone-only 100% accuracy at 22.6 avg context tokens vs best flat RAG 63.9% at 101.4",
        "source": "results/xmemory_bench.json",
    },
]
CTA = {
    "label": "Open HoloIO Lab collection",
    "url": COLLECTION_URL,
    "secondary_label": "One live check: ack receipt",
    "secondary_url": LIVE_CALL_URL,
    "disclosure": "Gates 1-5 + 7 PASS (self-run) | Gate 6 measured/dropped | no outside verifier yet | coin not minted",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_html() -> str:
    return INDEX_HTML.read_text(encoding="utf-8")


def landing_manifest() -> dict:
    """Structured machine-readable manifest of the landing/demo page."""
    html = load_html()
    sections = re.findall(r'<section[^>]*\bid="([^"]+)"', html)
    return {
        "component": COMPONENT,
        "kind": "marketing_spec_web_door",
        "entrypoint": "web/index.html",
        "single_file": True,
        "offline_demos": ["byte_echo", "xmemory_toy", "zero_order_trainer"],
        "title": "HoloIO Lab — byte-native, verifiable I/O",
        "headline": "All I/O is bits n bytes. Receipts you can replay.",
        "sections": sections,
        "hero_stats": [
            {"value": "276/276", "label": "HoloIO-1 held-out exact (seed 3003)"},
            {"value": "1,074", "label": "tok/s AMD Radeon 8060S Vulkan bt_hs"},
            {"value": "4.49x", "label": "xMemory throughput-equivalent vs best flat RAG"},
            {"value": "HTTP 200", "label": "live Tor v3 onion in 4.17 s"},
        ],
        "proof_bullets": PROOF_BULLETS,
        "cta": CTA,
        "collection_url": COLLECTION_URL,
        "github_url": GITHUB_URL,
        "live_call_url": LIVE_CALL_URL,
        "spec_terms": {
            "receipt_fields": RECEIPT_FIELDS,
            "cairn_schema": CAIRN_SCHEMA,
            "cairn_schema_spec_v022": CAIRN_SCHEMA_SPEC_V022,
            "cairn_kinds": CAIRN_KINDS,
            "manifest": "manifest(S) = f(manifest(S-1), all cairns covered by a finalized anchor at or before slot S)",
            "verify_rule": "only verify cairns from f-assigned keys move trust; result without verify counts for nothing",
        },
        "lanes": LANES,
        "honest_disclosures": [
            "Gates 1-5 + 7 PASS self-run; Gate 6 measured/dropped",
            "No outside verifier yet",
            "Coin not minted",
            "HoloIO-2 is not exact: 394/436 = 90.37% on fresh seed 7007",
            "Day one is trust-the-operator plus replay of HoloIO-1",
        ],
        "files": {
            "index_html": "web/index.html",
            "smoke_test": "web/test.mjs",
            "api": "web/landing_api.py",
            "launch_copy": "web/LAUNCH_COPY.md",
            "evidence": "web/evidence/web_demo.json",
        },
        "index_html_sha256": sha256_file(INDEX_HTML) if INDEX_HTML.exists() else None,
    }


def static_checks() -> dict:
    """Check single-file/offline/SPEC-term/CTA invariants of index.html."""
    html = load_html()
    required = [
        COLLECTION_URL, "payment", "verification", "slot", "qwg/cairn/1",
        "holo/cairn/1", "manifest(S)", "verify", "X-Holo-Receipt", "claim",
        "result", "handoff", "retract", "Compiled", "Specialist", "Personal",
        "Router", "HoloIO-1", "HoloIO-2", "276/276", "HTTP 200", "1,074",
        "4.49", "DeltaRAM", "xMemory", "in-weight circuits", "byte-native",
        "Gates 1–5 + 7 PASS", "No outside verifier yet", "Coin not minted",
    ]
    missing_terms = [t for t in required if t not in html]
    no_external_script = not re.search(r"<script\b[^>]*\bsrc\s*=", html, re.I)
    no_external_link = not re.search(r"<link\b[^>]*\bhref\s*=\s*[\"']https?:", html, re.I)
    no_import = not re.search(r"@import\b", html, re.I)
    no_network = not re.search(r"\bfetch\s*\(|XMLHttpRequest|WebSocket|EventSource", html)
    no_cdn = not re.search(r"cdn\.|unpkg\.|jsdelivr|cdnjs", html, re.I)
    cta_count = html.count(COLLECTION_URL)
    ids = ["echo-in", "echo-big", "echo-metrics", "xm-events", "xm-query", "xm-big",
           "zo-seed", "zo-steps", "zo-run", "zo-big", "zo-spark"]
    missing_ids = [i for i in ids if f'id="{i}"' not in html]
    checks = {
        "required_terms_present": not missing_terms,
        "missing_terms": missing_terms,
        "no_external_script": no_external_script,
        "no_external_stylesheet": no_external_link,
        "no_css_import": no_import,
        "no_network_calls": no_network,
        "no_cdn_reference": no_cdn,
        "collection_cta_present": cta_count >= 2,
        "collection_cta_count": cta_count,
        "demo_ids_present": not missing_ids,
        "missing_ids": missing_ids,
        "launch_copy_present": LAUNCH_COPY.exists(),
    }
    checks["ok"] = all(v is True for k, v in checks.items() if isinstance(v, bool)) and not missing_terms and not missing_ids
    return checks


def find_node() -> str:
    env = os.environ.get("NODE_BIN")
    if env and Path(env).exists():
        return env
    if Path(NODE_FALLBACK).exists():
        return NODE_FALLBACK
    found = shutil.which("node")
    if found:
        return found
    raise FileNotFoundError("node binary not found (set NODE_BIN)")


def run_smoke(timeout: int = 60) -> dict:
    """Run web/test.mjs and return its parsed JSON evidence."""
    node = find_node()
    proc = subprocess.run(
        [node, str(TEST_MJS)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    out = proc.stdout.strip()
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return {
            "ok": False,
            "error": "smoke test did not emit JSON",
            "returncode": proc.returncode,
            "stdout": out[-2000:],
            "stderr": proc.stderr[-2000:],
        }
    data["returncode"] = proc.returncode
    data["stderr_tail"] = proc.stderr[-500:] if proc.stderr else ""
    data["ok"] = bool(data.get("ok")) and proc.returncode == 0
    return data


def build_evidence(include_smoke: bool = True) -> dict:
    """Full machine-readable evidence bundle for the main agent."""
    static = static_checks()
    manifest = landing_manifest()
    smoke = run_smoke() if include_smoke else None
    ok = bool(static.get("ok")) and (smoke is None or bool(smoke.get("ok")))
    ev = {
        "component": COMPONENT,
        "ok": ok,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "manifest": manifest,
        "static_checks": static,
        "smoke_test": smoke,
        "files": {
            "web/index.html": {"sha256": sha256_file(INDEX_HTML), "bytes": INDEX_HTML.stat().st_size},
            "web/test.mjs": {"sha256": sha256_file(TEST_MJS), "bytes": TEST_MJS.stat().st_size},
            "web/landing_api.py": {"sha256": sha256_file(Path(__file__)), "bytes": Path(__file__).stat().st_size},
        },
        "gate_claims": {
            "self_run_gates": "1-5 + 7 PASS (self-run), 6 measured/dropped",
            "outside_verifier": False,
            "coin_minted": False,
            "simulations_never_unlock_gates": True,
        },
    }
    if LAUNCH_COPY.exists():
        ev["files"]["web/LAUNCH_COPY.md"] = {
            "sha256": sha256_file(LAUNCH_COPY), "bytes": LAUNCH_COPY.stat().st_size
        }
    return ev


def write_evidence(path: Path | str = DEFAULT_EVIDENCE, include_smoke: bool = True) -> dict:
    ev = build_evidence(include_smoke=include_smoke)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(ev, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    return ev


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="HoloIO Lab web door API")
    ap.add_argument("--manifest", action="store_true", help="print structured landing manifest")
    ap.add_argument("--check", action="store_true", help="run static + Node smoke checks, print JSON")
    ap.add_argument("--emit-evidence", nargs="?", const=str(DEFAULT_EVIDENCE), default=None,
                    help="run checks and write evidence JSON (optional path)")
    ap.add_argument("--static-only", action="store_true", help="with --check, skip the Node smoke test")
    args = ap.parse_args(argv)

    if args.emit_evidence is not None:
        ev = write_evidence(args.emit_evidence, include_smoke=not args.static_only)
        print(json.dumps({
            "ok": ev["ok"],
            "evidence_path": str(Path(args.emit_evidence)),
            "static_ok": ev["static_checks"]["ok"],
            "smoke_ok": None if ev["smoke_test"] is None else ev["smoke_test"]["ok"],
            "smoke_checks": None if ev["smoke_test"] is None else {
                "total": ev["smoke_test"].get("checks_total"),
                "passed": ev["smoke_test"].get("checks_passed"),
                "failed": ev["smoke_test"].get("checks_failed"),
            },
            "outputs_digest_sha256": None if ev["smoke_test"] is None else ev["smoke_test"].get("outputs_digest_sha256"),
        }, indent=2))
        return 0 if ev["ok"] else 1

    if args.check:
        ev = build_evidence(include_smoke=not args.static_only)
        print(json.dumps(ev, indent=2))
        return 0 if ev["ok"] else 1

    print(json.dumps(landing_manifest(), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
