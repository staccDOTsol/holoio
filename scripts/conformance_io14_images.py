#!/usr/bin/env python3
"""IO14 / OR27 image generation conformance: OpenAI images generations+edits and Gemini image output live with hr1 Ed25519 receipts."""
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
KEY = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()
AICHAT = "https://aichat.fyi"
RPC = "https://rpc.holosol.xyz"
PAD = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
PROMPT = "a red apple on a wooden table"
EDIT_PROMPT = "make the background pale blue"


def raw_request(url, method="GET", body=None, headers=None, timeout=180):
    h = {"User-Agent": "holoio-io14-images-conformance/1", "Accept": "application/json, text/event-stream"}
    if body is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()
    except Exception as e:
        return 0, {}, str(e).encode()


def multipart(fields, files):
    bnd = "----holoioio14" + "7f3a"
    out = b""
    for k, v in fields.items():
        out += f'--{bnd}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    for k, (fn, ct, data) in files.items():
        out += f'--{bnd}\r\nContent-Disposition: form-data; name="{k}"; filename="{fn}"\r\nContent-Type: {ct}\r\n\r\n'.encode() + data + b"\r\n"
    out += f"--{bnd}--\r\n".encode()
    return out, f"multipart/form-data; boundary={bnd}"


def verify(hdr, raw, pub, expected_kid):
    out = {"ok": False, "reason": None}
    if not hdr or not hdr.startswith("hr1."):
        out["reason"] = "missing or not hr1"
        return out
    parts = hdr.split(".")
    if len(parts) != 4:
        out["reason"] = "bad parts"
        return out
    _, kid, pb64, sb64 = parts
    try:
        payload = json.loads(base64.urlsafe_b64decode(PAD(pb64)))
        sig = base64.urlsafe_b64decode(PAD(sb64))
        pub.verify(sig, f"hr1.{kid}.{pb64}".encode("ascii"))
        out.update({
            "ok": True, "kid": kid, "kid_ok": kid == expected_kid, "sig_len": len(sig),
            "sig_ok": True, "body_ok": payload.get("body") == hashlib.sha256(raw).hexdigest(),
            "slot": payload.get("slot"), "f_version": payload.get("f_version") or payload.get("f"),
            "manifest_slot": payload.get("manifest_slot"), "adapter": payload.get("adapter"),
            "sig_alg": payload.get("sig_alg"), "trace_root": payload.get("trace_root"),
            "payload": payload,
        })
    except Exception as e:
        out["reason"] = f"{type(e).__name__}: {str(e)[:120]}"
    return out


