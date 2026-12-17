#!/usr/bin/env python3
"""HoloIO Oracle Onion - live market tape mints a Tor v3 hidden service inside HoloIO-1 weights.

Pipeline:
  1. Capture raw public exchange WebSocket bytes (free, no keys; 9 venues).
  2. HoloIO-1 in-weight SHA-256 circuit hashes every raw message and builds a
     Merkle root over them (no hashlib in the model path).
  3. First 32 bytes of the root seed the HoloIO-1 in-weight Ed25519 / Tor v3
     circuit -> Ed25519 keypair + Tor host key files + .onion hostname.
  4. Qwen4-35B-A3B via aichat.fyi produces a compact market brief; its signed
     X-Holo-Receipt is replay-verified.
  5. Real Tor 0.4.9.8 boots a hidden service using the circuit-derived keys and
     serves the attestation JSON at http://<onion>/.
  6. The script fetches the onion through the Tor SOCKS proxy and verifies HTTP 200
     + attestation contents; writes results/oracle_onion/manifest.json.

Self-run, canonical false, no trading/price-prediction claim. Legitimate replay
can reproduce the Merkle root and .onion from the 26MB checkpoint + raw tape.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import http.server
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import wave
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402

from holoio.circuits import CircuitBank, sha256 as circuit_sha256, tor_v3_identity  # noqa: E402
from holoio.st import load_file  # noqa: E402
from swarm.real_receipt import HEADER_NAME, replay_check  # noqa: E402

CHECKPOINT = ROOT / "hf_upload" / "HoloIO-1" / "model.safetensors"
CAPTURE_SCRIPT = ROOT / "scripts" / "market_wire_capture.mjs"
OUT_DIR = ROOT / "results" / "oracle_onion"
AICHAT_URL = "https://aichat.fyi/v1/chat/completions"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def onion_from_seed_reference(seed: bytes) -> tuple[str, bytes]:
    priv = Ed25519PrivateKey.from_private_bytes(seed)
    pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    check = hashlib.sha3_256(b".onion checksum" + pub + b"\x03").digest()[:2]
    host = base64.b32encode(pub + check + b"\x03").decode("ascii").lower().rstrip("=") + ".onion"
    return host, pub


def extract_price(raw: bytes) -> str | None:
    try:
        j = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return None
    if isinstance(j, dict):
        for k in ("price", "price_str", "p", "px", "c", "last"):
            if isinstance(j.get(k), (str, int, float)):
                return str(j[k])
        if isinstance(j.get("data"), list) and j["data"]:
            d = j["data"][0]
            if isinstance(d, dict):
                for k in ("p", "px", "price", "last"):
                    if isinstance(d.get(k), (str, int, float)):
                        return str(d[k])
        if isinstance(j.get("data"), dict):
            for k in ("price", "price_str", "last"):
                if k in j["data"]:
                    return str(j["data"][k])
        if j.get("channel") == "ticker" and isinstance(j.get("data"), list) and j["data"]:
            d = j["data"][0]
            for k in ("last", "ask", "bid"):
                if isinstance(d.get(k), (str, int, float)):
                    return str(d[k])
    if isinstance(j, list):
        # bitfinex: [chanId, "te", [id, ts, amount, price, ...]]
        if len(j) >= 3 and isinstance(j[2], list) and len(j[2]) >= 4:
            return str(j[2][3])
    return None


def merkle_in_weight(cb: CircuitBank, leaves: list[bytes]) -> str:
    level = list(leaves)
    while len(level) > 1:
        level = [circuit_sha256(cb, level[i] + (level[i + 1] if i + 1 < len(level) else level[i])) for i in range(0, len(level), 2)]
    return level[0].hex() if level else circuit_sha256(cb, b"").hex()


def load_chat_key() -> str:
    env = os.environ.get("HOLOIO_CHAT_KEY", "").strip()
    if env:
        return env
    p = pathlib.Path("/tmp/recovered_key.txt")
    return p.read_text().strip() if p.exists() else ""


def load_receipt_keys() -> dict[str, bytes]:
    obj = json.loads((pathlib.Path.home() / ".config" / "holoio" / "receipt_keys.json").read_text())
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


def qwen_brief(prices: dict[str, str], key: str) -> dict[str, Any]:
    if not key:
        return {"ok": False, "error": "no chat key"}
    pairs = ", ".join(f"{k} {v}" for k, v in sorted(prices.items()))
    prompt = f"Raw trade prices: {pairs}. Return compact JSON with keys highest_price_venue, lowest_price_venue, spread_pct (number), note. Only JSON."
    body = json.dumps({"model": "holowire-qwen4-35b-a3b", "messages": [{"role": "user", "content": prompt}], "max_tokens": 180, "temperature": 0.0}).encode()
    req = urllib.request.Request(AICHAT_URL, data=body, headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "holoio-oracle-onion/1", "X-Holosol-Session": key})
    try:
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=75) as r:
            raw_body = r.read()
            hdr = r.headers.get(HEADER_NAME)
            elapsed = round(time.time() - t0, 2)
        j = json.loads(raw_body)
        content = ((j.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip(), flags=re.S).strip()
        parsed = None
        try:
            parsed = json.loads(text)
        except Exception:
            m = re.search(r"\{.*\}", text, flags=re.S)
            if m:
                try:
                    parsed = json.loads(m.group(0))
                except Exception:
                    parsed = None
        rec = None
        if hdr:
            rc = replay_check(hdr, load_receipt_keys(), raw_body, expected_kind="inference", expected_f="holo-f/1", min_slot=1)
            rec = {"verified": bool(rc.get("ok")), "checks": rc.get("checks"), "slot": ((rc.get("receipt") or {}).get("slot")), "header_sha256": sha256(hdr.encode())}
        return {"ok": bool(parsed is not None), "model": "holowire-qwen4-35b-a3b", "endpoint": AICHAT_URL, "elapsed_s": elapsed, "prompt": prompt, "raw_content": content[:800], "parsed": parsed, "receipt": rec}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=2.5)
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    ap.add_argument("--reuse-capture", default=None, help="use existing capture.jsonl instead of live capture")
    ap.add_argument("--skip-qwen", action="store_true")
    ap.add_argument("--skip-tor", action="store_true")
    ap.add_argument("--tor-timeout", type=float, default=75.0)
    a = ap.parse_args()
    out_dir = pathlib.Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    capture_path = pathlib.Path(a.reuse_capture) if a.reuse_capture else (out_dir / "capture.jsonl")

    # 1. capture raw exchange bytes
    if not a.reuse_capture:
        cp = subprocess.run(["node", str(CAPTURE_SCRIPT), "--seconds", str(a.seconds), "--out", str(capture_path)], capture_output=True, text=True, timeout=int(a.seconds) + 30)
        if cp.returncode != 0:
            raise SystemExit(f"capture failed: {cp.stderr[:400]}")
        print("captured", cp.stdout.strip().splitlines()[-1][:240], flush=True)
    if not capture_path.exists():
        raise SystemExit(f"missing capture {capture_path}")

    msgs = []
    prices: dict[str, str] = {}
    for line in capture_path.read_text().splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        raw = base64.b64decode(rec["raw_b64"])
        rec["raw"] = raw
        msgs.append(rec)
        if rec["exchange"] not in prices:
            pr = extract_price(raw)
            if pr:
                prices[rec["exchange"]] = pr
    if not msgs:
        raise SystemExit("empty capture")

    # 2/3. in-weight SHA-256 merkle root + in-weight Ed25519/Tor v3 identity
    ckpt_sha = sha256(CHECKPOINT.read_bytes())
    cb = CircuitBank(load_file(str(CHECKPOINT)))
    t0 = time.time()
    leaves = [circuit_sha256(cb, m["raw"]) for m in msgs]
    all_match = all(l == hashlib.sha256(m["raw"]).digest() for l, m in zip(leaves, msgs))
    root_hex = merkle_in_weight(cb, leaves)
    root = bytes.fromhex(root_hex)
    ref_level = [hashlib.sha256(m["raw"]).digest() for m in msgs]
    while len(ref_level) > 1:
        ref_level = [hashlib.sha256(ref_level[i] + (ref_level[i + 1] if i + 1 < len(ref_level) else ref_level[i])).digest() for i in range(0, len(ref_level), 2)]
    merkle_ref_ok = ref_level[0].hex() == root_hex if ref_level else False
    seed = root[:32]
    ident = tor_v3_identity(cb, seed)
    hostname = ident["hostname"].decode() if isinstance(ident["hostname"], bytes) else str(ident["hostname"])
    host_ref, pub_ref = onion_from_seed_reference(seed)
    onion_ref_ok = hostname == host_ref and ident["pubkey"] == pub_ref
    seal_elapsed = round(time.time() - t0, 3)
    print(f"tape msgs={len(msgs)} bytes={sum(len(m['raw']) for m in msgs)} in_weight_sha={all_match} merkle={root_hex[:16]} ref={merkle_ref_ok} onion={hostname} onion_ref={onion_ref_ok} seal_s={seal_elapsed}", flush=True)

    # 4. Qwen4 semantic brief
    brief = {"ok": False, "skipped": True} if a.skip_qwen else qwen_brief(prices, load_chat_key())
    print(f"qwen brief ok={brief.get('ok')} parsed={brief.get('parsed')} receipt_verified={(brief.get('receipt') or {}).get('verified')}", flush=True)

    attestation = {
        "schema": "holoio/oracle_onion_attestation/1",
        "epoch_unix": int(time.time()),
        "onion": hostname,
        "onion_pubkey_hex": pub_ref.hex(),
        "onion_derived_in_weights": True,
        "onion_matches_reference": onion_ref_ok,
        "market_tape": {
            "messages": len(msgs),
            "bytes": sum(len(m["raw"]) for m in msgs),
            "exchanges": sorted({m["exchange"] for m in msgs}),
            "prices": prices,
            "merkle_root": root_hex,
            "merkle_root_matches_reference": merkle_ref_ok,
            "in_weight_sha256_leaves": len(leaves),
            "in_weight_sha256_matches_reference": all_match,
        },
        "qwen4_brief": brief,
        "holoio1_checkpoint": {"path": str(CHECKPOINT.relative_to(ROOT)), "sha256": ckpt_sha, "bytes": CHECKPOINT.stat().st_size},
        "replay": "HoloIO-1 in-weight circuits over capture.jsonl reproduce merkle_root and .onion; Qwen brief receipt replayable against aichat-edge key",
        "canonical": False,
        "note": "market tape -> in-weight SHA-256 Merkle root -> in-weight Ed25519/Tor v3 onion; self-run, no trading or price prediction claim",
    }

    # 5. local HTTP server + real Tor hidden service using circuit-derived host keys
    http_port = free_port()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

        def do_GET(self) -> None:
            body = json.dumps(attestation, indent=2, sort_keys=True).encode()
            if self.path in ("/", "/attestation.json", "/oracle.json"):
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("X-Holo-Identity", hostname)
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", http_port), Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    tor_probe: dict[str, Any] = {"skipped": bool(a.skip_tor)}
    if not a.skip_tor:
        tor_bin = shutil.which("tor")
        if not tor_bin:
            tor_probe = {"ok": False, "error": "tor binary not found"}
        else:
            tmp = pathlib.Path(tempfile.mkdtemp(prefix="holoio_oracle_onion_"))
            hsdir = tmp / "hs"
            hsdir.mkdir(mode=0o700)
            os.chmod(hsdir, 0o700)
            (hsdir / "hs_ed25519_secret_key").write_bytes(ident["secret_file"])
            (hsdir / "hs_ed25519_public_key").write_bytes(ident["public_file"])
            os.chmod(hsdir / "hs_ed25519_secret_key", 0o600)
            os.chmod(hsdir / "hs_ed25519_public_key", 0o600)
            socks_port = free_port()
            torrc = tmp / "torrc"
            torrc.write_text(f"SocksPort 127.0.0.1:{socks_port}\nDataDirectory {tmp/'data'}\nHiddenServiceDir {hsdir}\nHiddenServicePort 80 127.0.0.1:{http_port}\nLog notice stdout\n")
            p = subprocess.Popen([tor_bin, "-f", str(torrc)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            boot_log: list[str] = []
            booted = threading.Event()

            def _read_tor() -> None:
                assert p.stdout is not None
                for line in p.stdout:
                    boot_log.append(line.rstrip())
                    if "Bootstrapped 100%" in line:
                        booted.set()
                    if len(boot_log) > 400:
                        del boot_log[:100]

            rt = threading.Thread(target=_read_tor, daemon=True)
            rt.start()
            t0 = time.time()
            booted_ok = booted.wait(a.tor_timeout)
            tor_hostname = (hsdir / "hostname").read_text().strip() if (hsdir / "hostname").exists() else None
            tor_probe = {"tor_bin": tor_bin, "bootstrap_ok": booted_ok, "bootstrap_s": round(time.time() - t0, 2), "tor_written_hostname": tor_hostname, "hostname_matches_circuit": tor_hostname == hostname, "socks": f"127.0.0.1:{socks_port}", "hidden_service_port": f"80 -> 127.0.0.1:{http_port}", "bootstrap_line": next((l for l in reverse_iter(boot_log) if "Bootstrapped" in l), None)}
            if booted_ok:
                url = f"http://{hostname}/"
                cp = subprocess.run(["curl", "-sS", "--max-time", "45", "--socks5-hostname", f"127.0.0.1:{socks_port}", "-o", str(out_dir / "tor_response.json"), "-w", "%{http_code} %{time_total}", url], capture_output=True, text=True, timeout=60)
                http_code, _, time_total = (cp.stdout.strip().partition(" ") + ("",))[:3] if cp.stdout else ("", "", "")
                tor_probe.update({"http_code": int(http_code) if http_code.isdigit() else None, "time_total_s": float(time_total) if time_total else None, "curl_stderr": cp.stderr[:300]})
                try:
                    tr = json.loads((out_dir / "tor_response.json").read_text())
                    tor_probe["response_schema"] = tr.get("schema")
                    tor_probe["response_onion_matches"] = tr.get("onion") == hostname
                    tor_probe["response_merkle_matches"] = (tr.get("market_tape") or {}).get("merkle_root") == root_hex
                    tor_probe["live_circuit"] = bool(tor_probe["http_code"] == 200 and tor_probe["response_onion_matches"] and tor_probe["response_merkle_matches"])
                except Exception as exc:  # noqa: BLE001
                    tor_probe["response_error"] = f"{type(exc).__name__}: {exc}"
                tor_probe["ok"] = bool(tor_probe.get("live_circuit"))
            else:
                tor_probe["ok"] = False
                tor_probe["tail"] = boot_log[-12:]
            try:
                p.terminate()
                p.wait(timeout=5)
            except Exception:
                p.kill()
            shutil.rmtree(tmp, ignore_errors=True)
    srv.shutdown()

    manifest = {
        "schema": "holoio/oracle_onion/1",
        "generated_unix": int(time.time()),
        "attestation": attestation,
        "capture": {"path": str(capture_path.relative_to(ROOT)) if str(capture_path).startswith(str(ROOT)) else str(capture_path), "sha256": sha256(capture_path.read_bytes()), "messages": len(msgs), "bytes": sum(len(m["raw"]) for m in msgs), "capture_seconds": None if a.reuse_capture else a.seconds},
        "seal_elapsed_s": seal_elapsed,
        "tor": tor_probe,
        "all_ok": bool(all_match and merkle_ref_ok and onion_ref_ok and (tor_probe.get("skipped") or tor_probe.get("ok"))),
        "canonical": False,
    }
    (out_dir / "attestation.json").write_text(json.dumps(attestation, indent=2) + "\n")
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps({"ok": manifest["all_ok"], "onion": hostname, "merkle_root": root_hex[:16], "in_weight_sha_all_match": all_match, "onion_matches_reference": onion_ref_ok, "qwen_ok": brief.get("ok"), "qwen_receipt_verified": (brief.get("receipt") or {}).get("verified"), "tor": {k: tor_probe.get(k) for k in ["bootstrap_ok", "bootstrap_s", "hostname_matches_circuit", "http_code", "time_total_s", "response_onion_matches", "response_merkle_matches", "live_circuit"]}}, indent=1))
    return 0 if manifest["all_ok"] else 1


def reverse_iter(seq: list[str]):
    for x in reversed(seq):
        yield x


if __name__ == "__main__":
    sys.exit(main())
