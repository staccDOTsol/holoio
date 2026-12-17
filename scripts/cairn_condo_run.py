#!/usr/bin/env python3
"""End-to-end human-relatable Cairn run with a live-updating HF Space.

Task: "Can Maya afford the $420k condo?"

What happens, with the Space rewritten after every Cairn transition:
  1. Create a Cairn fact-graph project on rpc.holosol.xyz/cairn with origin,
     goal and hints.
  2. Workers open intents, claim them with heartbeats, make paid live model
     calls through aichat.fyi (Qwen4-35b-a3b/finance specialist, HoloSol
     prepaid credits, curve quote, signed X-Holo-Receipt verified locally)
     and conclude intents into derived facts computed with Decimal math.
  3. An independent verifier recomputes every number with Fraction arithmetic
     and posts a signed qwg/cairn/1 verify post with a distinct Ed25519 key.
  4. Worker claim + result and verifier verify are submitted to
     /holoio/v1/cairns; the protocol store merkle root is anchored in a
     Solana memo transaction and checked on chain.
  5. The engine project is completed toward goal.

Space layout: top section is the current HEAD state only (no references to
former states). Bottom section lists immutable snapshots of old HEAD states,
newest first. Each publish commits index.html to the static HF Space.
"""
from __future__ import annotations

import copy
import hashlib
import html
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP, getcontext
from fractions import Fraction

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from swarm import graph_bus as gb  # noqa: E402
from swarm import sdk  # noqa: E402
from swarm.real_receipt import replay_check  # noqa: E402

PUBLIC = "https://rpc.holosol.xyz"
ENGINE = PUBLIC + "/cairn"
AICHAT = "https://aichat.fyi/v1/chat/completions"
SPACE = "staccs/cairn-condo-run"
SPACE_RAW = "https://staccs-cairn-condo-run.static.hf.space/"
OUT_DIR = ROOT / "results" / "cairn_condo_run"
SPACE_DIR = ROOT / "hf_cards" / "cairn-condo-run"
TASK_TITLE = "Can Maya afford the $420k condo?"
MODEL = "qwen4-35b-a3b/finance"
WORKER_NAME = "maya-auditor-worker"
VERIFIER_NAME = "maya-auditor-verifier"
HF_TOKEN_FILE = pathlib.Path("/tmp/hf_valid_token")
SESSION_KEY_FILE = pathlib.Path("/tmp/recovered_key.txt")
RECEIPT_KEYS_FILE = pathlib.Path.home() / ".config/holoio/receipt_keys.json"
SOLANA = "/Users/stacc/.local/share/solana/install/active_release/bin/solana"
SOLANA_KEY = pathlib.Path.home() / ".config/solana/arena-players/player-1.json"
SOLANA_RPCS = ["https://api.mainnet-beta.solana.com", "https://solana-rpc.publicnode.com"]
WORKER_SEED = hashlib.sha256(b"holoio-cairn-condo-worker-v1").hexdigest()
VERIFIER_SEED = hashlib.sha256(b"holoio-cairn-condo-verifier-v1").hexdigest()

ORIGIN = (
    "Maya earns $92,000/yr gross. She has $38,000 saved. Her car payment is $650/mo. "
    "Target condo: $420,000 purchase price, 30-year fixed at 6.4% APR. "
    "Texas property tax 1.8%/yr of purchase price; home insurance $1,800/yr; HOA $180/mo. "
    "PMI 0.5%/yr of loan balance while loan-to-value > 80%. "
    "Closing costs 3% of purchase price paid from savings; the remainder of savings is down payment; no other cash. "
    "Lending limits: 28% front-end DTI (housing payment / gross monthly income) and 36% back-end DTI (total debt / gross monthly income)."
)
GOAL = (
    "A defensible YES or NO verdict on whether Maya can afford the $420,000 condo, the maximum affordable purchase price, "
    "the full monthly payment breakdown at the target price and at the max price, the binding constraint, and the PMI status. "
    "Every number reproducible from the origin facts."
)
HINTS = [
    "Round each line item to cents half-up; total monthly payment is the sum of the rounded line items.",
    "Use the closed-form 30-year fixed mortgage payment for principal and interest; verifier recomputes with independent arithmetic.",
    "Closing costs are 3% of purchase price paid from the $38,000 savings; the remainder is down payment; no other cash.",
    "PMI is 0.5%/yr of loan balance while loan-to-value > 80%.",
    "Binding constraint = whichever limit sets the max price first among front-end DTI, back-end DTI, and cash.",
    "Keep 5 derived facts and one completed verdict; state all assumptions explicitly.",
]

getcontext().prec = 40
CENT = Decimal("0.01")


# ---------------------------------------------------------------------------
# Deterministic finance math (Decimal, published) and independent Fraction
# verifier (separate implementation, not shown to the worker).
# ---------------------------------------------------------------------------
def q(x: Decimal) -> Decimal:
    return Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)


def pi_decimal(loan: Decimal, annual: Decimal = Decimal("0.064"), years: int = 30) -> Decimal:
    r = annual / 12
    n = years * 12
    return loan * r * (1 + r) ** n / ((1 + r) ** n - 1)


def breakdown_decimal(price: Decimal, savings: Decimal = Decimal("38000"), closing_rate: Decimal = Decimal("0.03")) -> dict:
    closing = q(price * closing_rate)
    down = q(savings - closing)
    loan = q(price - down)
    ltv = loan / price
    pmi = q(Decimal("0.005") * loan / 12) if loan > price * Decimal("0.8") else Decimal("0.00")
    pi = q(pi_decimal(loan))
    tax = q(Decimal("0.018") * price / 12)
    ins = q(Decimal("1800") / 12)
    hoa = q(Decimal("180"))
    total = pi + pmi + tax + ins + hoa
    return {"price": price, "closing": closing, "down": down, "loan": loan, "ltv": ltv, "pi": pi,
            "pmi": pmi, "tax": tax, "ins": ins, "hoa": hoa, "total": total}


def solve_max_price(cap: Decimal) -> Decimal:
    lo, hi = Decimal("50000"), Decimal("1000000")
    for _ in range(120):
        mid = (lo + hi) / 2
        if breakdown_decimal(mid)["total"] > cap:
            hi = mid
        else:
            lo = mid
    p = q(lo)
    while breakdown_decimal(p)["total"] > cap:
        p -= CENT
    while breakdown_decimal(p + CENT)["total"] <= cap:
        p += CENT
    return p


def money(x: Decimal) -> str:
    return f"${x:,.2f}"


def pct(x: Decimal) -> str:
    return f"{q(x * 100)}%"


def compute_facts() -> dict:
    income = q(Decimal("92000") / 12)
    front = q(income * Decimal("0.28"))
    back_total = q(income * Decimal("0.36"))
    back_house = q(back_total - Decimal("650"))
    at_target = breakdown_decimal(Decimal("420000"))
    max_price = solve_max_price(back_house)
    at_max = breakdown_decimal(max_price)
    max_front = solve_max_price(front)
    at_front = breakdown_decimal(max_front)
    down_short_target = q(Decimal("420000") * Decimal("0.20")) - Decimal("25400")
    target_gap = max_price - Decimal("420000")
    return {
        "income": income, "front": front, "back_total": back_total, "back_house": back_house,
        "at_target": at_target, "max_price": max_price, "at_max": at_max,
        "max_front": max_front, "at_front": at_front,
        "down_pct_target": q(Decimal("25400") / Decimal("420000") * 10000) / 100,
        "down_pct_max": q(at_max["down"] / max_price * 10000) / 100,
        "ltv_target_pct": q(at_target["ltv"] * 10000) / 100,
        "ltv_max_pct": q(at_max["ltv"] * 10000) / 100,
        "ltv_front_pct": q(at_front["ltv"] * 10000) / 100,
        "need_20pct_cash": q(Decimal("420000") * Decimal("0.20")) + at_target["closing"],
        "target_gap": target_gap,
        "over_back": at_target["total"] - back_house,
        "over_front": at_target["total"] - front,
        "front_minus_back": front - back_house,
        "front_delta": max_front - max_price,
    }


