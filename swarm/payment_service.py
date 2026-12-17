#!/usr/bin/env python3
"""HoloIO payment/treasury service on existing Cherry nodes.

Exposes the revised v0.51 payment index, plans, quotes, and a real SQLite
burn-obligation ledger. No private keys live here; burn proofs are recorded and
optionally chain-verified via Solana RPC. No fabricated "burned" states.
"""
from __future__ import annotations
import hashlib, json, os, pathlib, re, sqlite3, sys, threading, time, urllib.request, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
try:
    from swarm import payment_plans as pp
except Exception:
    import payment_plans as pp

DB_PATH = pathlib.Path(os.environ.get("HOLOIO_PAYMENTS_DB", "/var/lib/holoio-payments/payments.db"))
VAULT_ADDRESS = os.environ.get("HOLOIO_VAULT_ADDRESS", "iyS2ASZVYvW1FUBsuzbNeAmzCpxQXCavmGFBHL9zPxD")
BURN_RPC = os.environ.get("HOLOIO_BURN_RPC", "").strip()
PORT = int(os.environ.get("HOLOIO_PAYMENTS_PORT", "17421"))
HOST = os.environ.get("HOLOIO_PAYMENTS_HOST", "127.0.0.1")
LOCK = threading.RLock()
B58_SIG_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{80,90}$")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS obligations (
  id TEXT PRIMARY KEY,
  created_unix INTEGER NOT NULL,
  plan_id TEXT NOT NULL,
  rail_id TEXT NOT NULL,
  rail_ref TEXT,
  amount_usd REAL NOT NULL,
  paid_usd REAL NOT NULL,
  discount_usd REAL NOT NULL,
  burn_usd REAL NOT NULL,
  verified_usd REAL NOT NULL,
  experts_usd REAL NOT NULL,
  pay_with_holoio INTEGER NOT NULL,
  settlement_state TEXT NOT NULL,
  burn_tx TEXT,
  buy_tx TEXT,
  burned_raw INTEGER,
  supply_before INTEGER,
  supply_after INTEGER,
  burn_verified INTEGER NOT NULL DEFAULT 0,
  burned_unix INTEGER,
  finalized_unix INTEGER,
  quote_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_obligations_state ON obligations(settlement_state);
