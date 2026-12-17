"""FTL Intercomposer simulate-as-verify (REBUILD v0.2 step 4).

First specialist domain with *free* verification (no human): a built
transaction (the off-chain payload of a ``qwg/cairn/1`` *result* cairn) is
verified by **simulating it at the named slot** against deterministic mock
DEX/AMM state.  Pass/fail is a pure function of (tx, slot, pool state), so an
independent bonded verifier key can post a ``qwg/cairn/1`` *verify* cairn with
a score and eval-set hash.

What is modelled here (honest boundary)
---------------------------------------
* Mock FTL Intercomposer domain: **2 dummy constant-product AMM pools**
  (``pool_a`` AAA/BBB, ``pool_b`` BBB/CCC, 30 bps fee).
* Deterministic DEX/AMM state at **named slots**: reserves are a pure function
  of ``(domain_seed, pool_id, slot)`` (deterministic +-5% drift from base);
  used nonces per slot are also a pure function of ``(domain_seed, slot)``.
* A built transaction (schema ``ftl/tx/1``) names its slot, route (one or more
  hops), ``amount_in``, ``min_out``, ``deadline_slot``, ``nonce``, claimed
  ``expected_out`` and claimed post-swap ``expected_reserves_after``.
* Simulation applies the AMM math hop by hop and checks: schema, named slot,
  deadline, nonce replay, route legality, slippage (``min_out``), claimed
  output, claimed reserve state diffs, and the constant-product invariant.
* A result payload (schema ``ftl/result/1``) carries one built tx per named
  slot of a hashed eval set (``qwg/evalset/1``, fixed slot range hashed as a
  named eval set).  Verification returns a verdict: ``pass`` only when every
  case simulates exactly as claimed; the verify cairn score is 1.0 on pass and
  0.0 on fail (the graded fraction is kept in the off-chain verdict payload).

What is NOT claimed
-------------------
* No 37-DEX production FTL Intercomposer routes, no real Solana RPC / real
  slot state / real DEX reserves, no paper results reproduced.
* Single-tx simulation at a named slot only: no block building, ordering, MEV,
  cross-program CPIs, or multi-DEX routing.  Latency numbers are local Python
  measurements for this mock, not a production endpoint.

Cairn semantics
---------------
``swarm/graph_bus.py`` is a verbatim copy of w25's ``graph_bus.py`` (same
sha256).  Only a fresh ``qwg/cairn/1`` *verify* cairn moves trust: the result's
worker posts a result, a **different** bonded swarm key (fresh bond only by a
``kind: "bond"`` cairn) simulates the tx at the named slot and posts the verify
cairn (score + eval-set hash).  Old vouches, tips, social posts and wrong
schemas are ignored by ``f``; self-verify and unbonded/legacy-staked verifiers
are rejected as evidence.
"""

from __future__ import annotations

import copy
import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from . import graph_bus as g

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DOMAIN = "ftl-intercomposer/v1"
DEFAULT_SEED = "ftl/intercomposer/mock/v1"

TX_SCHEMA = "ftl/tx/1"
RESULT_PAYLOAD_SCHEMA = "ftl/result/1"
VERIFY_PAYLOAD_SCHEMA = "ftl/verify/1"

FEE_DENOM = 10_000
MAX_RESERVE_DRIFT_BPS = 500  # +-5% deterministic drift around base reserves
NONCE_SPACE = 1_000_000
USED_NONCES_PER_SLOT = 4
DEFAULT_SLIPPAGE_BPS = 100  # 1% min_out tolerance used by the tx builder
DEFAULT_DEADLINE_SLOTS = 50

# Named eval set: fixed slot range sampled deterministically and hashed.
EVAL_SET_NAME = "ftl-intercomposer-v1"
EVAL_SET_START = 1000
EVAL_SET_COUNT = 8
EVAL_SET_STRIDE = 8


@dataclass(frozen=True)
class PoolSpec:
    """One dummy AMM pool (constant product, integer math)."""

    pool_id: str
    token0: str
    token1: str
    fee_bps: int
    base_reserve0: int
    base_reserve1: int

    def to_dict(self) -> dict:
        return {
            "pool_id": self.pool_id,
            "token0": self.token0,
            "token1": self.token1,
            "fee_bps": self.fee_bps,
            "base_reserve0": self.base_reserve0,
            "base_reserve1": self.base_reserve1,
        }


# 2 dummy pools are enough to test single-hop and 2-hop routes.
POOLS: tuple[PoolSpec, ...] = (
    PoolSpec("pool_a", "AAA", "BBB", 30, 1_000_000, 2_000_000),
    PoolSpec("pool_b", "BBB", "CCC", 30, 500_000, 1_500_000),
)
POOLS_BY_ID: dict[str, PoolSpec] = {p.pool_id: p for p in POOLS}

# Canonical routes over the 2 dummy pools.
ROUTE_SINGLE_HOP = ("pool_a", "AAA", "BBB")  # AAA -> BBB via pool_a
ROUTE_MULTI_HOP = (("pool_a", "AAA", "BBB"), ("pool_b", "BBB", "CCC"))


# ---------------------------------------------------------------------------
# Canonical JSON / hashing helpers (same conventions as graph_bus)
# ---------------------------------------------------------------------------


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def content_hash(obj: Any) -> str:
    return _sha256_hex(canonical_json(obj))


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