def fact_texts(m: dict) -> dict:
    a, b, c, d, e = m["at_target"], m["at_max"], m["at_front"], m["max_front"], m["max_price"]
    return {
        "f001": (
            f"Gross monthly income {money(m['income'])}. Front-end 28% DTI cap {money(m['front'])}/mo. "
            f"Back-end 36% DTI cap {money(m['back_total'])}/mo total debt; after the $650.00/mo car payment, "
            f"max housing payment is {money(m['back_house'])}/mo. Back-end cap binds housing by {money(m['front_minus_back'])}/mo."
        ),
        "f002": (
            f"At the $420,000 target: closing costs {money(a['closing'])}; down payment {money(a['down'])} "
            f"({m['down_pct_target']}%, which is {money(m['need_20pct_cash'] - Decimal('38000'))} short of a 20% down payment "
            f"including closing costs: {money(m['need_20pct_cash'])} needed vs $38,000.00 saved); loan {money(a['loan'])}; "
            f"LTV {m['ltv_target_pct']}%, so PMI applies. Monthly payment: P&I {money(a['pi'])}, PMI {money(a['pmi'])}, "
            f"property tax {money(a['tax'])}, insurance {money(a['ins'])}, HOA {money(a['hoa'])}; total {money(a['total'])}. "
            f"This exceeds the {money(m['back_house'])} back-end housing cap by {money(m['over_back'])}/mo and the "
            f"{money(m['front'])} front-end cap by {money(m['over_front'])}/mo."
        ),
        "f003": (
            f"Maximum affordable purchase price is {money(m['max_price'])}. At that price: closing costs {money(b['closing'])}; "
            f"down payment {money(b['down'])} ({m['down_pct_max']}%); loan {money(b['loan'])}; LTV {m['ltv_max_pct']}%, so PMI applies. "
            f"Monthly payment: P&I {money(b['pi'])}, PMI {money(b['pmi'])}, property tax {money(b['tax'])}, insurance {money(b['ins'])}, "
            f"HOA {money(b['hoa'])}; total {money(b['total'])}. Binding constraint: back-end 36% DTI with the $650.00/mo car payment. "
            f"The front-end 28% cap alone would allow {money(d)} (monthly {money(c['total'])}); cash is not binding because "
            f"$38,000.00 covers closing plus down at this price."
        ),
        "f004": (
            f"Verdict: NO. At $420,000 the monthly payment is {money(a['total'])} versus a {money(m['back_house'])} maximum housing "
            f"payment (over by {money(m['over_back'])}/mo). Maximum affordable price is {money(m['max_price'])}, which is "
            f"{money(Decimal('420000') - m['max_price'])} below the $420,000 target. At the target, a 20% down payment plus 3% closing "
            f"costs needs {money(m['need_20pct_cash'])} cash versus $38,000.00 saved (short {money(m['need_20pct_cash'] - Decimal('38000'))}), "
            f"and LTV {m['ltv_target_pct']}% forces PMI of {money(a['pmi'])}/mo. Binding constraint: back-end 36% DTI with the $650.00/mo car payment."
        ),
        "f005": (
            f"If the $650.00/mo car payment were removed, the back-end housing cap rises to {money(m['back_total'])}/mo, so the "
            f"front-end 28% cap of {money(m['front'])}/mo becomes binding. Maximum affordable price becomes {money(m['max_front'])} "
            f"(monthly total {money(c['total'])}), {money(m['front_delta'])} above the {money(m['max_price'])} max with the car payment. "
            f"Loan {money(c['loan'])}, LTV {m['ltv_front_pct']}%, PMI {money(c['pmi'])}/mo, P&I {money(c['pi'])}, property tax {money(c['tax'])}, "
            f"insurance {money(c['ins'])}, HOA {money(c['hoa'])}, closing costs {money(c['closing'])}, down payment {money(c['down'])}."
        ),
    }


# --- independent Fraction verifier ------------------------------------------
def q_half_up_fraction(value: Fraction) -> int:
    """Round a non-negative Fraction of cents to integer cents, half-up."""
    if value >= 0:
        return (value.numerator * 2 + value.denominator) // (2 * value.denominator)
    return -q_half_up_fraction(-value)


def pi_fraction(loan_cents: int, annual_bps: int = 640, years: int = 30) -> Fraction:
    r = Fraction(annual_bps, 10000 * 12)
    n = years * 12
    return Fraction(loan_cents) * r * (1 + r) ** n / ((1 + r) ** n - 1)


def breakdown_fraction(price_cents: int, savings_cents: int = 3_800_000, closing_bps: int = 300) -> dict:
    closing = q_half_up_fraction(Fraction(price_cents) * Fraction(closing_bps, 10000))
    down = savings_cents - closing
    loan = price_cents - down
    pi = q_half_up_fraction(pi_fraction(loan))
    # LTV > 80% means loan/price > 4/5
    pmi = q_half_up_fraction(Fraction(loan) * Fraction(50, 10000) / 12) if loan * 5 > price_cents * 4 else 0
    tax = q_half_up_fraction(Fraction(price_cents) * Fraction(180, 10000) / 12)
    ins = q_half_up_fraction(Fraction(180000, 12))
    hoa = q_half_up_fraction(Fraction(18000))
    total = pi + pmi + tax + ins + hoa
    return {"closing": closing, "down": down, "loan": loan, "pi": pi, "pmi": pmi, "tax": tax,
            "ins": ins, "hoa": hoa, "total": total}


def solve_fraction(cap_cents: int) -> int:
    lo, hi = 5_000_000, 100_000_000
    for _ in range(80):
        mid = (lo + hi) // 2
        if breakdown_fraction(mid)["total"] > cap_cents:
            hi = mid
        else:
            lo = mid
    p = lo
    while breakdown_fraction(p)["total"] > cap_cents:
        p -= 1
    while breakdown_fraction(p + 1)["total"] <= cap_cents:
        p += 1
    return p


def independent_recompute() -> dict:
    income = q_half_up_fraction(Fraction(9_200_000, 12))
    front = q_half_up_fraction(Fraction(income) * Fraction(28, 100))
    back_total = q_half_up_fraction(Fraction(income) * Fraction(36, 100))
    back_house = back_total - 65_000
    at_target = breakdown_fraction(42_000_000)
    max_price = solve_fraction(back_house)
    at_max = breakdown_fraction(max_price)
    max_front = solve_fraction(front)
    at_front = breakdown_fraction(max_front)
    return {
        "income_cents": income, "front_cents": front, "back_total_cents": back_total, "back_house_cents": back_house,
        "at_target_cents": at_target, "max_price_cents": max_price, "at_max_cents": at_max,
        "max_front_cents": max_front, "at_front_cents": at_front,
    }


def decimal_to_cents(x: Decimal) -> int:
    return int((x * 100).to_integral_value(rounding=ROUND_HALF_UP))


def verify_against_independent(m: dict) -> dict:
    v = independent_recompute()
    checks = {
        "income": decimal_to_cents(m["income"]) == v["income_cents"],
        "front_cap": decimal_to_cents(m["front"]) == v["front_cents"],
        "back_total_cap": decimal_to_cents(m["back_total"]) == v["back_total_cents"],
        "back_housing_cap": decimal_to_cents(m["back_house"]) == v["back_house_cents"],
        "target_total": decimal_to_cents(m["at_target"]["total"]) == v["at_target_cents"]["total"],
        "max_price": decimal_to_cents(m["max_price"]) == v["max_price_cents"],
        "max_total": decimal_to_cents(m["at_max"]["total"]) == v["at_max_cents"]["total"],
        "max_down": decimal_to_cents(m["at_max"]["down"]) == v["at_max_cents"]["down"],
        "max_loan": decimal_to_cents(m["at_max"]["loan"]) == v["at_max_cents"]["loan"],
        "max_pmi": decimal_to_cents(m["at_max"]["pmi"]) == v["at_max_cents"]["pmi"],
        "front_only_max_price": decimal_to_cents(m["max_front"]) == v["max_front_cents"],
        "front_only_total": decimal_to_cents(m["at_front"]["total"]) == v["at_front_cents"]["total"],
    }
    return {"method": "independent Fraction arithmetic with closed-form amortization and half-up integer-cent rounding",
            "checks": checks, "all_numbers_match": all(checks.values())}


