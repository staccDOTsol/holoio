#!/usr/bin/env python3
"""HoloIO deterministic MIME pre/post processor pipeline (holoio-mime.service, port 17470).

Any MIME in -> pinned deterministic pre-processors -> optional post-processor to requested MIME out.
Processors: text/html/plain/markdown, json canonicalize, csv/tsv table, PDF layout text (pdftotext -layout),
image OCR + layout TSV (tesseract --psm 6 single thread), audio ASR (ffmpeg decode + faster-whisper tiny.en greedy),
code exec (python3 -I in temp cwd with rlimit CPU/AS/NOFILE/FSIZE + timeout), binary passthrough metadata.
Every stage output is hashed; the hr1 Ed25519 receipt includes the stage list and stages_root.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import html as html_mod
import io
import json
import os
import pathlib
import platform
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import holoio_openai_adapter as adapter  # noqa: E402

HOST = "127.0.0.1"
PORT = int(os.environ.get("HOLOIO_MIME_PORT", "17470"))
PIPELINE = "holoio-mime/1"
_ASR = {"model": None}
_VERS = {}


def sha256(data) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _cmd_version(cmd: list[str]) -> str:
    key = cmd[0]
    if key in _VERS:
        return _VERS[key]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        out = (p.stdout or p.stderr).strip().splitlines()
        v = out[0].strip() if out else "unknown"
    except Exception as e:
        v = "unavailable: " + type(e).__name__
    _VERS[key] = v
    return v


def processor_versions() -> dict:
    return {
        "tesseract": _cmd_version(["tesseract", "--version"]),
        "pdftotext": _cmd_version(["pdftotext", "-v"]),
        "av": _pkg_version("av"),
        "faster_whisper": _pkg_version("faster-whisper"),
        "pypdf": _pkg_version("pypdf"),
        "python": platform.python_version(),
        "pipeline": PIPELINE,
    }


def _pkg_version(name: str) -> str:
    try:
        from importlib.metadata import version
        return version(name)
    except Exception:
        return "unavailable"


def make_stage(name: str, version: str, inp: bytes, out: bytes, params: dict | None = None) -> dict:
    return {"name": name, "version": version, "params": params or {}, "input_sha256": sha256(inp), "output_sha256": sha256(out), "output_bytes": len(out)}


def html_to_text(data: bytes) -> bytes:
    t = data.decode("utf-8", "replace")
    t = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", t)
    t = re.sub(r"(?s)<[^>]+>", " ", t)
    t = html_mod.unescape(t)
    lines = [" ".join(ln.split()) for ln in t.splitlines()]
    return ("\n".join(ln for ln in lines if ln) + "\n").encode("utf-8")


def asr_model():
    if _ASR["model"] is None:
        from faster_whisper import WhisperModel
        _ASR["model"] = WhisperModel("tiny.en", device="cpu", compute_type="int8", cpu_threads=1, download_root=os.environ.get("HF_HOME", "/opt/holoio-mime/hf"))
    return _ASR["model"]


def run_code(src: bytes) -> tuple[bytes, dict]:
    tmpd = tempfile.mkdtemp(prefix="holoio_mime_code_")
    path = os.path.join(tmpd, "main.py")
    with open(path, "wb") as f:
        f.write(src)

    def limits():
        resource.setrlimit(resource.RLIMIT_CPU, (3, 3))
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
        resource.setrlimit(resource.RLIMIT_FSIZE, (1 * 1024 * 1024, 1 * 1024 * 1024))
    try:
        p = subprocess.run([sys.executable, "-I", path], cwd=tmpd, env={"PATH": "/usr/bin:/bin", "PYTHONHASHSEED": "0", "LC_ALL": "C.UTF-8"},
                           capture_output=True, timeout=5, preexec_fn=limits)
        out = {"exit_code": p.returncode, "stdout": p.stdout.decode("utf-8", "replace"), "stderr": p.stderr.decode("utf-8", "replace")[:2000]}
    except subprocess.TimeoutExpired:
        out = {"exit_code": 124, "stdout": "", "stderr": "timeout after 5s"}
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)
    return canon(out), out


def process(mime: str, data: bytes, out_mime: str | None = None) -> dict:
    mime = (mime or "application/octet-stream").split(";")[0].strip().lower()
    stages: list[dict] = []
    versions = processor_versions()
    result = {"text": None, "structured": None}
    default_out = "application/json"
    deterministic = True
    note = ""

    if mime in ("text/html", "application/xhtml+xml"):
        out = html_to_text(data)
        stages.append(make_stage("html_to_text", versions["pipeline"], data, out, {"strip_scripts_styles": True}))
        result["text"] = out.decode("utf-8"); result["structured"] = {"text": result["text"]}; default_out = "text/plain"
    elif mime in ("text/plain", "text/markdown"):
        try:
            txt = data.decode("utf-8")
        except Exception:
            txt = data.decode("utf-8", "replace")
        out = txt.encode("utf-8")
        stages.append(make_stage("text_normalize", versions["pipeline"], data, out, {"encoding": "utf-8"}))
        result["text"] = txt; result["structured"] = {"text": txt}; default_out = "text/plain"
    elif mime == "application/json":
        try:
            obj = json.loads(data.decode("utf-8"))
        except Exception as e:
            raise ValueError("invalid JSON input: " + str(e)[:120])
        out = canon(obj)
        stages.append(make_stage("json_canonicalize", versions["pipeline"], data, out, {"sort_keys": True, "separators": "compact"}))
        result["structured"] = obj; result["text"] = out.decode("utf-8"); default_out = "application/json"
    elif mime in ("text/csv", "text/tab-separated-values", "application/csv"):
        delim = "\t" if "tab" in mime else ","
        txt = data.decode("utf-8-sig", "replace")
        rows = list(csv.reader(io.StringIO(txt), delimiter=delim))
        header = rows[0] if rows else []
        body_rows = rows[1:] if rows else []
        records = [dict(zip(header, r + [""] * (len(header) - len(r)))) for r in body_rows]
        obj = {"columns": header, "rows": records, "row_count": len(records)}
        out = canon(obj)
        stages.append(make_stage("table_parse", versions["pipeline"], data, out, {"delimiter": delim, "header": True}))
        result["structured"] = obj; result["text"] = out.decode("utf-8"); default_out = "application/json"
    elif mime == "application/pdf":
        ext = ".pdf"
        with tempfile.NamedTemporaryFile("wb", suffix=ext, delete=False, dir="/tmp") as f:
            f.write(data); path = f.name
        try:
            p = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", path, "-"], capture_output=True, timeout=20)
            if p.returncode != 0:
                raise ValueError("pdftotext failed: " + (p.stderr or b"").decode("utf-8", "replace")[:200])
            out = p.stdout
        finally:
            os.unlink(path)
        stages.append(make_stage("pdf_layout_text", versions["pdftotext"], data, out, {"layout": True, "encoding": "UTF-8"}))
        result["text"] = out.decode("utf-8", "replace"); result["structured"] = {"text": result["text"], "pages_text_bytes": len(out)}; default_out = "text/plain"
    elif mime.startswith("image/"):
        suffix = ".png" if "png" in mime else (".jpg" if "jpeg" in mime or "jpg" in mime else ".img")
        with tempfile.NamedTemporaryFile("wb", suffix=suffix, delete=False, dir="/tmp") as f:
            f.write(data); path = f.name
        try:
            env = {"PATH": "/usr/bin:/bin", "OMP_THREAD_LIMIT": "1", "LC_ALL": "C.UTF-8"}
            p = subprocess.run(["tesseract", path, "stdout", "--psm", "6", "-l", "eng"], capture_output=True, timeout=30, env=env)
            if p.returncode != 0:
                raise ValueError("tesseract failed: " + (p.stderr or b"").decode("utf-8", "replace")[:200])
            text_bytes = p.stdout
            p2 = subprocess.run(["tesseract", path, "stdout", "--psm", "6", "-l", "eng", "tsv"], capture_output=True, timeout=30, env=env)
            tsv_bytes = p2.stdout
        finally:
            os.unlink(path)
        words = []
        tsv_lines = tsv_bytes.decode("utf-8", "replace").splitlines()
        for ln in tsv_lines[1:]:
            parts = ln.split("\t")
            if len(parts) >= 12 and parts[11].strip():
                try:
                    words.append({"text": parts[11], "conf": float(parts[10]), "left": int(parts[6]), "top": int(parts[7]), "width": int(parts[8]), "height": int(parts[9]), "line": [int(parts[2]), int(parts[3]), int(parts[4]), int(parts[5])]})
                except Exception:
                    pass
        stages.append(make_stage("ocr_text", versions["tesseract"], data, text_bytes, {"psm": 6, "lang": "eng", "omp_thread_limit": 1}))
        stages.append(make_stage("ocr_layout_tsv", versions["tesseract"], data, tsv_bytes, {"psm": 6, "lang": "eng", "format": "tsv"}))
        obj = {"text": text_bytes.decode("utf-8", "replace").strip(), "words": words, "word_count": len(words), "layout_tsv_sha256": sha256(tsv_bytes)}
        out = canon(obj)
        stages.append(make_stage("ocr_combine", versions["pipeline"], text_bytes + tsv_bytes, out, {"fields": ["text", "words", "layout_tsv_sha256"]}))
        result["text"] = obj["text"]; result["structured"] = obj; default_out = "application/json"
    elif mime.startswith("audio/"):
        suffix = ".wav" if "wav" in mime else (".mp3" if "mpeg" in mime or "mp3" in mime else (".ogg" if "ogg" in mime else ".audio"))
        with tempfile.NamedTemporaryFile("wb", suffix=suffix, delete=False, dir="/tmp") as f:
            f.write(data); path = f.name
        try:
            import numpy as np
            try:
                import av as _av
                if not getattr(_av.open, "_holoio_compat", False):
                    _orig_open = _av.open
                    def _open_compat(*a, **kw):
                        kw.pop("metadata_errors", None)
                        return _orig_open(*a, **kw)
                    _open_compat._holoio_compat = True
                    _av.open = _open_compat
            except Exception:
                pass
            from faster_whisper.audio import decode_audio
            audio = decode_audio(path, sampling_rate=16000)
            pcm = np.asarray(audio, dtype="<f4").tobytes()
            stages.append(make_stage("audio_decode_16k_mono_pyav", "pyav " + versions["av"], data, pcm, {"sampling_rate": 16000, "channels": 1, "dtype": "float32"}))
            model = asr_model()
            segs, info = model.transcribe(audio, beam_size=1, temperature=0.0, vad_filter=False, condition_on_previous_text=False)
            seg_list = []
            for s in segs:
                seg_list.append({"start": round(float(s.start), 3), "end": round(float(s.end), 3), "text": s.text.strip()})
            text = " ".join(s["text"] for s in seg_list).strip()
            obj = {"text": text, "language": getattr(info, "language", "en"), "duration_s": round(float(getattr(info, "duration", 0.0) or 0.0), 3), "segments": seg_list, "model": "tiny.en"}
            out = canon(obj)
            stages.append(make_stage("asr_transcribe", "faster-whisper " + versions["faster_whisper"], pcm, out, {"model": "tiny.en", "beam_size": 1, "temperature": 0.0, "compute_type": "int8", "cpu_threads": 1}))
        finally:
            try: os.unlink(path)
            except OSError: pass
        result["text"] = obj["text"]; result["structured"] = obj; default_out = "application/json"
    elif mime in ("application/x-python", "text/x-python", "text/x-python-code"):
        out, obj = run_code(data)
        stages.append(make_stage("code_exec_python_isolated", "python " + versions["python"], data, out, {"argv": ["python3", "-I"], "rlimit_cpu_s": 3, "rlimit_as_mb": 512, "rlimit_nofile": 64, "timeout_s": 5, "cwd": "tempdir", "env": "minimal"}))
        result["text"] = obj["stdout"]; result["structured"] = obj; default_out = "application/json"
    else:
        obj = {"mime": mime, "bytes": len(data), "sha256": sha256(data), "base64": base64.b64encode(data).decode("ascii")}
        out = canon(obj)
        stages.append(make_stage("binary_passthrough", versions["pipeline"], data, out, {"encode": "base64", "mime": mime}))
        result["structured"] = obj; default_out = "application/json"; result["passthrough_bytes"] = data

    # Post-process to requested out_mime
    requested = (out_mime or default_out).split(";")[0].strip().lower()
    if result.get("passthrough_bytes") is not None and requested in (mime, "application/octet-stream"):
        final_bytes = result["passthrough_bytes"]; final_mime = mime if requested == mime else "application/octet-stream"
    elif requested == "text/plain":
        txt = result["text"] if result["text"] is not None else json.dumps(result["structured"], sort_keys=True, separators=(",", ":"))
        final_bytes = txt.encode("utf-8"); final_mime = "text/plain"
    elif requested == "text/markdown":
        txt = result["text"] if result["text"] is not None else json.dumps(result["structured"], sort_keys=True, separators=(",", ":"))
        final_bytes = ("```\n" + txt + "\n```\n").encode("utf-8"); final_mime = "text/markdown"
    elif requested == "text/html":
        txt = result["text"] if result["text"] is not None else json.dumps(result["structured"], sort_keys=True, separators=(",", ":"))
        final_bytes = ("<pre>" + html_mod.escape(txt) + "</pre>\n").encode("utf-8"); final_mime = "text/html"
    else:
        requested = "application/json"
        obj = result["structured"] if result["structured"] is not None else {"text": result["text"]}
        final_bytes = canon(obj); final_mime = "application/json"
    try:
        final_text = final_bytes.decode("utf-8")
    except Exception:
        final_text = None
    if out_mime and requested != default_out:
        stages.append(make_stage("postprocess_to_" + requested.replace("/", "_"), versions["pipeline"], canon(result["structured"] or {"text": result["text"]}), final_bytes, {"out_mime": requested}))
    return {"stages": stages, "final_mime": final_mime, "final_bytes": final_bytes, "final_text": final_text, "structured": result["structured"], "default_out": default_out, "deterministic": deterministic, "note": note}


def make_mime_receipt(body: bytes, input_sha: str, output_sha: str, stages: list, slot: int, mime_in: str, mime_out: str) -> tuple[str, dict]:
    key, kid, _pub = adapter.load_key()
    stages_compact = [{"name": s["name"], "version": s["version"], "params": s["params"], "input_sha256": s["input_sha256"], "output_sha256": s["output_sha256"]} for s in stages]
    stages_root = sha256(canon(stages_compact))
    rc = {
        "body": sha256(body), "f": "holo-f/1", "id": sha256(os.urandom(32)), "input_sha": input_sha, "kind": "mime_pipeline",
        "model_sha": sha256("holoio-mime/1"), "output_sha": output_sha, "payment": None, "sig_alg": "ed25519",
        "slot": int(slot), "ts": int(time.time() * 1000), "v": "holo/receipt/1", "verification": {"ref": None, "status": "unverified"},
        "pipeline": "holoio-mime/1", "mime_in": mime_in, "mime_out": mime_out, "stages": stages_compact, "stages_root": stages_root,
    }
    pb64 = adapter.b64u(adapter.canonical_json(rc))
    sig = key.sign(f"hr1.{kid}.{pb64}".encode("ascii"))
    return f"hr1.{kid}.{pb64}.{adapter.b64u(sig)}", rc


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def _send(self, status: int, body: bytes, extra: dict | None = None, ct: str = "application/json; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Expose-Headers", "X-Holo-Receipt, X-Holoio-Adapter")
        for k, v in (extra or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def do_OPTIONS(self):
        return self._send(204, b"")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/holoio/v1/mime/health":
            return self._send(200, json.dumps({"ok": True, "service": "holoio-mime/1", "processors": processor_versions()}, separators=(",", ":")).encode())
        if path == "/holoio/v1/mime/processors":
            return self._send(200, json.dumps({"ok": True, "pipeline": PIPELINE, "processors": processor_versions(),
                                               "capabilities": {"pre": ["html_to_text", "text_normalize", "json_canonicalize", "table_parse", "pdf_layout_text", "ocr_text", "ocr_layout_tsv", "audio_decode_16k_mono", "asr_transcribe", "code_exec_python_isolated", "binary_passthrough"],
                                                                "post": ["text/plain", "application/json", "text/markdown", "text/html", "application/octet-stream"]},
                                               "replay": {"all_stages_hashed": True, "deterministic": True}}, separators=(",", ":")).encode())
        return self._send(404, json.dumps({"error": {"message": "not found", "type": "not_found"}}).encode())

    def _audio_receipt_headers(self, path: str, body: bytes, extra: dict | None = None) -> dict:
        h = dict(extra or {})
        slot = adapter.finalized_slot()
        if slot > 0:
            hdr, _ = adapter.make_receipt_header(body, sha256(path), sha256(body), "audio", "holoio-audio", slot)
            h["X-Holo-Receipt"] = hdr
            h["X-Holoio-Adapter"] = "holoio-audio"
        return h

    def _handle_transcription(self, path: str):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(min(max(n, 0), 25_000_000)) if n > 0 else b""
        except Exception:
            raw = b""
        session = adapter.extract_session(self.headers)
        if not session:
            return self._send(401, json.dumps({"error": {"message": "Provide Authorization: Bearer hs_... or X-Holosol-Session", "type": "authentication_error"}}).encode())
        try:
            if n <= 0 or n > 25_000_000:
                raise ValueError("invalid content length")
            ct = self.headers.get("Content-Type") or ""
            parts = adapter.parse_multipart(ct, raw) if "multipart/form-data" in ct.lower() else {}
            fp = parts.get("file") or next((v for v in parts.values() if v.get("filename")), None)
            if not fp:
                raise ValueError("multipart file field required")
            data = fp["content"]; fname = fp.get("filename") or "audio.wav"
            fmt = (parts.get("response_format") or {}).get("content", b"json").decode("utf-8", "replace").strip() or "json"
        except Exception as e:
            return self._send(400, json.dumps({"error": {"message": str(e)[:200], "type": "invalid_request_error"}}).encode())
        suffix = os.path.splitext(fname)[1] or ".wav"
        with tempfile.NamedTemporaryFile("wb", suffix=suffix, delete=False, dir="/tmp") as f:
            f.write(data); pth = f.name
        try:
            if not _ASR["model"]:
                try:
                    import av as _av
                    if not getattr(_av.open, "_holoio_compat", False):
                        _orig_open = _av.open
                        def _open_compat(*a, **kw):
                            kw.pop("metadata_errors", None)
                            return _orig_open(*a, **kw)
                        _open_compat._holoio_compat = True
                        _av.open = _open_compat
                except Exception:
                    pass
            from faster_whisper.audio import decode_audio
            import numpy as np
            audio = decode_audio(pth, sampling_rate=16000)
            model = asr_model()
            segs, info = model.transcribe(audio, beam_size=1, temperature=0.0, vad_filter=False, condition_on_previous_text=False)
            text = " ".join(s0.text.strip() for s0 in segs).strip()
        except Exception as e:
            return self._send(400, json.dumps({"error": {"message": "transcription failed: " + str(e)[:200], "type": "processor_error"}}).encode())
        finally:
            try: os.unlink(pth)
            except OSError: pass
        if fmt == "text":
            body = text.encode("utf-8")
            return self._send(200, body, self._audio_receipt_headers(path, body), ct="text/plain; charset=utf-8")
        obj = {"text": text, "task": "translate" if path.endswith("translations") else "transcribe", "language": getattr(info, "language", "en"), "duration": round(float(getattr(info, "duration", 0.0) or 0.0), 3), "model": "tiny.en"}
        body = json.dumps(obj, separators=(",", ":")).encode()
        return self._send(200, body, self._audio_receipt_headers(path, body))

    def _handle_speech(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw_body = self.rfile.read(min(max(n, 0), 200_000)) if n > 0 else b""
        except Exception:
            n, raw_body = 0, b""
        session = adapter.extract_session(self.headers)
        if not session:
            return self._send(401, json.dumps({"error": {"message": "Provide Authorization: Bearer hs_... or X-Holosol-Session", "type": "authentication_error"}}).encode())
        try:
            if n <= 0 or n > 200_000:
                raise ValueError("invalid content length")
            req = json.loads(raw_body)
            text = str(req.get("input") or "").strip()
            if not text or len(text) > 2000:
                raise ValueError("input string required (1..2000 chars)")
            fmt = str(req.get("response_format") or "wav").lower()
            rate = int(req.get("speed") and 150 or 150)
        except Exception as e:
            return self._send(400, json.dumps({"error": {"message": str(e)[:200], "type": "invalid_request_error"}}).encode())
        wav = None; out_path = None
        try:
            with tempfile.NamedTemporaryFile("wb", suffix=".wav", delete=False, dir="/tmp") as f:
                wav = f.name
            p = subprocess.run(["espeak-ng", "-w", wav, "-s", "150", "-v", "en-us", text], capture_output=True, timeout=20)
            if p.returncode != 0:
                raise ValueError("espeak-ng failed: " + (p.stderr or b"").decode("utf-8", "replace")[:160])
            data = open(wav, "rb").read()
            if fmt == "wav":
                out_bytes = data; ct = "audio/wav"
            elif fmt == "mp3" and shutil.which("ffmpeg"):
                out_path = wav + ".mp3"
                p2 = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav, "-codec:a", "libmp3lame", "-q:a", "4", out_path], capture_output=True, timeout=20)
                if p2.returncode != 0:
                    raise ValueError("mp3 encode failed")
                out_bytes = open(out_path, "rb").read(); ct = "audio/mpeg"
            else:
                raise ValueError("response_format wav or mp3 supported (mp3 requires ffmpeg)")
        except Exception as e:
            return self._send(400, json.dumps({"error": {"message": str(e)[:200], "type": "processor_error"}}).encode())
        finally:
            for pth in (wav, out_path):
                if pth:
                    try: os.unlink(pth)
                    except OSError: pass
        return self._send(200, out_bytes, self._audio_receipt_headers("/v1/audio/speech", out_bytes), ct=ct)

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path in ("/v1/audio/transcriptions", "/v1/audio/translations"):
            return self._handle_transcription(path)
        if path == "/v1/audio/speech":
            return self._handle_speech()
        if path == "/v1/audio/translations":
            return self._handle_transcription(path)
        if path != "/holoio/v1/mime/process":
            return self._send(404, json.dumps({"error": {"message": "not found", "type": "not_found"}}).encode())
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 7_000_000:
                raise ValueError("invalid content length")
            req = json.loads(self.rfile.read(n))
            if not isinstance(req, dict):
                raise ValueError("JSON object required")
            mime = str(req.get("mime") or "application/octet-stream")
            if isinstance(req.get("base64"), str):
                data = base64.b64decode(req["base64"])
            elif isinstance(req.get("text"), str):
                data = req["text"].encode("utf-8")
            else:
                raise ValueError("base64 or text field required")
            if len(data) > 5_000_000:
                raise ValueError("input exceeds 5MB cap")
            out_mime = req.get("out_mime")
        except Exception as e:
            return self._send(400, json.dumps({"error": {"message": str(e)[:200], "type": "invalid_request_error"}}).encode())
        slot = adapter.finalized_slot()
        if slot <= 0:
            return self._send(503, json.dumps({"error": {"message": "Finalized Solana slot unavailable", "type": "service_unavailable_error"}}).encode())
        try:
            res = process(mime, data, out_mime)
        except Exception as e:
            return self._send(400, json.dumps({"error": {"message": str(e)[:240], "type": "processor_error"}}).encode())
        final_bytes = res["final_bytes"]
        stages = res["stages"]
        stages_root = sha256(canon([{"name": s["name"], "version": s["version"], "params": s["params"], "input_sha256": s["input_sha256"], "output_sha256": s["output_sha256"]} for s in stages]))
        obj = {
            "ok": True, "schema": "holoio/mime-pipeline/1", "service": "holoio-mime/1", "pipeline": PIPELINE,
            "input": {"mime": mime.split(";")[0].strip().lower(), "bytes": len(data), "sha256": sha256(data)},
            "output": {"mime": res["final_mime"], "bytes": len(final_bytes), "sha256": sha256(final_bytes), "text": res["final_text"],
                       "base64": (base64.b64encode(final_bytes).decode() if res["final_text"] is None else None)},
            "stages": stages, "stages_root": stages_root, "deterministic": res["deterministic"],
            "replay_policy": {"all_stages_hashed_in_receipt": True, "stages_root_sha256": stages_root, "non_replay_stages": []},
        }
        body = json.dumps(obj, separators=(",", ":")).encode()
        hdr, _rc = make_mime_receipt(body, sha256(data), sha256(final_bytes), stages, slot, obj["input"]["mime"], res["final_mime"])
        return self._send(200, body, {"X-Holo-Receipt": hdr, "X-Holoio-Adapter": "holoio-mime"})


def main():
    print(json.dumps({"service": "holoio-mime/1", "host": HOST, "port": PORT, "processors": processor_versions()}), flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
