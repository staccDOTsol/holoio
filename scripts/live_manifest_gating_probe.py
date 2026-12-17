#!/usr/bin/env python3
"""Live Gate 5 evidence: manifest-gated /v1/models on rpc.holosol.xyz."""
from __future__ import annotations
import base64, hashlib, json, pathlib, subprocess, sys, time, urllib.request, urllib.error
ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "live_manifest_gating.json"
RPC = "https://api.mainnet-beta.solana.com"
SOLANA = "/Users/stacc/.local/share/solana/install/active_release/bin/solana"
URL = "https://rpc.holosol.xyz/v1/models"

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent":"holoio-gate5-probe/1"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r: return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()

def _holosol_rpc(method, params):
    import os
    tok = os.environ.get("HOLOSOL_API_KEY", "").strip()
    if not tok:
        kp = pathlib.Path.home() / ".config" / "holosol" / "fleet-token"
        tok = kp.read_text().strip() if kp.exists() else ""
    if not tok: raise RuntimeError("holosol RPC token unavailable")
    req = urllib.request.Request("https://rpc.holosol.xyz/", data=json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params}).encode(), headers={"Content-Type":"application/json","x-api-key":tok,"User-Agent":"holoio-gate5-probe/1"})
    with urllib.request.urlopen(req, timeout=15) as r:
        j = json.load(r)
    if "result" not in j: raise RuntimeError(f"holosol rpc {method}: {j}")
    return j["result"]

def _public_rpc(method, params):
    last = None
    for url in ["https://solana-rpc.publicnode.com", "https://api.mainnet-beta.solana.com"]:
        try:
            req = urllib.request.Request(url, data=json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params}).encode(), headers={"Content-Type":"application/json","User-Agent":"holoio-gate5-probe/1"})
            with urllib.request.urlopen(req, timeout=15) as r:
                j = json.load(r)
            if "result" in j: return j["result"]
            last = j
        except Exception as e: last = e
    raise RuntimeError(f"independent rpc {method} failed: {last}")

def _tx_both(sig):
    params = [sig, {"encoding":"json","maxSupportedTransactionVersion":0,"commitment":"finalized"}]
    return _holosol_rpc("getTransaction", params), _public_rpc("getTransaction", params)

def _tx_memos(tx):
    B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    def b58d(txt):
        n = 0
        for ch in txt: n = n * 58 + B58.index(ch)
        raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
        return b"\x00" * (len(txt) - len(txt.lstrip("1"))) + raw
    keys = tx["transaction"]["message"]["accountKeys"]
    return [b58d(i["data"]).decode("utf-8", "replace") for i in tx["transaction"]["message"]["instructions"] if keys[i["programIdIndex"]] == "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"]

def b64d(s): return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))

