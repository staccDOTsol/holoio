#!/usr/bin/env python3
"""Public HoloIO-1 receipt verifier (launch post).

Pinned Ed25519 key is fetched as a Solana memo transaction and compared to the pin, not trusted
from /pubkey or a hardcoded constant alone. Checks signature, finality/time and reruns HoloIO-1 locally.
Usage: python scripts/verify_holoio1.py [--task ack] [--src 000000070040] [--checkpoint model.safetensors]
"""
import argparse, base64, hashlib, json, pathlib, sys, time, urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from holoio.corpus import prompt_for
from holoio.model_np import NumpyByteLlama
from holoio.vocab import TASKS

# The key and model_sha are NOT hardcoded or fetched from the signing box: they are read from the
# node's Solana pin memo tx through two independent RPC witnesses (holosol + a public RPC).
PIN_MEMO_TX = "4PQxcE6wfFTqwBiMgYLAiAXUNybx9SR5YgHz8u3wRM5cnYjW2oicpWgWVfB5Est2mj3PMsoxtjL4gVViYPARzdNk"
MEMO_PROGRAM = "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"
HOLOSOL_RPC = "https://rpc.holosol.xyz/"
PUBLIC_RPCS = ["https://solana-rpc.publicnode.com", "https://api.mainnet-beta.solana.com"]
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"

def b58d(s):
    n = 0
    for ch in s: n = n * 58 + B58.index(ch)
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return b"\x00" * (len(s) - len(s.lstrip("1"))) + raw
def b64d(s): return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "holoio-verify/1"}), timeout=30) as r:
        return r.read(), r.headers.get("X-Holo-Receipt")
def _holosol_token():
    import os
    tok = os.environ.get("HOLOSOL_API_KEY", "").strip()
    if tok: return tok
    p = pathlib.Path.home() / ".config" / "holosol" / "fleet-token"
    return p.read_text().strip() if p.exists() else ""

def rpc_holosol(method, params):
    tok = _holosol_token()
    if not tok: raise RuntimeError("holosol RPC needs HOLOSOL_API_KEY or ~/.config/holosol/fleet-token")
    req = urllib.request.Request(HOLOSOL_RPC, data=json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params}).encode(), headers={"Content-Type":"application/json","x-api-key":tok,"User-Agent":"holoio-verify/1"})
    with urllib.request.urlopen(req, timeout=20) as r:
        j = json.load(r)
    if "result" not in j: raise RuntimeError(f"holosol rpc {method}: {j}")
    return j["result"]

def rpc_public(method, params):
    last = None
    for url in PUBLIC_RPCS:
        try:
            req = urllib.request.Request(url, data=json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params}).encode(), headers={"Content-Type":"application/json","User-Agent":"holoio-verify/1"})
            with urllib.request.urlopen(req, timeout=20) as r:
                j = json.load(r)
            if "result" in j: return j["result"]
            last = j
        except Exception as e: last = e
    raise RuntimeError(f"independent solana rpc {method} failed: {last}")

def pinned_from_memo():
    params = [PIN_MEMO_TX, {"encoding":"json","maxSupportedTransactionVersion":0,"commitment":"finalized"}]
    tx_h = rpc_holosol("getTransaction", params)
    tx_p = rpc_public("getTransaction", params)
    assert tx_h and tx_p and tx_h.get("meta", {}).get("err") is None and tx_p.get("meta", {}).get("err") is None, "pin memo tx not found/failed"
    assert tx_h.get("slot") == tx_p.get("slot"), f"RPC disagreement on pin memo tx slot: {tx_h.get('slot')} vs {tx_p.get('slot')}"
    memos = []
    for tx in (tx_h, tx_p):
        keys = tx["transaction"]["message"]["accountKeys"]
        got = [b58d(ins["data"]).decode("utf-8", "replace") for ins in tx["transaction"]["message"]["instructions"] if keys[ins["programIdIndex"]] == MEMO_PROGRAM]
        memos.append(got)
    assert memos[0] == memos[1], "RPC disagreement on pin memo contents"
    prefix = "holoio1-ed25519-pubkey:"
    assert any(m.startswith(prefix) for m in memos[0]), "pin memo missing key prefix"
    memo = next(m for m in memos[0] if m.startswith(prefix))
    parts = memo.split(":")
    key = parts[1]
    assert len(key) == 64 and all(c in "0123456789abcdef" for c in key), "bad key in memo"
    model_sha = parts[parts.index("model_sha") + 1] if "model_sha" in parts else ""
    assert len(model_sha) == 64, "pin memo missing model_sha"
    return key, model_sha, memo

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="https://rpc.holosol.xyz")
    ap.add_argument("--task", default="ack")
    ap.add_argument("--src", default="000000070040")
    ap.add_argument("--checkpoint", default="hf_upload/HoloIO-1/model.safetensors")
    a = ap.parse_args()
    pinned_key, pinned_model, memo = pinned_from_memo()
    pub = json.loads(get(a.base + "/holoio/v1/pubkey")[0])
    assert pub["public_key_hex"] == pinned_key and pub["alg"] == "ed25519" and pub["model_sha"] == pinned_model
    body, hdr = get(f"{a.base}/holoio/v1/run?task={a.task}&src={a.src}")
    prefix, kid, payload_b64, sig_b64 = hdr.split(".")
    payload = b64d(payload_b64); rec = json.loads(payload)
    assert prefix == "hr1" and kid == "holo-gw" and rec["sig_alg"] == "ed25519"
    assert json.dumps(rec, sort_keys=True, separators=(",", ":")).encode() == payload
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(pinned_key)).verify(b64d(sig_b64), f"hr1.{kid}.{payload_b64}".encode())
    src = bytes.fromhex(a.src)
    assert rec["model_sha"] == pinned_model and rec["input_sha"] == hashlib.sha256(src).hexdigest()
    assert rec["body"] == hashlib.sha256(body).hexdigest()
    bth = rpc_holosol("getBlockTime", [rec["slot"]]); btp = rpc_public("getBlockTime", [rec["slot"]])
    assert isinstance(bth, int) and bth == btp, f"RPC blockTime disagreement: {bth} vs {btp}"
    sh = rpc_holosol("getSlot", [{"commitment": "finalized"}]); sp = rpc_public("getSlot", [{"commitment": "finalized"}])
    assert 0 <= sh - rec["slot"] <= 300 and 0 <= sp - rec["slot"] <= 300 and abs(sh - sp) <= 16
    assert abs(bth * 1000 - rec["ts"]) <= 180000 and abs(int(time.time() * 1000) - rec["ts"]) <= 180000
    out = json.loads(body)["output_hex"]
    assert hashlib.sha256(bytes.fromhex(out)).hexdigest() == rec["output_sha"]
    model, _ = NumpyByteLlama.from_checkpoint(a.checkpoint)
    local = model.generate(prompt_for(TASKS[a.task], src), max_new=76)
    assert local.hex() == out and hashlib.sha256(local).hexdigest() == rec["output_sha"]
    print(f"OK task={a.task} slot={rec['slot']} finalized_delta_holosol={sh-rec['slot']} finalized_delta_public={sp-rec['slot']} blocktime_agree={bth} model_sha={rec['model_sha'][:12]} input_sha={rec['input_sha'][:12]} output_sha={rec['output_sha'][:12]} pin_memo_key_both_rpc=ok local_model_replay=exact")

if __name__ == "__main__":
    main()
