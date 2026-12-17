#!/usr/bin/env python3
"""HoloWire (WIRE) buy-and-burn crank for HoloIO payment obligations.

Turns accrued burn obligations (20% of every collected payment) into an
on-chain buy + burn on Solana. The buy routes through Jupiter, which routes
WIRE liquidity on Pump.fun AMM / PumpSwap, then burns the received WIRE via
the Token-2022 burn instruction.

The vault key never leaves local ~/.config/holoio/vault.json. Run this on the
machine that holds the key. Dry-run is the default; pass --execute to send.

Usage:
  python3 swarm/burn_crank.py status
  python3 swarm/burn_crank.py buy-burn --amount-sol 0.02            # simulate only
  python3 swarm/burn_crank.py buy-burn --amount-sol 0.02 --execute  # live
  python3 swarm/burn_crank.py crank                                  # plan obligations
  python3 swarm/burn_crank.py crank --execute                        # live obligations
"""
from __future__ import annotations
import argparse, base64, json, os, pathlib, struct, sys, time, urllib.parse, urllib.request

from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.message import Message
from solders.pubkey import Pubkey
from solders.transaction import Transaction, VersionedTransaction

WIRE_MINT = "CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump"
SOL_MINT = "So11111111111111111111111111111111111111112"
TOKEN_2022_PROGRAM = Pubkey.from_string("TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb")
ATA_PROGRAM = Pubkey.from_string("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")
WIRE_PUBKEY = Pubkey.from_string(WIRE_MINT)
SOL_PUBKEY = Pubkey.from_string(SOL_MINT)
JUP_QUOTE = "https://lite-api.jup.ag/swap/v1/quote"
JUP_SWAP = "https://lite-api.jup.ag/swap/v1/swap"
JUP_PRICE = "https://lite-api.jup.ag/price/v3"
DEFAULT_RPC = os.environ.get("HOLOIO_SOLANA_RPC", "https://api.mainnet-beta.solana.com")
DEFAULT_API = os.environ.get("HOLOIO_API_BASE", "https://rpc.holosol.xyz/holoio/v1")
DEFAULT_VAULT = os.environ.get("HOLOIO_VAULT_KEY", str(pathlib.Path.home() / ".config/holoio/vault.json"))
BURN_DISCRIMINATOR = 8  # spl-token-2022 TokenInstruction::Burn
RESERVE_LAMPORTS = 20_000_000  # keep 0.02 SOL for fees/rent in vault
LOG_PATH = pathlib.Path(__file__).resolve().parent.parent / "results/burn_crank_log.json"