# ---------------------------------------------------------------------------
# AMM math (constant product with fee, integer floor)
# ---------------------------------------------------------------------------


def swap_output(amount_in: int, reserve_in: int, reserve_out: int, fee_bps: int) -> int:
    """Constant-product output with fee: dy = dx*(1-f)*y / (x + dx*(1-f))."""
    if not _is_int(amount_in) or amount_in <= 0:
        raise ValueError("amount_in must be a positive int")
    if not _is_int(reserve_in) or reserve_in <= 0 or not _is_int(reserve_out) or reserve_out <= 0:
        raise ValueError("reserves must be positive ints")
    if not _is_int(fee_bps) or not 0 <= fee_bps < FEE_DENOM:
        raise ValueError("fee_bps out of range")
    amount_in_with_fee = amount_in * (FEE_DENOM - fee_bps)
    numerator = amount_in_with_fee * reserve_out
    denominator = reserve_in * FEE_DENOM + amount_in_with_fee
    return numerator // denominator


def apply_swap(
    reserve_in: int, reserve_out: int, amount_in: int, fee_bps: int
) -> tuple[int, int, int]:
    """Apply one swap; returns (amount_out, new_reserve_in, new_reserve_out)."""
    amount_out = swap_output(amount_in, reserve_in, reserve_out, fee_bps)
    if amount_out <= 0:
        raise ValueError("swap output is zero")
    new_in = reserve_in + amount_in
    new_out = reserve_out - amount_out
    if new_out <= 0:
        raise ValueError("swap drains reserve")
    return amount_out, new_in, new_out


# ---------------------------------------------------------------------------
# Eval-set builder (Old Faithful style: fixed slot ranges hashed as named sets)
# ---------------------------------------------------------------------------


def sample_slot_range(
    start_slot: int = EVAL_SET_START, count: int = EVAL_SET_COUNT, stride: int = EVAL_SET_STRIDE
) -> list[int]:
    """Sample a fixed slot range deterministically."""
    if not _is_int(start_slot) or start_slot < 0:
        raise ValueError("start_slot must be a non-negative int")
    if not _is_int(count) or count <= 0:
        raise ValueError("count must be a positive int")
    if not _is_int(stride) or stride <= 0:
        raise ValueError("stride must be a positive int")
    return [start_slot + i * stride for i in range(count)]


def build_eval_set(
    name: str = EVAL_SET_NAME,
    slots: Optional[Sequence[int]] = None,
    *,
    domain: str = DOMAIN,
    bar: float = 1.0,
    seed: str = DEFAULT_SEED,
    pools: Sequence[PoolSpec] = POOLS,
) -> dict:
    """Build a named eval set: fixed slots + domain rules, content-hashable."""
    slot_list = list(sample_slot_range() if slots is None else slots)
    if not slot_list or any(not _is_int(s) or s < 0 for s in slot_list):
        raise ValueError("eval set slots must be non-negative ints")
    if len(set(slot_list)) != len(slot_list):
        raise ValueError("eval set slots must be unique")
    if not isinstance(name, str) or not name:
        raise ValueError("eval set name required")
    return {
        "schema": g.EVALSET_SCHEMA,
        "name": name,
        "domain": domain,
        "slots": sorted(slot_list),
        "bar": float(bar),
        "rules": {
            "amm": "constant_product_int",
            "fee_denom": FEE_DENOM,
            "max_reserve_drift_bps": MAX_RESERVE_DRIFT_BPS,
            "per_pool_fee_bps": {p.pool_id: p.fee_bps for p in pools},
            "used_nonces_per_slot": USED_NONCES_PER_SLOT,
            "simulation": "single_tx_at_named_slot",
            "score": "1.0_pass_0.0_fail",
            "seed": seed,
        },
        "pools": [p.to_dict() for p in pools],
    }


def eval_set_hash(eval_set_doc: Mapping[str, Any]) -> str:
    """Content hash naming an eval set (64-hex)."""
    return content_hash(dict(eval_set_doc))


def default_eval_set() -> dict:
    return build_eval_set()


# ---------------------------------------------------------------------------
# Deterministic DEX/AMM domain at named slots
# ---------------------------------------------------------------------------


