#!/usr/bin/env python3
"""Public ~20-line-style HoloIO-1 receipt verifier (launch post).

Pinned public key (not fetched from the signing box): f73172f0...c087, also in a Solana memo
(cFWUFxV...) and docs/HOLOIO1_PUBKEY.json. Fetches /holoio/v1/run, checks Ed25519 signature against
the pinned key, checks slot is finalized/close via Solana RPC, reruns HoloIO-1 locally and compares output sha.
Usage: python scripts/verify_holoio1.py [--task ack] [--src 000000070040] [--checkpoint model.safetensors]
"""
import argparse, base64, hashlib, json, pathlib, sys, time, urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from holoio.corpus import prompt_for
from holoio.model_np import NumpyByteLlama
from holoio.vocab import TASKS

PINNED_PUBKEY = "f73172f01e65e259429d7c1044731d9e7202f1f2365b71175dd14a5b401cc087"
PINNED_MODEL_SHA = "4cad764072a70523573cc0e312b7be039fb86ebbe98624ae59b049de2b5f5b9f"
SOLANA_RPC = "https://api.mainnet-beta.solana.com"

def b64d(s): return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "holoio-verify/1"}), timeout=30) as r:
        return r.read(), r.headers.get("X-Holo-Receipt")
def rpc(method, params):
    req = urllib.request.Request(SOLANA_RPC, data=json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params}).encode(), headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(req, timeout=20) as r: return json.load(r)["result"]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="https://rpc.holosol.xyz")
    ap.add_argument("--task", default="ack")
    ap.add_argument("--src", default="000000070040")
    ap.add_argument("--checkpoint", default="hf_upload/HoloIO-1/model.safetensors")
    a = ap.parse_args()
    pub = json.loads(get(a.base + "/holoio/v1/pubkey")[0])
    assert pub["public_key_hex"] == PINNED_PUBKEY and pub["alg"] == "ed25519" and pub["model_sha"] == PINNED_MODEL_SHA
    body, hdr = get(f"{a.base}/holoio/v1/run?task={a.task}&src={a.src}")
    prefix, kid, payload_b64, sig_b64 = hdr.split(".")
    payload = b64d(payload_b64); rec = json.loads(payload)
    assert prefix == "hr1" and kid == "holo-gw" and rec["sig_alg"] == "ed25519"
    assert json.dumps(rec, sort_keys=True, separators=(",", ":")).encode() == payload
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(PINNED_PUBKEY)).verify(b64d(sig_b64), f"hr1.{kid}.{payload_b64}".encode())
    src = bytes.fromhex(a.src)
    assert rec["model_sha"] == PINNED_MODEL_SHA and rec["input_sha"] == hashlib.sha256(src).hexdigest()
    assert rec["body"] == hashlib.sha256(body).hexdigest()
    # slot must be finalized and close to receipt time
    cur = rpc("getSlot", [{"commitment": "finalized"}]); bt = rpc("getBlockTime", [rec["slot"]])
    assert isinstance(bt, int) and 0 <= cur - rec["slot"] <= 300
    assert abs(bt * 1000 - rec["ts"]) <= 180000 and abs(int(time.time() * 1000) - rec["ts"]) <= 180000
    out = json.loads(body)["output_hex"]
    assert hashlib.sha256(bytes.fromhex(out)).hexdigest() == rec["output_sha"]
    model, _ = NumpyByteLlama.from_checkpoint(a.checkpoint)
    local = model.generate(prompt_for(TASKS[a.task], src), max_new=76)
    assert local.hex() == out and hashlib.sha256(local).hexdigest() == rec["output_sha"]
    print(f"OK task={a.task} slot={rec['slot']} finalized_delta={cur-rec['slot']} model_sha={rec['model_sha'][:12]} input_sha={rec['input_sha'][:12]} output_sha={rec['output_sha'][:12]} pinned_key=ok local_model_replay=exact")

if __name__ == "__main__":
    main()
