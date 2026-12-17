#!/usr/bin/env python3
"""HoloIO Swarm CLI (`holo`).

Verbs (SPEC §3 doors: CLI):
    holo expert add ./data.jsonl --base <hash> --domain <domain>
    holo expert status <id>
    holo expert pull <id>
    holo expert promote <id> [--slot N]
    holo expert list [--domain <domain>]

Helpers:
    holo capture sign ./slice.json --input ./verified.jsonl --base <hash>
    holo capture verify ./slice.json

Every command prints machine-readable JSON with ``--json`` (also the only format
for `add`/`status`/`pull` internals) or a compact key: value summary.  Errors go
to stderr and exit non-zero; rejected artifacts never produce a manifest.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

try:  # allow `python swarm/cli.py` as well as `python -m swarm.cli`
    from swarm import ingest as ing
except ImportError:  # pragma: no cover
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from swarm import ingest as ing


def _print_json(obj: Any) -> None:
    print(json.dumps(obj, indent=2, sort_keys=True, default=str))


def _kv(pairs: List[tuple]) -> None:
    width = max((len(k) for k, _ in pairs), default=0)
    for k, v in pairs:
        print(f"{k:<{width}}  {v}")


def _fmt_pct(x: Any) -> str:
    if isinstance(x, (int, float)):
        return f"{x * 100:+.2f}%"
    return str(x)


# ---------------------------------------------------------------------------
# expert add
# ---------------------------------------------------------------------------


def cmd_expert_add(args: argparse.Namespace) -> int:
    try:
        result = ing.add_expert(
            args.artifact,
            base=args.base,
            domain=args.domain,
            owner=args.owner,
            home=args.home,
            opt_in=True if args.opt_in else None,
            rank=args.rank,
            alpha=args.alpha,
            steps=args.steps,
            lr=args.lr,
            weight_decay=args.weight_decay,
            seed=args.seed,
            arm=args.arm,
            parent=args.parent,
            promote=not args.no_promote,
            slot=args.slot,
            max_drift=args.max_drift,
        )
    except ing.IngestError as exc:
        err: Dict[str, Any] = {"ok": False, "error": type(exc).__name__, "message": str(exc)}
        if isinstance(exc, ing.EvalGateFailed) and exc.report:
            err["eval_report"] = exc.report
        if getattr(args, "json", False):
            _print_json(err)
        else:
            print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
            if isinstance(exc, ing.EvalGateFailed) and exc.report:
                gates = exc.report.get("gates", {})
                print(f"gates: {gates}", file=sys.stderr)
        return 1

    payload = {
        "ok": True,
        "expert_id": result["expert_id"],
        "domain": result["domain"],
        "base_hash": result["base_hash"],
        "adapter_hash": result["adapter_hash"],
        "manifest_hash": result["manifest_hash"],
        "promoted": result["promoted"],
        "promotion_slot": result["promotion_slot"],
        "job_id": result["job_id"],
        "job_status": result["job"]["status"],
        "stages": [
            {"stage": s["stage"], "ok": s["ok"], "ms": s["ms"]} for s in result["stages"]
        ],
        "eval": {
            "passed": result["eval_report"].get("passed"),
            "gates": result["eval_report"].get("gates"),
            "held_out": result["eval_report"].get("held_out"),
            "canary": result["eval_report"].get("canary"),
            "drift": result["eval_report"].get("drift"),
        },
        "verify": result["verify"],
        "train": result["train"],
        "fingerprint": {
            "method": result["manifest"].get("fingerprint", {}).get("method"),
            "hash": result["manifest"].get("fingerprint", {}).get("hash"),
        },
        "stored_home": str(ing.SwarmStore(args.home).home),
    }
    if args.json:
        _print_json(payload)
        return 0

    ev = payload["eval"]
    ho = ev.get("held_out") or {}
    can = ev.get("canary") or {}
    drift = ev.get("drift") or {}
    pairs = [
        ("expert", payload["expert_id"]),
        ("domain", payload["domain"]),
        ("base", payload["base_hash"][:16] + "…"),
        ("adapter", payload["adapter_hash"][:16] + "…"),
        ("manifest", payload["manifest_hash"][:16] + "…"),
        (
            "promotion",
            f"slot {payload['promotion_slot']} (mock finalized)"
            if payload["promoted"]
            else "staged (not promoted)",
        ),
        (
            "stages",
            " -> ".join(
                f"{s['stage']}{'✓' if s['ok'] else '✗'}" for s in payload["stages"]
            ),
        ),
        (
            "verify",
            (
                f"kept {result['verify'].get('kept')} of {result['verify'].get('input')} rows "
                f"(unverified={result['verify'].get('dropped_unverified', 0)}, "
                f"failed={result['verify'].get('dropped_failed_verification', 0)}, "
                f"paid-but-wrong dropped={result['verify'].get('paid_but_wrong_dropped', 0)})"
            )
            if result["verify"].get("kept") is not None
            else "n/a (pre-trained adapter)",
        ),
    ]
    if ho and not ho.get("skipped"):
        pairs.append(("held-out loss", f"{ho['base_loss']:.4f} -> {ho['adapter_loss']:.4f} ({_fmt_pct(ho['relative_change'])})"))
    pairs.append(("canary drift", f"{_fmt_pct(can.get('signed_drift'))} (gate <2% abs)"))
    pairs.append(("existing-expert drift", f"{_fmt_pct(drift.get('signed_drift'))} (gate {drift.get('threshold', 0.02) * 100:.0f}%)"))
    pairs.append(("gates", "ALL PASS" if ev.get("passed") else "FAILED"))
    pairs.append(("fingerprint", payload["fingerprint"]["method"]))
    _kv(pairs)
    return 0


# ---------------------------------------------------------------------------
# expert status / pull / promote / list
# ---------------------------------------------------------------------------


def cmd_expert_status(args: argparse.Namespace) -> int:
    st = ing.expert_status(args.expert_id, home=args.home)
    if args.json:
        _print_json(st)
        return 0 if st.get("found") else 1
    if not st.get("found"):
        print(f"error: {st.get('error', 'not found')}", file=sys.stderr)
        return 1
    promo = st.get("promotion") or {}
    ev = st.get("eval") or {}
    ho = ev.get("held_out") or {}
    pairs = [
        ("expert", st["expert_id"]),
        ("domain", st["domain"]),
        ("owner", st["owner"]),
        ("base", st["base_hash"]),
        ("adapter", st["adapter_hash"]),
        ("manifest", st["manifest_hash"]),
        ("signature", f"valid={st['signature']['verified']} key={st['signature']['key'][:16]}… mock={st['signature']['mock']}"),
        ("promotion", f"{promo.get('status')} slot={promo.get('slot')} finalized={promo.get('finalized')} finality={promo.get('finality')}"),
        ("active for domain", st["is_active"]),
        ("parent", st.get("parent")),
        ("lineage", " -> ".join(st.get("lineage") or []) or "(root)"),
        ("gates", ev.get("gates")),
        ("fingerprint", f"{st['fingerprint']['method']} {str(st['fingerprint']['hash'])[:16]}…"),
    ]
    if ho and not ho.get("skipped"):
        pairs.append(("held-out loss", f"{ho['base_loss']:.4f} -> {ho['adapter_loss']:.4f} ({_fmt_pct(ho['relative_change'])})"))
    if ev.get("canary"):
        pairs.append(("canary drift", _fmt_pct(ev["canary"].get("signed_drift"))))
    if ev.get("drift"):
        pairs.append(("drift", _fmt_pct(ev["drift"].get("signed_drift"))))
    _kv(pairs)
    return 0


def cmd_expert_pull(args: argparse.Namespace) -> int:
    try:
        receipt = ing.pull_expert(args.expert_id, slot=args.slot, home=args.home)
    except ing.IngestError as exc:
        err = {"ok": False, "error": type(exc).__name__, "message": str(exc)}
        if args.json:
            _print_json(err)
        else:
            print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if args.json:
        _print_json(receipt)
        return 0
    _kv(
        [
            ("expert", receipt["expert_id"]),
            ("domain", receipt["domain"]),
            ("manifest", receipt["manifest_hash"]),
            ("adapter", receipt["adapter_hash"]),
            ("promotion slot", receipt["promotion_slot"]),
            ("slot checked", receipt["slot_checked"]),
            ("signature verified", receipt["manifest_signature_verified"]),
            ("adapter hash verified", receipt["adapter_hash_verified"]),
            ("pulled dir", receipt["pulled_dir"]),
            ("bytes", f"manifest={receipt['bytes']['manifest']} adapter={receipt['bytes']['adapter']}"),
        ]
    )
    return 0


def cmd_expert_promote(args: argparse.Namespace) -> int:
    try:
        res = ing.promote_expert(args.expert_id, slot=args.slot, home=args.home)
    except ing.IngestError as exc:
        err = {"ok": False, "error": type(exc).__name__, "message": str(exc)}
        if args.json:
            _print_json(err)
        else:
            print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if args.json:
        _print_json(res)
        return 0
    _kv(
        [
            ("expert", res["expert_id"]),
            ("domain", res["domain"]),
            ("manifest", res["manifest_hash"]),
            ("slot", res["promotion"]["slot"]),
            ("status", res["promotion"]["status"]),
            ("signature verified", res["signature_verified"]),
        ]
    )
    return 0


def cmd_expert_list(args: argparse.Namespace) -> int:
    store = ing.SwarmStore(args.home)
    rows = store.list_experts(domain=args.domain)
    if args.json:
        _print_json({"ok": True, "experts": rows})
        return 0
    if not rows:
        print("no experts")
        return 0
    for r in rows:
        print(
            f"{r['expert_id']}  domain={r['domain']}  status={r.get('status')}  "
            f"slot={r.get('promotion_slot')}  adapter={str(r.get('adapter_hash'))[:16]}…"
        )
    return 0


# ---------------------------------------------------------------------------
# capture sign / verify (mock signed verified capture slice)
# ---------------------------------------------------------------------------


def cmd_capture_sign(args: argparse.Namespace) -> int:
    try:
        path = Path(args.input)
        if path.suffix.lower() == ".jsonl":
            meta, rows = ing._parse_jsonl_lines(path)
        else:
            obj = json.loads(path.read_text())
            meta = obj if isinstance(obj, dict) else {}
            rows = obj.get("examples", obj) if not isinstance(obj, list) else obj
        examples = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            ex = {k: v for k, v in r.items() if k not in ("_meta",)}
            if "verification" not in ex:
                ex["verification"] = {"passed": False, "reason": "not verified"}
            examples.append(ex)
        base = args.base or (meta or {}).get("base_hash")
        if not base:
            raise ing.SchemaError("--base or meta.base_hash is required")
        slice_obj = ing.sign_capture_slice(
            examples, base_hash=base, opt_in=not args.opt_out, signer=args.signer
        )
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(slice_obj, indent=2, sort_keys=True))
        info = {
            "ok": True,
            "output": str(out),
            "base_hash": base,
            "examples": len(examples),
            "verified_examples": sum(
                1 for e in examples if isinstance(e.get("verification"), dict) and e["verification"].get("passed") is True
            ),
            "signature_key": slice_obj["signature"]["key"],
            "mock": True,
        }
        if args.json:
            _print_json(info)
        else:
            _kv(list(info.items()))
        return 0
    except (ing.IngestError, OSError, json.JSONDecodeError) as exc:
        if args.json:
            _print_json({"ok": False, "error": type(exc).__name__, "message": str(exc)})
        else:
            print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


def cmd_capture_verify(args: argparse.Namespace) -> int:
    try:
        obj = json.loads(Path(args.slice).read_text())
        ing.verify_capture_slice(obj)
        out = {
            "ok": True,
            "verified": True,
            "kind": obj.get("kind"),
            "base_hash": obj.get("base_hash"),
            "opt_in": obj.get("opt_in"),
            "signer": obj.get("signer"),
            "examples": len(obj.get("examples", [])),
            "signature_key": obj.get("signature", {}).get("key"),
        }
        if args.json:
            _print_json(out)
        else:
            _kv(list(out.items()))
        return 0
    except (ing.IngestError, OSError, json.JSONDecodeError) as exc:
        if args.json:
            _print_json({"ok": False, "verified": False, "error": type(exc).__name__, "message": str(exc)})
        else:
            print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def _add_home(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--home",
        default=argparse.SUPPRESS,
        help=f"swarm state dir (default: ${ing.SWARM_HOME_ENV} or ./.holo_swarm)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="holo",
        description="HoloIO Swarm CLI — one artifact in, one gated expert out.",
    )
    parser.add_argument("--home", default=None, help="swarm state dir")
    sub = parser.add_subparsers(dest="group", required=True)

    expert = sub.add_parser("expert", help="expert lifecycle")
    esub = expert.add_subparsers(dest="action", required=True)

    add = esub.add_parser("add", help="ingest an artifact and emit a gated expert")
    add.add_argument("artifact", help="jsonl | capture slice json | lora npz/json | full-ft diff")
    add.add_argument("--base", default=None, help="pool base_hash (must match artifact)")
    add.add_argument("--domain", required=True, help="expert domain, e.g. solana-idl")
    add.add_argument("--owner", default="did:holo:dev")
    add.add_argument("--opt-in", action="store_true", help="mark jsonl dataset opted in")
    add.add_argument("--rank", type=int, default=ing.LORA_DEFAULTS["rank"])
    add.add_argument("--alpha", type=float, default=None)
    add.add_argument("--steps", type=int, default=ing.LORA_DEFAULTS["steps"])
    add.add_argument("--lr", type=float, default=ing.LORA_DEFAULTS["lr"])
    add.add_argument("--weight-decay", type=float, default=ing.LORA_DEFAULTS["weight_decay"])
    add.add_argument("--seed", type=int, default=ing.LORA_DEFAULTS["seed"])
    add.add_argument("--arm", default="lora", choices=["lora", "hera"])
    add.add_argument("--parent", default=None)
    add.add_argument("--no-promote", action="store_true", help="leave manifest staged")
    add.add_argument("--slot", type=int, default=None, help="explicit mock finalized slot")
    add.add_argument("--max-drift", type=float, default=ing.MAX_DRIFT)
    add.add_argument("--json", action="store_true")
    _add_home(add)
    add.set_defaults(func=cmd_expert_add)

    status = esub.add_parser("status", help="expert status")
    status.add_argument("expert_id")
    status.add_argument("--json", action="store_true")
    _add_home(status)
    status.set_defaults(func=cmd_expert_status)

    pull = esub.add_parser("pull", help="pull promoted manifest + adapter into local cache")
    pull.add_argument("expert_id")
    pull.add_argument("--slot", type=int, default=None, help="only allow manifests eligible at this slot")
    pull.add_argument("--json", action="store_true")
    _add_home(pull)
    pull.set_defaults(func=cmd_expert_pull)

    promote = esub.add_parser("promote", help="promote a staged manifest at a mock finalized slot")
    promote.add_argument("expert_id")
    promote.add_argument("--slot", type=int, default=None)
    promote.add_argument("--json", action="store_true")
    _add_home(promote)
    promote.set_defaults(func=cmd_expert_promote)

    lst = esub.add_parser("list", help="list experts")
    lst.add_argument("--domain", default=None)
    lst.add_argument("--json", action="store_true")
    _add_home(lst)
    lst.set_defaults(func=cmd_expert_list)

    capture = sub.add_parser("capture", help="mock signed capture slices")
    csub = capture.add_subparsers(dest="action", required=True)

    csign = csub.add_parser("sign", help="sign verified examples into a capture slice")
    csign.add_argument("output")
    csign.add_argument("--input", required=True)
    csign.add_argument("--base", default=None)
    csign.add_argument("--signer", default="did:holo:mock-verifier")
    csign.add_argument("--opt-out", action="store_true")
    csign.add_argument("--json", action="store_true")
    _add_home(csign)
    csign.set_defaults(func=cmd_capture_sign)

    cver = csub.add_parser("verify", help="verify a capture slice")
    cver.add_argument("slice")
    cver.add_argument("--json", action="store_true")
    _add_home(cver)
    cver.set_defaults(func=cmd_capture_verify)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "home") or args.home is None:
        args.home = None
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
