#!/usr/bin/env python3
"""Live probe for the real signed three-field X-Holo-Receipt.

GETs ``https://aichat.fyi/v1/models`` and ``https://rpc.holosol.xyz/``,
parses ``X-Holo-Receipt`` with the w41 hr1 codec, fails on the temporary
timestamp+random header (``holoio.v1.<ms>.<seq>.<hex>``), validates
payment / verification / slot / f / body hash and (when a verification key
is configured) verifies the HMAC with constant-time compare.  It then
re-fetches each endpoint and confirms the deterministic body commitment
matches.  Writes ``results/receipt_probe.json`` and exits nonzero until a
real signed replayable receipt is live and verifiable on both gateways.

Key sources (first match wins per endpoint):
  * env ``HOLO_RECEIPT_KEY`` / ``HOLO_RECEIPT_KEY_HEX`` (hex or base64),
    optional key id env ``HOLO_RECEIPT_KEY_ID`` (if unset, the key applies
    to the key id carried by the header)
  * env ``HOLO_RECEIPT_KEYS`` JSON object ``{key_id: hex_or_base64}``
  * ``~/.config/holoio/receipt_keys.json`` (``{key_id: hex}`` or
    ``{"keys": {key_id: hex}}``)
  * ``~/.config/holoio/real_receipt_keys.json``

Run:
    /Users/stacc/holoio/.venv/bin/python scripts/verify_real_receipt.py
"""

from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.real_receipt import (  # noqa: E402
    F_VERSION,
    HEADER_NAME,
    MAX_HEADER_BYTES,
    RECEIPT_VERSION,
    ReceiptError,
    decode_receipt,
    inspect_header,
    looks_like_temp_header,
    validate_payment,
    validate_receipt,
    validate_verification,
    verify_header_mac,
)

ENDPOINTS = [
    ("aichat_v1_models", "https://aichat.fyi/v1/models", "inference"),
    ("holo_gw_root", "https://rpc.holosol.xyz/", "rpc"),
]
USER_AGENT = "holoio-real-receipt-probe/1"
TIMEOUT_SEC = 15
_HEX_RE = re.compile(r"^[0-9a-fA-F]+$")


def _decode_key_material(raw: Any) -> Optional[bytes]:
    if raw is None:
        return None
    if isinstance(raw, (bytes, bytearray)):
        return bytes(raw) if len(raw) >= 8 else None
    text = str(raw).strip()
    if not text:
        return None
    # hex (preferred)
    if len(text) % 2 == 0 and _HEX_RE.match(text):
        try:
            key = bytes.fromhex(text)
            if len(key) >= 8:
                return key
        except ValueError:
            pass
    # base64 / base64url
    try:
        padded = text + "=" * (-len(text) % 4)
        key = base64.urlsafe_b64decode(padded.encode("ascii"))
        if len(key) >= 8:
            return key
    except Exception:
        pass
    # last resort raw utf-8 key (>=8 bytes)
    raw_bytes = text.encode("utf-8")
    return raw_bytes if len(raw_bytes) >= 8 else None