class FTLDomain:
    """Deterministic mock FTL Intercomposer domain: 2 AMM pools + slot state.

    Slot state is a pure function of ``(seed, pool_id, slot)``: base reserves
    drifted by a deterministic +-5% (``MAX_RESERVE_DRIFT_BPS``), plus a
    deterministic set of already-used nonces at that slot.  Simulating a tx at
    a slot never mutates that slot's base state; it returns the post-tx state
    and diffs.
    """

    def __init__(
        self,
        pools: Sequence[PoolSpec] = POOLS,
        seed: str = DEFAULT_SEED,
        used_nonces_per_slot: int = USED_NONCES_PER_SLOT,
        max_drift_bps: int = MAX_RESERVE_DRIFT_BPS,
    ) -> None:
        self.pools: tuple[PoolSpec, ...] = tuple(pools)
        self.pools_by_id: dict[str, PoolSpec] = {p.pool_id: p for p in self.pools}
        self.seed = str(seed)
        self.used_nonces_per_slot = int(used_nonces_per_slot)
        self.max_drift_bps = int(max_drift_bps)

    # -- deterministic slot state -----------------------------------------
    def _drift_bps(self, pool_id: str, slot: int) -> tuple[int, int]:
        h = _sha256_hex(f"{self.seed}|drift|{pool_id}|{int(slot)}".encode("utf-8"))
        span = 2 * self.max_drift_bps + 1
        d0 = int(h[0:8], 16) % span - self.max_drift_bps
        d1 = int(h[8:16], 16) % span - self.max_drift_bps
        return d0, d1

    def reserves_at(self, slot: int, pool_id: str) -> tuple[int, int]:
        """Deterministic reserves (reserve0, reserve1) of `pool_id` at `slot`."""
        if not _is_int(slot) or slot < 0:
            raise ValueError("slot must be a non-negative int")
        spec = self.pools_by_id[pool_id]
        d0, d1 = self._drift_bps(pool_id, slot)
        r0 = spec.base_reserve0 * (FEE_DENOM + d0) // FEE_DENOM
        r1 = spec.base_reserve1 * (FEE_DENOM + d1) // FEE_DENOM
        return max(r0, 1), max(r1, 1)

    def state_at(self, slot: int) -> dict[str, dict]:
        """Full pool state at a named slot (fresh copy each call)."""
        out: dict[str, dict] = {}
        for spec in self.pools:
            r0, r1 = self.reserves_at(slot, spec.pool_id)
            out[spec.pool_id] = {
                "pool_id": spec.pool_id,
                "token0": spec.token0,
                "token1": spec.token1,
                "reserve0": r0,
                "reserve1": r1,
                "fee_bps": spec.fee_bps,
            }
        return out

    def used_nonces_at(self, slot: int) -> set[int]:
        """Deterministic nonces already consumed at `slot` (replay guard)."""
        if not _is_int(slot) or slot < 0:
            raise ValueError("slot must be a non-negative int")
        out: set[int] = set()
        for i in range(self.used_nonces_per_slot):
            h = _sha256_hex(f"{self.seed}|nonce|{int(slot)}|{i}".encode("utf-8"))
            out.add(int(h[0:12], 16) % NONCE_SPACE)
        return out

    def suggest_nonce(self, slot: int, token_in: str, amount_in: int, fingerprint: str = "") -> int:
        """Deterministic, unused nonce for a built tx at `slot`."""
        used = self.used_nonces_at(slot)
        h = _sha256_hex(
            f"{self.seed}|build|{int(slot)}|{token_in}|{int(amount_in)}|{fingerprint}".encode("utf-8")
        )
        nonce = int(h[0:12], 16) % NONCE_SPACE
        for _ in range(NONCE_SPACE):
            if nonce not in used:
                return nonce
            nonce = (nonce + 1) % NONCE_SPACE
        raise RuntimeError("no free nonce at slot")

    # -- route simulation ---------------------------------------------------
    @staticmethod
    def normalize_hops(route: Sequence[Mapping[str, Any]]) -> list[dict]:
        hops: list[dict] = []
        for hop in route:
            if not isinstance(hop, Mapping) or set(hop) != {"pool", "token_in", "token_out"}:
                raise ValueError("hop must have exactly pool,token_in,token_out")
            hops.append(
                {"pool": hop["pool"], "token_in": hop["token_in"], "token_out": hop["token_out"]}
            )
        return hops

    def _apply_route(
        self, state: dict[str, dict], token_in: str, amount_in: int, hops: Sequence[Mapping[str, Any]]
    ) -> dict:
        """Apply normalized hops to a working state (mutates `state`)."""
        working = state
        current_token = token_in
        current_amount = amount_in
        out_hops: list[dict] = []
        for hop in hops:
            pool_id = hop["pool"]
            spec = self.pools_by_id.get(pool_id)
            if spec is None:
                return {"ok": False, "reason": "bad_route", "detail": f"unknown_pool:{pool_id}", "hops": out_hops}
            if hop["token_in"] != current_token or hop["token_out"] == hop["token_in"]:
                return {"ok": False, "reason": "bad_route", "detail": "token_chain", "hops": out_hops}
            if {hop["token_in"], hop["token_out"]} != {spec.token0, spec.token1}:
                return {"ok": False, "reason": "bad_route", "detail": f"pair_mismatch:{pool_id}", "hops": out_hops}
            pool = working[pool_id]
            if hop["token_in"] == spec.token0:
                r_in, r_out = pool["reserve0"], pool["reserve1"]
                idx_in = 0
            else:
                r_in, r_out = pool["reserve1"], pool["reserve0"]
                idx_in = 1
            k_before = r_in * r_out
            try:
                out, new_in, new_out = apply_swap(r_in, r_out, current_amount, pool["fee_bps"])
            except ValueError as exc:
                return {"ok": False, "reason": "bad_route", "detail": f"swap_invalid:{exc}", "hops": out_hops}
            if idx_in == 0:
                pool["reserve0"], pool["reserve1"] = new_in, new_out
            else:
                pool["reserve1"], pool["reserve0"] = new_in, new_out
            k_after = new_in * new_out
            if k_after < k_before:
                return {
                    "ok": False,
                    "reason": "invariant_violation",
                    "detail": f"{pool_id}:{k_after}<{k_before}",
                    "hops": out_hops,
                }
            out_hops.append(
                {
                    "pool": pool_id,
                    "token_in": hop["token_in"],
                    "token_out": hop["token_out"],
                    "amount_in": current_amount,
                    "amount_out": out,
                    "reserve_in_before": r_in,
                    "reserve_out_before": r_out,
                    "reserve_in_after": new_in,
                    "reserve_out_after": new_out,
                    "k_before": k_before,
                    "k_after": k_after,
                }
            )
            current_token = hop["token_out"]
            current_amount = out
        return {"ok": True, "reason": None, "hops": out_hops, "out": current_amount, "token_out": current_token}

    # -- transaction builder ------------------------------------------------
    def build_tx(
        self,
        slot: int,
        hops: Sequence[Mapping[str, Any]] | Sequence[tuple[str, str, str]],
        *,
        token_in: str = "AAA",
        amount_in: int = 10_000,
        slippage_bps: int = DEFAULT_SLIPPAGE_BPS,
        deadline_slots: int = DEFAULT_DEADLINE_SLOTS,
        sender: str = "acct_worker",
        nonce: Optional[int] = None,
    ) -> dict:
        """Build a deterministic transaction for `slot` (fills expected_out/reserves)."""
        if not _is_int(amount_in) or amount_in <= 0:
            raise ValueError("amount_in must be a positive int")
        if not _is_int(slot) or slot < 0:
            raise ValueError("slot must be a non-negative int")
        if not _is_int(slippage_bps) or not 0 <= slippage_bps < FEE_DENOM:
            raise ValueError("slippage_bps out of range")
        if not _is_int(deadline_slots) or deadline_slots < 0:
            raise ValueError("deadline_slots must be a non-negative int")
        norm_hops: list[dict] = []
        for hop in hops:
            if isinstance(hop, Mapping):
                norm_hops.append(dict(hop))
            else:
                pool_id, tin, tout = hop
                norm_hops.append({"pool": pool_id, "token_in": tin, "token_out": tout})
        if not norm_hops:
            raise ValueError("route must be non-empty")
        state = self.state_at(slot)
        res = self._apply_route(state, token_in, amount_in, norm_hops)
        if not res["ok"]:
            raise ValueError(f"cannot build tx: {res['reason']} ({res.get('detail')})")
        out = res["out"]
        min_out = out * (FEE_DENOM - slippage_bps) // FEE_DENOM
        if min_out <= 0:
            min_out = 1
        if nonce is None:
            fp = "|".join(f"{h['pool']}:{h['token_in']}>{h['token_out']}" for h in norm_hops)
            nonce = self.suggest_nonce(slot, token_in, amount_in, fp)
        if not _is_int(nonce) or nonce < 0:
            raise ValueError("nonce must be a non-negative int")
        touched = sorted(state)
        expected_reserves_after = {
            pid: [state[pid]["reserve0"], state[pid]["reserve1"]] for pid in touched
        }
        core = {
            "schema": TX_SCHEMA,
            "slot": slot,
            "sender": sender,
            "nonce": nonce,
            "token_in": token_in,
            "amount_in": amount_in,
            "min_out": min_out,
            "expected_out": out,
            "deadline_slot": slot + deadline_slots,
            "route": norm_hops,
            "expected_reserves_after": expected_reserves_after,
        }
        core["tx_id"] = content_hash(core)
        return core

    def build_result_payload(
        self,
        eval_set_doc: Mapping[str, Any],
        *,
        hops: Sequence[Mapping[str, Any]] | Sequence[tuple[str, str, str]] = (ROUTE_SINGLE_HOP,),
        token_in: str = "AAA",
        amount_in_fn: Optional[Callable[[int], int]] = None,
        slippage_bps: int = DEFAULT_SLIPPAGE_BPS,
        deadline_slots: int = DEFAULT_DEADLINE_SLOTS,
        sender: str = "acct_worker",
    ) -> dict:
        """Build a result payload: one deterministic tx per eval-set slot."""
        if amount_in_fn is None:
            amount_in_fn = default_amount_in
        cases = []
        for slot in eval_set_doc["slots"]:
            tx = self.build_tx(
                slot,
                hops,
                token_in=token_in,
                amount_in=int(amount_in_fn(slot)),
                slippage_bps=slippage_bps,
                deadline_slots=deadline_slots,
                sender=sender,
            )
            cases.append({"slot": slot, "tx": tx})
        return {
            "schema": RESULT_PAYLOAD_SCHEMA,
            "domain": DOMAIN,
            "eval_set": eval_set_hash(eval_set_doc),
            "cases": cases,
        }

    # -- single-tx simulation ----------------------------------------------
    def simulate(
        self,
        tx: Mapping[str, Any],
        slot: int,
        *,
        state: Optional[dict[str, dict]] = None,
        seen_nonces: Optional[set[tuple[str, int]]] = None,
        used_nonces: Optional[set[int]] = None,
    ) -> dict:
        """Simulate one built tx at the named `slot`; returns verdict + diffs.

        Check order: schema -> slot match -> deadline -> nonce replay -> route
        -> slippage (min_out) -> claimed output -> state diffs -> invariant.
        """
        checks: dict[str, bool] = {}
        reasons: list[str] = []

        def fail(check: str, reason: str, detail: str = "") -> dict:
            checks[check] = False
            reasons.append(reason)
            return {
                "pass": False,
                "reason": reason,
                "detail": detail,
                "reason_chain": list(reasons),
                "checks": checks,
                "slot": slot,
                "out": None,
                "expected_out": tx.get("expected_out") if isinstance(tx, Mapping) else None,
                "min_out": tx.get("min_out") if isinstance(tx, Mapping) else None,
                "hops": [],
                "reserves_before": {},
                "reserves_after": {},
                "state_diff": {},
            }

        # 1. schema / field validation
        expected_keys = {
            "schema",
            "tx_id",
            "slot",
            "sender",
            "nonce",
            "token_in",
            "amount_in",
            "min_out",
            "expected_out",
            "deadline_slot",
            "route",
            "expected_reserves_after",
        }
        if not isinstance(tx, Mapping) or set(tx) != expected_keys:
            return fail("schema", "bad_schema", "tx keys mismatch")
        if tx["schema"] != TX_SCHEMA:
            return fail("schema", "bad_schema", "schema != ftl/tx/1")
        if not _is_int(tx["slot"]) or not _is_int(tx["deadline_slot"]):
            return fail("schema", "bad_schema", "slot/deadline must be ints")
        if not _is_int(tx["nonce"]) or tx["nonce"] < 0:
            return fail("schema", "bad_schema", "nonce must be a non-negative int")
        if not isinstance(tx["sender"], str) or not tx["sender"]:
            return fail("schema", "bad_schema", "sender must be a non-empty string")
        if not _is_int(tx["amount_in"]) or tx["amount_in"] <= 0:
            return fail("schema", "bad_schema", "amount_in must be positive int")
        if not _is_int(tx["min_out"]) or tx["min_out"] < 0:
            return fail("schema", "bad_schema", "min_out must be a non-negative int")
        if not _is_int(tx["expected_out"]) or tx["expected_out"] < 0:
            return fail("schema", "bad_schema", "expected_out must be a non-negative int")
        if not isinstance(tx["route"], list) or not tx["route"]:
            return fail("schema", "bad_schema", "route must be a non-empty list")
        try:
            hops = self.normalize_hops(tx["route"])
        except ValueError as exc:
            return fail("schema", "bad_schema", str(exc))
        expected_after = tx["expected_reserves_after"]
        if not isinstance(expected_after, Mapping) or not expected_after:
            return fail("schema", "bad_schema", "expected_reserves_after must be a non-empty mapping")
        checks["schema"] = True

        # 2. named slot match
        if tx["slot"] != slot:
            return fail("slot_match", "wrong_slot", f"tx.slot={tx['slot']} named_slot={slot}")
        checks["slot_match"] = True

        # 3. deadline
        if tx["deadline_slot"] < slot:
            return fail("deadline", "expired_deadline", f"deadline={tx['deadline_slot']} slot={slot}")
        checks["deadline"] = True

        # 4. nonce / replay guard
        used = self.used_nonces_at(slot) if used_nonces is None else used_nonces
        if tx["nonce"] in used:
            return fail("nonce", "nonce_replay", f"nonce={tx['nonce']} already used at slot {slot}")
        key = (tx["sender"], tx["nonce"])
        if seen_nonces is not None and key in seen_nonces:
            return fail("nonce", "nonce_replay", f"nonce={tx['nonce']} replayed in same slot")
        checks["nonce"] = True

        # 5. route + pool reserves + AMM math on slot state
        before_state = self.state_at(slot) if state is None else copy.deepcopy(state)
        before_view = {
            pid: [s["reserve0"], s["reserve1"]] for pid, s in before_state.items()
        }
        working = copy.deepcopy(before_state)
        route_res = self._apply_route(working, tx["token_in"], tx["amount_in"], hops)
        if not route_res["ok"]:
            out = fail("route", str(route_res["reason"]), str(route_res.get("detail", "")))
            out["reserves_before"] = before_view
            return out
        checks["route"] = True
        out_hops = route_res["hops"]
        final_out = route_res["out"]

        # 6. slippage / min_out
        if final_out < tx["min_out"]:
            out = fail(
                "slippage",
                "insufficient_output",
                f"sim_out={final_out} < min_out={tx['min_out']}",
            )
            out["out"] = final_out
            out["hops"] = out_hops
            out["reserves_before"] = before_view
            out["reserves_after"] = {pid: [s["reserve0"], s["reserve1"]] for pid, s in working.items()}
            return out
        checks["slippage"] = True

        # 7. claimed output
        if tx["expected_out"] != final_out:
            out = fail(
                "output_claim",
                "output_mismatch",
                f"expected_out={tx['expected_out']} != sim_out={final_out}",
            )
            out["out"] = final_out
            out["hops"] = out_hops
            out["reserves_before"] = before_view
            out["reserves_after"] = {pid: [s["reserve0"], s["reserve1"]] for pid, s in working.items()}
            return out
        checks["output_claim"] = True

        # 8. state diffs (reserves after swap must match the claim)
        after_view = {pid: [s["reserve0"], s["reserve1"]] for pid, s in working.items()}
        after_view = {pid: list(v) for pid, v in after_view.items()}
        state_diff: dict[str, dict] = {}
        for pid in sorted(before_view):
            b0, b1 = before_view[pid]
            a0, a1 = after_view[pid]
            state_diff[pid] = {
                "reserve0_before": b0,
                "reserve1_before": b1,
                "reserve0_after": a0,
                "reserve1_after": a1,
                "reserve0_delta": a0 - b0,
                "reserve1_delta": a1 - b1,
                "k_before": b0 * b1,
                "k_after": a0 * a1,
                "invariant_holds": a0 * a1 >= b0 * b1,
            }
        claimed = {str(k): [int(v[0]), int(v[1])] for k, v in expected_after.items() if isinstance(v, (list, tuple)) and len(v) == 2}
        if claimed != after_view:
            out = fail(
                "state_diff",
                "state_diff_mismatch",
                f"claimed={claimed} sim={after_view}",
            )
            out["out"] = final_out
            out["hops"] = out_hops
            out["reserves_before"] = before_view
            out["reserves_after"] = after_view
            out["state_diff"] = state_diff
            return out
        checks["state_diff"] = True
        checks["invariant"] = all(d["invariant_holds"] for d in state_diff.values())

        if seen_nonces is not None:
            seen_nonces.add(key)
        return {
            "pass": True,
            "reason": None,
            "detail": "",
            "reason_chain": [],
            "checks": checks,
            "slot": slot,
            "out": final_out,
            "token_out": route_res["token_out"],
            "expected_out": tx["expected_out"],
            "min_out": tx["min_out"],
            "hops": out_hops,
            "reserves_before": before_view,
            "reserves_after": after_view,
            "state_diff": state_diff,
        }

    # -- result-payload verification (the /verify simulation) --------------
    def verify_result_payload(
        self,
        payload: Mapping[str, Any],
        eval_set_doc: Mapping[str, Any],
        *,
        result_slot: Optional[int] = None,
    ) -> dict:
        """Simulate every named-slot tx in a result payload; produce a verdict.

        ``pass`` is True only when the payload binds the eval set, covers
        exactly its slots, and every tx simulates exactly as claimed at its
        named slot.  ``score`` is 1.0 on pass and 0.0 on fail; the graded
        per-case fraction is kept for diagnostics.
        """
        expected_eval_hash = eval_set_hash(eval_set_doc)
        eval_slots = list(eval_set_doc["slots"])
        started = time.perf_counter()

        def structural_fail(reason: str, detail: str = "") -> dict:
            return {
                "schema": VERIFY_PAYLOAD_SCHEMA,
                "domain": DOMAIN,
                "eval_set": expected_eval_hash,
                "eval_set_name": eval_set_doc.get("name"),
                "pass": False,
                "score": 0.0,
                "fraction": 0.0,
                "cases_passed": 0,
                "cases_total": len(eval_slots),
                "bar": float(eval_set_doc.get("bar", 1.0)),
                "reason": reason,
                "detail": detail,
                "failed_cases": [],
                "cases": [],
                "simulation_time_us": 0.0,
            }

        if not isinstance(payload, Mapping):
            return structural_fail("bad_payload", "payload must be an object")
        if payload.get("schema") != RESULT_PAYLOAD_SCHEMA:
            return structural_fail("bad_payload", "payload schema != ftl/result/1")
        if payload.get("eval_set") != expected_eval_hash:
            return structural_fail(
                "eval_set_mismatch",
                f"payload.eval_set={payload.get('eval_set')} expected={expected_eval_hash}",
            )
        cases = payload.get("cases")
        if not isinstance(cases, list) or not cases:
            return structural_fail("bad_payload", "cases must be a non-empty list")
        case_slots: list[int] = []
        for case in cases:
            if not isinstance(case, Mapping) or set(case) != {"slot", "tx"} or not _is_int(case.get("slot")):
                return structural_fail("bad_payload", "each case must be {slot:int, tx:object}")
            case_slots.append(case["slot"])
        if len(set(case_slots)) != len(case_slots):
            return structural_fail("eval_slot_mismatch", "duplicate case slots")
        if set(case_slots) != set(eval_slots):
            return structural_fail(
                "eval_slot_mismatch",
                f"case slots {sorted(case_slots)} != eval slots {sorted(eval_slots)}",
            )
        if result_slot is not None:
            if not _is_int(result_slot) or result_slot < max(eval_slots):
                return structural_fail(
                    "result_slot_before_eval",
                    f"result_slot={result_slot} < max eval slot {max(eval_slots)}",
                )

        case_results: list[dict] = []
        passed = 0
        failed_cases: list[dict] = []
        for case in sorted(cases, key=lambda c: c["slot"]):
            slot = case["slot"]
            sim = self.simulate(case["tx"], slot, seen_nonces=set())
            case_ok = bool(sim["pass"])
            if case_ok:
                passed += 1
            else:
                failed_cases.append({"slot": slot, "reason": sim["reason"], "detail": sim.get("detail", "")})
            case_results.append(
                {
                    "slot": slot,
                    "pass": case_ok,
                    "reason": sim["reason"],
                    "detail": sim.get("detail", ""),
                    "out": sim.get("out"),
                    "expected_out": sim.get("expected_out"),
                    "min_out": sim.get("min_out"),
                    "hops": len(sim.get("hops", [])),
                    "k_invariants_hold": all(
                        d["invariant_holds"] for d in (sim.get("state_diff") or {}).values()
                    ),
                    "state_diff": sim.get("state_diff", {}),
                }
            )
        total = len(cases)
        fraction = passed / total if total else 0.0
        overall_pass = passed == total
        first_reason = failed_cases[0]["reason"] if failed_cases else None
        elapsed_us = (time.perf_counter() - started) * 1e6
        return {
            "schema": VERIFY_PAYLOAD_SCHEMA,
            "domain": DOMAIN,
            "eval_set": expected_eval_hash,
            "eval_set_name": eval_set_doc.get("name"),
            "pass": overall_pass,
            "score": 1.0 if overall_pass else 0.0,
            "fraction": fraction,
            "cases_passed": passed,
            "cases_total": total,
            "bar": float(eval_set_doc.get("bar", 1.0)),
            "reason": first_reason,
            "detail": "" if overall_pass else (failed_cases[0]["detail"] if failed_cases else ""),
            "failed_cases": failed_cases,
            "cases": case_results,
            "simulation_time_us": elapsed_us,
        }