# ---------------------------------------------------------------------------
# HTTP / Solana / HF helpers
# ---------------------------------------------------------------------------
def http(method: str, url: str, body=None, headers: dict | None = None, timeout: int = 120):
    data = json.dumps(body).encode() if body is not None else None
    hdrs = {"accept": "application/json", "user-agent": "holoio-cairn-condo-run/1"}
    if headers:
        hdrs.update(headers)
    if data is not None:
        hdrs.setdefault("content-type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, {k.lower(): v for k, v in r.headers.items()}, raw
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def engine_json(method: str, path: str, body=None):
    st, _h, raw = http(method, ENGINE + path, body)
    try:
        parsed = json.loads(raw) if raw else None
    except Exception:
        parsed = raw.decode("utf-8", "replace")
    return st, parsed


def solana_finalized_slot() -> int:
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getSlot", "params": [{"commitment": "finalized"}]}).encode()
    for url in SOLANA_RPCS:
        try:
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=12) as r:
                return int(json.loads(r.read())["result"])
        except Exception:
            continue
    return 0


def solana_rpc(method: str, params: list, timeout: int = 15):
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    last = None
    for url in SOLANA_RPCS:
        try:
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read()).get("result")
        except Exception as e:
            last = str(e)[:160]
    return {"error": last}


def solana_anchor(memo: str) -> dict:
    addr = subprocess.run([SOLANA, "address", "-k", str(SOLANA_KEY)], capture_output=True, text=True, timeout=15).stdout.strip()
    out = {"keypair": "player-1", "address": addr, "memo": memo, "ok": False, "signature": None, "slot": None, "memo_matches": False}
    last = ""
    for url in SOLANA_RPCS:
        p = subprocess.run([SOLANA, "transfer", addr, "0.000000001", "--from", str(SOLANA_KEY), "--with-memo", memo,
                            "--allow-unfunded-recipient", "--output", "json", "--url", url], capture_output=True, text=True, timeout=90)
        last = (p.stdout + p.stderr).strip()
        if p.returncode == 0:
            try:
                js = json.loads(p.stdout[p.stdout.find("{"):])
                out["signature"] = js.get("signature")
                out["rpc"] = url
                out["ok"] = bool(out["signature"])
                break
            except Exception:
                out["error"] = "unparseable solana output: " + last[-200:]
        else:
            out["error"] = last[-240:]
    if not out["ok"]:
        return out
    sig = out["signature"]
    for _ in range(30):
        tx = solana_rpc("getTransaction", [sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}])
        if isinstance(tx, dict) and tx.get("slot"):
            out["slot"] = tx.get("slot")
            memo_seen = None
            for ix in (tx.get("transaction", {}).get("message", {}).get("instructions") or []):
                program = ix.get("program") or ix.get("programId") or ""
                if "Memo" in program or "memo" in program.lower():
                    parsed = ix.get("parsed")
                    memo_seen = parsed if isinstance(parsed, str) else (parsed or {}).get("info") if isinstance(parsed, dict) else None
                    if isinstance(memo_seen, dict):
                        memo_seen = memo_seen.get("memo") or memo_seen.get("data")
                    if memo_seen is None and isinstance(ix.get("data"), str):
                        memo_seen = ix["data"]
            out["memo_on_chain"] = memo_seen
            out["memo_matches"] = bool(memo_seen == memo)
            break
        time.sleep(1.0)
    return out


def safe_html(text: str) -> str:
    if text is None:
        return ""
    s = str(text).replace("\u2014", "-").replace("\u2013", "-")
    return html.escape(s, quote=True)


def short(s: str | None, n: int = 16) -> str:
    return (s or "")[:n]


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Paid model call via aichat.fyi
# ---------------------------------------------------------------------------
def load_receipt_keys() -> dict:
    obj = json.loads(RECEIPT_KEYS_FILE.read_text())
    obj = obj.get("keys", obj)
    return {k: bytes.fromhex(v) for k, v in obj.items()}


def paid_specialist_call(n: int, purpose: str, prompt: str, receipt_keys: dict) -> dict:
    key = SESSION_KEY_FILE.read_text().strip()
    body = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": "You are a careful finance specialist. Reply concisely with exact dollar amounts and show the key numbers."},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": 180,
        "stream": False,
    }
    st, hdrs, raw = 0, {}, b""
    for attempt in range(4):
        st, hdrs, raw = http("POST", AICHAT, body, headers={
            "User-Agent": "Mozilla/5.0",
            "X-Holosol-Session": key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }, timeout=120)
        if st == 200:
            break
        time.sleep(2 * (attempt + 1))
    if st != 200:
        raise RuntimeError(f"paid model call {n} failed HTTP {st}: {raw[:300]!r}")
    parsed = json.loads(raw)
    output = ((parsed.get("choices") or [{}])[0].get("message") or {}).get("content", "") or ""
    receipt = hdrs.get("x-holo-receipt")
    verified = False
    receipt_obj = {}
    if receipt:
        rc = replay_check(receipt, receipt_keys, raw, expected_kind="inference", expected_f="holo-f/1", min_slot=1)
        verified = bool(rc.get("ok"))
        receipt_obj = rc.get("receipt") or {}
    pricing = (parsed.get("holoio") or {}).get("pricing") or {}
    rec = {
        "n": n,
        "purpose": purpose,
        "requested_model": MODEL,
        "resolved_model": hdrs.get("x-aichat-resolved-model") or parsed.get("model"),
        "route_chosen": hdrs.get("x-holoio-route-chosen") or hdrs.get("x-holoio-arrow-chosen") or "",
        "helper": hdrs.get("x-holoio-helper") or "",
        "rail": hdrs.get("x-aichat-rail") or "",
        "http_status": st,
        "credits_charged": int(hdrs.get("x-holosol-credits-charged") or 0),
        "credits_remaining": hdrs.get("x-holosol-credits-remaining"),
        "quote_micro_usd": int(hdrs.get("x-holoio-price-micro-usd") or pricing.get("effective_price_micro_usd") or 0),
        "price_credits_equiv": hdrs.get("x-holoio-price-credits") or str(pricing.get("credits_equiv", "")),
        "price_mode": hdrs.get("x-holoio-price-mode") or pricing.get("mode") or "",
        "billing": pricing.get("billing") or "",
        "charge_rule": pricing.get("charge_rule") or "",
        "surges_bps": pricing.get("surges_bps") or {},
        "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        "output": output,
        "output_sha256": hashlib.sha256(output.encode()).hexdigest(),
        "receipt_sha256": hashlib.sha256((receipt or "").encode()).hexdigest() if receipt else None,
        "receipt_verified": verified,
        "receipt_slot": receipt_obj.get("slot"),
        "receipt_kind": receipt_obj.get("kind"),
        "receipt_body_sha256": receipt_obj.get("body"),
        "at": utc_now(),
    }
    return rec


