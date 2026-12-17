#!/usr/bin/env python3
"""HoloIO Market Wire: raw public exchange WebSocket bytes -> HoloIO-1 frame model -> receipts.

Free, public, no-key market-data WebSockets from Binance, Coinbase, Kraken, Bybit,
OKX, Hyperliquid, Bitstamp, Bitfinex, Deribit are captured as exact raw bytes by
scripts/market_wire_capture.mjs (Node built-in WebSocket). For each exchange one
trade-like raw message is chunked into <=32-byte pieces and every chunk is sent
to the live HoloIO-1 exact model task=frame. Every call is checked bit-exact
(output == len byte + chunk) and its Ed25519 receipt is verified against the
pinned key in docs/HOLOIO1_PUBKEY.json.

Honest scope: HoloIO-1 is a byte-exact I/O model, not a price predictor and not
Bloomberg (licensed, unavailable). This is the verifiable raw-wire ingestion /
receipt layer; no trading, no orders, canonical false.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
import pathlib
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey  # noqa: E402

OUT_DIR = ROOT / "results" / "market_wire"
CONTROL_PATTERNS = [
    b'"type":"subscriptions"', b'"method":"subscribe"', b'"event":"subscribed"',
    b'"event":"bts:subscription_succeeded"', b'bts:subscription_succeeded', b'"event":"info"',
    b'"channel":"status"', b'subscriptionResponse', b'"channel":"subscriptions"',
    b'"event":"pong"', b'"result":[]', b'"type":"heartbeat"',
]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class HoloIO1Verifier:
    def __init__(self, base: str = "https://rpc.holosol.xyz"):
        pin = json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())
        self.pubkey_hex = pin["public_key_hex"]
        self.model_sha = pin["model_sha"]
        self.pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(self.pubkey_hex))
        self.base = base
        self.host = urllib.parse.urlparse(base).hostname or "rpc.holosol.xyz"
        self.conn: http.client.HTTPSConnection | None = None
        self.calls = 0

    def live_pubkey_matches(self) -> bool:
        try:
            j = json.loads(urllib.request.urlopen(urllib.request.Request(self.base + "/holoio/v1/pubkey", headers={"User-Agent": "holoio-market-wire/1"}), timeout=15).read())
            return j.get("public_key_hex") == self.pubkey_hex and j.get("model_sha") == self.model_sha
        except Exception:
            return False

    def run_frame(self, chunk: bytes) -> dict[str, Any]:
        path = f"/holoio/v1/run?task=frame&src={chunk.hex()}"
        last_err = ""
        for attempt in range(3):
            try:
                if self.conn is None:
                    self.conn = http.client.HTTPSConnection(self.host, timeout=20)
                self.conn.request("GET", path, headers={"User-Agent": "holoio-market-wire/1", "Connection": "keep-alive"})
                r = self.conn.getresponse()
                raw_body = r.read()
                hdr = r.getheader("X-Holo-Receipt")
                if r.status != 200:
                    raise RuntimeError(f"http {r.status}: {raw_body[:160]!r}")
                body = json.loads(raw_body)
                prefix, kid, pb64, sb64 = hdr.split(".")
                payload = base64.urlsafe_b64decode(pb64 + "=" * (-len(pb64) % 4))
                rec = json.loads(payload)
                canonical = json.dumps(rec, sort_keys=True, separators=(",", ":")).encode() == payload
                sig_ok = True
                try:
                    self.pub.verify(base64.urlsafe_b64decode(sb64 + "=" * (-len(sb64) % 4)), f"hr1.{kid}.{pb64}".encode())
                except Exception:
                    sig_ok = False
                out = bytes.fromhex(body.get("output_hex", ""))
                exact = out == bytes([len(chunk)]) + chunk
                verified = bool(
                    prefix == "hr1" and kid == "holo-gw" and rec.get("sig_alg") == "ed25519" and canonical and sig_ok
                    and rec.get("model_sha") == self.model_sha
                    and rec.get("input_sha") == sha256(chunk)
                    and rec.get("output_sha") == sha256(out)
                    and rec.get("body") == sha256(raw_body)
                )
                self.calls += 1
                return {"ok": True, "chunk_len": len(chunk), "output_exact": exact, "receipt_verified": verified,
                        "slot": rec.get("slot"), "receipt_header_sha256": sha256(hdr.encode()),
                        "output_hex": out.hex()}
            except Exception as exc:  # noqa: BLE001
                last_err = f"{type(exc).__name__}: {exc}"
                self.conn = None
                if attempt == 2:
                    break
                time.sleep(0.25)
        return {"ok": False, "error": last_err, "chunk_len": len(chunk)}


def pick_sample(messages: list[dict[str, Any]]) -> dict[str, Any] | None:
    best = None
    for m in messages:
        raw = base64.b64decode(m["raw_b64"])
        low = raw
        if any(p in low for p in CONTROL_PATTERNS):
            continue
        # prefer a message that looks like a trade/quote with numbers
        if re.search(rb'"(?:p|px|price|c|bid|ask)"\s*:', raw) or len(raw) > 60:
            return m
        if best is None:
            best = m
    return best


def price_preview(raw: bytes) -> str | None:
    try:
        j = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return None
    # common shapes
    for k in ("price", "p", "px", "c"):
        if isinstance(j, dict) and isinstance(j.get(k), (str, int, float)):
            return str(j[k])
    if isinstance(j, dict) and isinstance(j.get("data"), list) and j["data"]:
        d = j["data"][0]
        if isinstance(d, dict):
            for k in ("p", "px", "price"):
                if k in d:
                    return str(d[k])
    if isinstance(j, dict) and isinstance(j.get("data"), dict):
        for k in ("price", "price_str"):
            if k in j["data"]:
                return str(j["data"][k])
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=3.0)
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    ap.add_argument("--capture-file", default=None, help="reuse existing capture.jsonl instead of live capture")
    ap.add_argument("--no-capture", action="store_true")
    a = ap.parse_args()
    out_dir = pathlib.Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    capture_path = pathlib.Path(a.capture_file) if a.capture_file else (out_dir / "capture.jsonl")

    capture_meta: dict[str, Any] = {}
    if not a.no_capture and not a.capture_file:
        cmd = ["node", str(ROOT / "scripts" / "market_wire_capture.mjs"), "--seconds", str(a.seconds), "--out", str(capture_path)]
        cp = subprocess.run(cmd, capture_output=True, text=True, timeout=int(a.seconds) + 30)
        if cp.returncode != 0:
            raise SystemExit(f"capture failed rc={cp.returncode}: {cp.stderr[:500]}")
        try:
            capture_meta = json.loads(cp.stdout.strip().splitlines()[-1])
        except Exception:
            capture_meta = {"stdout": cp.stdout.strip()[:500]}
    if not capture_path.exists():
        raise SystemExit(f"no capture file at {capture_path}")

    by_exchange: dict[str, list[dict[str, Any]]] = {}
    total_msgs = 0
    total_bytes = 0
    capture_lines = 0
    for line in capture_path.read_text().splitlines():
        if not line.strip():
            continue
        capture_lines += 1
        rec = json.loads(line)
        by_exchange.setdefault(rec["exchange"], []).append(rec)
        total_msgs += 1
        total_bytes += int(rec.get("bytes", 0))

    verifier = HoloIO1Verifier()
    pub_ok = verifier.live_pubkey_matches()
    exchanges_out: dict[str, Any] = {}
    total_calls = 0
    total_verified = 0
    total_exact = 0
    samples = 0
    t0 = time.time()
    for ex in sorted(by_exchange):
        msgs = by_exchange[ex]
        sample = pick_sample(msgs)
        if sample is None:
            exchanges_out[ex] = {"captured_messages": len(msgs), "captured_bytes": sum(m["bytes"] for m in msgs), "sample": None}
            continue
        raw = base64.b64decode(sample["raw_b64"])
        chunks = [raw[i:i + 32] for i in range(0, len(raw), 32)]
        results = []
        for ch in chunks:
            r = verifier.run_frame(ch)
            results.append(r)
            total_calls += 1
            if r.get("receipt_verified"):
                total_verified += 1
            if r.get("output_exact"):
                total_exact += 1
            if not r.get("ok"):
                break
        samples += 1
        exchanges_out[ex] = {
            "captured_messages": len(msgs),
            "captured_bytes": sum(m["bytes"] for m in msgs),
            "sample": {
                "raw_bytes": len(raw),
                "raw_sha256": sha256(raw),
                "preview": raw.decode("utf-8", "replace")[:200],
                "price_preview": price_preview(raw),
                "chunks": len(chunks),
                "all_outputs_exact": all(r.get("output_exact") for r in results),
                "all_receipts_verified": all(r.get("receipt_verified") for r in results),
                "model_calls": len(results),
                "slots": [r.get("slot") for r in results],
                "chunk_results": [{"chunk_len": r.get("chunk_len"), "output_exact": r.get("output_exact"), "receipt_verified": r.get("receipt_verified"), "slot": r.get("slot"), "receipt_header_sha256": r.get("receipt_header_sha256")} for r in results],
            },
        }
        print(f"{ex:12s} captured={len(msgs):4d} bytes={sum(m['bytes'] for m in msgs):6d} sample={len(raw):4d}B chunks={len(chunks)} exact={exchanges_out[ex]['sample']['all_outputs_exact']} receipts={exchanges_out[ex]['sample']['all_receipts_verified']} price={exchanges_out[ex]['sample']['price_preview']}", flush=True)

    elapsed = round(time.time() - t0, 2)
    manifest = {
        "schema": "holoio/market_wire/1",
        "generated_unix": int(time.time()),
        "capture": {
            "file": str(capture_path.relative_to(ROOT)) if str(capture_path).startswith(str(ROOT)) else str(capture_path),
            "sha256": sha256(capture_path.read_bytes()),
            "seconds": a.seconds if not a.capture_file else None,
            "lines": capture_lines,
            "messages": total_msgs,
            "bytes": total_bytes,
            "exchanges_seen": sorted(by_exchange),
            "exchanges_with_messages": len(by_exchange),
            "capture_meta": capture_meta,
        },
        "model": {
            "name": "holoio-1",
            "endpoint": verifier.base + "/holoio/v1/run",
            "task": "frame",
            "max_chunk_bytes": 32,
            "pinned_pubkey": verifier.pubkey_hex,
            "pinned_model_sha": verifier.model_sha,
            "live_pubkey_matches_pin": pub_ok,
            "samples": samples,
            "model_calls": total_calls,
            "outputs_exact": total_exact,
            "receipts_verified": total_verified,
            "receipts_total": total_calls,
        },
        "exchanges": exchanges_out,
        "totals": {
            "captured_messages": total_msgs,
            "captured_bytes": total_bytes,
            "exchanges_with_messages": len(by_exchange),
            "sampled_exchanges": samples,
            "model_calls": total_calls,
            "outputs_exact": total_exact,
            "receipts_verified": total_verified,
        },
        "elapsed_s": elapsed,
        "canonical": False,
        "notes": [
            "Public free exchange market-data WebSockets, no API keys, no auth.",
            "No Bloomberg data: Bloomberg Terminal/business feeds are licensed and not redistributable.",
            "HoloIO-1 task=frame length-frames raw bytes; it is a byte-exact I/O model, not a price predictor.",
            "Every model call verified bit-exact and Ed25519 receipt-checked against docs/HOLOIO1_PUBKEY.json (pinned in Solana memo).",
            "No orders, no trading, no custody; payment:null verification:unverified; canonical false; no outside verifier.",
        ],
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps({"ok": True, "exchanges": len(by_exchange), "captured_messages": total_msgs, "captured_bytes": total_bytes, "model_calls": total_calls, "outputs_exact": total_exact, "receipts_verified": total_verified, "elapsed_s": elapsed, "manifest": str(out_dir / "manifest.json")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
