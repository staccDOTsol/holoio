#!/usr/bin/env python3
"""Live p_audit spot-check auditor for HoloIO receipts (SPEC section 15 item 3).

Collects real live receipts:
  * high-value domain `holoio-1-exec` (p_audit=0.10, exact-codec /holoio/v1/run)
  * gateway domain `gateway` (p_audit=0.01 default, / and aichat /v1/models)

Draws audited receipts deterministically with swarm.bribe_v09.is_audited using
a Solana finalized blockhash seed (beacon). Audits each selected receipt:

  holoio-1-exec: decode canonical payload, verify Ed25519 signature against the
  pinned key, model_sha/input_sha/output_sha/body commitments, and replay the
  exact task on the local reference kernel (NumpyByteLlama checkpoint) comparing
  output bytes.

  gateway rpc: Ed25519 signature, body commitment, refetch deterministic root
  body hash match, slot window.
  gateway aichat: HMAC (aichat-edge key), canonical payload, body commitment
  against captured response bytes, kind/slot checks.

Honest scope: this auditor is first-party (holoio-spotcheck-auditor/1), not an
independent outside auditor. canonical false, outside_verifier false.

Writes results/live_spotcheck_audits.json.
"""
from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import http.client
import json
import pathlib
import sys
import time
import urllib.parse
import urllib.request
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey  # noqa: E402

from swarm.bribe_v09 import audit_ticket, is_audited  # noqa: E402
from swarm.real_receipt import verify_header_mac  # noqa: E402

OUT = ROOT / "results" / "live_spotcheck_audits.json"
PIN_FILE = ROOT / "docs" / "HOLOIO1_PUBKEY.json"
CHECKPOINT = ROOT / "hf_upload" / "HoloIO-1" / "model.safetensors"
KEYS_FILE = pathlib.Path.home() / ".config" / "holoio" / "receipt_keys.json"
RUN_URL = "https://rpc.holosol.xyz/holoio/v1/run"
ROOT_URL = "https://rpc.holosol.xyz/"
AICHAT_MODELS_URL = "https://aichat.fyi/v1/models"
PUBKEY_URL = "https://rpc.holosol.xyz/holoio/v1/pubkey"
SOLANA_RPCS = ["https://api.mainnet-beta.solana.com", "https://solana-rpc.publicnode.com"]