def main():
    manifest_bytes = (ROOT / "docs" / "HOLOIO_MANIFEST.json").read_bytes().strip()
    manifest = json.loads(manifest_bytes)
    mcanon = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    mhash = hashlib.sha256(mcanon).hexdigest()
    pin = json.loads((ROOT / "docs" / "HOLOIO_MANIFEST_PIN.json").read_text())
    keys = json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())
    checks = {}
    checks["manifest_doc_canonical_hash_matches_pin"] = (mcanon == manifest_bytes and mhash == pin["manifest_sha256"] and manifest["slot"] == pin["slot"])
    # Solana manifest pin memo confirmed by TWO RPC witnesses (holosol + independent) agreeing on slot/memo
    try:
        th, tp = _tx_both(pin["solana_memo_tx"])
        ok = bool(th and tp and th.get("meta", {}).get("err") is None and tp.get("meta", {}).get("err") is None and th.get("slot") == tp.get("slot") and _tx_memos(th) == _tx_memos(tp) and any(pin["manifest_sha256"] in m for m in _tx_memos(th)))
        checks["manifest_pin_solana_memo_confirmed"] = ok
        pin_confirm_out = {"slot_holosol": (th or {}).get("slot"), "slot_public": (tp or {}).get("slot"), "memo": _tx_memos(th)[:1] if th else []}
    except Exception as e:
        checks["manifest_pin_solana_memo_confirmed"] = False; pin_confirm_out = str(e)
    st, h, body = fetch(URL)
    slot = manifest["slot"]
    checks["v1_models_http_200"] = st == 200
    checks["manifest_headers_match"] = (h.get("x-holo-manifest-slot") == str(slot) and h.get("x-holo-manifest-sha256") == mhash and h.get("x-holo-manifest-f") == "holo-f/1")
    data = json.loads(body)
    models = data.get("data", [])
    ids = [m.get("id") for m in models]
    h1 = next((m for m in models if m.get("id") == "holoio-1"), {})
    h2 = next((m for m in models if m.get("id") == "holoio-2"), {})
    checks["lists_listed_holoio1_and_holoio2_canonical_false"] = (
        len(models) == 2 and ids == ["holoio-1", "holoio-2"]
        and h1.get("model_sha") == "4cad764072a70523573cc0e312b7be039fb86ebbe98624ae59b049de2b5f5b9f"
        and h2.get("model_sha") == "a25e76defa24ef5ab4e678c726c262b7fcf8f97a281f52bc1fe0baa123434890"
        and h2.get("endpoint") == "/holoio/v2/run"
        and all(m.get("listed") is True and m.get("canonical") is False and m.get("manifest_slot") == slot and "signed hash list until f can assign verifiers" in str(m.get("canonical_status", "")) for m in models)
    )
    checks["manifest_rule_signed_hash_list_not_canonical"] = ("signed hash list until f can assign verifiers" in str(data.get("manifest", {}).get("rule", "")) and "canonical" in str(data.get("manifest", {}).get("rule", "")))
    checks["excludes_aichat_qwen"] = all(x not in ids for x in ["staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "qwen3.5-9b-aichat"])
    checks["response_manifest_meta_matches"] = (data.get("manifest", {}).get("sha256") == mhash and data.get("manifest", {}).get("slot") == slot and data.get("manifest", {}).get("f") == "holo-f/1")
    # signed hr1 receipt on /v1/models
    rec_info = {}
    try:
        val = h.get("x-holo-receipt")
        rec_info["header_present"] = val is not None
        prefix, kid, payload_b64, sig_b64 = val.split(".")
        payload = b64d(payload_b64); rec = json.loads(payload)
        rec_info["receipt"] = {k: rec.get(k) for k in ("v","kind","f","slot","ts","sig_alg","body","payment","verification")}
        rec_info["canonical"] = json.dumps(rec, sort_keys=True, separators=(",", ":")).encode() == payload
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(keys["public_key_hex"])).verify(b64d(sig_b64), f"hr1.{kid}.{payload_b64}".encode())
        rec_info["signature_valid_pinned_key"] = True
        rec_info["body_sha_matches"] = rec.get("body") == hashlib.sha256(body).hexdigest()
        bth = _holosol_rpc("getBlockTime", [rec.get("slot")]); btp = _public_rpc("getBlockTime", [rec.get("slot")])
        sh = _holosol_rpc("getSlot", [{"commitment":"finalized"}]); sp = _public_rpc("getSlot", [{"commitment":"finalized"}])
        rec_info["finalized_slot"] = {"holosol": sh, "public": sp}; rec_info["block_time"] = bth
        rec_info["slot_finalized_and_close"] = bool(isinstance(bth, int) and bth == btp and isinstance(rec.get("ts"), int) and 0 <= sh - rec["slot"] <= 300 and 0 <= sp - rec["slot"] <= 300 and abs(sh - sp) <= 16 and abs(bth*1000 - rec["ts"]) <= 180000 and abs(int(time.time()*1000) - rec["ts"]) <= 180000)
    except Exception as e:
        rec_info["error"] = f"{type(e).__name__}: {e}"
        rec_info.setdefault("signature_valid_pinned_key", False); rec_info.setdefault("body_sha_matches", False); rec_info.setdefault("slot_finalized_and_close", False)
    checks["v1_models_signed_hr1_ed25519_valid"] = bool(rec_info.get("header_present") and rec_info.get("canonical") and rec_info.get("signature_valid_pinned_key") and rec_info.get("body_sha_matches"))
    checks["v1_models_receipt_slot_finalized_close"] = bool(rec_info.get("slot_finalized_and_close"))
    checks["receipt_honest_payment_null_verification_unverified"] = bool(rec_info.get("receipt", {}).get("payment") is None and rec_info.get("receipt", {}).get("verification") == {"status":"unverified","ref":None})
    # slot pinning: exact slot OK, stale slot rejected 409
    st_ok, _, _ = fetch(f"{URL}?slot={slot}")
    st_stale, _, body_stale = fetch(f"{URL}?slot={slot-1}")
    checks["slot_query_exact_accepted"] = st_ok == 200
    try: stale_err = json.loads(body_stale).get("error")
    except Exception: stale_err = None
    checks["slot_query_stale_rejected_409"] = st_stale == 409 and stale_err == "slot not served by this manifest"
    # manifest slot is finalized on Solana
    try:
        mbth = _holosol_rpc("getBlockTime", [slot]); mbtp = _public_rpc("getBlockTime", [slot])
        msh = _holosol_rpc("getSlot", [{"commitment":"finalized"}]); msp = _public_rpc("getSlot", [{"commitment":"finalized"}])
        checks["manifest_slot_finalized_on_solana"] = bool(isinstance(mbth, int) and mbth == mbtp and msh >= slot and msp >= slot and abs(msh - msp) <= 16)
        manifest_slot_info = {"slot": slot, "finalized_slot": {"holosol": msh, "public": msp}, "delta_holosol": msh - slot, "delta_public": msp - slot, "block_time_agree": mbth}
    except Exception as e:
        checks["manifest_slot_finalized_on_solana"] = False; manifest_slot_info = {"error": str(e)}
    out = {"schema":"holoio/live_manifest_gating/1","url":URL,"manifest_sha256":mhash,"manifest_slot":slot,"pin":pin,
           "manifest_slot_info":manifest_slot_info,"receipt_check":rec_info,"checks":checks,
           "stale_slot_probe":{"status":st_stale,"error":stale_err},
           "all_checks_true":all(checks.values()),"generated_at_unix":int(time.time())}
    OUT.write_text(json.dumps(out, indent=2))
    print(json.dumps({"all_checks_true":out["all_checks_true"],"checks":checks,"receipt_slot_check":rec_info.get("slot_finalized_and_close")}, indent=2))
    return 0 if out["all_checks_true"] else 1

if __name__ == "__main__":
    sys.exit(main())
