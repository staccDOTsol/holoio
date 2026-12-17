#!/usr/bin/env python3
"""Live probe: verify signed X-Holo-Receipt on aichat chat/specialist responses.

Sends real prepaid requests to https://aichat.fyi/v1/chat/completions for:
  - auto model routing to a Qwen4 specialist (JSON, stream=false)
  - explicit graph chat model (JSON, stream=false)
  - auto specialist stream=true (synthesized SSE)
For each response it replay-verifies the X-Holo-Receipt with
swarm.real_receipt.replay_check (decode + HMAC with key from
~/.config/holoio/receipt_keys.json + SHA-256 body commitment + slot/f/kind),
and repeats each request to confirm a fresh signed receipt is emitted.

Writes results/aichat_chat_receipt_probe.json and exits nonzero if not all_ok.

Key source: env HOLOIO_CHAT_KEY or --key-file (default /tmp/recovered_key.txt).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.request
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from swarm.real_receipt import HEADER_NAME, ReplayError, replay_check  # noqa: E402

URL = "https://aichat.fyi/v1/chat/completions"
OUT = ROOT / "results" / "aichat_chat_receipt_probe.json"


def load_keys(path: pathlib.Path | None = None) -> dict[str, bytes]:
    p = path or (pathlib.Path.home() / ".config" / "holoio" / "receipt_keys.json")
    obj = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(obj, dict) and isinstance(obj.get("keys"), dict):
        obj = obj["keys"]
    out: dict[str, bytes] = {}
    for kid, raw in obj.items():
        if not isinstance(kid, str) or not isinstance(raw, str):
            continue
        text = raw.strip()
        try:
            if len(text) % 2 == 0:
                out[kid] = bytes.fromhex(text)
                continue
        except ValueError:
            pass
        out[kid] = text.encode("utf-8")
    return out


def validate_chat_receipt(header: str | None, body_bytes: bytes, keys: dict[str, bytes], expected_kind: str = "inference") -> dict[str, Any]:
    """Replay-verify one signed receipt header against the exact response bytes."""
    res: dict[str, Any] = {
        "header_present": bool(header),
        "header_prefix_ok": bool(header and header.startswith("hr1.")),
        "header_bytes": len(header.encode("utf-8")) if header else 0,
        "body_sha256": hashlib.sha256(body_bytes).hexdigest(),
        "replay": None,
        "receipt": None,
        "ok": False,
        "error": None,
    }
    if not header:
        res["error"] = "X-Holo-Receipt header absent"
        return res
    try:
        rc = replay_check(header, keys, body_bytes, expected_kind=expected_kind, expected_f="holo-f/1", min_slot=1)
    except ReplayError as exc:  # pragma: no cover - defensive
        res["error"] = str(exc)
        return res
    res["replay"] = {"ok": bool(rc.get("ok")), "checks": rc.get("checks"), "error": rc.get("error")}
    rec = rc.get("receipt")
    if isinstance(rec, dict):
        res["receipt"] = {k: rec.get(k) for k in ("v", "kind", "id", "slot", "f", "body", "payment", "verification")}
        res["receipt_body_matches_response"] = rec.get("body") == res["body_sha256"]
    res["ok"] = bool(rc.get("ok"))
    if not res["ok"]:
        res["error"] = rc.get("error") or "replay check failed"
    return res


def _post(chat_key: str, model: str, prompt: str, max_tokens: int, stream: bool) -> dict[str, Any]:
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": max_tokens, "stream": stream}).encode()
    headers = {
        "User-Agent": "holoio-chat-receipt-probe/1",
        "Content-Type": "application/json",
        "Accept": "text/event-stream" if stream else "application/json",
        "X-Holosol-Session": chat_key,
    }
    req = urllib.request.Request(URL, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=70) as r:
            raw = r.read()
            return {
                "http": r.status,
                "content_type": r.headers.get("Content-Type"),
                "resolved_model": r.headers.get("X-Aichat-Resolved-Model"),
                "specialists": r.headers.get("X-Holoio-Specialists"),
                "rail": r.headers.get("X-Aichat-Rail"),
                "credits_charged": r.headers.get("X-Holosol-Credits-Charged"),
                "credits_remaining": r.headers.get("X-Holosol-Credits-Remaining"),
                "receipt_header": r.headers.get(HEADER_NAME),
                "raw": raw,
                "error": None,
            }
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return {"http": exc.code, "raw": raw, "receipt_header": exc.headers.get(HEADER_NAME), "error": f"http {exc.code}: {raw[:200].decode('utf-8', 'replace')}"}
    except Exception as exc:  # noqa: BLE001
        return {"http": None, "raw": b"", "receipt_header": None, "error": f"{type(exc).__name__}: {exc}"}


def parse_output(raw: bytes, stream: bool) -> tuple[str | None, str | None, Any]:
    text = raw.decode("utf-8", "replace")
    if stream:
        out, model, holo = [], None, None
        for line in text.splitlines():
            if not line.startswith("data: "):
                continue
            payload = line[6:].strip()
            if payload == "[DONE]":
                continue
            try:
                j = json.loads(payload)
            except Exception:
                continue
            model = j.get("model") or model
            delta = ((j.get("choices") or [{}])[0].get("delta") or {}).get("content") or ""
            out.append(delta)
            holo = j.get("holoio") or holo
        return "".join(out), model, holo
    try:
        j = json.loads(text)
        content = ((j.get("choices") or [{}])[0].get("message") or {}).get("content")
        return content, j.get("model"), j.get("holoio")
    except Exception:
        return None, None, None


def run_case(name: str, chat_key: str, keys: dict[str, bytes], model: str, prompt: str, max_tokens: int, stream: bool) -> dict[str, Any]:
    def once() -> dict[str, Any]:
        r = _post(chat_key, model, prompt, max_tokens, stream)
        raw = r.pop("raw", b"")
        hdr = r.pop("receipt_header", None)
        output, resp_model, holo = parse_output(raw, stream)
        v = validate_chat_receipt(hdr, raw, keys)
        return {
            "http": r.get("http"),
            "content_type": r.get("content_type"),
            "resolved_model": r.get("resolved_model"),
            "specialists": r.get("specialists"),
            "rail": r.get("rail"),
            "credits_charged": r.get("credits_charged"),
            "credits_remaining": r.get("credits_remaining"),
            "response_model": resp_model,
            "output_preview": (output or "")[:100],
            "route_chosen": ((holo or {}).get("route") or {}).get("chosen") if isinstance(holo, dict) else None,
            "receipt": v,
            "error": r.get("error"),
        }
    first = once()
    repeat = once()
    ok = bool(first["http"] == 200 and first["receipt"]["ok"] and repeat["http"] == 200 and repeat["receipt"]["ok"] and not first["error"])
    return {"model_requested": model, "stream": stream, "prompt": prompt, "first": first, "repeat": repeat, "ok": ok}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--key-file", default=os.environ.get("HOLOIO_CHAT_KEY_FILE", "/tmp/recovered_key.txt"))
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    chat_key = os.environ.get("HOLOIO_CHAT_KEY", "").strip()
    if not chat_key:
        chat_key = pathlib.Path(a.key_file).read_text().strip()
    keys = load_keys()
    cases = {
        "auto_specialist_json": run_case("auto_specialist_json", chat_key, keys, "auto", "Convert hex 0xff to decimal. Answer with the integer only.", 32, False),
        "graph_chat_json": run_case("graph_chat_json", chat_key, keys, "holowire-qwen3.5-9b", "Say hi in one word.", 32, False),
        "auto_specialist_stream": run_case("auto_specialist_stream", chat_key, keys, "auto", "Convert hex 0xff to decimal. Answer with the integer only.", 32, True),
    }
    all_ok = all(c["ok"] for c in cases.values())
    out = {
        "schema": "holoio/aichat_chat_receipt_probe/1",
        "generated_unix": int(time.time()),
        "endpoint": URL,
        "header_name": HEADER_NAME,
        "receipt_format": "hr1.<kid>.<b64u(canonical-json receipt)>.<b64u(HMAC-SHA256)>",
        "key_id": "aichat-edge",
        "cases": cases,
        "all_ok": all_ok,
        "note": "self-run live probe; canonical false; payment:null verification:unverified; key from ~/.config/holoio/receipt_keys.json",
    }
    pathlib.Path(a.out).write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps({"all_ok": all_ok, "cases": {k: {"ok": v["ok"], "http": v["first"]["http"], "model": v["first"]["response_model"], "receipt_ok": v["first"]["receipt"]["ok"], "slot": (v["first"]["receipt"]["receipt"] or {}).get("slot"), "repeat_ok": v["repeat"]["receipt"]["ok"]} for k, v in cases.items()}}, indent=1))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
