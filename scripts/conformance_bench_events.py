#!/usr/bin/env python3
"""G11 bench signed-item SSE conformance: public /holoio/v1/bench/events streams cycle totals and every item result with a verifiable Ed25519 signature."""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import time
import urllib.error
import urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = "https://rpc.holosol.xyz"
URL = BASE + "/holoio/v1/bench/events?all=1&once=1"
PAD = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731


def fetch(url, timeout=240):
    t = time.time()
    req = urllib.request.Request(url, headers={"User-Agent": "holoio-bench-events-conformance/1", "Accept": "text/event-stream"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, {k.lower(): v for k, v in r.headers.items()}, raw, round(time.time() - t, 2)
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read(), round(time.time() - t, 2)
    except Exception as e:
        return 0, {}, str(e).encode(), round(time.time() - t, 2)


def parse_sse(raw: bytes):
    events = []
    for block in raw.replace(b"\r\n", b"\n").split(b"\n\n"):
        if not block.strip():
            continue
        ev = None
        eid = None
        data_lines = []
        for line in block.split(b"\n"):
            if line.startswith(b"event:"):
                ev = line[6:].strip().decode("utf-8", "replace")
            elif line.startswith(b"id:"):
                eid = line[3:].strip().decode("utf-8", "replace")
            elif line.startswith(b"data:"):
                data_lines.append(line[5:].lstrip(b" "))
        if ev:
            events.append({"event": ev, "id": eid, "data": b"\n".join(data_lines)})
    return events


def verify_item(it: dict, pub: Ed25519PublicKey) -> str | None:
    if not isinstance(it, dict) or not it.get("sig"):
        return None
    try:
        sig = bytes.fromhex(str(it["sig"]))
    except Exception:
        return None
    base = {k: v for k, v in it.items() if k != "sig"}
    variants = [("full", base)]
    v2 = {k: v for k, v in base.items() if k not in ("suite", "cycle_id")}
    variants.append(("legacy", v2))
    v3 = dict(v2)
    v3["replay"] = None
    variants.append(("legacy_replay_null", v3))
    v4 = dict(base)
    v4["replay"] = None
    variants.append(("full_replay_null", v4))
    for label, v in variants:
        canon = json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        try:
            pub.verify(sig, canon)
            return label
        except Exception:
            continue
    return None


def verify_receipt(hdr: str | None, body: bytes, pub: Ed25519PublicKey, expected_kid: str) -> dict:
    out = {"ok": False}
    if not hdr or not hdr.startswith("hr1."):
        out["reason"] = "missing or not hr1"
        return out
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        payload = json.loads(base64.urlsafe_b64decode(PAD(pb64)))
        sig = base64.urlsafe_b64decode(PAD(sb64))
        pub.verify(sig, f"hr1.{kid}.{pb64}".encode("ascii"))
        out.update({"ok": True, "kid": kid, "kid_ok": kid == expected_kid, "sig_len": len(sig),
                    "body_ok": payload.get("body") == hashlib.sha256(body).hexdigest(),
                    "slot": payload.get("slot"), "f": payload.get("f"), "payload": payload})
    except Exception as e:
        out["reason"] = f"{type(e).__name__}: {str(e)[:120]}"
    return out


def main() -> int:
    ev = {"schema": "holoio/bench-events-conformance/1", "generated_unix": int(time.time()), "url": URL, "checks": {}, "details": {}}
    c = ev["checks"]
    pub_hex = json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]
    pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex))
    st, headers, raw, elapsed = fetch(URL)
    events = parse_sse(raw) if st == 200 else []
    by_type = {}
    for e in events:
        by_type.setdefault(e["event"], []).append(e)
    ev["details"]["http"] = {"status": st, "content_type": headers.get("content-type"), "bytes": len(raw), "seconds": elapsed,
                             "event_counts": {k: len(v) for k, v in by_type.items()}}
    c["bench_events_sse_http_200"] = bool(st == 200 and "text/event-stream" in (headers.get("content-type") or "").lower() and len(by_type.get("item", [])) > 0)
    c["bench_events_cycle_snapshot_streamed"] = False
    c["bench_events_summary_matches_items"] = False
    c["every_streamed_item_signed_valid_ed25519"] = False
    c["done_event_hr1_receipt_verified"] = False

    if by_type.get("cycle"):
        try:
            cyc = json.loads(by_type["cycle"][0]["data"])
            ev["details"]["cycle"] = {"cycle_id": cyc.get("cycle_id"), "status": cyc.get("status"), "items_scored": cyc.get("items_scored"),
                                      "suites_done": cyc.get("suites_done"), "index_suites": cyc.get("index_suites"), "rows": len(cyc.get("rows") or {}),
                                      "counts": cyc.get("counts")}
            c["bench_events_cycle_snapshot_streamed"] = bool(cyc.get("cycle_id") and isinstance(cyc.get("rows"), dict) and cyc.get("counts") is not None)
        except Exception as e:
            ev["details"]["cycle_error"] = str(e)[:120]

    items = by_type.get("item", [])
    sig_formats = {"full": 0, "legacy": 0, "legacy_replay_null": 0, "full_replay_null": 0}
    invalid = 0
    suites = set()
    cycles = set()
    item_ids = set()
    first_by_id = {}
    duplicate_records = 0
    duplicate_bad = 0
    replay_items = 0
    baseline = {}
    for e in items:
        try:
            it = json.loads(e["data"])
        except Exception:
            invalid += 1
            continue
        if it.get("cycle_id"):
            cycles.add(it["cycle_id"])
        if it.get("suite"):
            suites.add(it["suite"])
        rid = f"{it.get('cycle_id')}:{it.get('suite')}:{it.get('i')}"
        if it.get("replay") is not None:
            replay_items += 1
        if rid in first_by_id:
            duplicate_records += 1
            prev = first_by_id[rid]
            if not (it.get("replay") in ("match", "mismatch") or prev.get("replay") in ("match", "mismatch")):
                duplicate_bad += 1
        else:
            first_by_id[rid] = it
        item_ids.add(rid)
        label = verify_item(it, pub)
        if label:
            sig_formats[label] = sig_formats.get(label, 0) + 1
        else:
            invalid += 1
        # keep one example per format for evidence
        if label and label not in baseline:
            baseline[label] = {"suite": it.get("suite"), "i": it.get("i"), "cycle_id": it.get("cycle_id"), "runner": it.get("runner"), "sig": str(it.get("sig"))[:24] + "..."}
    ev["details"]["items"] = {"streamed": len(items), "unique_ids": len(item_ids), "duplicate_replay_records": duplicate_records,
                               "duplicate_bad": duplicate_bad, "replay_items": replay_items, "invalid": invalid, "sig_formats": sig_formats,
                               "suites": len(suites), "cycles": sorted(cycles), "examples": baseline}
    c["every_streamed_item_signed_valid_ed25519"] = bool(len(items) > 0 and invalid == 0 and len(suites) > 0)
    c["duplicate_ids_are_signed_replay_records"] = bool(duplicate_bad == 0 and duplicate_records == replay_items)

    if by_type.get("summary"):
        try:
            summ = json.loads(by_type["summary"][0]["data"])
            ev["details"]["summary"] = summ
            c["bench_events_summary_matches_items"] = bool(
                summ.get("items_total") == len(items) and summ.get("items_with_sig") == len(items)
                and summ.get("items_streamed_initial") == len(items) and summ.get("all") is True
            )
        except Exception as e:
            ev["details"]["summary_error"] = str(e)[:120]

    if by_type.get("done"):
        try:
            done = json.loads(by_type["done"][0]["data"])
            done_marker = raw.rfind(b"event: done")
            prefix = raw[:done_marker] if done_marker >= 0 else b""
            rr = verify_receipt(done.get("receipt"), prefix, pub, "holo-gw")
            ev["details"]["done"] = {"receipt": {k: rr.get(k) for k in ("ok", "kid", "kid_ok", "sig_len", "body_ok", "slot", "f", "reason")},
                                      "items_streamed": done.get("items_streamed"), "transcript_sha256": done.get("transcript_sha256"),
                                      "transcript_sha256_match": done.get("transcript_sha256") == hashlib.sha256(prefix).hexdigest()}
            c["done_event_hr1_receipt_verified"] = bool(rr.get("ok") and rr.get("kid_ok") and rr.get("body_ok") and int(rr.get("slot") or 0) > 0 and rr.get("f") == "holo-f/1" and done.get("items_streamed") == len(items))
        except Exception as e:
            ev["details"]["done_error"] = str(e)[:120]

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "bench_events_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all_checks_true": ev["all_checks_true"]}, indent=2))
    print(json.dumps({"http": ev["details"].get("http"), "items": {k: v for k, v in (ev["details"].get("items") or {}).items() if k != "examples"}, "done": ev["details"].get("done")}, indent=1))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
