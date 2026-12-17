#!/usr/bin/env python3
"""Hugging Face Inference task endpoint conformance (text-generation JSON + SSE token stream)."""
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
BASE = "https://rpc.holosol.xyz"
MODEL = "holowire-qwen3.5-9b"
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))


def raw(method: str, path: str, body=None, headers=None):
    h = {"User-Agent": "holoio-hf-conformance/1", "Accept": "application/json"}
    if body is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def verify(hdr: str | None, rawb: bytes) -> bool:
    if not hdr or not hdr.startswith("hr1."):
        return False
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
        PUB.verify(base64.urlsafe_b64decode(pad(sb64)), f"hr1.{kid}.{pb64}".encode())
        rc = json.loads(base64.urlsafe_b64decode(pad(pb64)))
        return rc.get("body") == hashlib.sha256(rawb).hexdigest() and rc.get("slot", 0) > 0
    except Exception:
        return False


def main() -> int:
    ev = {"schema": "holoio/hf-inference-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    auth = {"Authorization": "Bearer " + KEY}

    st, h, rawb = raw("POST", "/models/" + MODEL, {"inputs": "Reply with one word: hello", "parameters": {"max_new_tokens": 16}}, auth)
    j = json.loads(rawb) if st == 200 else None
    gt = (j[0].get("generated_text") if isinstance(j, list) and j else "") or ""
    ev["details"]["text_generation"] = {"status": st, "result": j, "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["hf_text_generation_json"] = st == 200 and isinstance(j, list) and len(j) == 1 and bool(gt.strip())
    c["hf_text_generation_receipt"] = verify(h.get("x-holo-receipt"), rawb)

    st, h, rawb = raw("POST", "/models/" + MODEL, {"inputs": "Hello", "parameters": {"max_new_tokens": 8, "return_full_text": True}}, auth)
    j2 = json.loads(rawb) if st == 200 else None
    gt2 = (j2[0].get("generated_text") if isinstance(j2, list) and j2 else "") or ""
    ev["details"]["return_full_text"] = {"status": st, "text": gt2[:120], "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["hf_return_full_text"] = st == 200 and gt2.startswith("Hello") and verify(h.get("x-holo-receipt"), rawb)

    st, h, rawb = raw("POST", "/models/" + MODEL, {"inputs": "Reply with one word: hello", "parameters": {"max_new_tokens": 16}}, dict(auth, Accept="text/event-stream"))
    txt = rawb.decode("utf-8", "replace")
    toks = []
    for ln in txt.splitlines():
        if ln.startswith("data: ") and ln[6:].strip() != "[DONE]":
            try:
                toks.append((json.loads(ln[6:]).get("token") or {}).get("text", ""))
            except Exception:
                pass
    assembled = "".join(toks)
    ev["details"]["sse_stream"] = {"status": st, "ct": h.get("content-type"), "token_count": len(toks), "text": assembled[:100], "done_marker": "[DONE]" in txt, "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["hf_sse_token_stream"] = st == 200 and "text/event-stream" in (h.get("content-type") or "") and len(toks) >= 1 and bool(assembled.strip()) and "[DONE]" in txt
    c["hf_sse_receipt"] = verify(h.get("x-holo-receipt"), rawb)

    st, h, rawb = raw("POST", "/models/" + MODEL, {"inputs": "Reply with one word: hello", "parameters": {"max_new_tokens": 16}, "stream": True}, auth)
    txt2 = rawb.decode("utf-8", "replace")
    c["hf_stream_body_flag"] = st == 200 and "text/event-stream" in (h.get("content-type") or "") and "[DONE]" in txt2

    st, h, rawb = raw("POST", "/models/holoio", {"inputs": "Reply with one word: hello", "parameters": {"max_new_tokens": 16}}, auth)
    c["hf_alias_holoio_model"] = st == 200 and isinstance(json.loads(rawb), list) and bool((json.loads(rawb)[0].get("generated_text") or "").strip())

    st, h, rawb = raw("POST", "/models/" + MODEL, {"inputs": "", "parameters": {"max_new_tokens": 8}}, auth)
    c["hf_missing_inputs_400"] = st == 400
    st, h, rawb = raw("POST", "/models/" + MODEL, {"inputs": "hi"})
    c["hf_missing_key_401"] = st == 401

    try:
        from huggingface_hub import InferenceClient
        ic = InferenceClient(base_url=BASE + "/models/" + MODEL, api_key=KEY, timeout=120)
        out = ic.text_generation("Reply with one word: hello", max_new_tokens=16)
        ev["details"]["huggingface_hub_sdk"] = {"result": str(out)[:100]}
        c["huggingface_hub_sdk_text_generation"] = bool(str(out).strip())
    except Exception as e:
        ev["details"]["huggingface_hub_sdk"] = {"error": type(e).__name__ + ": " + str(e)[:300]}
        c["huggingface_hub_sdk_text_generation"] = False

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "hf_inference_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