def default_amount_in(slot: int) -> int:
    """Deterministic per-slot amount_in (varies with the named slot)."""
    return 5_000 + (int(slot) % 5) * 1_000


# ---------------------------------------------------------------------------
# Negative-case mutations (deterministic corruption of a result payload)
# ---------------------------------------------------------------------------

MUTATIONS = (
    "bad_route",
    "expired_deadline",
    "insufficient_output",
    "wrong_slot",
    "nonce_replay",
    "state_diff_mismatch",
    "output_mismatch",
)


def mutate_result_payload(
    domain: FTLDomain,
    payload: Mapping[str, Any],
    case_index: int,
    mutation: str,
) -> dict:
    """Return a deep-copied result payload with exactly one case corrupted."""
    if mutation not in MUTATIONS:
        raise ValueError(f"unknown mutation: {mutation}")
    out = copy.deepcopy(dict(payload))
    cases = out["cases"]
    case = cases[case_index % len(cases)]
    slot = case["slot"]
    tx = case["tx"]
    if mutation == "bad_route":
        tx["route"] = [{"pool": "pool_b", "token_in": "AAA", "token_out": "BBB"}]
    elif mutation == "expired_deadline":
        tx["deadline_slot"] = slot - 1
    elif mutation == "insufficient_output":
        tx["min_out"] = tx["expected_out"] + 1
    elif mutation == "wrong_slot":
        # Worker built the tx against a different slot's reserves.
        wrong_slot = slot + 7
        hops = domain.normalize_hops(tx["route"])
        fresh = domain.build_tx(
            wrong_slot,
            hops,
            token_in=tx["token_in"],
            amount_in=tx["amount_in"],
            sender=tx["sender"],
        )
        case["tx"] = fresh
    elif mutation == "nonce_replay":
        tx["nonce"] = sorted(domain.used_nonces_at(slot))[0]
    elif mutation == "state_diff_mismatch":
        pid = sorted(tx["expected_reserves_after"])[0]
        tx["expected_reserves_after"][pid][0] += 1
    elif mutation == "output_mismatch":
        tx["expected_out"] = tx["expected_out"] + 123
    # Keep claim payload hashable/valid: tx_id is now stale on purpose (the
    # simulator re-simulates; tx_id is not trusted).
    return out