def _collect_keys() -> Tuple[Dict[str, bytes], Optional[bytes], Optional[str], list]:
    """Return (keys_by_id, wildcard_key, expected_key_id, sources_used)."""
    keys: Dict[str, bytes] = {}
    wildcard: Optional[bytes] = None
    expected_kid: Optional[str] = os.environ.get("HOLO_RECEIPT_KEY_ID") or None
    sources: list = []

    # env single key
    for env_name in ("HOLO_RECEIPT_KEY", "HOLO_RECEIPT_KEY_HEX"):
        raw = os.environ.get(env_name)
        if raw:
            key = _decode_key_material(raw)
            if key is not None:
                if expected_kid:
                    keys[expected_kid] = key
                else:
                    wildcard = key
                sources.append(f"env:{env_name}")
                break

    # env JSON mapping
    raw_map = os.environ.get("HOLO_RECEIPT_KEYS")
    if raw_map:
        try:
            obj = json.loads(raw_map)
            if isinstance(obj, dict):
                for kid, val in obj.items():
                    key = _decode_key_material(val)
                    if key is not None and isinstance(kid, str):
                        keys[kid] = key
                sources.append("env:HOLO_RECEIPT_KEYS")
        except Exception:
            pass

    # config files
    for path in (
        Path.home() / ".config" / "holoio" / "receipt_keys.json",
        Path.home() / ".config" / "holoio" / "real_receipt_keys.json",
    ):
        try:
            if not path.exists():
                continue
            obj = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(obj, dict) and isinstance(obj.get("keys"), dict):
                obj = obj["keys"]
            if isinstance(obj, dict):
                added = 0
                for kid, val in obj.items():
                    if not isinstance(kid, str):
                        continue
                    key = _decode_key_material(val)
                    if key is not None:
                        keys.setdefault(kid, key)
                        added += 1
                if added:
                    sources.append(str(path))
        except Exception:
            continue
    return keys, wildcard, expected_kid, sources


