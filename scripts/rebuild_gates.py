"""REBUILD v0.2 gated-order checker.

A step counts as PASS only when its named check (tests + machine-readable
evidence) is actually green — not when a worker exits or writes RESULT.md.
Step N is BLOCKED unless step N-1 PASSed. Emits results/rebuild_gates.json.
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORK = pathlib.Path("/Users/stacc/holoio-swarm/workers")
PY = "/Users/stacc/holoio/.venv/bin/python"
OUT = ROOT / "results" / "rebuild_gates.json"

# (step, name, worker, test_cmd, json_checks)
# json_checks: list of (relative path, extractor description) handled below
STEPS = [
    (1, "X-Holo-Receipt header on aichat + holo-gw (manifest /v1/models)", "w20_receipt_headers",
     [PY, "-m", "unittest", "tests.test_gateway_receipt", "-v"],
     ("results/gateway_receipt_demo.json", "checks")),
    (2, "holes: SPEC v0.22 any-transport holo/cairn/1 over holo-gw + second transport, two anchorers (old qwencoin-graph gate2 retired)", "w25_graph_vouch_stake",
     [PY, "-m", "unittest", "tests.test_graph_bus", "-v"],
     ("results/graph_bus_demo.json", "checks")),
    (3, "Anchor timer on chi-1 (1-min merkle root memo)", "w21_anchor_timer",
     [PY, "-m", "unittest", "tests.test_anchor_clock", "-v"],
     ("results/anchor_clock_sim.json", "all_checks")),
    (4, "FTL verify simulate-as-verify (first real measurement); gate = five SPEC 10 first-test checks", "w22_ftl_verify",
     [PY, "-m", "unittest", "tests.test_ftl_verify", "-v"],
     ("results/ftl_verify_sim.json", "all_checks")),
    (5, "Manifest-driven /v1/models (Arrow over manifest(S))", "w20_receipt_headers",
     [PY, "-m", "unittest", "tests.test_gateway_receipt", "-v"],
     ("results/gateway_receipt_demo.json", "checks")),
    (6, "qwencoin expert_hash: cost measurement at 10 vs 100 experts first; header rule only if scales", "w24_expert_hash_header",
     [PY, "-m", "unittest", "tests.test_pow_cost", "-v"],
     ("results/pow_cost_measurement.json", "checks")),
    (7, "hfindex intake: Arrow fingerprint + signed claim cairns (unparked)", "w23_hfindex_intake",
     [PY, "-m", "unittest", "tests.test_hfindex_intake", "-v"],
     ("results/hfindex_sim.json", "all_checks")),
]




def decode_hr1_receipt(value):
    """Decode an hr1 w20-style X-Holo-Receipt header. Returns (receipt_dict, error)."""
    import base64, json as _json, re
    if not isinstance(value, str) or not value.startswith("hr1."):
        return None, "not hr1.<key_id>.<payload_b64>.<mac_b64> (got timestamp+random or unknown format)"
    parts = value.split(".")
    if len(parts) != 4:
        return None, "hr1 must have exactly 4 dot-separated parts"
    _p, key_id, payload_b64, mac_b64 = parts
    if not re.match(r"^[A-Za-z0-9_-]{1,32}$", key_id) or not mac_b64:
        return None, "bad key_id or mac"
    try:
        pad = "=" * (-len(payload_b64) % 4)
        raw = base64.urlsafe_b64decode(payload_b64 + pad)
        obj = _json.loads(raw.decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        return None, f"payload decode failed: {type(e).__name__}"
    if not isinstance(obj, dict):
        return None, "payload is not an object"
    # canonical JSON check (sorted keys, tight separators, UTF-8)
    canon = _json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    if canon != raw:
        return None, "payload is not canonical JSON"
    required = {"v", "kind", "id", "slot", "f", "body", "payment", "verification"}
    missing = sorted(required - set(obj))
    if missing:
        return None, f"missing receipt fields: {missing}"
    if obj.get("v") != "holo/receipt/1":
        return None, f"bad receipt version {obj.get('v')!r}"
    if obj.get("kind") not in ("inference", "rpc"):
        return None, "bad kind"
    if not isinstance(obj.get("slot"), int) or isinstance(obj.get("slot"), bool) or obj["slot"] < 0:
        return None, "slot must be a non-negative finalized integer"
    if not isinstance(obj.get("f"), str) or not re.match(r"^holo-f/[0-9]+$", obj["f"]):
        return None, "bad f version"
    if not isinstance(obj.get("body"), str) or not re.match(r"^[0-9a-f]{64}$", obj["body"]):
        return None, "body must be sha256 hex"
    if obj.get("payment") is not None and not isinstance(obj.get("payment"), dict):
        return None, "payment must be null or object"
    ver = obj.get("verification")
    if not isinstance(ver, dict) or set(ver) != {"status", "ref"} or ver.get("status") not in ("unverified", "pending", "verified", "failed"):
        return None, "verification must be {status,ref}"
    if ver["status"] == "unverified":
        if ver["ref"] is not None:
            return None, "unverified verification ref must be null"
    elif not isinstance(ver["ref"], str) or not ver["ref"]:
        return None, "verification ref required when status != unverified"
    if "manifest" in obj and obj["manifest"] is not None and not isinstance(obj["manifest"], (str, dict)):
        return None, "manifest must be string or object"
    return obj, None


def verify_hr1_mac(value, keys):
    """Verify HMAC-SHA256 of an hr1 header against {key_id: hex_key}. Returns (ok, key_id, err)."""
    import base64, hashlib, hmac
    try:
        parts = value.split(".")
        if len(parts) != 4 or parts[0] != "hr1":
            return False, None, "not hr1"
        kid = parts[1]
        if kid not in keys:
            return False, kid, f"unknown key id {kid!r}"
        key = bytes.fromhex(keys[kid])
        mac_b64 = parts[3]
        pad = "=" * (-len(mac_b64) % 4)
        got = base64.urlsafe_b64decode(mac_b64 + pad)
        exp = hmac.new(key, f"hr1.{kid}.{parts[2]}".encode("ascii"), hashlib.sha256).digest()
        return hmac.compare_digest(got, exp), kid, (None if hmac.compare_digest(got, exp) else "HMAC mismatch")
    except Exception as e:  # noqa: BLE001
        return False, None, f"{type(e).__name__}: {e}"


def verify_hr1_signature(value, hmac_keys, ed_keys):
    """Verify hr1 signature: Ed25519 (sig_alg=ed25519) via public key map, else HMAC-SHA256."""
    import base64, hashlib, hmac, json
    try:
        parts = value.split(".")
        if len(parts) != 4 or parts[0] != "hr1":
            return False, None, "not hr1"
        kid = parts[1]
        payload = base64.urlsafe_b64decode(parts[2] + "=" * (-len(parts[2]) % 4))
        sig = base64.urlsafe_b64decode(parts[3] + "=" * (-len(parts[3]) % 4))
        obj = json.loads(payload)
        signing_input = f"hr1.{kid}.{parts[2]}".encode("ascii")
        if obj.get("sig_alg") == "ed25519":
            if kid not in ed_keys:
                return False, kid, f"unknown ed25519 key id {kid!r}"
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(ed_keys[kid])).verify(sig, signing_input)
            return True, kid, None
        # legacy HMAC path (aichat-edge, out of scope for Gate 1)
        if kid not in hmac_keys:
            return False, kid, f"unknown hmac key id {kid!r}"
        exp = hmac.new(bytes.fromhex(hmac_keys[kid]), signing_input, hashlib.sha256).digest()
        ok = hmac.compare_digest(sig, exp)
        return ok, kid, (None if ok else "HMAC mismatch")
    except Exception as e:  # noqa: BLE001
        return False, None, f"{type(e).__name__}: {e}"


def _reference_exact(task, src):
    """Local reference kernel for HoloIO-1 exact-codec tasks (matches HoloIO-1 corpus.target_for)."""
    if task == "echo": return src
    if task == "frame": return bytes([len(src)]) + src
    if task == "ack":
        seq = int.from_bytes(src[:4], "big")
        return ((seq + 1) % (2**32)).to_bytes(4, "big") + src[4:6] + b"\x12\x18"
    if task == "tracker": return b"d8:intervali1800e5:peers6:" + src + b"e"
    if task == "bt_hs": return b"\x13BitTorrent protocol" + b"\x00" * 8 + src
    if task == "bt_msg": return len(bytes([src[0]]) + src[1:]).to_bytes(4, "big") + src
    if task == "dns_q": return b"".join(bytes([len(l)]) + l for l in src.split(b".")) + b"\x00"
    if task == "http_req": return b"GET " + src + b" HTTP/1.0\r\nHost: holoio.local\r\nUser-Agent: holoio-1\r\n\r\n"
    if task == "http_resp": return b"HTTP/1.0 200 OK\r\nServer: holoio\r\nContent-Type: application/octet-stream\r\n\r\n" + src
    if task == "bt_ext": return b"d1:md11:ut_metadatai1ee1:p20:" + src + b"e"
    raise ValueError(task)


def _holosol_rpc(method, params):
    import json, os, pathlib, urllib.request
    tok = os.environ.get("HOLOSOL_API_KEY", "").strip()
    if not tok:
        kp = pathlib.Path.home() / ".config" / "holosol" / "fleet-token"
        tok = kp.read_text().strip() if kp.exists() else ""
    if not tok:
        raise RuntimeError("holosol RPC token unavailable")
    req = urllib.request.Request("https://rpc.holosol.xyz/", data=json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params}).encode(), headers={"Content-Type":"application/json","x-api-key":tok,"User-Agent":"holoio-gate/1.2"})
    with urllib.request.urlopen(req, timeout=15) as r:
        j = json.load(r)
    if "result" not in j: raise RuntimeError(f"holosol rpc {method}: {j}")
    return j["result"]


def _public_rpc(method, params):
    import json, time, urllib.request
    last = None
    for url in ["https://solana-rpc.publicnode.com", "https://api.mainnet-beta.solana.com"]:
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, data=json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params}).encode(), headers={"Content-Type":"application/json","User-Agent":"holoio-gate/1.2"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    j = json.load(r)
                if "result" in j: return j["result"]
                last = j
            except Exception as ex:
                last = ex
                time.sleep(0.4 * (attempt + 1))
    raise RuntimeError(f"independent solana rpc {method} failed: {last}")


def _holoio1_endpoint_check():
    """SPEC v0.23 Gate 1: HoloIO-1 endpoint, key read from Solana pin memo via two RPC witnesses, model/input/output sha, reference replay."""
    import hashlib, json, urllib.request
    out = {"url": "https://rpc.holosol.xyz/holoio/v1/run", "checks": {}, "tasks": {}}
    try:
        st, hdrs, pub_body, _ = _fetch_url("https://rpc.holosol.xyz/holoio/v1/pubkey")
        pub = json.loads(pub_body)
        out["pubkey"] = pub
        kp = ROOT / "docs" / "HOLOIO1_PUBKEY.json"
        pinned_doc = json.loads(kp.read_text()) if kp.exists() else {}
        out["pin_doc"] = {"solana_pin_memo_tx": pinned_doc.get("solana_pin_memo_tx"), "public_key_hex": pinned_doc.get("public_key_hex")}
        pin_sig = pinned_doc.get("solana_pin_memo_tx")
        B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
        def _b58d(txt):
            n = 0
            for ch in txt: n = n * 58 + B58.index(ch)
            raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
            return b"\x00" * (len(txt) - len(txt.lstrip("1"))) + raw
        def _memos(tx):
            keys = tx["transaction"]["message"]["accountKeys"]
            memo_prog = "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"
            return [ _b58d(ins["data"]).decode("utf-8", "replace") for ins in tx["transaction"]["message"]["instructions"] if keys[ins["programIdIndex"]] == memo_prog ]
        pin_ok = False; pin_err = None; memo_key = None; memo_model = None
        try:
            params = [pin_sig, {"encoding":"json","maxSupportedTransactionVersion":0,"commitment":"finalized"}]
            tx_h = _holosol_rpc("getTransaction", params); tx_p = _public_rpc("getTransaction", params)
            if tx_h and tx_p and tx_h.get("meta", {}).get("err") is None and tx_p.get("meta", {}).get("err") is None:
                mh = _memos(tx_h); mp = _memos(tx_p)
                same_slot = tx_h.get("slot") == tx_p.get("slot")
                same_memo = mh == mp
                prefix = "holoio1-ed25519-pubkey:"
                m = next((x for x in mh if x.startswith(prefix)), None)
                if m and same_slot and same_memo:
                    parts = m.split(":")
                    memo_key = parts[1]
                    memo_model = parts[parts.index("model_sha")+1] if "model_sha" in parts else None
                    pin_ok = bool(len(memo_key) == 64 and len(memo_model or "") == 64 and all(c in "0123456789abcdef" for c in memo_key))
                out["pin_memo_onchain"] = {"tx": pin_sig, "slot_holosol": tx_h.get("slot"), "slot_public": tx_p.get("slot"), "rpc_agree_slot": same_slot, "rpc_agree_memo": same_memo, "memo_key": memo_key, "memo_model_sha": memo_model}
            else:
                pin_err = "tx not found/failed on one witness"
        except Exception as pe:
            pin_err = f"{type(pe).__name__}: {pe}"
        if pin_err: out["pin_memo_error"] = pin_err
        ed_keys = {pinned_doc.get("key_id", "holo-gw"): memo_key} if memo_key else {}
        out["local_pubkey_matches_memo"] = bool(memo_key and pinned_doc.get("public_key_hex") == memo_key)
        out["pin_memo_tx"] = pin_sig
        out["checks"]["pubkey_ed25519_pinned_and_endpoint_matches"] = bool(pub.get("alg") == "ed25519" and memo_key and pub.get("public_key_hex") == memo_key and pub.get("model_sha") == memo_model and out["local_pubkey_matches_memo"])
        out["checks"]["pubkey_pin_memo_posted"] = bool(pin_sig)
        out["checks"]["pubkey_pin_memo_confirmed_on_solana"] = bool(pin_ok)
        tasks = [("ack", "010203040506"), ("echo", "000102030405060708090a0b0c0d0e0f"), ("frame", "aabbccddeeff0011"), ("dns_q", "6578616d706c652e636f6d")]
        all_ok = True
        for task, src_hex in tasks:
            rec = {"task": task, "ok": False}
            try:
                src = bytes.fromhex(src_hex)
                expected = _reference_exact(task, src)
                url = f"https://rpc.holosol.xyz/holoio/v1/run?task={task}&src={src_hex}"
                st, hdrs, body, digest = _fetch_url(url)
                val = hdrs.get("x-holo-receipt")
                rec["http"] = st; rec["header_present"] = val is not None
                if not val:
                    rec["error"] = "missing X-Holo-Receipt"
                else:
                    obj, err = decode_hr1_receipt(val)
                    if err:
                        rec["error"] = err
                    else:
                        ok_sig, kid, serr = verify_hr1_signature(val, {}, ed_keys)
                        body_json = json.loads(body)
                        # slot finalized and close: query Solana finalized slot + blockTime
                        import time as _time
                        slot_ok = False; slot_err = None; cur_slot = None; bt = None
                        try:
                            bth = _holosol_rpc("getBlockTime", [obj.get("slot")])
                            btp = _public_rpc("getBlockTime", [obj.get("slot")])
                            sh = _holosol_rpc("getSlot", [{"commitment":"finalized"}])
                            sp = _public_rpc("getSlot", [{"commitment":"finalized"}])
                            slot_ok = bool(isinstance(obj.get("ts"), int) and isinstance(bth, int) and bth == btp and 0 <= sh - obj["slot"] <= 300 and 0 <= sp - obj["slot"] <= 300 and abs(sh - sp) <= 16 and abs(bth*1000 - obj["ts"]) <= 180000 and abs(int(_time.time()*1000) - obj["ts"]) <= 180000)
                            cur_slot = {"holosol": sh, "public": sp}
                            bt = bth
                        except Exception as se:
                            slot_err = f"{type(se).__name__}: {se}"
                        rec["slot_check"] = {"finalized_slot_holosol": cur_slot.get("holosol") if isinstance(cur_slot, dict) else None, "finalized_slot_public": cur_slot.get("public") if isinstance(cur_slot, dict) else None, "delta_holosol": (cur_slot.get("holosol",0) - obj.get("slot")) if isinstance(cur_slot, dict) else None, "delta_public": (cur_slot.get("public",0) - obj.get("slot")) if isinstance(cur_slot, dict) else None, "block_time_agree": bt, "receipt_ts": obj.get("ts"), "ok": slot_ok, "error": slot_err}
                        checks = {
                            "hr1_and_fields": True,
                            "kind_inference": obj.get("kind") == "inference",
                            "f_version": obj.get("f") == "holo-f/1",
                            "slot_finalized_int": isinstance(obj.get("slot"), int) and obj.get("slot", 0) > 0,
                            "slot_finalized_and_close_to_receipt_time": bool(slot_ok),
                            "ts_present": isinstance(obj.get("ts"), int),
                            "sig_alg_ed25519": obj.get("sig_alg") == "ed25519",
                            "signature_valid_public_key": bool(ok_sig),
                            "payment_honest": obj.get("payment") is None,
                            "verification_unverified": obj.get("verification") == {"status": "unverified", "ref": None},
                            "model_sha_matches": bool(memo_model and obj.get("model_sha") == memo_model and pub.get("model_sha") == memo_model),
                            "input_sha_matches": obj.get("input_sha") == hashlib.sha256(src).hexdigest(),
                            "output_sha_matches": obj.get("output_sha") == hashlib.sha256(expected).hexdigest(),
                            "body_sha_matches": obj.get("body") == digest,
                            "output_hex_matches_reference_kernel": body_json.get("output_hex") == expected.hex(),
                            "body_output_sha_matches": body_json.get("output_sha") == obj.get("output_sha"),
                        }
                        # replay: refetch deterministic call and require same output_sha/input_sha
                        st2, hdrs2, body2, digest2 = _fetch_url(url)
                        val2 = hdrs2.get("x-holo-receipt")
                        obj2, err2 = decode_hr1_receipt(val2) if val2 else (None, "missing on replay")
                        checks["replay_same_input_output_sha"] = bool(obj2 and obj2.get("input_sha") == obj.get("input_sha") and obj2.get("output_sha") == obj.get("output_sha") and hashlib.sha256(expected).hexdigest() == obj2.get("output_sha"))
                        rec["checks"] = checks
                        rec["receipt"] = {k: obj.get(k) for k in ("v", "kind", "f", "slot", "sig_alg", "model_sha", "input_sha", "output_sha", "body", "payment", "verification")}
                        rec["signature_error"] = serr
                        rec["ok"] = all(checks.values())
            except Exception as e:  # noqa: BLE001
                rec["error"] = f"{type(e).__name__}: {e}"
            out["tasks"][task] = rec
            all_ok = all_ok and rec["ok"]
        out["checks"]["all_reference_tasks_ok"] = all_ok
        try:
            import urllib.error
            try:
                r_err = urllib.request.urlopen(urllib.request.Request("https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=zz", headers={"User-Agent":"holoio-gate/1.1"}), timeout=12)
                st_err = r_err.status; hdrs_err = {k.lower(): v for k, v in r_err.headers.items()}; r_err.read()
            except urllib.error.HTTPError as he:
                st_err = he.code; hdrs_err = {k.lower(): v for k, v in he.headers.items()}; he.read()
            out["error_no_receipt"] = {"status": st_err, "x_holo_receipt_present": "x-holo-receipt" in hdrs_err, "ok": st_err == 400 and "x-holo-receipt" not in hdrs_err}
            out["checks"]["error_calls_do_not_get_receipts"] = bool(out["error_no_receipt"]["ok"])
        except Exception as ee:
            out["checks"]["error_calls_do_not_get_receipts"] = False
            out["error_no_receipt_error"] = str(ee)
        out["live_replayable"] = bool(all_ok and out["checks"]["pubkey_ed25519_pinned_and_endpoint_matches"] and out["checks"]["pubkey_pin_memo_posted"] and out["checks"].get("pubkey_pin_memo_confirmed_on_solana") and out["checks"].get("error_calls_do_not_get_receipts"))
    except Exception as e:  # noqa: BLE001
        out["error"] = f"{type(e).__name__}: {e}"
        out["live_replayable"] = False
    return out


def _fetch_url(url):
    import urllib.request, hashlib
    req = urllib.request.Request(url, headers={"User-Agent": "holoio-gate/1.1"})
    with urllib.request.urlopen(req, timeout=12) as r:
        body = r.read()
        hdrs = {k.lower(): v for k, v in r.headers.items()}
        return r.status, hdrs, body, hashlib.sha256(body).hexdigest()


def _live_gateway_header_check():
    """Check signed hr1 X-Holo-Receipt fields (payment/verification/slot/f/body), HMAC and body commitment."""
    import hashlib, json as _json, pathlib
    keys = {}
    try:
        kp = pathlib.Path.home() / ".config" / "holoio" / "receipt_keys.json"
        if kp.exists():
            keys = _json.loads(kp.read_text())
    except Exception:  # noqa: BLE001
        keys = {}
    ed_keys = {}
    try:
        ep = pathlib.Path.home() / ".config" / "holoio" / "holoio1_ed25519.json"
        if ep.exists():
            ed = _json.loads(ep.read_text())
            ed_keys[ed.get("key_id", "holo-gw")] = ed["public_key_hex"]
    except Exception:  # noqa: BLE001
        pass
    out = {}
    for name, url in [("aichat_v1_models", "https://aichat.fyi/v1/models"),
                      ("holo_gw_rpc", "https://rpc.holosol.xyz/")]:
        rec = {"reachable": False, "header_present": False, "signed_receipt_format": False,
               "receipt_fields_valid": False, "body_commitment_matches": False,
               "replay_body_matches": False, "replayable": False, "valid_signed_receipt": False}
        try:
            status, hdrs, body, digest = _fetch_url(url)
            rec.update({"reachable": True, "http": status, "header_names": sorted(k for k in hdrs if "receipt" in k or "holo" in k)})
            val = hdrs.get("x-holo-receipt")
            rec["header_present"] = val is not None
            rec["x_holo_receipt"] = val is not None
            if val is None:
                rec["error"] = "x-holo-receipt header absent"
            else:
                rec["header_sample"] = val[:160]
                obj, err = decode_hr1_receipt(val)
                if err is not None:
                    rec["receipt_error"] = err
                    rec["note"] = "header present only (temporary timestamp+random value); not a signed three-field receipt, not replayable"
                else:
                    rec["signed_receipt_format"] = True
                    rec["receipt"] = {k: obj.get(k) for k in ("v", "kind", "id", "slot", "f", "body", "payment", "verification")}
                    rec["receipt_fields_valid"] = True
                    rec["body_commitment_matches"] = (obj["body"] == digest)
                    ok_mac, kid, merr = verify_hr1_signature(val, keys, ed_keys)
                    rec["key_id"] = kid
                    rec["signature_valid"] = bool(ok_mac)
                    if merr:
                        rec["signature_error"] = merr
                    # refetch: deterministic endpoints should reproduce body; dynamic fields may differ but
                    # the receipt still commits the exact bytes served on this request (body_commitment_matches).
                    try:
                        st2, _h2, body2, digest2 = _fetch_url(url)
                        rec["replay_http"] = st2
                        rec["refetch_body_matches"] = bool(digest == digest2 and obj["body"] == digest2)
                    except Exception as e2:  # noqa: BLE001
                        rec["replay_error"] = f"{type(e2).__name__}: {e2}"
                    rec["replayable"] = bool(rec["receipt_fields_valid"] and rec["body_commitment_matches"] and rec["signature_valid"])
                    rec["valid_signed_receipt"] = bool(rec["signed_receipt_format"] and rec["replayable"])
        except Exception as e:  # noqa: BLE001
            rec["error"] = f"{type(e).__name__}: {e}"
        out[name] = rec
    out["live_header_deployed"] = all(v.get("header_present") for v in out.values() if isinstance(v, dict) and "header_present" in v)
    out["live_receipts_valid_and_replayable"] = all(v.get("valid_signed_receipt") for v in out.values() if isinstance(v, dict) and "valid_signed_receipt" in v)
    return out


def check_all_true(val):
    if isinstance(val, bool):
        return val
    if isinstance(val, dict):
        return len(val) > 0 and all(bool(x) for x in val.values())
    return bool(val)


MAC2_WORKERS = {"w4_first_test", "w5_holoio2", "w6_xmem_cluster", "w7_gguf_gpu", "w8_docs_evidence",
                "w9_cairns", "w12_sdk_py", "w14_spotcheck", "w16_payment_split", "w18_web_demo",
                "w21_anchor_timer", "w25_graph_vouch_stake"}


def _is_local(worker):
    return worker not in MAC2_WORKERS


def _read_remote_or_local(worker, rel):
    if _is_local(worker):
        ep = WORK / worker / rel
        return ep.read_text() if ep.exists() else None
    r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "192.168.2.25", f"cat ~/holoio-swarm/workers/{worker}/{rel} 2>/dev/null"],
                       capture_output=True, text=True, timeout=30)
    return r.stdout if r.returncode == 0 and r.stdout.strip() else None


def _run_tests(worker, test_cmd):
    if _is_local(worker):
        p = subprocess.run(test_cmd, cwd=str(WORK / worker), capture_output=True, text=True, timeout=180)
        return p.returncode == 0, "\n".join((p.stderr or p.stdout).strip().splitlines()[-4:])
    # remote mac2 worker: test_cmd format [PY, -m, unittest, <mod>, -v]
    mod = test_cmd[3] if len(test_cmd) > 3 else ""
    cmd = f"cd ~/holoio-swarm/workers/{worker} && {PY} -m unittest {mod} -v"
    p = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "192.168.2.25", cmd], capture_output=True, text=True, timeout=180)
    return p.returncode == 0, "\n".join((p.stderr or p.stdout).strip().splitlines()[-4:])


def run_step(step, name, worker, test_cmd, evidence):
    rec = {"step": step, "name": name, "worker": worker, "status": "BLOCKED", "checks": {}}
    if not _is_local(worker):
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "192.168.2.25", f"test -d ~/holoio-swarm/workers/{worker}"],
                           capture_output=True, timeout=20)
        if r.returncode != 0:
            rec["checks"]["worker_dir"] = False
            rec["reason"] = "worker dir missing on mac1 and mac2"
            return rec
    rec["location"] = "mac1" if _is_local(worker) else "mac2"
    try:
        ok, tail = _run_tests(worker, test_cmd)
        rec["checks"]["tests_rc0"] = ok
        rec["tests_tail"] = tail
    except Exception as e:  # noqa: BLE001
        rec["checks"]["tests_rc0"] = False
        rec["tests_tail"] = f"{type(e).__name__}: {e}"
    rel, field = evidence
    try:
        txt = _read_remote_or_local(worker, rel)
        if txt is not None:
            data = json.loads(txt)
            ok = check_all_true(data.get(field))
            rec["checks"]["evidence_all_true"] = ok
        else:
            rec["checks"]["evidence_all_true"] = False
    except Exception as e:  # noqa: BLE001
        rec["checks"]["evidence_all_true"] = False
        rec["evidence_error"] = str(e)
    if step == 2:
        indep = ROOT / "results" / "any_transport_cairns.json"
        try:
            rec["checks"]["any_transport_cairns_all_checks"] = bool(indep.exists() and json.loads(indep.read_text()).get("all_checks_true"))
        except Exception:
            rec["checks"]["any_transport_cairns_all_checks"] = False
        rec["spec_v022_note"] = "SPEC v0.22 12: gate 2 must re-run on holo/cairn/1 signed JSON over holo-gw + second transport with two anchorers; old qwencoin-graph gate 2 run retired"
        if rec.get("status") == "PASS" and not rec["checks"].get("any_transport_cairns_all_checks"):
            rec["status"] = "BLOCKED"
            rec["reason"] = "SPEC v0.22 gate 2 must re-run on any-transport holo/cairn/1 (results/any_transport_cairns.json missing); old qwencoin graph run retired"
    if all(rec["checks"].values()):
        rec["status"] = "PASS"
    else:
        rec["reason"] = "named check not green (worker may still be running)"
    return rec


def main():
    results = []
    prev_pass = True
    gate1 = None
    live_first = None
    for step, name, worker, test_cmd, evidence in STEPS:
        if step == 1:
            rec = run_step(step, name, worker, test_cmd, evidence)
            live_first = _live_gateway_header_check()
            ep_check = _holoio1_endpoint_check()
            rec["live_gateway_check"] = live_first
            rec["holoio1_endpoint_check"] = ep_check
            rec["checks"]["live_holoio1_endpoint_ed25519_replayable"] = bool(ep_check.get("live_replayable"))
            rec["checks"]["live_gateway_header_present_both"] = bool(live_first.get("live_header_deployed"))
            gate1 = rec["status"] == "PASS" and bool(ep_check.get("live_replayable"))
            if rec["status"] == "PASS" and ep_check.get("live_replayable"):
                rec["reason"] = ("SPEC v0.19/21 Gate 1: named HoloIO-1 endpoint /holoio/v1/run on rpc.holosol.xyz returns hr1 receipt signed with Ed25519 (public key published at /holoio/v1/pubkey), "
                                 "fields model_sha, input_sha, output_sha, slot, f, body verified; reference kernel tasks ack/echo/frame/dns_q replay exact. "
                                 "aichat receipt is HMAC stub out of scope. Gate 5 remains blocked until /v1/models is gated on manifest(slot)")
            elif rec["status"] == "PASS":
                rec["status"] = "BLOCKED"
                rec["reason"] = "named HoloIO-1 endpoint Ed25519 receipt/model_sha/input_sha/output_sha/reference-kernel replay not valid"
            rec["gate1_named_checks_pass"] = bool(gate1)
            prev_pass = gate1
            results.append(rec)
            continue
        # step 4 also requires SPEC 10 first-test named check (w4)
        if step == 4:
            ft_ok = False
            try:
                txt = _read_remote_or_local("w4_first_test", "results/spec_first_test.json")
                ft_ok = bool(json.loads(txt).get("all_checks_true")) if txt else False
            except Exception:
                ft_ok = False
            if not prev_pass:
                results.append({"step": step, "name": name, "worker": worker, "status": "BLOCKED",
                                "reason": f"previous step (step {step-1}) not PASS; first_test_checks={ft_ok}"})
                prev_pass = False
                continue
            rec = run_step(step, name, worker, test_cmd, evidence)
            rec["checks"]["spec10_first_test_all_checks_true"] = ft_ok
            rec["status"] = "PASS" if all(rec["checks"].values()) else "BLOCKED"
            prev_pass = rec["status"] == "PASS"
            results.append(rec)
            continue
        if step == 6:
            # Gate 6 was a cost measurement whose recommendation dropped the expert_hash header rule.
            w24j = WORK / "w24_expert_hash_header" / "results" / "pow_cost_measurement.json"
            rec = {"step": 6, "name": name, "worker": worker, "status": "MEASURED_DROPPED",
                   "reason": "measured: PoW mining-time Sybil cost only; expert_hash header rule dropped per measurement recommendation (not a PASS gate)"}
            if w24j.exists():
                try:
                    d = json.loads(w24j.read_text())
                    rec["measurement_decision"] = d.get("recommendation", {}).get("decision")
                    rec["measurement_note"] = d.get("recommendation", {}).get("reason") or "header rule dropped"
                except Exception as e:  # noqa: BLE001
                    rec["measurement_error"] = str(e)
            results.append(rec)
            # Gate 6 is dropped by measurement, not a gate; do not block Gate 7 on it.
            continue
        if step == 5:
            live5 = live_first if live_first is not None else _live_gateway_header_check()
            rec = run_step(step, name, worker, test_cmd, evidence)
            rec["live_gateway_check"] = live5
            rec["checks"]["live_signed_receipt_fields_valid_and_replayable_both"] = bool(live5.get("live_receipts_valid_and_replayable"))
            # manifest gating on live /v1/models requires live evidence file (not just local mock tests)
            mg = ROOT / "results" / "live_manifest_gating.json"
            rec["checks"]["live_manifest_gating_evidence"] = bool(mg.exists() and json.loads(mg.read_text()).get("all_checks_true"))
            if rec["status"] == "PASS" and not all(rec["checks"].values()):
                rec["status"] = "BLOCKED"
                rec["reason"] = ("manifest-gated /v1/models not live: signed hr1 receipts are live on both gateways, but /v1/models is not gated on manifest(slot); "
                                 "needs live_manifest_gating.json evidence")
            results.append(rec)
            prev_pass = rec["status"] == "PASS"
            continue
        if not prev_pass:
            rec = {"step": step, "name": name, "worker": worker, "status": "BLOCKED",
                   "reason": f"previous step (step {step-1}) not PASS"}
            results.append(rec)
            prev_pass = False
            continue
        rec = run_step(step, name, worker, test_cmd, evidence)
        prev_pass = rec["status"] == "PASS"
        results.append(rec)
    try:
        ft_txt = _read_remote_or_local("w4_first_test", "results/spec_first_test.json")
        spec10 = bool(json.loads(ft_txt).get("all_checks_true")) if ft_txt else False
    except Exception:
        spec10 = False
    try:
        live_gw = _live_gateway_header_check()
    except Exception as e:  # noqa: BLE001
        live_gw = {"live_header_deployed": False, "error": str(e)}
    out = {"gated_order": "REBUILD v0.2: step N starts only after step N-1 named check PASS; corrected 2026-12-17 for real signed receipt",
           "gate1_receipt_headers_pass": bool(gate1),
           "gate1_receipt_headers_pass_local_demo": bool(gate1),
           "gate1_header_present_both": bool(live_gw.get("live_header_deployed")),
           "gate1_signed_receipt_fields_valid_and_replayable": bool(live_gw.get("live_receipts_valid_and_replayable")),
           "gate1_holoio1_endpoint_ed25519_replayable": bool((next((r.get("holoio1_endpoint_check") for r in results if r.get("step") == 1 and r.get("holoio1_endpoint_check")), {}) or {}).get("live_replayable")),
           "holoio1_endpoint_probe": (next((r.get("holoio1_endpoint_check") for r in results if r.get("step") == 1 and r.get("holoio1_endpoint_check")), None)),
           "gate1_scope": ("SPEC v0.19/21 Gate 1: named HoloIO-1 endpoint /holoio/v1/run on holo-gw, Ed25519 signature with published public key /holoio/v1/pubkey, model_sha+input_sha+output_sha+slot+f, "
                           "reference-kernel replay exact for ack/echo/frame/dns_q. aichat /v1/models receipt is HMAC(out of scope) and not counted toward replay. Gate 5 blocked (no manifest gating)."),
           "live_gateway_header_probe": live_gw,
           "gate5_status": "BLOCKED: header does not gate /v1/models on a manifest; requires signed replayable receipt + live manifest gating evidence",
           "spec_v019_gate1_note": "SPEC v0.19/21 15.1: HoloIO-1 endpoint /holoio/v1/run on holo-gw returns Ed25519-signed receipt (public key /holoio/v1/pubkey) with model_sha, input_sha, output_sha, slot, f, body; reference kernel replay exact; aichat out of scope.",
           "gate5_hard_condition": "step 5 cannot PASS until /v1/models is gated on manifest(slot) live (live_manifest_gating.json evidence)",
           "gate6_status": "MEASURED_DROPPED: cost measurement dropped the expert_hash header rule (not a PASS gate)",
           "spec10_offline_first_test_harness_all_checks_true": spec10,
           "spec10_note": "separate offline prerequisite check; REBUILD order step 4 is FTL simulate-as-verify (not started until step 3 passes); SPEC 10 does not unlock FTL",
           "steps": results,
           "pass_count": sum(1 for r in results if r["status"] == "PASS")}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=2))
    for r in results:
        print(f"STEP {r['step']}: {r['status']:7s} {r['name'][:65]} | {r.get('reason','')}")
    print("gate1_header_present:", out["gate1_header_present_both"], "holoio1_endpoint_ed25519_replayable:", out["gate1_holoio1_endpoint_ed25519_replayable"], "pass_count:", out["pass_count"], "->", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