# ---------------------------------------------------------------------------
# FTL /verify endpoint mock: result cairn -> simulate -> verify cairn
# ---------------------------------------------------------------------------


class FTLVerifyEndpoint:
    """Mock FTL Intercomposer ``/verify`` endpoint backed by the cairn bus.

    Given a worker's *result* cairn post, it fetches the off-chain tx payload
    from the content store, simulates it at the named slot(s) with
    ``FTLDomain.verify_result_payload``, and posts a ``qwg/cairn/1`` *verify*
    cairn (score + eval-set hash) from the verifier key.  The verifier key must
    be a different bonded swarm key; graph_bus enforces that at replay time.
    """

    def __init__(
        self,
        bus: g.GraphBus,
        domain: FTLDomain,
        verifier_key: g.KeyPair,
        eval_set_doc: Mapping[str, Any],
    ) -> None:
        self.bus = bus
        self.domain = domain
        self.key = verifier_key
        self.eval_set_doc = dict(eval_set_doc)
        self.eval_set_hash = eval_set_hash(eval_set_doc)

    def verify_result_post(
        self,
        result_post: Mapping[str, Any],
        *,
        slot: Optional[int] = None,
        submit: bool = True,
    ) -> dict:
        """Verify one result cairn post; returns verdict + verify cairn post."""
        started = time.perf_counter()
        result_cairn = g.parse_cairn_text(result_post.get("text"))
        if result_cairn is None or result_cairn.get("kind") != "result":
            raise ValueError("verify_result_post needs a qwg/cairn/1 result post")
        result_hash = g.cairn_hash_of_post(dict(result_post))
        payload = self.bus.store.get(result_cairn["body"])
        at_slot = result_cairn["slot"] if slot is None else int(slot)
        verdict = self.domain.verify_result_payload(
            payload, self.eval_set_doc, result_slot=result_cairn["slot"]
        )
        score = float(verdict["score"])
        # Store a deterministic verdict off-chain: timing is a local measurement,
        # not part of the attested payload (so replay yields the same cairn hash).
        stored_verdict = {k: v for k, v in verdict.items() if k != "simulation_time_us"}
        verify_payload = {
            "schema": g.VERIFY_SCHEMA,
            "task": result_cairn["task"],
            "result": result_hash,
            "verifier": self.key.pubkey_hex,
            "eval_set": self.eval_set_hash,
            "value": score,
            "pass": bool(verdict["pass"]),
            "fraction": verdict["fraction"],
            "cases_passed": verdict["cases_passed"],
            "cases_total": verdict["cases_total"],
            "reason": verdict["reason"],
            "detail": verdict["detail"],
            "domain": DOMAIN,
            "verdict": stored_verdict,
        }
        body = self.bus.store.put(verify_payload)
        verify_cairn = g.make_cairn(
            "verify",
            task=result_cairn["task"],
            prev=result_hash,
            slot=at_slot,
            body=body,
            score=g.make_score(score, self.eval_set_hash),
        )
        post = self.bus.post_cairn(self.key, verify_cairn) if submit else None
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return {
            "verify_post": post,
            "verify_cairn": verify_cairn,
            "verify_hash": g.cairn_hash_of_post(post) if post is not None else None,
            "verify_body": body,
            "verify_payload": verify_payload,
            "verdict": verdict,
            "score": score,
            "eval_set": self.eval_set_hash,
            "result_hash": result_hash,
            "result_slot": result_cairn["slot"],
            "slot": at_slot,
            "verifier": self.key.pubkey_hex,
            "latency_ms": elapsed_ms,
        }