# ---------------------------------------------------------------------------
# Space rendering
# ---------------------------------------------------------------------------
SPACE_CSS = """
:root{--bg:#080b12;--panel:#111726;--panel2:#0d1320;--line:#23304a;--fg:#eef2ff;--muted:#96a4c0;--cyan:#67e8f9;--green:#6ee7b7;--amber:#fcd34d;--red:#fca5a5}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 -apple-system,BlinkMacSystemFont,Segoe UI,Inter,sans-serif}
main{max-width:1040px;margin:0 auto;padding:20px 14px 64px}
h1{font-size:clamp(26px,4.6vw,42px);line-height:1.06;letter-spacing:-.03em;margin:8px 0 14px}
h2{font-size:19px;margin:0 0 4px;letter-spacing:-.015em}
h3{font-size:12px;text-transform:uppercase;letter-spacing:.09em;color:var(--muted);margin:0 0 8px}
a{color:var(--cyan)}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.86em;color:#b7f4ff;background:#0b111c;border:1px solid #1f2c44;border-radius:6px;padding:1px 5px;overflow-wrap:anywhere}
.topline{display:flex;gap:7px;align-items:center;flex-wrap:wrap}
.kicker{color:var(--green);font-weight:800;letter-spacing:.09em;text-transform:uppercase;font-size:11px}
.badge{display:inline-flex;align-items:center;gap:5px;border:1px solid var(--line);background:var(--panel);border-radius:999px;padding:3px 9px;font-size:11px;font-weight:800;color:#d7e3fb}
.badge.ok{border-color:#2b6b57;color:var(--green);background:#0e201b}
.badge.warn{border-color:#6b5a2b;color:var(--amber);background:#201c0e}
.badge.bad{border-color:#7a3434;color:var(--red);background:#221010}
.badge.head{border-color:#2f6f85;color:var(--cyan);background:#0b2028}
.answer{display:flex;gap:18px;align-items:center;background:var(--panel);border:1px solid var(--line);border-radius:18px;padding:18px 20px;margin:12px 0 14px}
.verdict{font-size:clamp(54px,11vw,110px);font-weight:900;line-height:.85;letter-spacing:-.05em;color:var(--red)}
.verdict.pending{font-size:clamp(22px,4vw,34px);color:var(--cyan);letter-spacing:-.02em;line-height:1.12}
.answer-main{font-size:clamp(17px,2.6vw,24px);font-weight:800;letter-spacing:-.01em}
.answer-sub{color:#cbd5ea;margin-top:5px;font-size:14px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:9px;margin:12px 0}
.kpi{background:var(--panel2);border:1px solid var(--line);border-radius:13px;padding:10px 12px}
.kpi b{display:block;font-size:clamp(19px,3vw,26px);line-height:1.12;color:#fff;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.kpi span{font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.05em}
.event{display:flex;gap:8px;align-items:flex-start;flex-wrap:wrap;background:#0d1626;border:1px solid var(--line);border-radius:12px;padding:9px 12px;margin:10px 0 14px;font-size:13px}
.event .pill{flex:none}
.pill{display:inline-block;border:1px solid #2b4668;background:#0e1b2d;color:var(--cyan);border-radius:999px;padding:1px 8px;font-size:11px;font-weight:800;letter-spacing:.04em;text-transform:uppercase}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:14px 16px;margin:12px 0}
.fact{display:grid;grid-template-columns:auto 1fr;gap:8px;padding:7px 0;border-top:1px solid #1c2740;font-size:13.5px}
.fact:first-of-type{border-top:0}
.fid{color:var(--cyan);font-weight:800;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;padding-top:1px}
.origin{font-size:12.5px;color:#c6d1e8;background:var(--panel2);border:1px solid #1c2740;border-radius:10px;padding:8px 10px;margin-bottom:8px}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:12px}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{text-align:left;padding:5px 5px;border-bottom:1px solid #1c2740;vertical-align:top}
th{color:var(--muted);font-size:10px;text-transform:uppercase;letter-spacing:.06em}
.scroll{overflow-x:auto}
.proof{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:9px}
.proof .box{background:var(--panel2);border:1px solid var(--line);border-radius:12px;padding:10px 12px;font-size:12px;color:#cbd5ea;overflow-wrap:anywhere}
.proof .box b{display:block;color:#fff;font-size:12.5px;margin-bottom:3px}
.chips{display:flex;gap:6px;flex-wrap:wrap;margin:7px 0}
.chip{border:1px solid var(--line);background:var(--panel2);border-radius:9px;padding:5px 9px;font-size:12px;font-variant-numeric:tabular-nums}
.chip b{color:#fff}
#old-states{margin-top:44px;padding-top:20px;border-top:1px solid var(--line)}
.oldnote{color:var(--muted);font-size:12.5px;margin:0 0 12px}
.oldstate{background:var(--panel2);border:1px solid #1e2a42;border-radius:13px;padding:11px 13px;margin:9px 0}
.oldmeta{display:flex;gap:7px;align-items:center;flex-wrap:wrap;margin-bottom:7px;font-size:11px;color:var(--muted)}
.oldmeta .num{font-weight:800;color:#dbe7ff}
.oldrow{font-size:12.5px;margin:3px 0}
.oldrow b{color:#dbe7ff;font-weight:700}
.oldfacts{font-size:11.5px;color:#b9c6df;margin:4px 0 0;padding-left:16px}
.oldfacts li{margin:2px 0}
footer{margin-top:30px;color:var(--muted);font-size:12px}
@media(max-width:700px){.cols{grid-template-columns:1fr}.answer{align-items:flex-start}.verdict{min-width:92px}}
""".strip()


