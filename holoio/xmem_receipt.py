"""Receipt + cairn bridge for xMemory (the personal/agent memory organ).

Keeps the inference-side ``holoio.xmemory`` module free of hashlib/base64
imports (see ``tests/test_units.py::test_hygiene``).  Everything here is a
thin, deterministic, machine-readable wrapper in SPEC terms:

* **receipt** (``holo/receipt/1``): one receipt with three separate fields
  ``payment``, ``verification``, ``slot`` (plus ``body`` = sha256 of the
  canonical query-result payload and the manifest slot/f that served it).
* **verification**: an independent deterministic schema/consistency check of
  an xMemory query result (``verify_xmem_result``).  No LLM, no network.
* **cairn** (``qwg/cairn/1``): result and verify cairns.  Only a *fresh*
  ``qwg/cairn/1`` ``verify`` cairn with a score + eval-set hash, authored by a
  staked verifier key different from the worker key, counts as verify
  evidence (``is_verify_evidence``).  Old vouches / tips / social posts are
  never verify evidence, even if they carry a ``kind: verify`` field.

CLI (stdlib only, prints canonical JSON to stdout):

  python -m holoio.xmem_receipt add      --state S --text T [--role user] [--ts F]
  python -m holoio.xmem_receipt query    --state S --question Q [--slot N] [--receipt]
  python -m holoio.xmem_receipt stats    --state S
  python -m holoio.xmem_receipt verify   --result FILE_OR_DASH
  python -m holoio.xmem_receipt evidence --result FILE_OR_DASH --task HEX --prev HEX \
        --slot N --score F --eval-set HEX --worker-key K --verifier-key V [--staked]
  python -m holoio.xmem_receipt check-cairn --cairn FILE_OR_JSON

Honest boundaries: this is a local, deterministic schema/provenance checker,
not a semantic truth oracle.  A verified receipt says the context/tokens/
abstention invariants of the memory answer hold and the body is committed;
it does not prove the answer is correct in the world.  Slot numbers passed to
these helpers are caller-supplied until wired to a finalized anchor clock.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import pathlib
import re
import sys

from .xmemory import XMemory, approx_tokens

RECEIPT_VERSION = "holo/receipt/1"
CAIRN_SCHEMA = "qwg/cairn/1"
F_VERSION = "holo-f/1"
XMEM_SCHEMA_EVAL_SET = hashlib.sha256(b"xmem-schema-v1").hexdigest()

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_CAIRN_KINDS = {"claim", "result", "verify", "handoff", "retract"}
_CAIRN_FIELDS = {"schema", "kind", "task", "prev", "slot", "body", "lease", "score"}


# --------------------------------------------------------------------- helpers
def canonical_json(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def sha256_hex(data) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _is_hex64(v) -> bool:
    return isinstance(v, str) and bool(_SHA256.match(v))


def _is_slot(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def result_payload(result: dict) -> dict:
    """Stable, minimal payload of an xMemory query result committed by body."""
    return {
        "question": result["question"],
        "context": result["context"],
        "tokens": result["tokens"],
        "confidence": result["confidence"],
        "abstain": bool(result["abstain"]),
        "expanded": bool(result["expanded"]),
        "backbone_ids": [b["id"] for b in result.get("backbone", [])],
        "expanded_message_ids": [m["id"] for m in result.get("expanded_messages", [])],
    }


# ----------------------------------------------------------------- verification
def verify_xmem_result(result: dict, expected_answer: str | None = None) -> dict:
    """Independent deterministic schema/consistency check of a query result.

    Returns {status: verified|failed, score, checks, eval_set, result_body}.
    Checks are structural and provenance-based; ``expected_answer`` optionally
    adds a substring check against the returned context.
    """
    ctx = result.get("context", "")
    if not isinstance(ctx, str):
        ctx = ""
    tokens_expected = approx_tokens(ctx) if ctx else 0
    backbone = result.get("backbone", []) or []
    expanded_msgs = result.get("expanded_messages", []) or []
    exp_texts = [m.get("text", "") for m in expanded_msgs]
    expected_ctx = "\n".join(exp_texts + [b.get("text", "") for b in backbone
                                          if b.get("text", "") not in exp_texts])
    conf = result.get("confidence")
    abstain = bool(result.get("abstain"))
    checks = {
        "tokens_match_context": result.get("tokens") == tokens_expected,
        "abstain_empty_context": (not abstain) or (ctx == "" and result.get("tokens") == 0),
        "abstain_zero_confidence": (not abstain) or (isinstance(conf, (int, float)) and float(conf) == 0.0),
        "confidence_bounds": (isinstance(conf, (int, float)) and not isinstance(conf, bool)
                              and math.isfinite(float(conf)) and 0.0 <= float(conf) <= 1.0),
        "backbone_ids_unique": len({b.get("id") for b in backbone}) == len(backbone),
        "expanded_flag_is_bool": isinstance(result.get("expanded"), bool),
        "context_matches_backbone_and_expansion": ctx == expected_ctx,
        "groups_within_total": len(result.get("groups_selected", []) or []) <= int(result.get("groups_total", 0) or 0),
    }
    if expected_answer is not None:
        checks["expected_answer_in_context"] = expected_answer in ctx
    passed = all(checks.values())
    body_hash = sha256_hex(canonical_json(result_payload(result)))
    return {
        "status": "verified" if passed else "failed",
        "score": 1.0 if passed else 0.0,
        "checks": checks,
        "eval_set": XMEM_SCHEMA_EVAL_SET,
        "result_body": body_hash,
    }


def xmem_receipt(result: dict, *, slot: int, payment: dict | None = None,
                 verification: dict | None = None, f: str = F_VERSION,
                 manifest=None, kind: str = "memory") -> dict:
    """Build a holo/receipt/1 receipt with separate payment/verification/slot.

    ``kind`` defaults to "memory"; pass "inference" or "rpc" to satisfy the
    existing hr1 decoder strict whitelist when wiring into that path.
    """
    if not _is_slot(slot):
        raise ValueError("slot must be a non-negative finalized integer")
    if kind not in ("memory", "inference", "rpc"):
        raise ValueError("kind must be memory, inference or rpc")
    if payment is None:
        payment = {"method": "free"}
    if not isinstance(payment, dict):
        raise ValueError("payment must be a dict or None")
    ver = verify_xmem_result(result)
    if verification is None:
        verification = {
            "status": ver["status"],
            "ref": (f"xmem-schema-v1:{ver['eval_set']}" if ver["status"] == "verified" else None),
        }
    if not isinstance(verification, dict) or set(verification) != {"status", "ref"}:
        raise ValueError("verification must be {status, ref}")
    if verification["status"] not in ("unverified", "pending", "verified", "failed"):
        raise ValueError("bad verification status")
    if verification["status"] == "unverified":
        if verification["ref"] is not None:
            raise ValueError("unverified verification ref must be null")
    elif not isinstance(verification["ref"], str) or not verification["ref"]:
        raise ValueError("verification ref required when status != unverified")
    if manifest is not None and not isinstance(manifest, (str, dict)):
        raise ValueError("manifest must be string, dict or None")
    body_hash = ver["result_body"]
    rcpt = {
        "v": RECEIPT_VERSION,
        "kind": kind,
        "id": body_hash,
        "slot": slot,
        "f": f,
        "body": body_hash,
        "payment": payment,
        "verification": verification,
        "manifest": manifest,
    }
    return rcpt


# ---------------------------------------------------------------------- cairns
def derive_task_hash(spec) -> str:
    """Content hash of a task spec (thread root) for cairn.task."""
    if isinstance(spec, str):
        return sha256_hex(spec.encode("utf-8"))
    return sha256_hex(canonical_json(spec))


def cairn_hash(cairn: dict) -> str:
    """Deterministic content hash of a cairn object (used as prev of answers)."""
    return sha256_hex(canonical_json(cairn))


def validate_cairn(cairn) -> tuple[bool, list[str]]:
    """Validate a qwg/cairn/1 object. Returns (ok, errors)."""
    errs: list[str] = []
    if not isinstance(cairn, dict):
        return False, ["cairn must be a JSON object"]
    if cairn.get("schema") != CAIRN_SCHEMA:
        errs.append("schema must be qwg/cairn/1")
    unknown = sorted(set(cairn) - _CAIRN_FIELDS)
    if unknown:
        errs.append(f"unknown fields: {unknown}")
    kind = cairn.get("kind")
    if kind not in _CAIRN_KINDS:
        errs.append("bad kind")
    if not _is_hex64(cairn.get("task")):
        errs.append("task must be sha256 hex")
    if not _is_hex64(cairn.get("prev")):
        errs.append("prev must be sha256 hex")
    if not _is_slot(cairn.get("slot")):
        errs.append("slot must be a non-negative integer")
    if not _is_hex64(cairn.get("body")):
        errs.append("body must be sha256 hex")
    if kind == "claim":
        if not _is_slot(cairn.get("lease")) or cairn.get("lease") == 0:
            errs.append("claim requires positive lease")
    elif "lease" in cairn:
        errs.append("lease is claim-only")
    if kind in ("result", "verify"):
        sc = cairn.get("score")
        if not isinstance(sc, dict) or set(sc) != {"value", "eval_set"}:
            errs.append("result/verify require score={value, eval_set}")
        else:
            val = sc.get("value")
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
                errs.append("score.value must be a finite number")
            if not _is_hex64(sc.get("eval_set")):
                errs.append("score.eval_set must be sha256 hex")
    elif "score" in cairn:
        errs.append("score is result/verify-only")
    return len(errs) == 0, errs


def _mk_cairn(kind, task, prev, slot, body, score=None, eval_set=None, lease=None):
    if not _is_hex64(task):
        raise ValueError("task must be sha256 hex")
    if not _is_hex64(prev):
        raise ValueError("prev must be sha256 hex")
    if not _is_slot(slot):
        raise ValueError("slot must be a non-negative integer")
    if not _is_hex64(body):
        raise ValueError("body must be sha256 hex")
    cairn = {"schema": CAIRN_SCHEMA, "kind": kind, "task": task,
             "prev": prev, "slot": slot, "body": body}
    if kind == "claim":
        if not _is_slot(lease) or lease == 0:
            raise ValueError("claim requires positive lease")
        cairn["lease"] = lease
    if kind in ("result", "verify"):
        if score is None or eval_set is None:
            raise ValueError("result/verify require score and eval_set")
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(float(score)):
            raise ValueError("score must be a finite number")
        if not _is_hex64(eval_set):
            raise ValueError("eval_set must be sha256 hex")
        cairn["score"] = {"value": float(score), "eval_set": eval_set}
    ok, errs = validate_cairn(cairn)
    if not ok:
        raise ValueError("invalid cairn: " + "; ".join(errs))
    return cairn


def xmem_result_cairn(result_or_receipt: dict, *, task: str, prev: str, slot: int,
                      score: float, eval_set: str) -> dict:
    """Result cairn for an xMemory query result/receipt (body = sha256 payload)."""
    if isinstance(result_or_receipt, dict) and result_or_receipt.get("v") == RECEIPT_VERSION:
        body_obj = {"receipt_body": result_or_receipt["body"]}
    else:
        body_obj = result_payload(result_or_receipt)
    body_hash = sha256_hex(canonical_json(body_obj))
    return _mk_cairn("result", task, prev, slot, body_hash, score=score, eval_set=eval_set)


def xmem_verify_cairn(result_cairn: dict, *, slot: int, score: float, eval_set: str) -> dict:
    """Fresh qwg/cairn/1 verify cairn answering a validated result cairn."""
    ok, errs = validate_cairn(result_cairn)
    if not ok or result_cairn.get("kind") != "result":
        raise ValueError("verify cairn requires a valid result cairn: " + "; ".join(errs))
    prev = cairn_hash(result_cairn)
    verifier_payload = {
        "verifies": prev,
        "eval_set": eval_set,
        "score": float(score),
        "checker": "xmem-schema-v1",
    }
    body_hash = sha256_hex(canonical_json(verifier_payload))
    return _mk_cairn("verify", result_cairn["task"], prev, slot, body_hash,
                     score=score, eval_set=eval_set)


def verify_evidence_check(cairn, *, worker_key: str | None, verifier_key: str | None,
                          staked: bool) -> dict:
    """Decide whether a post counts as verify evidence.

    Only a fresh qwg/cairn/1 verify cairn with score+eval_set from a staked
    verifier key different from the worker key counts.  Old vouch/tip/social
    posts never count.
    """
    reasons: list[str] = []
    ok, errs = validate_cairn(cairn)
    if not ok:
        reasons.extend(errs)
    else:
        if cairn.get("kind") != "verify":
            reasons.append("kind is not verify")
        sc = cairn.get("score")
        if not isinstance(sc, dict) or not _is_hex64(sc.get("eval_set")):
            reasons.append("missing score.eval_set")
    if not verifier_key:
        reasons.append("missing verifier key")
    if not worker_key:
        reasons.append("missing worker key")
    if verifier_key and worker_key and verifier_key == worker_key:
        reasons.append("verifier key equals worker key")
    if not staked:
        reasons.append("verifier key is not staked")
    return {"counts": len(reasons) == 0, "reasons": reasons}


def is_verify_evidence(cairn, *, worker_key: str | None, verifier_key: str | None,
                       staked: bool) -> bool:
    return verify_evidence_check(cairn, worker_key=worker_key,
                                 verifier_key=verifier_key, staked=staked)["counts"]


# ------------------------------------------------------------------- evidence
def xmem_evidence(result: dict, *, task: str, prev: str, slot: int, score: float,
                  eval_set: str, worker_key: str, verifier_key: str,
                  staked: bool = True, payment: dict | None = None,
                  manifest=None, kind: str = "memory") -> dict:
    """Full receipt + result/verify cairn evidence bundle for one query result."""
    receipt = xmem_receipt(result, slot=slot, payment=payment, manifest=manifest, kind=kind)
    result_cairn = xmem_result_cairn(receipt, task=task, prev=prev, slot=slot,
                                     score=score, eval_set=eval_set)
    verify_cairn = xmem_verify_cairn(result_cairn, slot=slot, score=score,
                                     eval_set=eval_set)
    ev = verify_evidence_check(verify_cairn, worker_key=worker_key,
                               verifier_key=verifier_key, staked=staked)
    old_vouch = {"schema": CAIRN_SCHEMA, "kind": "vouch", "task": task, "prev": prev,
                 "slot": slot, "body": sha256_hex(b"vouch"), "score": {"value": 1.0, "eval_set": eval_set}}
    old_tip = {"text": "tip: 5 QWG for this result", "kind": "verify", "score": 1.0}
    checks = {
        "receipt_verified": receipt["verification"]["status"] == "verified",
        "result_cairn_valid": validate_cairn(result_cairn)[0],
        "verify_cairn_valid": validate_cairn(verify_cairn)[0],
        "verify_answers_result": verify_cairn["prev"] == cairn_hash(result_cairn),
        "different_staked_verifier_counts": ev["counts"],
        "same_key_not_counted": not is_verify_evidence(
            verify_cairn, worker_key=worker_key, verifier_key=worker_key, staked=staked),
        "unstaked_not_counted": not is_verify_evidence(
            verify_cairn, worker_key=worker_key, verifier_key=verifier_key, staked=False),
        "old_vouch_not_counted": not is_verify_evidence(
            old_vouch, worker_key=worker_key, verifier_key=verifier_key, staked=staked),
        "old_tip_not_counted": not is_verify_evidence(
            old_tip, worker_key=worker_key, verifier_key=verifier_key, staked=staked),
    }
    return {
        "receipt": receipt,
        "result_cairn": result_cairn,
        "verify_cairn": verify_cairn,
        "verify_evidence": ev,
        "checks": checks,
        "all_checks": all(checks.values()),
    }


# ------------------------------------------------------------------------ CLI
def _load_json_arg(value: str):
    if value == "-":
        return json.load(sys.stdin)
    p = pathlib.Path(value)
    if p.exists():
        return json.loads(p.read_text())
    return json.loads(value)


def _print(obj):
    print(json.dumps(obj, sort_keys=True, separators=(",", ":")))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m holoio.xmem_receipt")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_add = sub.add_parser("add")
    p_add.add_argument("--state", required=True)
    p_add.add_argument("--text", required=True)
    p_add.add_argument("--role", default="user")
    p_add.add_argument("--ts", type=float, default=None)

    p_q = sub.add_parser("query")
    p_q.add_argument("--state", required=True)
    p_q.add_argument("--question", required=True)
    p_q.add_argument("--slot", type=int, default=0)
    p_q.add_argument("--payment", default='{"method":"free"}')
    p_q.add_argument("--manifest", default=None)
    p_q.add_argument("--kind", default="memory")
    p_q.add_argument("--receipt", action="store_true")

    p_s = sub.add_parser("stats")
    p_s.add_argument("--state", required=True)

    p_v = sub.add_parser("verify")
    p_v.add_argument("--result", required=True)
    p_v.add_argument("--expected-answer", default=None)

    p_e = sub.add_parser("evidence")
    p_e.add_argument("--result", required=True)
    p_e.add_argument("--task", required=True)
    p_e.add_argument("--prev", required=True)
    p_e.add_argument("--slot", type=int, required=True)
    p_e.add_argument("--score", type=float, default=1.0)
    p_e.add_argument("--eval-set", default=XMEM_SCHEMA_EVAL_SET)
    p_e.add_argument("--worker-key", required=True)
    p_e.add_argument("--verifier-key", required=True)
    p_e.add_argument("--staked", action="store_true")
    p_e.add_argument("--manifest", default=None)
    p_e.add_argument("--kind", default="memory")

    p_c = sub.add_parser("check-cairn")
    p_c.add_argument("--cairn", required=True)

    args = ap.parse_args(argv)

    if args.cmd == "add":
        xm = XMemory(persist_path=args.state)
        res = xm.add_message(args.text, role=args.role, ts=args.ts)
        _print(res)
        return 0
    if args.cmd == "query":
        xm = XMemory(persist_path=args.state)
        result = xm.query(args.question)
        if not args.receipt:
            _print(result)
            return 0
        payment = json.loads(args.payment)
        manifest = json.loads(args.manifest) if args.manifest else None
        receipt = xmem_receipt(result, slot=args.slot, payment=payment, manifest=manifest, kind=args.kind)
        task = derive_task_hash({"kind": "xmem_query", "question": args.question})
        prev = derive_task_hash({"kind": "xmem_task_root", "question": args.question})
        cairn = xmem_result_cairn(receipt, task=task, prev=prev, slot=args.slot,
                                  score=1.0, eval_set=XMEM_SCHEMA_EVAL_SET)
        _print({"result": result, "receipt": receipt, "cairn": cairn,
                "verification": verify_xmem_result(result)})
        return 0
    if args.cmd == "stats":
        xm = XMemory(persist_path=args.state)
        _print(xm.stats())
        return 0
    if args.cmd == "verify":
        result = _load_json_arg(args.result)
        if isinstance(result, dict) and "result" in result and "question" not in result:
            result = result["result"]
        ver = verify_xmem_result(result, expected_answer=args.expected_answer)
        _print(ver)
        return 0 if ver["status"] == "verified" else 1
    if args.cmd == "evidence":
        result = _load_json_arg(args.result)
        if isinstance(result, dict) and "result" in result and "question" not in result:
            result = result["result"]
        manifest = json.loads(args.manifest) if args.manifest else None
        ev = xmem_evidence(result, task=args.task, prev=args.prev, slot=args.slot,
                           score=args.score, eval_set=args.eval_set,
                           worker_key=args.worker_key, verifier_key=args.verifier_key,
                           staked=args.staked, manifest=manifest, kind=args.kind)
        _print(ev)
        return 0 if ev["all_checks"] else 1
    if args.cmd == "check-cairn":
        cairn = _load_json_arg(args.cairn)
        ok, errs = validate_cairn(cairn)
        _print({"valid": ok, "errors": errs})
        return 0 if ok else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
