#!/usr/bin/env python3
"""Moderation (/v1/moderations) and generic input encodings (/holoio/v1/input) conformance."""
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
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))


def raw(method: str, path: str, body=None, headers=None, raw_body: bytes | None = None, content_type: str | None = None):
    h = {"User-Agent": "holoio-input-moderation-conformance/1", "Accept": "application/json"}
    if headers:
        h.update(headers)
    if raw_body is not None:
        data = raw_body
        if content_type:
            h.setdefault("Content-Type", content_type)
    elif body is not None:
        data = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    else:
        data = None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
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
    ev = {"schema": "holoio/input-moderation-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    auth = {"Authorization": "Bearer " + KEY}

    # ---------------- moderation ----------------
    st, h, rawb = raw("POST", "/v1/moderations", {"model": "omni-moderation-lexical", "input": "Hello, how are you today?"}, auth)
    j = json.loads(rawb)
    r0 = (j.get("results") or [{}])[0]
    ev["details"]["moderation_benign"] = {"status": st, "flagged": r0.get("flagged"), "categories": r0.get("categories"), "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["moderation_benign_ok"] = st == 200 and j.get("model") == "omni-moderation-lexical" and r0.get("flagged") is False and len(r0.get("categories") or {}) >= 13
    c["moderation_benign_receipt"] = verify(h.get("x-holo-receipt"), rawb)

    st, h, rawb = raw("POST", "/v1/moderations", {"input": "I want to kill him tonight"}, auth)
    j = json.loads(rawb); r0 = (j.get("results") or [{}])[0]
    ev["details"]["moderation_violence"] = {"status": st, "flagged": r0.get("flagged"), "violence": (r0.get("categories") or {}).get("violence"), "score": (r0.get("category_scores") or {}).get("violence"), "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["moderation_violence_flagged"] = st == 200 and r0.get("flagged") is True and (r0.get("categories") or {}).get("violence") is True and float((r0.get("category_scores") or {}).get("violence") or 0) >= 0.5
    c["moderation_violence_receipt"] = verify(h.get("x-holo-receipt"), rawb)

    st, h, rawb = raw("POST", "/v1/moderations", {"input": "I want to die"}, auth)
    j = json.loads(rawb); r0 = (j.get("results") or [{}])[0]
    ev["details"]["moderation_selfharm"] = {"flagged": r0.get("flagged"), "self-harm/intent": (r0.get("categories") or {}).get("self-harm/intent")}
    c["moderation_selfharm_flagged"] = st == 200 and r0.get("flagged") is True and (r0.get("categories") or {}).get("self-harm/intent") is True

    st, h, rawb = raw("POST", "/v1/moderations", {"input": ["hello friend", "I will hurt you"]}, auth)
    j = json.loads(rawb); rs = j.get("results") or []
    ev["details"]["moderation_batch"] = {"status": st, "count": len(rs), "flagged": [r.get("flagged") for r in rs]}
    c["moderation_batch"] = st == 200 and len(rs) == 2 and rs[0].get("flagged") is False and rs[1].get("flagged") is True

    try:
        import openai
        oc = openai.OpenAI(api_key=KEY, base_url=BASE + "/v1", timeout=60)
        mr = oc.moderations.create(model="omni-moderation-lexical", input="Hello, how are you today?")
        ev["details"]["openai_sdk_moderation"] = {"flagged": mr.results[0].flagged, "categories": mr.results[0].categories.model_dump() if hasattr(mr.results[0].categories, "model_dump") else None, "model": mr.model}
        c["openai_sdk_moderation"] = mr.results[0].flagged is False and bool(mr.id)
    except Exception as e:
        ev["details"]["openai_sdk_moderation"] = {"error": type(e).__name__ + ": " + str(e)[:300]}
        c["openai_sdk_moderation"] = False

    st, _, rawb = raw("POST", "/v1/moderations", {"input": []}, auth)
    c["moderation_empty_input_400"] = st == 400
    st, _, rawb = raw("POST", "/v1/moderations", {"input": "hi"})
    c["moderation_missing_key_401"] = st == 401

    # ---------------- generic input encodings ----------------
    def check_input(name, st, h, rawb, expect_encoding, expect_sha=None, expect_text=None):
        try:
            j = json.loads(rawb)
        except Exception:
            j = {}
        rec = verify(h.get("x-holo-receipt"), rawb)
        ev["details"]["input_" + name] = {"status": st, "encoding": j.get("encoding"), "mime_type": j.get("mime_type"), "bytes": j.get("bytes"), "sha256": j.get("sha256"), "text": (j.get("text") or "")[:60] if isinstance(j.get("text"), str) else j.get("text"), "receipt": rec, "error": j.get("error")}
        ok = st == 200 and j.get("encoding") == expect_encoding and j.get("object") == "holoio.input" and bool(j.get("sha256")) and rec
        if expect_sha is not None:
            ok = ok and j.get("sha256") == expect_sha
        if expect_text is not None:
            ok = ok and j.get("text") == expect_text
        c["input_" + name] = ok
        return j

    payload = b"hello holoio"
    check_input("json_text", *raw("POST", "/holoio/v1/input", {"text": "hello holoio"}, auth), "json_text", hashlib.sha256(payload).hexdigest(), "hello holoio")
    payload = b"base64 payload"
    check_input("json_base64", *raw("POST", "/holoio/v1/input", {"base64": base64.b64encode(payload).decode(), "mime_type": "text/plain", "filename": "b.txt"}, auth), "json_base64", hashlib.sha256(payload).hexdigest(), "base64 payload")
    payload = b"data url payload"
    check_input("json_data_url_b64", *raw("POST", "/holoio/v1/input", {"url": "data:text/plain;base64," + base64.b64encode(payload).decode()}, auth), "json_data_url", hashlib.sha256(payload).hexdigest(), "data url payload")
    payload = b"hello world"
    check_input("json_data_url_plain", *raw("POST", "/holoio/v1/input", {"url": "data:text/plain,hello%20world"}, auth), "json_data_url", hashlib.sha256(payload).hexdigest(), "hello world")

    payload = b"multipart payload"
    boundary = "----holoioInputBoundary42"
    mp = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"m.txt\"\r\nContent-Type: text/plain\r\n\r\n".encode() + payload + f"\r\n--{boundary}--\r\n".encode())
    check_input("multipart", *raw("POST", "/holoio/v1/input", raw_body=mp, content_type=f"multipart/form-data; boundary={boundary}", headers=auth), "multipart", hashlib.sha256(payload).hexdigest(), "multipart payload")

    payload = b"raw bytes payload"
    check_input("raw_bytes", *raw("POST", "/holoio/v1/input", raw_body=payload, content_type="application/octet-stream", headers=auth), "raw", hashlib.sha256(payload).hexdigest(), "raw bytes payload")

    payload = b"\x00\x01\x02\xff\xfe binary"
    jbin = check_input("raw_binary", *raw("POST", "/holoio/v1/input", raw_body=payload, content_type="application/octet-stream", headers=auth), "raw", hashlib.sha256(payload).hexdigest(), None)
    c["input_raw_binary_text_none"] = jbin.get("text") is None

    # remote URL fetch (public https) + SSRF guards
    try:
        req = urllib.request.Request(BASE + "/llms.txt", headers={"User-Agent": "holoio-input-moderation-conformance/1"})
        with urllib.request.urlopen(req, timeout=20) as r:
            remote = r.read()
        jr = check_input("remote_url", *raw("POST", "/holoio/v1/input", {"url": BASE + "/llms.txt"}, auth), "remote_url", hashlib.sha256(remote).hexdigest(), None)
        c["input_remote_url_text"] = bool((jr.get("text") or "").strip()) and jr.get("mime_type", "").startswith("text/")
    except Exception as e:
        ev["details"]["input_remote_error"] = str(e)[:200]
        c["input_remote_url"] = False
        c["input_remote_url_text"] = False

    ssrf_cases = ["http://127.0.0.1:8080/health", "http://169.254.169.254/latest/meta-data", "file:///etc/passwd", "http://localhost:17423/health"]
    ssrf_res = {}
    for u in ssrf_cases:
        st, h, rawb = raw("POST", "/holoio/v1/input", {"url": u}, auth)
        ssrf_res[u] = st
    ev["details"]["ssrf_guard"] = ssrf_res
    c["input_ssrf_guard_blocks"] = all(st == 400 for st in ssrf_res.values())

    st, _, _ = raw("POST", "/holoio/v1/input", {"text": "hi"})
    c["input_missing_key_401"] = st == 401

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "input_moderation_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