# ---------------------------------------------------------------------------
# Small cairn-flow helpers (used by tests and the sim script)
# ---------------------------------------------------------------------------


def make_paid_relay(graph: g.MockQwencoinGraph, coins: int = 100_000) -> g.RelayNode:
    """Paid relay node: QWG_RELAY=1 + QWG_RELAY_PAY=1, drains FIFO."""
    return g.RelayNode(
        coins=coins,
        env={"QWG_RELAY": "1", "QWG_RELAY_PAY": "1"},
        graph=graph,
    )


def register_and_bond_all(bus: g.GraphBus, relay: g.RelayNode, keys: Iterable[g.KeyPair], amount: int = 100) -> list[dict]:
    """Register keys in the swarm, post fresh bond cairns, pump + ingest.

    Stake enters the bond only through fresh ``kind: "bond"`` cairns; after
    this pump each key classifies as ``swarm`` (8-bit PoW, 60 posts/min).
    """
    keys = list(keys)
    for key in keys:
        bus.register_swarm_key(key.pubkey_hex)
    posts = [bus.post_bond(key, amount, slot=0) for key in keys]
    bus.pump(relay)
    return posts


def make_task_hash(name: str, eval_set_hash_hex: str, slot: int) -> str:
    return g.content_hash(
        {
            "schema": g.TASK_SCHEMA,
            "domain": DOMAIN,
            "name": name,
            "eval_set": eval_set_hash_hex,
            "slot": slot,
        }
    )