"""

def db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DB_PATH), timeout=20)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA_SQL)
    cols = {r[1] for r in con.execute("PRAGMA table_info(obligations)").fetchall()}
    for name, ddl in (("buy_tx", "TEXT"), ("burned_raw", "INTEGER"), ("supply_before", "INTEGER"), ("supply_after", "INTEGER")):
        if name not in cols:
            try:
                con.execute(f"ALTER TABLE obligations ADD COLUMN {name} {ddl}")
            except Exception:
                pass
    return con

def row_dict(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["pay_with_holoio"] = bool(d["pay_with_holoio"])
    d["burn_verified"] = bool(d["burn_verified"])
    d["quote"] = json.loads(d.pop("quote_json"))
    return d

WIRE_MINT = "CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump"

def verify_solana_tx(sig: str) -> bool:
    """Verify a finalized Solana tx succeeded and burned HoloWire (Token-2022 Burn)."""
    if not BURN_RPC:
        return False
    body = json.dumps({"jsonrpc":"2.0","id":1,"method":"getTransaction","params":[sig,{"encoding":"json","maxSupportedTransactionVersion":0,"commitment":"finalized"}]}).encode()
    req = urllib.request.Request(BURN_RPC, data=body, headers={"content-type":"application/json","User-Agent":"Mozilla/5.0 holoio-payments/1"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            j = json.load(r)
        tx = j.get("result")
        if not isinstance(tx, dict):
            return False
        meta = tx.get("meta") or {}
        if meta.get("err") is not None:
            return False
        logs = " ".join(meta.get("logMessages") or [])
        if "Instruction: Burn" not in logs:
            return False
        msg = (tx.get("transaction") or {}).get("message") or {}
        keys = msg.get("accountKeys") or []
        key_strs = [k.get("pubkey") if isinstance(k, dict) else str(k) for k in keys]
        return WIRE_MINT in key_strs
    except Exception:
        return False

def index_payload() -> dict:
    c = pp.catalog()
    with LOCK:
        con = db()
        try:
            n = con.execute("SELECT COUNT(*) c FROM obligations").fetchone()["c"]
            pending = con.execute("SELECT COALESCE(SUM(burn_usd),0) s FROM obligations WHERE settlement_state IN ('pending_burn','paid_pending_burn')").fetchone()["s"]
            burned = con.execute("SELECT COALESCE(SUM(burn_usd),0) s FROM obligations WHERE burn_verified=1").fetchone()["s"]
            recent = con.execute("SELECT id,burn_tx,buy_tx,burn_usd,burned_raw,burn_verified,burned_unix FROM obligations WHERE burn_tx IS NOT NULL ORDER BY burned_unix DESC LIMIT 10").fetchall()
            recent_burns = [dict(r) | {"burn_verified": bool(r["burn_verified"])} for r in recent]
        finally:
            con.close()
    return {
        **c,
        "vault": {"address": VAULT_ADDRESS, "chain": "solana", "role": "creator-fee/work vault + buy-and-burn crank destination", "private_key_here": False},
        "ledger": {"obligations": n, "pending_burn_usd": round(pending, 8), "burned_verified_usd": round(burned, 8), "recent_burns": recent_burns, "db": str(DB_PATH)},
        "service": "holoio-payments/1",
    }

def create_obligation(data: dict) -> dict:
    plan_id = str(data.get("plan_id", "payg"))
    rail_id = str(data.get("rail_id", "x402_exact"))
    amount = float(data.get("amount_usd", 0))
    pay_token = bool(data.get("pay_with_holoio", False))
    q = pp.quote(plan_id, rail_id, amount, pay_with_holoio=pay_token)
    oid = "obl_" + uuid.uuid4().hex
    now = int(time.time())
    sp = q["split"]
    rail_ref = data.get("rail_ref")
    with LOCK:
        con = db()
        try:
            con.execute(
                "INSERT INTO obligations (id,created_unix,plan_id,rail_id,rail_ref,amount_usd,paid_usd,discount_usd,burn_usd,verified_usd,experts_usd,pay_with_holoio,settlement_state,quote_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (oid, now, plan_id, rail_id, rail_ref, sp["amount_usd"], sp["paid_usd"], sp["discount_usd"], sp["burn_usd"], sp["verified_usd"], sp["experts_usd"], 1 if pay_token else 0, "pending_burn", json.dumps(q, sort_keys=True)),
            )
            con.commit()
            r = con.execute("SELECT * FROM obligations WHERE id=?", (oid,)).fetchone()
        finally:
            con.close()
    out = row_dict(r)
    out["vault_address"] = VAULT_ADDRESS
    out["burn_timing"] = q["rail"]["burn_timing"]
    out["settlement_note"] = "signed answer receipt may exist now; final settlement only after burn proof"
    return out

def record_burn_proof(oid: str, burn_tx: str, buy_tx: str | None = None, burned_raw: int | None = None, supply_before: int | None = None, supply_after: int | None = None) -> tuple[int, dict]:
    burn_tx = (burn_tx or "").strip()
    if not B58_SIG_RE.match(burn_tx):
        return 400, {"error": "burn_tx must be a Solana transaction signature (base58, 80-90 chars)"}
    with LOCK:
        con = db()
        try:
            r = con.execute("SELECT * FROM obligations WHERE id=?", (oid,)).fetchone()
            if r is None:
                return 404, {"error": "unknown obligation"}
            if r["settlement_state"] == "pending_burn":
                return 409, {"error": "obligation is not paid/captured yet; payment must be confirmed first", "state": r["settlement_state"]}
            verified = verify_solana_tx(burn_tx) if BURN_RPC else False
            now = int(time.time())
            state = "finalized" if verified else "burn_proof_recorded"
            con.execute("UPDATE obligations SET burn_tx=?, buy_tx=COALESCE(?, buy_tx), burned_raw=COALESCE(?, burned_raw), supply_before=COALESCE(?, supply_before), supply_after=COALESCE(?, supply_after), burn_verified=?, settlement_state=?, burned_unix=?, finalized_unix=? WHERE id=?",
                        (burn_tx, buy_tx, burned_raw, supply_before, supply_after, 1 if verified else 0, state, now, now if verified else None, oid))
            con.commit()
            r2 = con.execute("SELECT * FROM obligations WHERE id=?", (oid,)).fetchone()
        finally:
            con.close()
    return 200, row_dict(r2)

def mark_paid(oid: str, rail_ref: str | None = None) -> tuple[int, dict]:
    with LOCK:
        con = db()
        try:
            r = con.execute("SELECT * FROM obligations WHERE id=?", (oid,)).fetchone()
            if r is None: return 404, {"error": "unknown obligation"}
            if r["settlement_state"] != "pending_burn":
                return 200, row_dict(r)
            con.execute("UPDATE obligations SET settlement_state='paid_pending_burn', rail_ref=COALESCE(?, rail_ref) WHERE id=?", (rail_ref, oid))
            con.commit()
            r2 = con.execute("SELECT * FROM obligations WHERE id=?", (oid,)).fetchone()
        finally:
            con.close()
    return 200, row_dict(r2)

def list_obligations(limit: int = 100) -> dict:
    with LOCK:
        con = db()
        try:
            rows = con.execute("SELECT * FROM obligations ORDER BY created_unix DESC LIMIT ?", (limit,)).fetchall()
        finally:
            con.close()
    return {"object": "list", "data": [row_dict(r) for r in rows]}

class Handler(BaseHTTPRequestHandler):
    server_version = "holoio-payments/1"
    def log_message(self, fmt, *args): pass
    def _json(self, status: int, body: dict):
        raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        self.send_response(status); self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("cache-control", "no-store"); self.send_header("content-length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def do_GET(self):
        u = urlsplit(self.path); path = u.path; qs = parse_qs(u.query)
        if path in ("/health", "/"):
            return self._json(200, {"ok": True, "service": "holoio-payments/1", "vault_address": VAULT_ADDRESS, "version": pp.VERSION})
        if path in ("/index", "/payments", "/payment-index"):
            return self._json(200, index_payload())
        if path in ("/plans", "/payment-plans"):
            return self._json(200, {"schema": pp.SCHEMA, "version": pp.VERSION, "plans": pp.PLANS, "split_bps": pp.DEFAULT_SPLIT_BPS, "rails": pp.RAILS})
        if path == "/quote":
            try:
                plan = (qs.get("plan_id") or ["payg"])[0]; rail = (qs.get("rail_id") or ["x402_exact"])[0]
                amount = float((qs.get("amount_usd") or ["0"])[0]); tok = (qs.get("pay_with_holoio") or ["false"])[0].lower() in ("1","true","yes")
                return self._json(200, pp.quote(plan, rail, amount, pay_with_holoio=tok))
            except Exception as e:
                return self._json(400, {"error": f"{type(e).__name__}: {e}"})
        if path == "/obligations":
            try: limit = min(1000, max(1, int((qs.get("limit") or ["100"])[0])))
            except Exception: limit = 100
            return self._json(200, list_obligations(limit))
        if path.startswith("/obligations/"):
            oid = path.split("/obligations/",1)[1]
            with LOCK:
                con = db()
                try: r = con.execute("SELECT * FROM obligations WHERE id=?", (oid,)).fetchone()
                finally: con.close()
            return self._json(200, row_dict(r)) if r else self._json(404, {"error":"unknown obligation"})
        return self._json(404, {"error": "not found"})
    def do_POST(self):
        u = urlsplit(self.path); path = u.path
        try:
            n = int(self.headers.get("content-length", "0"))
            if n < 0 or n > 65536: raise ValueError("bad content length")
            data = json.loads(self.rfile.read(n) or b"{}")
            if path in ("/obligations", "/quote"):
                if path == "/quote":
                    q = pp.quote(str(data.get("plan_id","payg")), str(data.get("rail_id","x402_exact")), float(data.get("amount_usd",0)), pay_with_holoio=bool(data.get("pay_with_holoio",False)))
                    return self._json(200, q)
                return self._json(201, create_obligation(data))
            if path.startswith("/obligations/") and path.endswith("/paid"):
                oid = path[len("/obligations/"):-len("/paid")]
                status, body = mark_paid(oid, data.get("rail_ref"))
                return self._json(status, body)
            if path.startswith("/obligations/") and path.endswith("/burn-proof"):
                oid = path[len("/obligations/"):-len("/burn-proof")]
                status, body = record_burn_proof(oid, data.get("burn_tx",""), buy_tx=data.get("buy_tx"), burned_raw=data.get("burned_raw"), supply_before=data.get("supply_before"), supply_after=data.get("supply_after"))
                return self._json(status, body)
            return self._json(404, {"error":"not found"})
        except Exception as e:
            return self._json(400, {"error": f"{type(e).__name__}: {e}"})

if __name__ == "__main__":
    print(json.dumps({"event":"start","service":"holoio-payments/1","listen":f"{HOST}:{PORT}","db":str(DB_PATH),"vault":VAULT_ADDRESS,"burn_rpc":bool(BURN_RPC)}), flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