def _fetch(url: str) -> Dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, */*",
            "Cache-Control": "no-cache",
        },
        method="GET",
    )
    out: Dict[str, Any] = {
        "url": url,
        "reachable": False,
        "http": None,
        "headers": {},
        "body": b"",
        "body_sha256": None,
        "error": None,
    }
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
            body = resp.read()
            out.update(
                reachable=True,
                http=int(getattr(resp, "status", resp.getcode())),
                headers={str(k).lower(): str(v) for k, v in resp.headers.items()},
                body=body,
                body_sha256=hashlib.sha256(body).hexdigest(),
            )
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read()
        except Exception:
            body = b""
        out.update(
            reachable=True,
            http=int(exc.code),
            headers={str(k).lower(): str(v) for k, v in (exc.headers or {}).items()},
            body=body,
            body_sha256=hashlib.sha256(body).hexdigest(),
            error=f"HTTP {exc.code}",
        )
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def _probe_endpoint(
    url: str,
    expected_kind: str,
    keys_by_id: Dict[str, bytes],
    wildcard_key: Optional[bytes],
    expected_kid: Optional[str],
) -> Dict[str, Any]:
    rec: Dict[str, Any] = {
        "url": url,
        "expected_kind": expected_kind,
        "http": None,
        "reachable": False,
        "header_name": HEADER_NAME,
        "header_present": False,
        "header_bytes": None,
        "header_size_ok": False,
        "temp_timestamp_random_header": False,
        "hr1_format": False,
        "canonical_payload": False,
        "schema_valid": False,
        "payment_valid": False,
        "verification_valid": False,
        "slot_valid": False,
        "f_valid": False,
        "kind_valid": False,
        "body_commitment_matches": False,
        "mac_verified": False,
        "mac_error": None,
        "key_id_used": None,
        "receipt": None,
        "header_value": None,
        "body_sha256": None,
        "replay": {
            "attempted": False,
            "http": None,
            "reachable": False,
            "body_sha256": None,
            "matches_receipt_body": False,
            "error": None,
        },
        "checks": {},
        "ok": False,
        "error": None,
    }
    first = _fetch(url)
    rec["reachable"] = first["reachable"]
    rec["http"] = first["http"]
    rec["body_sha256"] = first["body_sha256"]
    if first["error"] and not first["reachable"]:
        rec["error"] = first["error"]
    header_val = first["headers"].get("x-holo-receipt")
    rec["header_present"] = header_val is not None
    if header_val is None:
        rec["error"] = rec["error"] or "X-Holo-Receipt header absent"
    else:
        rec["header_value"] = header_val
        rec["header_bytes"] = len(header_val.encode("utf-8", "ignore"))
        rec["header_size_ok"] = rec["header_bytes"] <= MAX_HEADER_BYTES
        if looks_like_temp_header(header_val):
            rec["temp_timestamp_random_header"] = True
            rec["error"] = (
                "temporary timestamp+random header is NOT a receipt "
                "(no slot/manifest/f/body/MAC; not replayable)"
            )
        elif not header_val.startswith("hr1."):
            rec["error"] = (
                "not hr1.<key_id>.<payload_b64>.<mac_b64> "
                "(unknown or temporary header format; not a signed receipt)"
            )
        else:
            rec["hr1_format"] = True
            try:
                info = inspect_header(header_val)
                receipt = info["receipt"]
                rec["canonical_payload"] = info["canonical"]
                rec["key_id_used"] = info["key_id"]
                rec["receipt"] = receipt
                # explicit field checks (schema validator already enforces each)
                try:
                    validate_receipt(receipt)
                    rec["schema_valid"] = True
                    rec["payment_valid"] = validate_payment(receipt["payment"]) == receipt["payment"]
                    rec["verification_valid"] = validate_verification(receipt["verification"]) == receipt["verification"]
                    slot = receipt["slot"]
                    rec["slot_valid"] = isinstance(slot, int) and not isinstance(slot, bool) and slot >= 0
                    rec["f_valid"] = isinstance(receipt["f"], str) and re.match(r"^holo-f/[0-9]+$", receipt["f"]) is not None
                    rec["kind_valid"] = receipt["kind"] == expected_kind
                    rec["body_commitment_matches"] = receipt["body"] == first["body_sha256"]
                except ReceiptError as exc:
                    rec["error"] = f"schema validation failed: {exc}"

                # HMAC verification (key id bound)
                kid = info["key_id"]
                if expected_kid and kid != expected_kid:
                    rec["mac_error"] = f"key id {kid!r} does not match configured {expected_kid!r}"
                else:
                    key = keys_by_id.get(kid)
                    if key is None:
                        key = wildcard_key
                    if key is None:
                        rec["mac_error"] = (
                            "no verification key configured for key id "
                            f"{kid!r} (set HOLO_RECEIPT_KEY / ~/.config/holoio/receipt_keys.json)"
                        )
                    else:
                        ok_mac, _kid, merr = verify_header_mac(header_val, key, kid)
                        rec["mac_verified"] = bool(ok_mac)
                        rec["mac_error"] = merr
                        if ok_mac:
                            try:
                                decoded = decode_receipt(header_val, key, kid)
                                rec["receipt"] = decoded
                            except ReceiptError as exc:
                                rec["mac_verified"] = False
                                rec["mac_error"] = str(exc)
            except ReceiptError as exc:
                rec["error"] = str(exc)

    # Replay: re-fetch same deterministic endpoint and compare body commitment
    if rec["receipt"] is not None:
        second = _fetch(url)
        replay = rec["replay"]
        replay["attempted"] = True
        replay["reachable"] = second["reachable"]
        replay["http"] = second["http"]
        replay["body_sha256"] = second["body_sha256"]
        replay["error"] = second["error"]
        replay["matches_receipt_body"] = (
            second["reachable"]
            and second["http"] == 200
            and second["body_sha256"] == rec["receipt"]["body"]
        )
        if not replay["matches_receipt_body"]:
            rec["error"] = rec["error"] or "replay body commitment mismatch"

    checks = {
        "reachable": bool(rec["reachable"]),
        "http_200": rec["http"] == 200,
        "header_present": bool(rec["header_present"]),
        "not_temp_timestamp_random": bool(rec["header_present"] and not rec["temp_timestamp_random_header"]),
        "hr1_format": bool(rec["hr1_format"]),
        "header_size_le_1024": bool(rec["header_size_ok"]),
        "canonical_payload": bool(rec["canonical_payload"]),
        "schema_valid": bool(rec["schema_valid"]),
        "payment_valid": bool(rec["payment_valid"]),
        "verification_valid": bool(rec["verification_valid"]),
        "slot_valid_finalized_nonneg": bool(rec["slot_valid"]),
        "f_version_valid": bool(rec["f_valid"]),
        "kind_valid": bool(rec["kind_valid"]),
        "body_commitment_matches_response": bool(rec["body_commitment_matches"]),
        "mac_verified": bool(rec["mac_verified"]),
        "replay_body_matches": bool(rec["replay"]["matches_receipt_body"]),
    }
    rec["checks"] = checks
    rec["ok"] = all(checks.values())
    return rec


def main() -> Dict[str, Any]:
    keys_by_id, wildcard_key, expected_kid, sources = _collect_keys()
    endpoints: Dict[str, Any] = {}
    for name, url, expected_kind in ENDPOINTS:
        endpoints[name] = _probe_endpoint(
            url, expected_kind, keys_by_id, wildcard_key, expected_kid
        )

    aggregate = {
        "both_reachable": all(e["reachable"] for e in endpoints.values()),
        "both_have_x_holo_receipt": all(e["header_present"] for e in endpoints.values()),
        "no_temp_timestamp_random_header": all(
            not e["temp_timestamp_random_header"] for e in endpoints.values()
        ),
        "both_real_hr1_signed_fields": all(
            e["hr1_format"] and e["schema_valid"] and e["payment_valid"]
            and e["verification_valid"] and e["slot_valid"] and e["f_valid"]
            for e in endpoints.values()
        ),
        "both_body_commitment_matches": all(
            e["body_commitment_matches"] for e in endpoints.values()
        ),
        "both_mac_verified": all(e["mac_verified"] for e in endpoints.values()),
        "both_replay_body_matches": all(
            e["replay"]["matches_receipt_body"] for e in endpoints.values()
        ),
        "both_ok": all(e["ok"] for e in endpoints.values()),
    }
    all_checks_pass = all(aggregate.values())
    evidence: Dict[str, Any] = {
        "worker": "w41_real_receipt",
        "probe": "scripts/verify_real_receipt.py",
        "generated_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "codec": {
            "header_name": HEADER_NAME,
            "format": "hr1.<key_id>.<base64url(canonical-json receipt)>.<base64url(HMAC-SHA256)>",
            "receipt_version": RECEIPT_VERSION,
            "f_version": F_VERSION,
            "max_header_bytes": MAX_HEADER_BYTES,
            "required_fields": ["v", "kind", "id", "slot", "f", "body", "payment", "verification"],
            "optional_fields": ["manifest", "manifest_sha256", "manifest_hash", "seed", "trace_root"],
        },
        "key_sources": sources,
        "keys_configured": bool(keys_by_id or wildcard_key),
        "expected_key_id": expected_kid,
        "endpoints": endpoints,
        "checks": aggregate,
        "all_checks_pass": all_checks_pass,
        "real_receipt_live": all_checks_pass,
        "status": "LIVE_REAL_RECEIPT" if all_checks_pass else "NOT_LIVE_OR_UNVERIFIED",
        "honest_status": (
            "Both live gateways returned verifiable signed hr1 receipts with matching "
            "body commitments and replayable deterministic bodies."
            if all_checks_pass
            else "Real signed replayable receipt is NOT confirmed live on both gateways. "
            "Until the holo-gw and aichat Worker patches are deployed (and a verification "
            "key is configured for this probe), exit code is nonzero."
        ),
    }
    return evidence


if __name__ == "__main__":
    evidence = main()
    out = ROOT / "results" / "receipt_probe.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {out}")
    for name, rec in evidence["endpoints"].items():
        failed = [k for k, v in rec["checks"].items() if not v]
        print(
            f"{name}: ok={rec['ok']} http={rec['http']} "
            f"header_present={rec['header_present']} temp={rec['temp_timestamp_random_header']} "
            f"mac={rec['mac_verified']} replay={rec['replay']['matches_receipt_body']} "
            f"{'failed=' + ','.join(failed) if failed else ''}"
        )
    print(
        f"checks: {sum(1 for v in evidence['checks'].values() if v)}/{len(evidence['checks'])} pass"
    )
    print(f"status: {evidence['status']}")
    if not evidence["all_checks_pass"]:
        sys.exit(1)
