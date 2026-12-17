#!/usr/bin/env python3
"""HoloIO deterministic MIME pipeline conformance: text/html, csv table, json canonicalize, PDF layout, OCR+layout, ASR, code exec, post-processing, passthrough, per-stage hashes inside hr1 receipt."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import pathlib
import time
import urllib.error
import urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = "https://rpc.holosol.xyz"
URL = BASE + "/holoio/v1/mime/process"
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))


def raw(method: str, url: str, body=None):
    h = {"User-Agent": "holoio-mime-conformance/1", "Accept": "application/json"}
    if body is not None:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def parse_hr1(hdr: str | None):
    if not hdr or not hdr.startswith("hr1."):
        return None
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
        PUB.verify(base64.urlsafe_b64decode(pad(sb64)), f"hr1.{kid}.{pb64}".encode())
        return json.loads(base64.urlsafe_b64decode(pad(pb64)))
    except Exception:
        return None


def verify_pipeline(hdr, rawb, obj) -> bool:
    rc = parse_hr1(hdr)
    if not rc:
        return False
    stages = obj.get("stages") or []
    compact = [{"name": s["name"], "version": s["version"], "params": s["params"], "input_sha256": s["input_sha256"], "output_sha256": s["output_sha256"]} for s in stages]
    stages_root = hashlib.sha256(json.dumps(compact, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    return (rc.get("body") == hashlib.sha256(rawb).hexdigest() and rc.get("slot", 0) > 0 and rc.get("kind") == "mime_pipeline"
            and rc.get("pipeline") == "holoio-mime/1" and rc.get("stages") == compact and rc.get("stages_root") == stages_root == obj.get("stages_root")
            and rc.get("input_sha") == obj["input"]["sha256"] and rc.get("output_sha") == obj["output"]["sha256"]
            and rc.get("mime_in") == obj["input"]["mime"] and rc.get("mime_out") == obj["output"]["mime"])


def make_pdf(text: str) -> bytes:
    stream = f"BT /F1 24 Tf 72 700 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, o in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def make_ocr_png() -> bytes:
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (700, 170), "white")
    d = ImageDraw.Draw(img)
    font = None
    for fp in ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Helvetica.ttc"):
        try:
            font = ImageFont.truetype(fp, 56)
            break
        except Exception:
            pass
    if font is None:
        font = ImageFont.load_default()
    d.text((30, 45), "HOLOIO OCR TEST", fill="black", font=font)
    buf = io.BytesIO(); img.save(buf, format="PNG")
    return buf.getvalue()


def main() -> int:
    ev = {"schema": "holoio/mime-pipeline-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]

    st, h, rawb = raw("GET", BASE + "/holoio/v1/mime/health")
    hj = json.loads(rawb) if st == 200 else {}
    procs = hj.get("processors") or {}
    ev["details"]["health"] = {"status": st, "processors": procs}
    c["mime_health_and_processor_versions"] = st == 200 and hj.get("ok") is True and all(procs.get(k) and not str(procs.get(k)).startswith("unavailable") for k in ("tesseract", "pdftotext", "faster_whisper", "pypdf", "python"))

    def run_case(name, mime, data: bytes, out_mime=None):
        body = {"mime": mime, "base64": base64.b64encode(data).decode()}
        if out_mime:
            body["out_mime"] = out_mime
        st, h, rawb = raw("POST", URL, body)
        try:
            obj = json.loads(rawb) if st == 200 else json.loads(rawb)
        except Exception:
            obj = {}
        rec = verify_pipeline(h.get("x-holo-receipt"), rawb, obj) if st == 200 else False
        det = {"status": st, "mime_out": (obj.get("output") or {}).get("mime"), "stages": [s.get("name") for s in (obj.get("stages") or [])],
               "receipt_stages_verified": rec, "error": obj.get("error"), "stages_root": obj.get("stages_root")}
        if st == 200:
            det["text"] = ((obj.get("output") or {}).get("text") or "")[:160]
        ev["details"][name] = det
        return st, obj, rec

    # text/html
    html_data = b"<html><body><h1>Hello</h1><script>bad()</script><p>World &amp; friends</p></body></html>"
    st, obj, rec = run_case("html_to_text", "text/html", html_data)
    txt = ((obj.get("output") or {}).get("text") or "")
    c["html_to_text_stage_receipt"] = st == 200 and rec and "Hello" in txt and "World & friends" in txt and "bad()" not in txt and [s["name"] for s in obj["stages"]] == ["html_to_text"]
    c["stage_hash_chain_html"] = st == 200 and obj["stages"][0]["input_sha256"] == hashlib.sha256(html_data).hexdigest() and obj["stages"][0]["output_sha256"] == obj["output"]["sha256"]

    # csv table
    csv_data = b"name,score\nalice,10\nbob,7\n"
    st, obj, rec = run_case("csv_table", "text/csv", csv_data)
    out = obj.get("output") or {}
    parsed = json.loads(out.get("text") or "{}") if st == 200 else {}
    c["csv_table_parse_receipt"] = st == 200 and rec and out.get("mime") == "application/json" and parsed.get("columns") == ["name", "score"] and parsed.get("row_count") == 2 and parsed["rows"][0] == {"name": "alice", "score": "10"} and obj["stages"][0]["name"] == "table_parse"

    # json canonicalize
    json_data = b'{"b":1,"a":[2,3]}'
    st, obj, rec = run_case("json_canonicalize", "application/json", json_data)
    c["json_canonicalize_receipt"] = st == 200 and rec and ((obj.get("output") or {}).get("text") == '{"a":[2,3],"b":1}') and obj["stages"][0]["name"] == "json_canonicalize"

    # PDF layout extraction
    pdf_data = make_pdf("HoloIO PDF test 42")
    st, obj, rec = run_case("pdf_layout", "application/pdf", pdf_data)
    ptxt = ((obj.get("output") or {}).get("text") or "")
    c["pdf_layout_text_receipt"] = st == 200 and rec and "HoloIO PDF test 42" in ptxt and obj["stages"][0]["name"] == "pdf_layout_text" and obj["stages"][0]["input_sha256"] == hashlib.sha256(pdf_data).hexdigest()

    # image OCR + layout
    png_data = make_ocr_png()
    st, obj, rec = run_case("ocr_image", "image/png", png_data)
    out = obj.get("output") or {}
    try:
        ocr_obj = json.loads(out.get("text") or "{}") if st == 200 else {}
    except Exception:
        ocr_obj = {}
    otxt = (ocr_obj.get("text") or "").upper()
    ev["details"]["ocr_image"]["structured_text"] = otxt[:160]
    ev["details"]["ocr_image"]["word_count"] = ocr_obj.get("word_count")
    c["ocr_layout_text_receipt"] = st == 200 and rec and "HOLOIO" in otxt and "OCR" in otxt and int(ocr_obj.get("word_count") or 0) >= 2 and "ocr_layout_tsv" in [s["name"] for s in obj["stages"]] and len(str(ocr_obj.get("layout_tsv_sha256") or "")) == 64

    # audio ASR
    wav_path = pathlib.Path("/tmp/holoio_asr.wav")
    if not wav_path.exists():
        import subprocess
        subprocess.run(["say", "-o", str(wav_path), "--file-format=WAVE", "--data-format=LEI16@16000", "hello world this is a test of the holoio pipeline"], check=False)
    wav_data = wav_path.read_bytes()
    st, obj, rec = run_case("audio_asr", "audio/wav", wav_data)
    out = obj.get("output") or {}
    try:
        asr_obj = json.loads(out.get("text") or "{}") if st == 200 else {}
    except Exception:
        asr_obj = {}
    asr_txt = (asr_obj.get("text") or "").lower()
    ev["details"]["audio_asr"]["asr_text"] = asr_txt[:160]
    c["audio_decode_asr_receipt"] = st == 200 and rec and ("hello" in asr_txt or "holoio" in asr_txt) and int(asr_obj.get("duration_s") or 0) > 0 and [s["name"] for s in obj["stages"]][:2] == ["audio_decode_16k_mono_pyav", "asr_transcribe"]

    # code exec sandbox
    code = b"print(6*7)\n"
    st, obj, rec = run_case("code_exec", "application/x-python", code)
    out = obj.get("output") or {}
    try:
        code_obj = json.loads(out.get("text") or "{}") if st == 200 else {}
    except Exception:
        code_obj = {}
    c["code_exec_python_receipt"] = st == 200 and rec and code_obj.get("exit_code") == 0 and code_obj.get("stdout") == "42\n" and obj["stages"][0]["name"] == "code_exec_python_isolated"
    # timeout guard
    st_t, obj_t, rec_t = run_case("code_exec_timeout", "application/x-python", b"while True:\n    pass\n")
    try:
        code_t = json.loads(((obj_t.get("output") or {}).get("text")) or "{}") if st_t == 200 else {}
    except Exception:
        code_t = {}
    c["code_exec_timeout_enforced"] = st_t == 200 and rec_t and code_t.get("exit_code") in (-9, 124) and code_t.get("stdout") == ""

    # post-process out_mime markdown
    st, obj, rec = run_case("csv_to_markdown", "text/csv", csv_data, out_mime="text/markdown")
    out = obj.get("output") or {}
    c["postprocess_markdown_receipt"] = st == 200 and rec and out.get("mime") == "text/markdown" and (out.get("text") or "").startswith("```") and "alice" in (out.get("text") or "") and any(s["name"].startswith("postprocess_to_text_markdown") for s in obj["stages"])

    # binary passthrough any MIME in/out
    raw_bin = b"\x00\x01binary\xff"
    st, obj, rec = run_case("binary_passthrough", "application/x-custom-binary", raw_bin, out_mime="application/octet-stream")
    out = obj.get("output") or {}
    decoded = base64.b64decode(out.get("base64") or "") if out.get("base64") else b""
    c["binary_passthrough_any_mime_receipt"] = st == 200 and rec and out.get("mime") == "application/octet-stream" and decoded == raw_bin and obj["stages"][0]["name"] == "binary_passthrough"

    # error shapes
    st1, _, _ = raw("POST", URL, {"mime": "application/pdf", "base64": base64.b64encode(b"not a pdf").decode()})
    st2, _, _ = raw("POST", URL, {"mime": "text/plain"})
    st3, _, _ = raw("POST", URL, {"mime": "application/json", "text": "{bad json"})
    ev["details"]["errors"] = {"bad_pdf": st1, "missing_data": st2, "bad_json": st3}
    c["mime_error_shapes_400"] = st1 == 400 and st2 == 400 and st3 == 400

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "mime_pipeline_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    print(json.dumps({k: {x: ev["details"][k].get(x) for x in ("status", "mime_out", "stages", "receipt_stages_verified", "text", "structured_text", "asr_text", "error")} for k in ("ocr_image", "audio_asr", "code_exec")}, indent=1)[:1200])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