def post_result_flow(
    bus: g.GraphBus,
    worker: g.KeyPair,
    task_hash: str,
    payload: Mapping[str, Any],
    eval_set_hash_hex: str,
    slot: int,
    *,
    value: float = 1.0,
    lease: int = 150,
    case_name: str = "case",
) -> dict:
    """Queue claim + result cairns for one result payload (no pump here).

    The result payload stays off-chain in the content store (body sha256); the
    result cairn carries its hash, the worker's self-reported score and the
    eval-set hash.  Call ``bus.pump(relay)`` after queuing to inscribe.
    """
    claim_payload = {
        "schema": g.CLAIM_SCHEMA,
        "agent": worker.pubkey_hex,
        "lease": lease,
        "slot": slot,
        "case": case_name,
    }
    claim_post = bus.post_claim(worker, task_hash, lease=lease, slot=slot, payload=claim_payload)
    claim_hash = g.cairn_hash_of_post(claim_post)
    body = bus.store.put(dict(payload))
    result_cairn = g.make_cairn(
        "result",
        task=task_hash,
        prev=claim_hash,
        slot=slot,
        body=body,
        score=g.make_score(float(value), eval_set_hash_hex),
    )
    result_post = bus.post_cairn(worker, result_cairn)
    return {
        "task": task_hash,
        "claim_post": claim_post,
        "claim_hash": claim_hash,
        "result_cairn": result_cairn,
        "result_post": result_post,
        "result_hash": g.cairn_hash_of_post(result_post),
        "body": body,
    }


def trust_of(f_view: Mapping[str, Any], pubkey: str) -> float:
    """Trust lookup from an ``f_read`` view (0.0 when absent)."""
    return float(f_view.get("trust", {}).get(pubkey, 0.0))


def validate_verify_cairn(post: Mapping[str, Any]) -> dict:
    """Parse a posted verify cairn and assert qwg/cairn/1 verify + score."""
    cairn = g.parse_cairn_text(post.get("text"))
    if cairn is None:
        raise ValueError("post is not a canonical qwg/cairn/1 cairn")
    if cairn.get("kind") != "verify":
        raise ValueError("cairn kind is not verify")
    g.validate_cairn_schema(cairn)
    score = cairn.get("score")
    if not isinstance(score, dict) or set(score) != {"value", "eval_set"}:
        raise ValueError("verify cairn missing score{value, eval_set}")
    if not g.is_hex64(score["eval_set"]):
        raise ValueError("verify cairn eval_set must be 64-hex")
    return cairn