def render_head(snap: dict) -> str:
    proj = snap["project"]
    status = snap["project_status"]
    status_badge = "ok" if status == "completed" else "warn"
    parts = ['<section id="head" class="head">']
    parts.append(
        '<div class="topline"><span class="kicker">HOLOIO CAIRN - LIVE RUN</span>'
        '<span class="badge head">HEAD</span>'
        f'<span class="badge {status_badge}">{safe_html(status.upper())}</span>'
        '<span class="badge warn">canonical false</span>'
        f'<span class="badge">snapshot {safe_html(snap["timestamp"])}</span></div>'
    )
    parts.append(f'<h1>{safe_html(TASK_TITLE)}</h1>')
    if snap.get("answer_big"):
        parts.append(
            '<div class="answer">'
            f'<div class="verdict">{safe_html(snap["answer_big"])}</div>'
            f'<div><div class="answer-main">{safe_html(snap["answer_main"])}</div>'
            f'<div class="answer-sub">{safe_html(snap["answer_sub"])}</div></div></div>'
        )
    else:
        parts.append(
            '<div class="answer">'
            f'<div class="verdict pending">{safe_html(snap["phase"])}</div>'
            f'<div><div class="answer-main">Cairn is exploring the fact graph</div>'
            f'<div class="answer-sub">{safe_html(snap["latest_event"])}</div></div></div>'
        )
    parts.append('<div class="grid">' + "".join(
        f'<div class="kpi"><b>{safe_html(v)}</b><span>{safe_html(k)}</span></div>' for k, v in snap["kpis"]
    ) + "</div>")
    parts.append(
        f'<div class="event"><span class="pill">latest event</span><span>{safe_html(snap["latest_event"])}</span></div>'
    )

    # board: origin/goal + derived facts
    facts = snap["facts"]
    origin = next((f["description"] for f in facts if f["id"] == "origin"), "")
    goal = next((f["description"] for f in facts if f["id"] == "goal"), "")
    derived = [f for f in facts if f["id"] not in ("origin", "goal")]
    board = ['<div class="panel"><h3>The board</h3>']
    board.append(f'<div class="origin"><b>origin</b> - {safe_html(origin)}</div>')
    board.append(f'<div class="origin"><b>goal</b> - {safe_html(goal)}</div>')
    if derived:
        for f in derived:
            board.append(f'<div class="fact"><span class="fid">{safe_html(f["id"])}</span><span>{safe_html(f["description"])}</span></div>')
    else:
        board.append('<div class="event"><span>No derived facts yet.</span></div>')
    hints = snap.get("hints") or []
    if hints:
        board.append('<div class="chips">' + "".join(f'<span class="chip">hint <b>{safe_html(h["id"])}</b> {safe_html(h["content"])}</span>' for h in hints) + "</div>")
    board.append("</div>")
    parts.append("".join(board))

    # intents + calls
    intents_rows = "".join(
        f'<tr><td><code>{safe_html(i["id"])}</code></td><td>{safe_html(i["status"])}</td>'
        f'<td>{safe_html(i.get("worker") or "-")}</td><td>{safe_html(",".join(i.get("from") or []))}</td>'
        f'<td>{safe_html(i.get("to") or "-")}</td><td>{safe_html(short(i.get("description"), 64))}</td></tr>'
        for i in snap["intents"]
    )
    calls = snap["calls"]
    calls_rows = "".join(
        f'<tr><td>{c["n"]}</td><td>{safe_html(c["purpose"])}</td><td><code>{safe_html(c["resolved_model"] or c["requested_model"])}</code></td>'
        f'<td>{c["credits_charged"]}</td><td>{c["quote_micro_usd"]}</td>'
        f'<td>{"yes" if c["receipt_verified"] else "NO"}</td><td><code>{safe_html(short(c.get("receipt_sha256"), 12))}</code></td></tr>'
        for c in calls
    )
    spend = snap["spend"]
    calls_panel = ['<div class="panel"><h3>Paid specialist calls</h3>']
    calls_panel.append('<div class="chips">' + "".join([
        f'<span class="chip">calls <b>{spend["calls"]}</b></span>',
        f'<span class="chip">credits charged <b>{spend["credits_charged"]}</b></span>',
        f'<span class="chip">quoted micro-USD <b>{spend["quote_micro_usd"]}</b></span>',
        f'<span class="chip">receipts verified <b>{spend["receipts_verified"]}/{spend["calls"]}</b></span>',
        f'<span class="chip">credits remaining <b>{safe_html(spend.get("credits_remaining") or "-")}</b></span>',
    ]) + '</div>')
    if calls:
        calls_panel.append('<div class="scroll"><table><thead><tr><th>#</th><th>purpose</th><th>model</th><th>credits</th><th>quote micro-USD</th><th>receipt verified</th><th>receipt sha</th></tr></thead><tbody>'
                           + calls_rows + "</tbody></table></div>")
        calls_panel.append('<div class="origin">Facts are derived by the worker Decimal calculator; each paid call is a live paid inference step with a verified signed receipt, not the arithmetic source of truth.</div>')
    calls_panel.append('</div>')
    intents_panel = ['<div class="panel"><h3>Intents</h3>']
    if snap["intents"]:
        intents_panel.append('<div class="scroll"><table><thead><tr><th>id</th><th>status</th><th>worker</th><th>from</th><th>to</th><th>description</th></tr></thead><tbody>'
                             + intents_rows + "</tbody></table></div>")
    else:
        intents_panel.append('<div class="event"><span>No intents opened yet.</span></div>')
    intents_panel.append('</div>')
    parts.append('<div class="cols">' + "".join(intents_panel) + "".join(calls_panel) + "</div>")

    # proof panel
    proto = snap["protocol"]
    anchor = snap["anchor"]
    posts = proto.get("posts") or []
    post_badges = " ".join(
        f'<span class="chip">{safe_html(p["kind"])} <b>{"ok" if p.get("ok") else "pending"}</b></span>' for p in posts
    ) or '<span class="chip">no protocol posts yet</span>'
    proto_status = proto.get("status") or "not started"
    anchor_txt = "not anchored yet"
    if anchor.get("signature"):
        anchor_txt = (
            f'tx <a href="https://solscan.io/tx/{safe_html(anchor["signature"])}" target="_blank" rel="noopener">'
            f'<code>{safe_html(short(anchor["signature"], 20))}...</code></a> slot <b>{safe_html(anchor.get("slot"))}</b> '
            f'memo match <b>{"yes" if anchor.get("memo_matches") else "no"}</b>'
        )
    proof = ['<div class="panel"><h3>Proof and state commitments</h3><div class="proof">']
    proof.append(
        '<div class="box"><b>Cairn engine project</b>'
        f'id <code>{safe_html(proj["project"]["id"])}</code> status <b>{safe_html(status)}</b><br/>'
        f'facts {len(facts)} | intents {len(snap["intents"])} | hints {len(hints)}<br/>'
        f'head sha256 <code>{safe_html(snap["head_sha256"])}</code></div>'
    )
    proof.append(
        '<div class="box"><b>Protocol cairns (qwg/cairn/1)</b>'
        f'task <code>{safe_html(short(proto.get("task_hash"), 24))}...</code><br/>'
        f'status <b>{safe_html(proto_status)}</b> | canonical <b>false</b><br/>'
        f'{post_badges}<br/>'
        f'worker key <code>{safe_html(short(proto.get("worker_pubkey"), 16))}...</code><br/>'
        f'verifier key <code>{safe_html(short(proto.get("verifier_pubkey"), 16))}...</code></div>'
    )
    proof.append(
        '<div class="box"><b>Solana memo anchor</b>'
        f'{anchor_txt}<br/>'
        f'root <code>{safe_html(short(anchor.get("root"), 24))}...</code><br/>'
        f'posts in store {safe_html(anchor.get("posts", "-"))} | memo <code>{safe_html(short(anchor.get("memo") or "-", 42))}...</code></div>'
    )
    proof.append(
        '<div class="box"><b>Verification</b>'
        f'independent recompute <b>{"all numbers match" if snap.get("verifier_ok") else "pending"}</b><br/>'
        f'verifier method: Fraction arithmetic, separate from worker Decimal code<br/>'
        f'self-run first-party verifier only | canonical false</div>'
    )
    proof.append("</div></div>")
    parts.append("".join(proof))
    parts.append("</section>")
    return "\n".join(parts)


def render_old_state(snap: dict, num: int) -> str:
    kpis = " ".join(f'<span class="chip">{safe_html(k)} <b>{safe_html(v)}</b></span>' for k, v in snap["kpis"][:4])
    derived = [f for f in snap["facts"] if f["id"] not in ("origin", "goal")]
    facts_html = "".join(f'<li><b>{safe_html(f["id"])}</b> {safe_html(f["description"])}</li>' for f in derived)
    spend = snap["spend"]
    proto = snap["protocol"]
    anchor = snap["anchor"]
    proto_line = f'protocol status <b>{safe_html(proto.get("status") or "not started")}</b>, posts {len(proto.get("posts") or [])}'
    anchor_line = (f'anchor tx <code>{safe_html(short(anchor.get("signature"), 18))}...</code> slot <b>{safe_html(anchor.get("slot"))}</b>'
                   if anchor.get("signature") else "anchor not yet confirmed")
    answer_line = snap.get("answer_big") and f'{snap["answer_big"]} - {snap.get("answer_main", "")}' or f'phase: {snap.get("phase", "")}'
    return (
        f'<article class="oldstate" data-state="{num}">'
        f'<div class="oldmeta"><span class="badge">OLD STATE {num}</span><span class="num">{safe_html(snap["timestamp"])}</span>'
        f'<span class="badge {"ok" if snap["project_status"] == "completed" else "warn"}">{safe_html(snap["project_status"].upper())}</span></div>'
        f'<div class="oldrow"><b>Event:</b> {safe_html(snap["latest_event"])}</div>'
        f'<div class="oldrow"><b>State:</b> {safe_html(answer_line)}</div>'
        f'<div class="chips">{kpis}</div>'
        f'<div class="oldrow"><b>Facts on board ({len(derived)}):</b></div>'
        f'<ul class="oldfacts">{facts_html or "<li>none</li>"}</ul>'
        f'<div class="oldrow"><b>Spend:</b> {spend["calls"]} calls, {spend["credits_charged"]} credits charged, {spend["quote_micro_usd"]} micro-USD quoted, receipts verified {spend["receipts_verified"]}/{spend["calls"]}</div>'
        f'<div class="oldrow"><b>Proof:</b> {proto_line}; {anchor_line}; head sha256 <code>{safe_html(short(snap["head_sha256"], 20))}...</code></div>'
        f'</article>'
    )


