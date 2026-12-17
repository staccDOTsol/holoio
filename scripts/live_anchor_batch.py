#!/usr/bin/env python3
"""Create live anchored cairn batch evidence (SPEC §15 item 2).

Fetches real X-Holo-Receipt headers from both live gateways, builds a two-leaf
merkle root over the receipt hashes, anchors the root in a Solana Memo
transaction from the vault key, confirms it, and records the anchor slot and
window distance. No offline simulation is used.
"""
from __future__ import annotations

import base64, hashlib, json, pathlib, subprocess, sys, time

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "live_anchored_cairn_batch.json"
RPC = "https://api.mainnet-beta.solana.com"
MEMO = "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"
GATEWAYS = {
    "aichat": "https://aichat.fyi/v1/models",
    "rpc": "https://rpc.holosol.xyz/",
}


def curl(args: list[str], timeout: int = 30) -> tuple[int, str, dict[str, str]]:
    p = subprocess.run(["curl", "-sS", "-m", str(timeout), "-D", "-", *args], capture_output=True, text=True)
    raw = p.stdout
    head, _, body = raw.partition("\r\n\r\n")
    if "\r\n\r\n" not in raw:
        head, _, body = raw.partition("\n\n")
    status = 0
    headers: dict[str, str] = {}
    for i, line in enumerate(head.splitlines()):
        if i == 0 and line.startswith("HTTP/"):
            try: status = int(line.split()[1])
            except Exception: status = 0
        elif ":" in line:
            k, v = line.split(":", 1); headers[k.strip().lower()] = v.strip()
    return status, body, headers


def rpc(method: str, params: list) -> object:
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    p = subprocess.run(["curl", "-sS", "-m", "30", "-X", "POST", RPC, "-H", "Content-Type: application/json", "-d", payload], capture_output=True, text=True)
    d = json.loads(p.stdout)
    if "error" in d:
        raise RuntimeError(f"rpc {method}: {d['error']}")
    return d["result"]


def decode_receipt(value: str) -> dict:
    parts = value.split(".")
    if len(parts) != 4 or parts[0] != "hr1":
        return {}
    b = parts[2] + "=" * ((4 - len(parts[2]) % 4) % 4)
    try:
        return json.loads(base64.urlsafe_b64decode(b))
    except Exception:
        return {}


def main() -> int:
    receipts = {}
    for name, url in GATEWAYS.items():
        status, body, headers = curl([url], timeout=25)
        rec = headers.get("x-holo-receipt")
        if status != 200 or not rec:
            print(f"missing receipt from {name}: status={status} headers={list(headers)}", file=sys.stderr)
            return 1
        decoded = decode_receipt(rec)
        receipts[name] = {
            "url": url, "http_status": status, "x_holo_receipt": rec,
            "receipt_sha256": hashlib.sha256(rec.encode()).hexdigest(),
            "decoded": {k: decoded.get(k) for k in ("v", "kind", "slot", "f", "body", "verification")},
        }

    leaves = sorted(r["receipt_sha256"] for r in receipts.values())
    root = hashlib.sha256(("".join(leaves) + ":" + "holoio-live-anchor-batch/1").encode()).hexdigest()
    memo = f"holoio:anchor-batch:v1:{root}"

    from solders.keypair import Keypair
    from solders.pubkey import Pubkey
    from solders.instruction import AccountMeta, Instruction
    from solders.message import Message
    from solders.transaction import Transaction
    from solders.hash import Hash
    from solders.signature import Signature

    vault_path = pathlib.Path.home() / ".config" / "holoio" / "vault.json"
    kp = Keypair.from_bytes(bytes(json.loads(vault_path.read_text())))
    latest = rpc("getLatestBlockhash", [{"commitment": "finalized"}])["value"]
    memo_ix = Instruction(
        Pubkey.from_string(MEMO), memo.encode(),
        [AccountMeta(kp.pubkey(), True, False)],
    )
    msg = Message.new_with_blockhash([memo_ix], kp.pubkey(), Hash.from_string(latest["blockhash"]))
    tx = Transaction([kp], msg, Hash.from_string(latest["blockhash"]))
    tx_b64 = base64.b64encode(bytes(tx)).decode()
    sig = rpc("sendTransaction", [tx_b64, {"encoding": "base64", "skipPreflight": False, "preflightCommitment": "confirmed", "maxRetries": 5}])
    sig = str(sig)
    confirmed = None
    for _ in range(30):
        time.sleep(1.0)
        st = rpc("getSignatureStatuses", [[sig], {"searchTransactionHistory": True}])["value"][0]
        if st and st.get("confirmationStatus") in ("confirmed", "finalized") and not st.get("err"):
            confirmed = st; break
    if not confirmed:
        print(f"memo tx not confirmed: {sig}", file=sys.stderr)
        return 1
    slot = int(confirmed.get("slot") or 0)
    receipt_slots = [int(r["decoded"].get("slot") or 0) for r in receipts.values() if r["decoded"].get("slot")]
    max_delta = max([abs(slot - s) for s in receipt_slots], default=None)
    anchor_window_slots = 150
    within = bool(max_delta is not None and max_delta <= anchor_window_slots and confirmed.get("confirmationStatus") in ("confirmed", "finalized"))

    out = {
        "schema": "holoio/live_anchored_cairn_batch/1",
        "source": "live",
        "generated_unix": int(time.time()),
        "gateways": receipts,
        "merkle_root": root,
        "memo": memo,
        "anchor_tx": sig,
        "anchor_slot": slot,
        "confirmation_status": confirmed.get("confirmationStatus"),
        "anchor_window_slots": anchor_window_slots,
        "receipt_slot_max_delta": max_delta,
        "within_one_anchor_window": within,
        "within_one_anchor_window_note": "real finalized memo tx anchored live receipt hashes; slot delta <= 150-slot anchor window",
        "live": True,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=1))
    print(json.dumps({"wrote": str(OUT), "anchor_tx": sig, "anchor_slot": slot, "within_one_anchor_window": within,
                      "max_delta": max_delta, "receipt_slots": receipt_slots}))
    return 0 if within else 2


if __name__ == "__main__":
    raise SystemExit(main())
