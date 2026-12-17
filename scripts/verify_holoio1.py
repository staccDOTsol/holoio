#!/usr/bin/env python3
"""Public 20-line-style HoloIO-1 receipt verifier (launch post).

Fetches /holoio/v1/run, checks the Ed25519 signature against the published public key,
reruns HoloIO-1 locally on the same input, and compares output sha256.
Usage: python scripts/verify_holoio1.py [--task ack] [--src 010203040506] [--checkpoint model.safetensors]
"""
import argparse, base64, hashlib, json, pathlib, sys, urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from holoio.corpus import prompt_for
from holoio.model_np import NumpyByteLlama
from holoio.vocab import TASKS

def b64d(s): return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
def get_json(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "holoio-verify/1"}), timeout=30) as r:
        body = r.read(); hdr = r.headers.get("X-Holo-Receipt")
    return body, hdr

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="https://rpc.holosol.xyz")
    ap.add_argument("--task", default="ack")
    ap.add_argument("--src", default="010203040506")
    ap.add_argument("--checkpoint", default="hf_upload/HoloIO-1/model.safetensors")
    a = ap.parse_args()
    pub = json.loads(get_json(a.base + "/holoio/v1/pubkey")[0])
    body, hdr = get_json(f"{a.base}/holoio/v1/run?task={a.task}&src={a.src}")
    prefix, kid, payload_b64, sig_b64 = hdr.split(".")
    payload = b64d(payload_b64); rec = json.loads(payload)
    assert prefix == "hr1" and kid == pub["key_id"] and rec["sig_alg"] == "ed25519"
    assert json.dumps(rec, sort_keys=True, separators=(",", ":")).encode() == payload
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub["public_key_hex"])).verify(
        b64d(sig_b64), f"hr1.{kid}.{payload_b64}".encode())
    src = bytes.fromhex(a.src)
    assert rec["model_sha"] == pub["model_sha"] and rec["input_sha"] == hashlib.sha256(src).hexdigest()
    assert rec["slot"] > 0 and rec["body"] == hashlib.sha256(body).hexdigest()
    out = json.loads(body)["output_hex"]
    assert hashlib.sha256(bytes.fromhex(out)).hexdigest() == rec["output_sha"]
    model, _ = NumpyByteLlama.from_checkpoint(a.checkpoint)
    local = model.generate(prompt_for(TASKS[a.task], src), max_new=76)
    assert local.hex() == out and hashlib.sha256(local).hexdigest() == rec["output_sha"]
    print(f"OK task={a.task} slot={rec['slot']} model_sha={rec['model_sha'][:12]} input_sha={rec['input_sha'][:12]} output_sha={rec['output_sha'][:12]} local_model_replay=exact")

if __name__ == "__main__":
    main()