def render_page(head_html: str, history: list[dict]) -> str:
    old_html = []
    for idx in range(len(history) - 1, -1, -1):
        snap = history[idx]
        old_html.append(render_old_state(snap, idx + 1))
    old_section = (
        '<section id="old-states">\n'
        '<h2>Old states</h2>\n'
        '<p class="oldnote">Immutable snapshots of prior HEAD states, newest first.</p>\n'
        + "\n".join(old_html) +
        '\n</section>'
    )
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8"/>\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1"/>\n'
        f'<title>{safe_html(TASK_TITLE)} - HoloIO Cairn live run</title>\n'
        f'<style>{SPACE_CSS}</style>\n</head>\n<body><main>\n{head_html}\n{old_section}\n'
        '<footer>HoloIO Cairn live run - engine rpc.holosol.xyz/cairn - protocol cairns rpc.holosol.xyz/holoio/v1/cairns - '
        'paid calls via aichat.fyi - self-run first-party verifier, canonical false - '
        'source github.com/staccDOTsol/holoio (scripts/cairn_condo_run.py)</footer>\n'
        '</main></body></html>\n'
    )


def check_head_language(head_html: str) -> list[str]:
    import re
    text = re.sub(r"<[^>]+>", " ", head_html).lower()
    banned = ["previously", "previous", "changed from", "old state", "earlier state", "prior state", "formerly", "was updated"]
    return [w for w in banned if w in text]


README_MD = """---
title: Cairn condo affordability live run
emoji: 🏠
colorFrom: green
colorTo: blue
sdk: static
pinned: false
license: mit
---

# Can Maya afford the $420k condo? - HoloIO Cairn live run

Static Space rewritten after every Cairn state transition.

- Top section: current HEAD state only.
- Bottom section: immutable snapshots of old HEAD states, newest first.

Each run drives the live Cairn fact-graph engine at https://rpc.holosol.xyz/cairn, makes paid
Qwen4-35b-a3b/finance specialist calls through https://aichat.fyi with HoloSol prepaid credits
and verified X-Holo-Receipt headers, posts signed qwg/cairn/1 claim/result/verify posts with a
distinct verifier key, and anchors the protocol merkle root in a Solana memo transaction.

Self-run first-party verifier only; canonical false.
Source: https://github.com/staccDOTsol/holoio (`scripts/cairn_condo_run.py`)
"""