def trace_root_ok(payload):
    try:
        canon = json.dumps({
            "f": payload["f_version"], "input_sha": payload["input_sha"],
            "manifest_slot": payload["manifest_slot"], "model_sha": payload["model_sha"],
            "output_sha": payload["output_sha"], "seed": payload["seed"], "slot": payload["slot"],
        }, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        return hashlib.sha256(canon).hexdigest() == payload.get("trace_root")
    except Exception:
        return False


def holo_gw_ok(r):
    return bool(r.get("ok") and r.get("kid_ok") and r.get("body_ok") and r.get("sig_alg") == "ed25519"
                and int(r.get("slot") or 0) > 0 and r.get("f_version") == "holo-f/1"
                and int(r.get("manifest_slot") or 0) > 0 and trace_root_ok(r.get("payload") or {}))


def edge_ok(r):
    return bool(r.get("ok") and r.get("kid_ok") and r.get("body_ok") and r.get("sig_alg") == "ed25519"
                and int(r.get("slot") or 0) > 0 and r.get("f_version") == "holo-f/1"
                and r.get("adapter") == "aichat-edge" and r.get("sig_len") == 64)


def is_jpeg_b64(b64):
    try:
        b = base64.b64decode(b64)
        return len(b) > 1000 and b[:3] == b"\xff\xd8\xff", len(b), hashlib.sha256(b).hexdigest()
    except Exception:
        return False, 0, ""


def img_from_openai(raw):
    try:
        j = json.loads(raw)
        return str(((j.get("data") or [{}])[0]).get("b64_json") or "")
    except Exception:
        return ""


def summarize(r):
    keep = ("ok", "kid", "kid_ok", "sig_alg", "sig_len", "sig_ok", "body_ok", "slot", "f_version",
            "manifest_slot", "adapter", "adapter_ok", "reason")
    return {k: r.get(k) for k in keep if k in r}


def main():
    ev = {"schema": "holoio/io14-images-conformance/1", "generated_unix": int(time.time()),
          "models": {"generations": "@cf/black-forest-labs/flux-1-schnell", "edits": "@cf/black-forest-labs/flux-2-klein-4b"},
          "checks": {}, "details": {}}
    c = ev["checks"]
    gw_pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))
    edge_pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "AICHAT_EDGE_PUBKEY.json").read_text())["public_key_hex"]))

    # 1) rpc OpenAI /v1/images/generations
    body = json.dumps({"model": "flux-1-schnell", "prompt": PROMPT, "n": 1, "response_format": "b64_json"}).encode()
    st, h, raw = raw_request(RPC + "/v1/images/generations", "POST", body, {"Authorization": "Bearer " + KEY})
    rr = verify(h.get("x-holo-receipt"), raw, gw_pub, "holo-gw")
    b64 = img_from_openai(raw)
    jok, jlen, jsha = is_jpeg_b64(b64)
    c["rpc_images_generations_ed25519_receipt"] = bool(st == 200 and holo_gw_ok(rr) and jok and rr.get("adapter") == "@cf/black-forest-labs/flux-1-schnell" and h.get("x-holoio-adapter") == "openai-images")
    c["rpc_images_generations_pricing_headers"] = bool(h.get("x-holoio-price-micro-usd") == "100" and h.get("x-holo-credits-charged") == "2")
    ev["details"]["rpc_generations"] = {"status": st, "receipt_ok": c["rpc_images_generations_ed25519_receipt"], "receipt": summarize(rr), "image_bytes": jlen, "image_sha256": jsha,
                                          "adapter_header": h.get("x-holoio-adapter"), "resolved": h.get("x-aichat-resolved-model"),
                                          "price_micro_usd": h.get("x-holoio-price-micro-usd"), "credits_charged": h.get("x-holo-credits-charged"),
                                          "trace_root_ok": trace_root_ok(rr.get("payload") or {})}
    src_img_bytes = base64.b64decode(b64) if b64 else b""

    # 2) rpc OpenAI /v1/images/edits (multipart)
    mp, ct = multipart({"prompt": EDIT_PROMPT, "response_format": "b64_json"}, {"image": ("in.jpg", "image/jpeg", src_img_bytes)})
    st, h, raw = raw_request(RPC + "/v1/images/edits", "POST", mp, {"Authorization": "Bearer " + KEY, "Content-Type": ct})
    rr = verify(h.get("x-holo-receipt"), raw, gw_pub, "holo-gw")
    b64e = img_from_openai(raw)
    jok, jlen, jsha = is_jpeg_b64(b64e)
    c["rpc_images_edits_ed25519_receipt"] = bool(st == 200 and holo_gw_ok(rr) and jok and rr.get("adapter") == "@cf/black-forest-labs/flux-2-klein-4b" and h.get("x-holoio-adapter") == "openai-images")
    ev["details"]["rpc_edits"] = {"status": st, "receipt_ok": c["rpc_images_edits_ed25519_receipt"], "receipt": summarize(rr), "image_bytes": jlen, "image_sha256": jsha,
                                   "adapter_header": h.get("x-holoio-adapter"), "resolved": h.get("x-aichat-resolved-model"),
                                   "price_micro_usd": h.get("x-holoio-price-micro-usd"), "credits_charged": h.get("x-holo-credits-charged")}

    # 3) rpc Gemini image output generateContent
    gbody = json.dumps({"contents": [{"parts": [{"text": PROMPT}]}], "generationConfig": {"responseModalities": ["IMAGE"]}}).encode()
    st, h, raw = raw_request(RPC + "/v1beta/models/gemini-2.5-flash-image:generateContent?key=" + KEY, "POST", gbody)
    rr = verify(h.get("x-holo-receipt"), raw, gw_pub, "holo-gw")
    try:
        gj = json.loads(raw)
        parts = (((gj.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
        inline = next((p.get("inlineData") for p in parts if isinstance(p, dict) and isinstance(p.get("inlineData"), dict)), {})
        gb64 = str((inline or {}).get("data") or "")
    except Exception:
        inline, gb64 = {}, ""
    jok, jlen, jsha = is_jpeg_b64(gb64)
    c["rpc_gemini_image_output_ed25519_receipt"] = bool(st == 200 and holo_gw_ok(rr) and jok and h.get("x-holoio-adapter") == "google-gemini-image")
    ev["details"]["rpc_gemini_generate"] = {"status": st, "receipt_ok": c["rpc_gemini_image_output_ed25519_receipt"], "receipt": summarize(rr), "mime_type": (inline or {}).get("mimeType"),
                                             "image_bytes": jlen, "image_sha256": jsha, "adapter_header": h.get("x-holoio-adapter"), "resolved": h.get("x-aichat-resolved-model"),
                                             "credits_charged": h.get("x-holo-credits-charged")}

    # 4) rpc Gemini image output streamGenerateContent SSE
    st, h, raw = raw_request(RPC + "/v1beta/models/gemini-2.5-flash-image:streamGenerateContent?alt=sse&key=" + KEY, "POST", gbody)
    rr = verify(h.get("x-holo-receipt"), raw, gw_pub, "holo-gw")
    c["rpc_gemini_image_stream_ed25519_receipt"] = bool(st == 200 and holo_gw_ok(rr) and b"inlineData" in raw and b"data: " in raw)
    ev["details"]["rpc_gemini_stream"] = {"status": st, "receipt_ok": c["rpc_gemini_image_stream_ed25519_receipt"], "receipt": summarize(rr),
                                           "has_inline_data": b"inlineData" in raw, "adapter_header": h.get("x-holoio-adapter")}

    # 5) aichat.fyi edge generations + edits (aichat-edge Ed25519 receipts)
    st, h, raw = raw_request(AICHAT + "/v1/images/generations", "POST", json.dumps({"model": "flux-1-schnell", "prompt": PROMPT, "n": 1, "response_format": "b64_json"}).encode(),
                             {"User-Agent": "Mozilla/5.0", "X-Holosol-Session": KEY})
    rr = verify(h.get("x-holo-receipt"), raw, edge_pub, "aichat-edge")
    b64 = img_from_openai(raw)
    jok, jlen, jsha = is_jpeg_b64(b64)
    c["aichat_edge_images_generations_ed25519_receipt"] = bool(st == 200 and edge_ok(rr) and jok and h.get("x-holosol-credits-charged") == "2")
    ev["details"]["aichat_generations"] = {"status": st, "receipt_ok": c["aichat_edge_images_generations_ed25519_receipt"], "receipt": summarize(rr), "image_bytes": jlen, "image_sha256": jsha,
                                            "adapter_header": h.get("x-holoio-adapter"), "resolved": h.get("x-aichat-resolved-model"), "credits_charged": h.get("x-holosol-credits-charged")}
    src2 = base64.b64decode(b64) if b64 else src_img_bytes

    mp, ct = multipart({"prompt": EDIT_PROMPT, "response_format": "b64_json"}, {"image": ("in.jpg", "image/jpeg", src2 if src2 else src_img_bytes)})
    st, h, raw = raw_request(AICHAT + "/v1/images/edits", "POST", mp, {"User-Agent": "Mozilla/5.0", "X-Holosol-Session": KEY, "Content-Type": ct})
    rr = verify(h.get("x-holo-receipt"), raw, edge_pub, "aichat-edge")
    b64 = img_from_openai(raw)
    jok, jlen, jsha = is_jpeg_b64(b64)
    c["aichat_edge_images_edits_ed25519_receipt"] = bool(st == 200 and edge_ok(rr) and jok and h.get("x-holosol-credits-charged") == "2")
    ev["details"]["aichat_edits"] = {"status": st, "receipt_ok": c["aichat_edge_images_edits_ed25519_receipt"], "receipt": summarize(rr), "image_bytes": jlen, "image_sha256": jsha,
                                      "adapter_header": h.get("x-holoio-adapter"), "resolved": h.get("x-aichat-resolved-model"), "credits_charged": h.get("x-holosol-credits-charged")}

    # 6) official openai SDK images.generate against rpc gateway
    try:
        from openai import OpenAI
        cli = OpenAI(base_url=RPC + "/v1", api_key=KEY, default_headers={"User-Agent": "holoio-io14-sdk/1"})
        res = cli.images.generate(model="flux-1-schnell", prompt=PROMPT, n=1, response_format="b64_json", extra_headers={"X-Holoio-Conformance": "io14"})
        sb64 = str(res.data[0].b64_json or "")
        jok, jlen, jsha = is_jpeg_b64(sb64)
        c["openai_sdk_images_generate"] = bool(jok)
        ev["details"]["openai_sdk"] = {"ok": bool(jok), "image_bytes": jlen, "image_sha256": jsha}
    except Exception as e:
        c["openai_sdk_images_generate"] = False
        ev["details"]["openai_sdk"] = {"ok": False, "error": str(e)[:200]}

    ev["all_checks_true"] = all(c.values())
    out = ROOT / "results" / "io14_images_conformance.json"
    out.write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all_checks_true": ev["all_checks_true"]}, indent=2))
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk in ("status", "receipt_ok", "image_bytes", "adapter_header", "resolved", "price_micro_usd", "credits_charged", "trace_root_ok")} for k, v in ev["details"].items()}, indent=1))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