def http_json(url: str, data: dict | None = None, timeout: int = 25) -> dict:
    body = None if data is None else json.dumps(data).encode()
    last = None
    for attempt in range(5):
        req = urllib.request.Request(url, data=body, headers={"content-type": "application/json", "accept": "application/json", "user-agent": "Mozilla/5.0 holoio-burn-crank/1"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (429, 500, 502, 503, 504) and attempt < 4:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
        except Exception as e:
            last = e
            if attempt < 4:
                time.sleep(1.0 * (attempt + 1))
                continue
            raise
    raise last


def rpc(method: str, params: list, rpc_url: str = DEFAULT_RPC) -> dict:
    out = http_json(rpc_url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    if "error" in out:
        raise RuntimeError(f"rpc {method}: {out['error']}")
    return out.get("result")


def load_keypair(path: str) -> Keypair:
    raw = json.loads(pathlib.Path(path).read_text())
    if not isinstance(raw, list) or len(raw) not in (32, 64):
        raise ValueError("vault key file must be a JSON byte array of 32 or 64 bytes")
    return Keypair.from_bytes(bytes(raw))


def sol_price_usd() -> float:
    d = http_json(f"{JUP_PRICE}?ids={SOL_MINT}")
    row = d.get(SOL_MINT) or next(iter(d.values()), {})
    p = float(row.get("usdPrice") or 0)
    if p <= 0:
        raise RuntimeError("no SOL/USD price from Jupiter")
    return p


def wire_market() -> dict:
    try:
        d = http_json(f"https://api.dexscreener.com/latest/dex/tokens/{WIRE_MINT}", timeout=20)
        pairs = d.get("pairs") or []
        best = max(pairs, key=lambda p: float(((p.get("liquidity") or {}).get("usd") or 0))) if pairs else None
        if best:
            return {
                "price_usd": best.get("priceUsd"),
                "market_cap_usd": best.get("marketCap"),
                "liquidity_usd": (best.get("liquidity") or {}).get("usd"),
                "dex": best.get("dexId"),
                "pair": best.get("pairAddress"),
            }
    except Exception as e:
        return {"error": str(e)}
    return {}


def token_supply_raw() -> int:
    r = rpc("getTokenSupply", [WIRE_MINT])
    return int(r["value"]["amount"])


def vault_sol_lamports(owner: str) -> int:
    return int(rpc("getBalance", [owner])["value"])


def vault_wire_account(owner: str) -> tuple[str | None, int]:
    r = rpc("getTokenAccountsByOwner", [owner, {"mint": WIRE_MINT}, {"encoding": "jsonParsed"}])
    vals = r.get("value") or []
    for v in vals:
        info = v["account"]["data"]["parsed"]["info"]
        amt = int(info["tokenAmount"]["amount"])
        return v["pubkey"], amt
    return None, 0


def wire_ata(owner: Pubkey) -> Pubkey:
    ata, _ = Pubkey.find_program_address([bytes(owner), bytes(TOKEN_2022_PROGRAM), bytes(WIRE_PUBKEY)], ATA_PROGRAM)
    return ata


def ensure_wire_ata(kp: Keypair, rpc_url: str, execute: bool) -> str | None:
    owner = str(kp.pubkey())
    existing, _ = vault_wire_account(owner)
    if existing:
        return None
    ata = wire_ata(kp.pubkey())
    ix = Instruction(
        ATA_PROGRAM,
        bytes([1]),  # CreateIdempotent
        [
            AccountMeta(kp.pubkey(), True, True),
            AccountMeta(ata, False, True),
            AccountMeta(kp.pubkey(), False, False),
            AccountMeta(WIRE_PUBKEY, False, False),
            AccountMeta(Pubkey.from_string("11111111111111111111111111111111"), False, False),
            AccountMeta(TOKEN_2022_PROGRAM, False, False),
        ],
    )
    blockhash = rpc("getLatestBlockhash", [{"commitment": "finalized"}], rpc_url)["value"]["blockhash"]
    msg = Message.new_with_blockhash([ix], kp.pubkey(), Hash.from_string(blockhash))
    tx = Transaction.new_unsigned(msg)
    tx.sign([kp], Hash.from_string(blockhash))
    raw = base64.b64encode(bytes(tx)).decode()
    if not execute:
        return None
    sig = rpc("sendTransaction", [raw, {"encoding": "base64", "maxRetries": 3, "preflightCommitment": "confirmed"}], rpc_url)
    confirm_signature(str(sig), rpc_url)
    return str(sig)


def confirm_signature(sig: str, rpc_url: str, timeout_s: int = 45) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        r = rpc("getSignatureStatuses", [[sig], {"searchTransactionHistory": False}], rpc_url)
        val = (r.get("value") or [None])[0]
        if val:
            if val.get("err"):
                raise RuntimeError(f"tx {sig} failed: {val['err']}")
            if val.get("confirmationStatus") in ("confirmed", "finalized"):
                return val
        time.sleep(1.0)
    raise RuntimeError(f"tx {sig} not confirmed in {timeout_s}s")


def simulate_tx(raw_signed_b64: str, rpc_url: str) -> dict:
    r = rpc("simulateTransaction", [raw_signed_b64, {"encoding": "base64", "sigVerify": True, "replaceRecentBlockhash": False, "commitment": "confirmed"}], rpc_url)
    return r["value"]


def jupiter_quote(amount_lamports: int, slippage_bps: int = 300, rpc_url: str = DEFAULT_RPC) -> dict:
    params = urllib.parse.urlencode({
        "inputMint": SOL_MINT, "outputMint": WIRE_MINT, "amount": str(amount_lamports),
        "slippageBps": str(slippage_bps), "restrictIntermediateTokens": "true",
    })
    d = http_json(f"{JUP_QUOTE}?{params}")
    if "outAmount" not in d:
        raise RuntimeError(f"jupiter quote failed: {d}")
    return d


def sign_versioned(tx_b64: str, kp: Keypair) -> tuple[VersionedTransaction, str]:
    tx = VersionedTransaction.from_bytes(base64.b64decode(tx_b64))
    signed = VersionedTransaction(tx.message, [kp])
    return signed, base64.b64encode(bytes(signed)).decode()


def buy_wire(kp: Keypair, amount_lamports: int, *, execute: bool, rpc_url: str, slippage_bps: int = 300) -> dict:
    quote = jupiter_quote(amount_lamports, slippage_bps, rpc_url)
    req = {
        "quoteResponse": quote,
        "userPublicKey": str(kp.pubkey()),
        "wrapAndUnwrapSol": True,
        "dynamicComputeUnitLimit": True,
    }
    r = http_json(JUP_SWAP, req, timeout=30)
    if not r.get("swapTransaction"):
        raise RuntimeError(f"jupiter swap build failed: {r}")
    if r.get("simulationError"):
        raise RuntimeError(f"jupiter simulation error: {r['simulationError']}")
    _, signed_b64 = sign_versioned(r["swapTransaction"], kp)
    sim = simulate_tx(signed_b64, rpc_url)
    if sim.get("err"):
        raise RuntimeError(f"swap simulation failed: {sim['err']} logs={sim.get('logs', [])[-6:]}")
    out = {
        "in_lamports": amount_lamports,
        "quoted_out_raw": int(quote["outAmount"]),
        "other_amount_threshold_raw": int(quote.get("otherAmountThreshold", 0)),
        "route": [rp["swapInfo"].get("label") for rp in quote.get("routePlan", [])],
        "price_impact_pct": quote.get("priceImpactPct"),
        "simulated": True,
        "executed": False,
        "buy_tx": None,
    }
    if execute:
        sig = rpc("sendTransaction", [signed_b64, {"encoding": "base64", "maxRetries": 3, "preflightCommitment": "confirmed"}], rpc_url)
        confirm_signature(str(sig), rpc_url)
        out["executed"] = True
        out["buy_tx"] = str(sig)
    return out


def burn_wire(kp: Keypair, amount_raw: int, *, execute: bool, rpc_url: str) -> dict:
    owner = kp.pubkey()
    ata_addr, have_raw = vault_wire_account(str(owner))
    if not ata_addr:
        raise RuntimeError("vault has no WIRE token account (run buy first)")
    to_burn = min(amount_raw, have_raw)
    if to_burn <= 0:
        raise RuntimeError(f"no WIRE to burn (balance raw={have_raw})")
    ata = Pubkey.from_string(ata_addr)
    data = bytes([BURN_DISCRIMINATOR]) + struct.pack("<Q", to_burn)
    ix = Instruction(TOKEN_2022_PROGRAM, data, [
        AccountMeta(ata, False, True),
        AccountMeta(WIRE_PUBKEY, False, True),
        AccountMeta(owner, True, False),
    ])
    blockhash = rpc("getLatestBlockhash", [{"commitment": "finalized"}], rpc_url)["value"]["blockhash"]
    msg = Message.new_with_blockhash([ix], owner, Hash.from_string(blockhash))
    tx = Transaction.new_unsigned(msg)
    tx.sign([kp], Hash.from_string(blockhash))
    raw = base64.b64encode(bytes(tx)).decode()
    sim = simulate_tx(raw, rpc_url)
    if sim.get("err"):
        raise RuntimeError(f"burn simulation failed: {sim['err']} logs={sim.get('logs', [])[-6:]}")
    out = {"to_burn_raw": to_burn, "to_burn_wire": to_burn / 1e6, "simulated": True, "executed": False, "burn_tx": None}
    if execute:
        sig = rpc("sendTransaction", [raw, {"encoding": "base64", "maxRetries": 3, "preflightCommitment": "confirmed"}], rpc_url)
        confirm_signature(str(sig), rpc_url)
        out["executed"] = True
        out["burn_tx"] = str(sig)
    return out


def append_log(entry: dict) -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    if LOG_PATH.exists():
        try:
            rows = json.loads(LOG_PATH.read_text())
        except Exception:
            rows = []
    rows.append(entry)
    LOG_PATH.write_text(json.dumps(rows, indent=2))


def cmd_status(args) -> int:
    kp = load_keypair(args.vault)
    owner = str(kp.pubkey())
    lamports = vault_sol_lamports(owner)
    supply = token_supply_raw()
    ata, wire_raw = vault_wire_account(owner)
    pending = http_json(f"{args.api}/obligations", timeout=15)
    pend = [o for o in pending.get("data", []) if o.get("settlement_state") == "paid_pending_burn"]
    print(json.dumps({
        "vault": owner,
        "vault_sol": lamports / 1e9,
        "sol_price_usd": sol_price_usd(),
        "vault_usd": round(lamports / 1e9 * sol_price_usd(), 2),
        "wire_supply": supply / 1e6,
        "wire_burned_from_1b": (1_000_000_000_000_000 - supply) / 1e6,
        "vault_wire_account": ata,
        "vault_wire": wire_raw / 1e6,
        "wire_market": wire_market(),
        "pending_obligations": len(pend),
        "pending_burn_usd": round(sum(float(o.get("burn_usd") or 0) for o in pend), 6),
    }, indent=2))
    return 0


def cmd_buy_burn(args) -> int:
    kp = load_keypair(args.vault)
    owner = str(kp.pubkey())
    lamports = int(round(args.amount_sol * 1e9))
    balance = vault_sol_lamports(owner)
    if lamports <= 0:
        raise SystemExit("amount-sol must be > 0")
    if lamports > balance - RESERVE_LAMPORTS:
        raise SystemExit(f"amount {args.amount_sol} SOL exceeds vault balance minus reserve ({balance/1e9:.4f} SOL)")
    if not args.execute:
        print(f"DRY RUN: would buy WIRE with {args.amount_sol} SOL from {owner} (vault balance {balance/1e9:.6f} SOL)")
    else:
        print(f"EXECUTE: buying WIRE with {args.amount_sol} SOL from {owner}")
    supply_before = token_supply_raw()
    ata_sig = ensure_wire_ata(kp, args.rpc, args.execute)
    if ata_sig:
        print(f"created WIRE ATA tx {ata_sig}")
    buy = buy_wire(kp, lamports, execute=args.execute, rpc_url=args.rpc, slippage_bps=args.slippage_bps)
    print(json.dumps({"buy": buy}, indent=2))
    if not args.execute:
        # For dry-run we cannot know exact received amount; burn quote estimate is shown only.
        resp = {
            "mode": "dry_run", "vault": owner, "amount_sol": args.amount_sol,
            "expected_wire_out": buy["quoted_out_raw"] / 1e6, "route": buy["route"],
            "wire_supply_before": supply_before / 1e6, "simulated": True,
        }
        append_log({**resp, "ts": int(time.time()), "kind": "buy_burn_simulated"})
        print(json.dumps({"dry_run": resp}, indent=2))
        return 0
    _, received_raw = vault_wire_account(owner)
    print(f"vault WIRE received raw={received_raw} ({received_raw/1e6:.6f} WIRE)")
    burn = burn_wire(kp, received_raw, execute=True, rpc_url=args.rpc)
    print(json.dumps({"burn": burn}, indent=2))
    supply_after = token_supply_raw()
    entry = {
        "ts": int(time.time()), "kind": "buy_and_burn_live", "vault": owner,
        "amount_sol": args.amount_sol, "buy_tx": buy["buy_tx"], "burn_tx": burn["burn_tx"],
        "bought_wire_raw": received_raw, "burned_wire_raw": burn["to_burn_raw"],
        "burned_wire": burn["to_burn_raw"] / 1e6,
        "wire_supply_before": supply_before / 1e6, "wire_supply_after": supply_after / 1e6,
        "supply_delta_raw": supply_before - supply_after,
        "route": buy["route"], "sol_price_usd": sol_price_usd(),
    }
    append_log(entry)
    print(json.dumps({"result": entry}, indent=2))
    return 0


def cmd_crank(args) -> int:
    kp = load_keypair(args.vault)
    owner = str(kp.pubkey())
    pending = http_json(f"{args.api}/obligations", timeout=15).get("data", [])
    todo = [o for o in pending if o.get("settlement_state") == "paid_pending_burn"]
    burn_usd = round(sum(float(o.get("burn_usd") or 0) for o in todo), 8)
    balance = vault_sol_lamports(owner)
    sol_usd = sol_price_usd()
    available_sol = max(0.0, balance / 1e9 - RESERVE_LAMPORTS / 1e9)
    wanted_sol = min(available_sol, burn_usd / sol_usd) if burn_usd > 0 else 0.0
    if args.max_burn_usd:
        wanted_sol = min(wanted_sol, args.max_burn_usd / sol_usd)
    plan = {
        "vault": owner, "pending_obligations": len(todo), "pending_burn_usd": burn_usd,
        "sol_price_usd": sol_usd, "vault_sol": balance / 1e9, "buy_sol": round(wanted_sol, 9),
        "burn_usd_covered": round(wanted_sol * sol_usd, 8),
    }
    if burn_usd <= 0 or wanted_sol <= 0:
        print(json.dumps({"plan": plan, "action": "nothing to burn (no paid_pending_burn obligations or zero balance)"}, indent=2))
        return 0
    print(json.dumps({"plan": plan}, indent=2))
    if not args.execute:
        print("DRY RUN: pass --execute to buy and burn")
        append_log({"ts": int(time.time()), "kind": "crank_dry_run", **plan})
        return 0
    lamports = int(wanted_sol * 1e9)
    supply_before = token_supply_raw()
    ensure_wire_ata(kp, args.rpc, True)
    before_ata, before_wire = vault_wire_account(owner)
    buy = buy_wire(kp, lamports, execute=True, rpc_url=args.rpc, slippage_bps=args.slippage_bps)
    _, after_buy_raw = vault_wire_account(owner)
    received = max(0, after_buy_raw - before_wire)
    burn = burn_wire(kp, received, execute=True, rpc_url=args.rpc)
    supply_after = token_supply_raw()
    entry = {
        "ts": int(time.time()), "kind": "crank_live", **plan,
        "buy_tx": buy["buy_tx"], "burn_tx": burn["burn_tx"],
        "bought_wire_raw": received, "burned_wire_raw": burn["to_burn_raw"],
        "wire_supply_before": supply_before / 1e6, "wire_supply_after": supply_after / 1e6,
    }
    # record the same burn tx against every covered obligation (oldest first)
    remaining_usd = burn_usd
    proofs = []
    for o in sorted(todo, key=lambda x: x.get("created_unix") or 0):
        if remaining_usd <= 0:
            break
        try:
            r = http_json(f"{args.api}/obligations/{o['id']}/burn-proof", {
                "burn_tx": burn["burn_tx"], "buy_tx": buy["buy_tx"],
                "burned_raw": burn["to_burn_raw"], "supply_before": supply_before, "supply_after": supply_after,
            }, timeout=20)
            proofs.append({"obligation": o["id"], "ok": True, "state": r.get("settlement_state"), "verified": r.get("burn_verified")})
        except Exception as e:
            proofs.append({"obligation": o["id"], "ok": False, "error": str(e)})
        remaining_usd -= float(o.get("burn_usd") or 0)
    entry["proofs"] = proofs
    append_log(entry)
    print(json.dumps({"result": entry}, indent=2))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="HoloWire buy-and-burn crank")
    ap.add_argument("--vault", default=DEFAULT_VAULT)
    ap.add_argument("--rpc", default=DEFAULT_RPC)
    ap.add_argument("--api", default=DEFAULT_API)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    bb = sub.add_parser("buy-burn")
    bb.add_argument("--amount-sol", type=float, required=True)
    bb.add_argument("--slippage-bps", type=int, default=300)
    bb.add_argument("--execute", action="store_true")
    cr = sub.add_parser("crank")
    cr.add_argument("--slippage-bps", type=int, default=300)
    cr.add_argument("--max-burn-usd", type=float, default=0.0)
    cr.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    if args.cmd == "status":
        return cmd_status(args)
    if args.cmd == "buy-burn":
        return cmd_buy_burn(args)
    if args.cmd == "crank":
        return cmd_crank(args)
    return 2


if __name__ == "__main__":
    sys.exit(main())