# ---------------------------------------------------------------------------
# Run orchestration
# ---------------------------------------------------------------------------
class CondoRun:
    def __init__(self, api, hf_token: str):
        self.api = api
        self.hf_token = hf_token
        self.project_id = None
        self.task_hash = gb.content_hash(TASK_TITLE)
        self.worker_pub = gb.key_from_seed(WORKER_SEED, "worker").pubkey_hex
        self.verifier_pub = gb.key_from_seed(VERIFIER_SEED, "verifier").pubkey_hex
        self.calls: list[dict] = []
        self.protocol_posts: list[dict] = []
        self.protocol_status = None
        self.protocol_state = None
        self.anchor: dict = {}
        self.history: list[dict] = []
        self.space_commits: list[dict] = []
        self.facts_metrics = compute_facts()
        self.fact_texts = fact_texts(self.facts_metrics)
        self.verifier_result = verify_against_independent(self.facts_metrics)
        self.kpis = [("Target price", "$420,000"), ("Savings", "$38,000"), ("Gross income", "$7,666.67/mo"), ("Car payment", "$650/mo")]
        self.answer_big = None
        self.answer_main = ""
        self.answer_sub = ""
        self.phase = "Project created"
        self.latest_event = "Project created on Cairn engine"
        self.verifier_ok = False
        self.slot = solana_finalized_slot()

    # --- engine/protocol state helpers ---
    def engine(self, method: str, path: str, body=None):
        st, data = engine_json(method, path, body)
        if st not in (200, 201, 204):
            raise RuntimeError(f"engine {method} {path} -> HTTP {st}: {str(data)[:300]}")
        return data

    def project_detail(self) -> dict:
        return self.engine("GET", f"/projects/{self.project_id}")

    def spend(self) -> dict:
        return {
            "calls": len(self.calls),
            "credits_charged": sum(c["credits_charged"] for c in self.calls),
            "quote_micro_usd": sum(c["quote_micro_usd"] for c in self.calls),
            "receipts_verified": sum(1 for c in self.calls if c["receipt_verified"]),
            "credits_remaining": self.calls[-1]["credits_remaining"] if self.calls else None,
        }

    def protocol_summary(self) -> dict:
        return {
            "task_hash": self.task_hash,
            "worker_pubkey": self.worker_pub,
            "verifier_pubkey": self.verifier_pub,
            "status": self.protocol_status or "not started",
            "posts": copy.deepcopy(self.protocol_posts),
            "canonical": False,
        }

    def head_sha256(self, detail: dict) -> str:
        core = {
            "project": detail,
            "calls": [{k: c.get(k) for k in ("n", "purpose", "resolved_model", "credits_charged", "quote_micro_usd",
                                             "receipt_verified", "receipt_sha256", "output_sha256")} for c in self.calls],
            "protocol": {"task_hash": self.task_hash, "status": self.protocol_status or "not started",
                         "posts": [{"kind": p["kind"], "ok": p.get("ok"), "post_hash": p.get("post_hash")} for p in self.protocol_posts]},
            "anchor": {k: self.anchor.get(k) for k in ("root", "signature", "slot", "memo_matches") if self.anchor.get(k) is not None},
            "answer": self.answer_big, "phase": self.phase,
        }
        raw = json.dumps(core, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(raw).hexdigest()

    def build_snapshot(self) -> dict:
        detail = self.project_detail()
        proj = detail["project"]
        facts = detail["facts"]
        intents = [{
            "id": i["id"], "from": i["from"], "to": i["to"], "description": i["description"],
            "creator": i["creator"], "worker": i["worker"],
            "status": "concluded" if i["to"] else ("claimed" if i["worker"] else "open"),
        } for i in detail["intents"]]
        snap = {
            "timestamp": utc_now(),
            "latest_event": self.latest_event,
            "phase": self.phase,
            "answer_big": self.answer_big,
            "answer_main": self.answer_main,
            "answer_sub": self.answer_sub,
            "project_status": proj["status"],
            "project": {"project": proj, "facts": facts, "intents": detail["intents"], "hints": detail["hints"]},
            "facts": facts,
            "intents": intents,
            "hints": [{"id": h["id"], "content": h["content"]} for h in detail["hints"]],
            "calls": copy.deepcopy(self.calls),
            "spend": self.spend(),
            "kpis": copy.deepcopy(self.kpis),
            "protocol": self.protocol_summary(),
            "anchor": copy.deepcopy(self.anchor),
            "verifier_ok": self.verifier_ok,
            "head_sha256": self.head_sha256(detail),
        }
        return snap

    def publish(self, event: str, phase: str | None = None):
        self.latest_event = event
        if phase:
            self.phase = phase
        snap = self.build_snapshot()
        state_num = len(self.history) + 1
        head_html = render_head(snap)
        leaks = check_head_language(head_html)
        if leaks:
            raise RuntimeError(f"HEAD contains forbidden history-reference words: {leaks}")
        page = render_page(head_html, self.history)
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        SPACE_DIR.mkdir(parents=True, exist_ok=True)
        (OUT_DIR / "index.html").write_text(page)
        (SPACE_DIR / "index.html").write_text(page)
        commit_oid = self.upload_space(page, f"state {state_num}: {event[:90]}")
        self.space_commits.append({"state": state_num, "commit": commit_oid, "event": event, "at": snap["timestamp"]})
        self.history.append(snap)
        self.save_run(complete=False)
        self.write_private_state()
        print(f"[state {state_num:02d}] {event} | HEAD {snap['head_sha256'][:12]} | commit {str(commit_oid)[:10]}", flush=True)

    def upload_space(self, page: str, commit_message: str) -> str | None:
        last = None
        for attempt in range(4):
            try:
                ci = self.api.upload_file(path_or_fileobj=page.encode("utf-8"), path_in_repo="index.html",
                                          repo_id=SPACE, repo_type="space", commit_message=commit_message)
                return getattr(ci, "oid", None) or getattr(ci, "commit_id", None)
            except Exception as e:
                last = e
                time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"HF Space upload failed: {last}")

    def save_run(self, complete: bool):
        out = {
            "schema": "holoio/cairn-condo-run/1",
            "run_id": "condo-001",
            "task_title": TASK_TITLE,
            "space": SPACE,
            "space_url": f"https://huggingface.co/spaces/{SPACE}",
            "space_raw": SPACE_RAW,
            "generated_at_unix": int(time.time()),
            "complete": complete,
            "public": PUBLIC,
            "project_id": self.project_id,
            "task_hash": self.task_hash,
            "worker_pubkey": self.worker_pub,
            "verifier_pubkey": self.verifier_pub,
            "origin": ORIGIN,
            "goal": GOAL,
            "hints": HINTS,
            "facts": self.fact_texts,
            "metrics": {
                k: (str(v) if isinstance(v, Decimal) else v) for k, v in self.facts_metrics.items()
                if not isinstance(v, dict)
            },
            "calls": self.calls,
            "spend": self.spend(),
            "verifier": {"pubkey": self.verifier_pub, **self.verifier_result},
            "protocol": {
                "task_hash": self.task_hash,
                "posts": self.protocol_posts,
                "final_status": self.protocol_status,
                "final_state": self.protocol_state,
                "canonical": False,
            },
            "anchor": self.anchor,
            "space_commits": self.space_commits,
            "history_states": len(self.history),
            "head_sha256": self.history[-1]["head_sha256"] if self.history else None,
            "honest_limits": [
                "Self-run first-party verifier only; protocol cairn state is verified_unconfirmed and canonical=false.",
                "Facts are computed by the worker Decimal calculator; the Qwen4/finance specialist calls are paid reasoning steps with verified signed receipts, not the arithmetic source of truth.",
                "HoloSol ledger debits whole credits using half-up nearest credit from the live curve quote; exact quote micro-USD is recorded per call.",
            ],
        }
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        (OUT_DIR / "run.json").write_text(json.dumps(out, indent=2) + "\n")

    def write_private_state(self):
        # No secrets here: snapshots and counters needed for resuming/inspection.
        (OUT_DIR / "timeline.json").write_text(json.dumps({
            "schema": "holoio/cairn-condo-timeline/1",
            "states": self.history,
        }, indent=2) + "\n")

    # --- steps ---
    def run(self):
        # 0. ensure Space exists + README
        self.api.create_repo(repo_id=SPACE, repo_type="space", space_sdk="static", private=False, exist_ok=True)
        self.api.upload_file(path_or_fileobj=README_MD.encode("utf-8"), path_in_repo="README.md",
                             repo_id=SPACE, repo_type="space", commit_message="space: cairn condo run README")
        SPACE_DIR.mkdir(parents=True, exist_ok=True)
        (SPACE_DIR / "README.md").write_text(README_MD)

        # 1. create engine project with inline hints
        st, created = engine_json("POST", "/projects", {
            "title": TASK_TITLE, "origin": ORIGIN, "goal": GOAL, "bootstrap_enabled": True,
            "hints": [{"content": h, "creator": "stacc"} for h in HINTS],
        })
        if st != 201:
            raise RuntimeError(f"create project failed HTTP {st}: {str(created)[:300]}")
        self.project_id = created["project"]["id"]
        self.phase = "Project created"
        self.publish(f"Project {self.project_id} created with origin, goal and {len(HINTS)} hints", "Project created")

        receipt_keys = load_receipt_keys()
        slot = self.slot

        # fact pipeline: (intent id by engine, from facts, intent description, fact id, prompt, phase, kpis after)
        steps = [
            {
                "from": ["origin"],
                "desc": "Compute gross monthly income, the 28% front-end and 36% back-end DTI caps, and max housing payment after the car payment.",
                "fact_id": "f001",
                "purpose": "DTI limits",
                "prompt": "Compute and state: gross monthly income from $92,000/yr; 28% front-end DTI housing cap; 36% back-end DTI total debt cap; and the maximum monthly housing payment after a $650/mo car payment. Reply in one concise sentence with dollar amounts.",
                "phase": "DTI limits derived",
                "next_kpis": [("Max housing payment", "$2,110.00/mo"), ("Front-end 28% cap", "$2,146.67/mo"), ("Back-end 36% cap", "$2,760.00/mo"), ("Gross income", "$7,666.67/mo")],
            },
            {
                "from": ["f001"],
                "desc": "At the $420,000 target compute closing costs, down payment, loan, LTV, PMI and the full monthly payment; compare with the DTI caps.",
                "fact_id": "f002",
                "purpose": "$420k payment",
                "prompt": "At a $420,000 price with $38,000 savings, 3% closing costs paid from savings, 30-year fixed 6.4% APR, property tax 1.8%/yr, insurance $1,800/yr, HOA $180/mo, PMI 0.5%/yr while LTV > 80%: compute closing costs, down payment, loan amount, LTV, monthly P&I, PMI, tax, insurance, HOA, and total monthly payment. Reply concisely with dollar amounts.",
                "phase": "Target payment computed",
                "next_kpis": [("Monthly at $420k", "$3,592.67"), ("Max housing payment", "$2,110.00/mo"), ("Over budget", "$1,482.67/mo"), ("PMI at $420k", "$164.42/mo")],
            },
            {
                "from": ["f001", "f002"],
                "desc": "Solve for the maximum affordable purchase price under cash, front-end and back-end DTI limits; state breakdown and binding constraint.",
                "fact_id": "f003",
                "purpose": "Max price",
                "prompt": "With max housing payment $2,110.00/mo, front-end 28% cap $2,146.67/mo, $38,000 savings, 3% closing costs paid from savings, 30-year fixed 6.4% APR, tax 1.8%/yr, insurance $1,800/yr, HOA $180/mo, PMI 0.5%/yr while LTV > 80%: find the maximum affordable purchase price, its monthly payment breakdown, and the binding constraint. Reply concisely.",
                "phase": "Max price solved",
                "next_kpis": [("Max affordable price", "$242,900.43"), ("Payment at max", "$2,110.00/mo"), ("Binding constraint", "Back-end DTI 36%"), ("Target price", "$420,000")],
            },
            {
                "from": ["f002", "f003"],
                "desc": "State the verdict on the $420,000 condo with monthly shortfall, price gap, cash gap for 20% down, and PMI.",
                "fact_id": "f004",
                "purpose": "Verdict",
                "prompt": "For the $420,000 condo: at the target the monthly payment is $3,592.67 and the maximum housing payment is $2,110.00/mo; maximum affordable price is $242,900.43; 20% down plus 3% closing costs needs $96,600 vs $38,000 saved; LTV 93.95% with PMI $164.42/mo. State the YES or NO verdict and the gaps in one concise sentence.",
                "phase": "Verdict delivered",
                "next_kpis": [("Verdict", "NO"), ("Max affordable price", "$242,900.43"), ("Shortfall at $420k", "$1,482.67/mo"), ("Binding constraint", "Back-end DTI 36%")],
            },
            {
                "from": ["f003"],
                "desc": "Sensitivity: if the $650/mo car payment is removed, recompute the binding DTI cap and maximum affordable price.",
                "fact_id": "f005",
                "purpose": "Car paid off",
                "prompt": "If the $650/mo car payment were removed, the back-end housing cap becomes $2,760.00/mo while the front-end 28% cap is $2,146.67/mo. With the same mortgage, closing, tax, insurance, HOA and PMI rules, what is the new maximum affordable price and which DTI cap binds? Reply concisely with dollar amounts.",
                "phase": "Sensitivity derived",
                "next_kpis": [("Verdict", "NO"), ("Max price with car", "$242,900.43"), ("Max price if car paid off", "$247,280.57"), ("Binding now", "Front-end DTI 28%")],
            },
        ]

        for idx, step in enumerate(steps, start=1):
            # open intent
            intent = self.engine("POST", f"/projects/{self.project_id}/intents", {
                "from": step["from"], "description": step["desc"], "creator": WORKER_NAME,
            })
            iid = intent["id"]
            self.phase = f"Intent {iid} open"
            self.publish(f"Intent {iid} opened from {', '.join(step['from'])}: {step['desc']}", self.phase)
            # claim via heartbeat
            self.engine("POST", f"/projects/{self.project_id}/intents/{iid}/heartbeat", {"worker": WORKER_NAME})
            self.phase = f"Worker on {iid}"
            self.publish(f"Worker {WORKER_NAME} claimed intent {iid} with heartbeat", self.phase)
            # paid specialist call
            call = paid_specialist_call(idx, step["purpose"], step["prompt"], receipt_keys)
            if not call["receipt_verified"]:
                raise RuntimeError(f"call {idx} receipt did not verify")
            self.calls.append(call)
            self.publish(
                f"Paid call {idx} ({step['purpose']}): {call['resolved_model']} charged {call['credits_charged']} credits at {call['quote_micro_usd']} micro-USD quote, receipt verified",
                f"Paid reasoning step {idx} recorded",
            )
            # conclude intent -> derived fact
            fact_id = step["fact_id"]
            con = self.engine("POST", f"/projects/{self.project_id}/intents/{iid}/conclude", {
                "worker": WORKER_NAME, "description": self.fact_texts[fact_id],
            })
            if con["fact"]["id"] != fact_id:
                raise RuntimeError(f"unexpected fact id {con['fact']['id']} != {fact_id}")
            if step["next_kpis"]:
                self.kpis = step["next_kpis"]
            if fact_id == "f004":
                self.answer_big = "NO"
                self.answer_main = "Maximum affordable price $242,900.43"
                self.answer_sub = "At $420,000 the payment is $3,592.67/mo, $1,482.67 over the $2,110.00/mo limit. Binding constraint: back-end 36% DTI with the $650/mo car payment."
            if fact_id == "f005":
                self.kpis = step["next_kpis"]
            self.publish(f"Intent {iid} concluded by {WORKER_NAME}: fact {fact_id} added to the board", step["phase"])

        # complete engine project toward goal
        completion = self.engine("POST", f"/projects/{self.project_id}/complete", {
            "from": ["f004", "f005"],
            "description": "Verdict delivered: NO at $420,000. Max affordable price $242,900.43 with $2,110.00/mo total payment; binding constraint is back-end 36% DTI with the $650/mo car payment. Removing the car payment raises the front-end-bound max only to $247,280.57.",
            "worker": WORKER_NAME,
        })
        if completion["to"] != "goal":
            raise RuntimeError("completion intent did not target goal")
        self.phase = "Project completed"
        self.publish(f"Project {self.project_id} completed toward goal from facts f004, f005", "Task completed")

        # protocol cairn posts: claim, result, verify (distinct keys)
        claim_body = gb.content_hash(f"claim: {TASK_TITLE} project={self.project_id}")
        claim = sdk.cairn_make_post(WORKER_SEED, "claim", task=self.task_hash, prev="genesis", slot=slot,
                                    body=claim_body, lease=300, bits=8, name="worker")
        self.submit_post("claim", claim)
        self.publish(f"Protocol claim posted by worker key {short(self.worker_pub, 12)}...", "Protocol claim posted")

        result_payload = {
            "task": TASK_TITLE, "verdict": "NO", "max_price_usd": "242900.43",
            "monthly_at_420k_usd": "3592.67", "max_housing_payment_usd": "2110.00",
            "binding_constraint": "back-end 36% DTI", "spend": self.spend(),
            "head_sha256": self.history[-1]["head_sha256"],
        }
        result_body = gb.content_hash(json.dumps(result_payload, sort_keys=True, separators=(",", ":")))
        result = sdk.cairn_make_post(WORKER_SEED, "result", task=self.task_hash, prev=claim["cairn_hash"], slot=slot + 1,
                                     body=result_body, score_value=1.0, eval_set=gb.content_hash("holoio-cairn-condo-eval-v1"), bits=8, name="worker")
        self.submit_post("result", result)
        self.publish(f"Protocol result posted by worker key {short(self.worker_pub, 12)}... with verdict NO and head {short(self.history[-1]['head_sha256'], 12)}", "Protocol result posted")

        self.verifier_ok = bool(self.verifier_result["all_numbers_match"])
        if not self.verifier_ok:
            raise RuntimeError("independent verifier recompute failed: " + str(self.verifier_result))
        verify_payload = {
            "task": TASK_TITLE, "independent_method": self.verifier_result["method"],
            "checks": self.verifier_result["checks"], "all_numbers_match": True,
            "result_body": result_body,
        }
        verify_body = gb.content_hash(json.dumps(verify_payload, sort_keys=True, separators=(",", ":")))
        verify = sdk.cairn_make_post(VERIFIER_SEED, "verify", task=self.task_hash, prev=result["cairn_hash"], slot=slot + 2,
                                     body=verify_body, score_value=1.0, eval_set=gb.content_hash("holoio-cairn-condo-eval-v1"), bits=8, name="verifier")
        self.submit_post("verify", verify)
        self.publish(f"Protocol verify posted by distinct verifier key {short(self.verifier_pub, 12)}...: status {self.protocol_status}, canonical false", "Verifier confirmed (unconfirmed canonical)")

        # anchor protocol store merkle root in a Solana memo
        st_a, _hdr, raw_a = http("GET", PUBLIC + "/holoio/v1/cairns/anchor")
        anchor_obj = json.loads(raw_a)
        root = anchor_obj["merkle_root"]
        memo = f"holoio-cairn-condo:v1:task:{self.task_hash}:root:{root}:posts:{anchor_obj['posts']}"
        anc = solana_anchor(memo)
        self.anchor = {
            "root": root, "posts": anchor_obj["posts"], "memo": memo, "signature": anc.get("signature"),
            "slot": anc.get("slot"), "memo_matches": bool(anc.get("memo_matches")), "ok": bool(anc.get("ok")),
            "address": anc.get("address"), "rpc": anc.get("rpc"),
        }
        if not (anc.get("ok") and anc.get("memo_matches")):
            raise RuntimeError("solana anchor failed: " + str(anc)[:300])
        self.publish(f"Solana memo anchor confirmed at slot {anc.get('slot')} for root {short(root, 16)}...", "Anchored on Solana")

        # final complete event
        self.publish(
            f"Run complete: project {self.project_id} completed, verifier confirmed with distinct key, Solana memo anchored at slot {anc.get('slot')}",
            "Run complete",
        )
        self.save_run(complete=True)
        return self.run_summary()

    def submit_post(self, kind: str, rec: dict):
        st, _hdr, raw = http("POST", PUBLIC + "/holoio/v1/cairns", {"post": rec["post"], "bits": 8})
        if st != 200:
            raise RuntimeError(f"protocol {kind} submit failed HTTP {st}: {raw[:300]!r}")
        resp = json.loads(raw)
        if not resp.get("ok"):
            raise RuntimeError(f"protocol {kind} rejected: {resp}")
        task_state = resp.get("task_state") or {}
        self.protocol_posts.append({
            "kind": kind, "ok": True, "status": st, "post_hash": resp.get("post_hash"),
            "cairn_hash": resp.get("cairn_hash"), "author": rec["author"],
            "task_status": task_state.get("status"),
        })
        self.protocol_status = task_state.get("status")
        self.protocol_state = task_state

    def run_summary(self) -> dict:
        return {
            "ok": True, "project_id": self.project_id, "space": SPACE, "space_raw": SPACE_RAW,
            "states": len(self.history), "facts": len([f for f in self.history[-1]["facts"] if f["id"] not in ("origin", "goal")]),
            "calls": len(self.calls), "credits_charged": self.spend()["credits_charged"],
            "quote_micro_usd": self.spend()["quote_micro_usd"],
            "receipts_verified": self.spend()["receipts_verified"],
            "verifier_ok": self.verifier_ok, "protocol_status": self.protocol_status,
            "anchor_signature": self.anchor.get("signature"), "anchor_slot": self.anchor.get("slot"),
            "head_sha256": self.history[-1]["head_sha256"],
            "old_states": len(self.history) - 1,
        }


def main() -> int:
    hf_token = HF_TOKEN_FILE.read_text().strip()
    from huggingface_hub import HfApi
    api = HfApi(token=hf_token)
    run = CondoRun(api, hf_token)
    res = run.run()
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