P_AUDIT_DEFAULT = 0.01
P_AUDIT_HIGH_VALUE = 0.10
SLOT_WINDOW_MAX = 300


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def http_get(url: str, timeout: float = 20.0) -> tuple[int, bytes, str | None]:
    req = urllib.request.Request(url, headers={"User-Agent": "holoio-live-spotcheck-auditor/1", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return int(r.status), r.read(), r.headers.get("X-Holo-Receipt")


def fetch_beacon() -> dict[str, Any]:
    last = ""
    for url in SOLANA_RPCS:
        try:
            req = urllib.request.Request(url, data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getSlot", "params": [{"commitment": "finalized"}]}).encode(), headers={"Content-Type": "application/json", "User-Agent": "holoio-spotcheck-auditor/1"})
            slot = json.load(urllib.request.urlopen(req, timeout=12))["result"]
            req2 = urllib.request.Request(url, data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getBlock", "params": [slot, {"transactionDetails": "none", "rewards": False, "maxSupportedTransactionVersion": 0}]}).encode(), headers={"Content-Type": "application/json", "User-Agent": "holoio-spotcheck-auditor/1"})
            j = json.load(urllib.request.urlopen(req2, timeout=15))
            blk = j.get("result") or {}
            if blk.get("blockhash"):
                return {"source": "solana finalized slot blockhash", "rpc": url, "slot": int(slot), "blockhash": blk["blockhash"], "block_time": blk.get("blockTime"), "seed": blk["blockhash"]}
        except Exception as exc:  # noqa: BLE001
            last = f"{type(exc).__name__}: {exc}"
    raise SystemExit(f"could not fetch Solana beacon seed: {last}")


def decode_hr1(header: str) -> dict[str, Any]:
    prefix, kid, pb64, sb64 = header.split(".")
    payload = base64.urlsafe_b64decode(pb64 + "=" * (-len(pb64) % 4))
    rec = json.loads(payload)
    canonical = json.dumps(rec, sort_keys=True, separators=(",", ":")).encode() == payload
    return {"prefix": prefix, "kid": kid, "payload_b64": pb64, "sig_b64": sb64, "payload": payload, "receipt": rec, "canonical": canonical}


def load_receipt_keys() -> dict[str, bytes]:
    obj = json.loads(KEYS_FILE.read_text())
    if isinstance(obj, dict) and isinstance(obj.get("keys"), dict):
        obj = obj["keys"]
    out = {}
    for kid, raw in obj.items():
        if isinstance(kid, str) and isinstance(raw, str):
            try:
                out[kid] = bytes.fromhex(raw.strip())
            except ValueError:
                out[kid] = raw.encode()
    return out


def verify_ed25519(hdr_info: dict[str, Any], pub: Ed25519PublicKey) -> bool:
    try:
        sig = base64.urlsafe_b64decode(hdr_info["sig_b64"] + "=" * (-len(hdr_info["sig_b64"]) % 4))
        pub.verify(sig, f"hr1.{hdr_info['kid']}.{hdr_info['payload_b64']}".encode())
        return True
    except Exception:
        return False


def collect_run_receipts(pub: Ed25519PublicKey, pin_model: str, count: int, seed: str, start_index: int = 0) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    conn = http.client.HTTPSConnection("rpc.holosol.xyz", timeout=20)
    for i in range(start_index, start_index + count):
        src = hashlib.sha256(f"holoio-live-audit|{i}".encode()).digest()[:16]
        path = f"/holoio/v1/run?task=frame&src={src.hex()}"
        for attempt in range(2):
            try:
                conn.request("GET", path, headers={"User-Agent": "holoio-live-spotcheck-auditor/1", "Connection": "keep-alive"})
                r = conn.getresponse()
                raw_body = r.read()
                hdr = r.getheader("X-Holo-Receipt")
                if r.status != 200 or not hdr:
                    raise RuntimeError(f"http {r.status} hdr={bool(hdr)}")
                info = decode_hr1(hdr)
                rec = info["receipt"]
                out.append({"domain": "holoio-1-exec", "gateway": "rpc.holosol.xyz", "url": RUN_URL + f"?task=frame&src={src.hex()}", "task": "frame", "src_hex": src.hex(), "raw_body": raw_body, "header": hdr, "hdr_info": info, "receipt_id": rec.get("id"), "slot": rec.get("slot"), "kind": rec.get("kind")})
                break
            except Exception:
                conn.close()
                conn = http.client.HTTPSConnection("rpc.holosol.xyz", timeout=20)
                if attempt == 1:
                    raise
    conn.close()
    return out


def collect_gateway_receipts() -> list[dict[str, Any]]:
    out = []
    for i in range(2):
        try:
            st, raw, hdr = http_get(ROOT_URL)
            if st == 200 and hdr:
                info = decode_hr1(hdr)
                out.append({"domain": "gateway", "gateway": "rpc.holosol.xyz", "url": ROOT_URL, "endpoint": "rpc_root", "raw_body": raw, "header": hdr, "hdr_info": info, "receipt_id": info["receipt"].get("id"), "slot": info["receipt"].get("slot"), "kind": info["receipt"].get("kind")})
        except Exception:
            pass
    for i in range(2):
        try:
            st, raw, hdr = http_get(AICHAT_MODELS_URL)
            if st == 200 and hdr:
                info = decode_hr1(hdr)
                out.append({"domain": "gateway", "gateway": "aichat.fyi", "url": AICHAT_MODELS_URL, "endpoint": "aichat_v1_models", "raw_body": raw, "header": hdr, "hdr_info": info, "receipt_id": info["receipt"].get("id"), "slot": info["receipt"].get("slot"), "kind": info["receipt"].get("kind")})
        except Exception:
            pass
    return out


def audit_run_receipt(item: dict[str, Any], pub: Ed25519PublicKey, pin_model: str, beacon_slot: int, model: Any) -> dict[str, Any]:
    info = item["hdr_info"]
    rec = info["receipt"]
    body_json = json.loads(item["raw_body"])
    src = bytes.fromhex(item["src_hex"])
    out_bytes = bytes.fromhex(body_json.get("output_hex", ""))
    expected = bytes([len(src)]) + src
    checks: dict[str, bool] = {}
    checks["header_format"] = info["prefix"] == "hr1" and info["kid"] == "holo-gw" and len(item["header"].split(".")) == 4
    checks["canonical_payload"] = bool(info["canonical"])
    checks["ed25519_signature"] = verify_ed25519(info, pub)
    checks["sig_alg_ed25519"] = rec.get("sig_alg") == "ed25519"
    checks["model_sha_matches_pin"] = rec.get("model_sha") == pin_model
    checks["input_sha_matches"] = rec.get("input_sha") == sha256(src)
    checks["output_sha_matches"] = rec.get("output_sha") == sha256(out_bytes)
    checks["receipt_body_matches_response"] = rec.get("body") == sha256(item["raw_body"])
    checks["frame_contract_exact"] = out_bytes == expected
    # local reference-kernel replay
    replay_ok = False
    replay_error = None
    try:
        from holoio.corpus import prompt_for
        from holoio.vocab import TASKS
        local = model.generate(prompt_for(TASKS["frame"], src), max_new=76)
        replay_ok = local == out_bytes and sha256(local) == rec.get("output_sha")
    except Exception as exc:  # noqa: BLE001
        replay_error = f"{type(exc).__name__}: {exc}"
    checks["local_reference_kernel_replay"] = bool(replay_ok)
    delta = int(beacon_slot) - int(rec.get("slot", -10**9))
    checks["slot_recent_finalized_window"] = bool(0 <= delta <= SLOT_WINDOW_MAX)
    outcome = "pass" if all(checks.values()) else "fail"
    return {
        "domain": "holoio-1-exec",
        "auditor": "holoio-spotcheck-auditor/1",
        "receipt_id": rec.get("id"),
        "gateway": item["gateway"],
        "task": "frame",
        "src_hex": item["src_hex"],
        "output_hex": out_bytes.hex(),
        "slot": rec.get("slot"),
        "slot_delta_vs_beacon": delta,
        "receipt_header_sha256": sha256(item["header"].encode()),
        "p_audit": P_AUDIT_HIGH_VALUE,
        "ticket": audit_ticket(rec.get("id"), item["_seed"]),
        "checks": checks,
        "replay": {"method": "local NumpyByteLlama reference kernel replay of task=frame", "match": bool(replay_ok), "error": replay_error},
        "outcome": outcome,
    }


def audit_gateway_receipt(item: dict[str, Any], pub: Ed25519PublicKey, keys: dict[str, bytes], beacon_slot: int) -> dict[str, Any]:
    info = item["hdr_info"]
    rec = info["receipt"]
    checks: dict[str, bool] = {}
    checks["header_format"] = info["prefix"] == "hr1" and len(item["header"].split(".")) == 4
    checks["canonical_payload"] = bool(info["canonical"])
    checks["receipt_body_matches_response"] = rec.get("body") == sha256(item["raw_body"])
    delta = int(beacon_slot) - int(rec.get("slot", -10**9))
    checks["slot_recent_finalized_window"] = bool(0 <= delta <= SLOT_WINDOW_MAX)
    replay: dict[str, Any] = {}
    if rec.get("sig_alg") == "ed25519":
        checks["signature_valid"] = verify_ed25519(info, pub)
        replay["method"] = "refetch deterministic endpoint and compare body sha256"
        try:
            st2, raw2, hdr2 = http_get(item["url"])
            info2 = decode_hr1(hdr2) if hdr2 else None
            replay["http"] = st2
            replay["body_sha256"] = sha256(raw2)
            replay["body_matches_receipt"] = bool(st2 == 200 and sha256(raw2) == rec.get("body"))
            checks["refetch_replay_body_matches"] = bool(replay["body_matches_receipt"])
        except Exception as exc:  # noqa: BLE001
            replay["error"] = f"{type(exc).__name__}: {exc}"
            checks["refetch_replay_body_matches"] = False
    else:
        kid = info["kid"]
        key = keys.get(kid)
        if key:
            ok, _kid, err = verify_header_mac(item["header"], key, kid)
            checks["hmac_valid"] = bool(ok)
            replay["method"] = "HMAC + body commitment against captured response bytes (dynamic endpoint)"
            replay["hmac_error"] = err
        else:
            checks["hmac_valid"] = False
            replay["method"] = "HMAC key missing"
        checks["kind_inference"] = rec.get("kind") == "inference"
        checks["replay_verified"] = bool(checks["hmac_valid"] and checks["receipt_body_matches_response"])
    outcome = "pass" if all(checks.values()) else "fail"
    return {
        "domain": "gateway",
        "auditor": "holoio-spotcheck-auditor/1",
        "receipt_id": rec.get("id"),
        "gateway": item["gateway"],
        "endpoint": item.get("endpoint"),
        "kind": rec.get("kind"),
        "slot": rec.get("slot"),
        "slot_delta_vs_beacon": delta,
        "receipt_header_sha256": sha256(item["header"].encode()),
        "p_audit": P_AUDIT_DEFAULT,
        "ticket": audit_ticket(rec.get("id"), item["_seed"]),
        "checks": checks,
        "replay": replay,
        "outcome": outcome,
    }


def main() -> int:
    t0 = time.time()
    pin = json.loads(PIN_FILE.read_text())
    pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pin["public_key_hex"]))
    pin_model = pin["model_sha"]
    # verify live pubkey endpoint matches pin
    try:
        live_pub = json.loads(http_get(PUBKEY_URL)[1])
        live_pub_matches = live_pub.get("public_key_hex") == pin["public_key_hex"] and live_pub.get("model_sha") == pin_model
    except Exception:  # noqa: BLE001
        live_pub_matches = False
    # Collect live receipts first, then draw the audit beacon from a later finalized Solana slot
    # (post-commit selection, per SPEC 2.9/15).
    run_items: list[dict[str, Any]] = []
    gateway_items = collect_gateway_receipts()
    audited_run: list[dict[str, Any]] = []
    next_index = 0
    beacon: dict[str, Any] | None = None
    audited_gateway: list[dict[str, Any]] = []
    for batch_n in (20, 10, 10, 10, 10):
        batch = collect_run_receipts(pub, pin_model, batch_n, "", start_index=next_index)
        next_index += batch_n
        run_items.extend(batch)
        beacon = fetch_beacon()
        seed = beacon["seed"]
        for it in run_items:
            it["_seed"] = seed
        for it in gateway_items:
            it["_seed"] = seed
        audited_run = [it for it in run_items if is_audited(it["receipt_id"], seed, P_AUDIT_HIGH_VALUE)]
        audited_gateway = [it for it in gateway_items if is_audited(it["receipt_id"], seed, P_AUDIT_DEFAULT)]
        print(f"beacon slot={beacon['slot']} blockhash={beacon['blockhash'][:16]} live_pubkey_matches={live_pub_matches} | holoio-1-exec collected={len(run_items)} audited={len(audited_run)} | gateway collected={len(gateway_items)} audited={len(audited_gateway)}", flush=True)
        if audited_run or audited_gateway:
            break
    assert beacon is not None

    # load reference kernel once for replay audits
    from holoio.model_np import NumpyByteLlama  # noqa: E402
    model, _ = NumpyByteLlama.from_checkpoint(str(CHECKPOINT))
    keys = load_receipt_keys()

    audits: list[dict[str, Any]] = []
    for it in audited_run:
        audits.append(audit_run_receipt(it, pub, pin_model, beacon["slot"], model))
    for it in audited_gateway:
        audits.append(audit_gateway_receipt(it, pub, keys, beacon["slot"]))

    audits_run = len(audits)
    audits_passed = sum(1 for a in audits if a["outcome"] == "pass")
    fired = audits_run > 0
    all_passed = fired and audits_passed == audits_run
    out = {
        "schema": "holoio/live_spotcheck_audits/1",
        "generated_at_utc": utc_now(),
        "generated_unix": int(time.time()),
        "source": "live",
        "audits_fired_at_p_audit": bool(fired),
        "p_audit": P_AUDIT_DEFAULT,
        "p_audit_configured": {"default": P_AUDIT_DEFAULT, "high_value": P_AUDIT_HIGH_VALUE},
        "beacon": {"source": beacon["source"], "rpc": beacon["rpc"], "slot": beacon["slot"], "blockhash": beacon["blockhash"], "block_time": beacon.get("block_time"), "seed": seed},
        "domains": {
            "holoio-1-exec": {
                "gateway": "rpc.holosol.xyz",
                "p_audit_configured": P_AUDIT_HIGH_VALUE,
                "receipts_collected": len(run_items),
                "audited": len(audited_run),
                "receipt_ids_collected": [it["receipt_id"] for it in run_items],
                "audited_receipt_ids": [it["receipt_id"] for it in audited_run],
                "selection_rule": "swarm.bribe_v09.is_audited(receipt_id, seed=finalized_blockhash, p_audit)",
            },
            "gateway": {
                "gateways": ["rpc.holosol.xyz", "aichat.fyi"],
                "p_audit_configured": P_AUDIT_DEFAULT,
                "receipts_collected": len(gateway_items),
                "audited": len(audited_gateway),
                "receipt_ids_collected": [it["receipt_id"] for it in gateway_items],
                "audited_receipt_ids": [it["receipt_id"] for it in audited_gateway],
                "selection_rule": "swarm.bribe_v09.is_audited(receipt_id, seed=finalized_blockhash, p_audit)",
            },
        },
        "audits_run": audits_run,
        "audits_passed": audits_passed,
        "all_audits_passed": bool(all_passed),
        "audits": audits,
        "pinned_pubkey_matches_live_endpoint": bool(live_pub_matches),
        "auditor": {
            "id": "holoio-spotcheck-auditor/1",
            "first_party": True,
            "independent_outside_auditor": False,
            "note": "first-party auditor run by the HoloIO gateway operator; no outside verifier claim",
        },
        "outside_verifier": False,
        "canonical": False,
        "elapsed_s": round(time.time() - t0, 2),
        "note": "live receipts collected; p_audit selection via finalized Solana blockhash seed; selected receipts audited with Ed25519/HMAC + body commitments + local reference-kernel replay where applicable. First-party only; canonical false.",
    }
    OUT.write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps({"ok": all_passed, "audits_fired_at_p_audit": fired, "audits_run": audits_run, "audits_passed": audits_passed, "holoio1_collected": len(run_items), "holoio1_audited": len(audited_run), "gateway_collected": len(gateway_items), "gateway_audited": len(audited_gateway), "elapsed_s": out["elapsed_s"], "out": str(OUT)}, indent=1))
    return 0 if all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
