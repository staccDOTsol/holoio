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
import urllib.request
import urllib.error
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
# Live graph / chat / Arrow route / realtime pricing verbs
# ---------------------------------------------------------------------------

def _http_json(url: str, body: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None, timeout: float = 30.0) -> Any:
    h = {"User-Agent": "holo-cli/1", "Accept": "application/json"}
    if headers:
        h.update(headers)
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def cmd_graph_models(args: argparse.Namespace) -> int:
    url = args.registry.rstrip("/") + "/v1/models"
    try:
        d = _http_json(url)
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    data = d.get("data") or []
    if args.json:
        _print_json(d)
        return 0
    man = d.get("manifest") or {}
    counts: Dict[str, int] = {}
    for m in data:
        dom = str(m.get("domain") or "unknown")
        counts[dom] = counts.get(dom, 0) + 1
    _kv([("registry", args.registry), ("models", str(len(data))), ("dynamic", str(man.get("dynamic"))),
         ("manifest_sha256", str(man.get("sha256") or "")[:16]), ("specialists", str(sum(v for k, v in counts.items() if k.startswith("specialist:")))),
         ("domains", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())[:12]))])
    for m in data[: args.limit]:
        print(f"  {m.get('id')}  domain={m.get('domain')}  endpoint={m.get('endpoint')}")
    return 0


def cmd_graph_route(args: argparse.Namespace) -> int:
    url = args.pod.rstrip("/") + "/route"
    try:
        d = _http_json(url, {"prompt": args.prompt, "top_k": args.top_k})
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if args.json:
        _print_json(d)
        return 0
    _kv([("chosen", str(d.get("chosen"))), ("method", str(d.get("method"))), ("gks", str(d.get("gks"))),
         ("modules_used", str(d.get("modules_used"))), ("gated", ", ".join(d.get("gated") or []))])
    for eid, sc in list((d.get("scores") or {}).items())[: args.top_k]:
        print(f"  {eid}: {sc}")
    return 0


def cmd_graph_chat(args: argparse.Namespace) -> int:
    endpoint = args.endpoint or "https://aichat.fyi/v1/chat/completions"
    headers = {}
    if args.key:
        headers["X-Holosol-Session"] = args.key
    body = {"model": args.model, "messages": [{"role": "user", "content": args.prompt}], "stream": False}
    if args.max_tokens:
        body["max_tokens"] = args.max_tokens
    try:
        d = _http_json(endpoint, body, headers=headers, timeout=args.timeout)
    except urllib.error.HTTPError as e:
        print(f"http {e.code}: {e.read().decode('utf-8', 'replace')[:400]}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if args.json:
        _print_json(d)
        return 0
    msg = (((d.get("choices") or [{}])[0]).get("message") or {})
    print(msg.get("content") or msg.get("reasoning_content") or "")
    return 0


def cmd_price_quote(args: argparse.Namespace) -> int:
    from swarm.realtime_pricing import RateScope, ScopedPricingProfile, pricing_trace, scoped_use
    profile = ScopedPricingProfile(
        floor_micro_usd=args.floor_micro_usd, base_micro_usd=args.base_micro_usd,
        ceiling_micro_usd=args.ceiling_micro_usd,
        scopes={
            "global": RateScope(args.global_bump_bps, args.global_half_life),
            "base": RateScope(args.base_bump_bps, args.base_half_life),
            "variant": RateScope(args.variant_bump_bps, args.variant_half_life),
            "node": RateScope(args.node_bump_bps, args.node_half_life),
        },
    )
    ev: Dict[str, Any] = {}
    scopes_used = ["global", "base", "variant", "node"]
    for i in range(args.uses):
        ev = scoped_use(ev, scopes_used, 0)
    tr = pricing_trace(profile, args.base_micro_usd, ev, args.age)
    if args.json:
        _print_json(tr)
    else:
        _kv([("price_micro_usd", str(tr["price_micro_usd"])), ("raw_micro_usd", str(tr["raw_price_micro_usd"])),
             ("base_micro_usd", str(tr["base_micro_usd"])), ("age_s", str(args.age)), ("uses", str(args.uses)),
             ("surges_bps", ", ".join(f"{k}={v['surge_bps']}" for k, v in tr["scopes"].items()))])
    return 0


def cmd_price_live(args: argparse.Namespace) -> int:
    try:
        d = _http_json(args.registry.rstrip("/") + "/holoio/v1/pricing")
    except Exception as e:
        print(f"error: {e}", file=sys.stderr); return 1
    if args.json:
        _print_json(d); return 0
    _kv([("service", str(d.get("service"))), ("mode", str(d.get("mode"))), ("events", str(d.get("paid_obligation_events"))), ("live_billing", str(d.get("live_billing")))])
    for m, v in (d.get("models") or {}).items():
        print(f"  {m:28s} {v.get('effective_price_micro_usd')} micro-USD  {v.get('credits_equiv')} cr  surges={v.get('surges_bps')}")
    return 0


def cmd_price_simulate(args: argparse.Namespace) -> int:
    import subprocess
    script = Path(__file__).resolve().parent.parent / "scripts" / "realtime_pricing_sim.py"
    if script.exists():
        return subprocess.call([sys.executable, str(script)])
    print("script not found", file=sys.stderr)
    return 1


# ---------------------------------------------------------------------------
# Cairn coordination tools (qwg/cairn/1 signed + PoW posts)
# ---------------------------------------------------------------------------

def _hex64_or_hash(value: str) -> str:
    from swarm import graph_bus as gb
    v = str(value or "")
    return v if gb.is_hex64(v) else gb.content_hash(v)


def cmd_cairn_keygen(args: argparse.Namespace) -> int:
    import secrets
    from swarm import graph_bus as gb
    seed = args.seed or secrets.token_hex(32)
    kp = gb.key_from_seed(seed, args.name)
    out = {"name": args.name, "seed": seed, "pubkey_hex": kp.pubkey_hex}
    if args.json:
        _print_json(out)
    else:
        _kv(list(out.items()))
    return 0


def cmd_cairn_post(args: argparse.Namespace) -> int:
    from swarm import graph_bus as gb
    kp = gb.key_from_seed(args.seed, args.name)
    task = _hex64_or_hash(args.task)
    prev = ("0" * 64) if args.prev in ("", "genesis", None) else _hex64_or_hash(args.prev)
    body = _hex64_or_hash(args.body)
    score = None
    if args.score_value is not None:
        score = {"value": float(args.score_value), "eval_set": _hex64_or_hash(args.eval_set or "eval")}
    cairn = gb.make_cairn(args.kind, task=task, prev=prev, slot=int(args.slot), body=body,
                          lease=args.lease if args.kind == "claim" else None, score=score)
    text = gb.canonical_json(cairn).decode("utf-8")
    post = gb.make_post(text, kp, int(args.bits))
    out = {"schema": gb.SCHEMA, "kind": args.kind, "cairn": cairn, "post": post,
           "cairn_hash": gb.cairn_hash(cairn, kp.pubkey_hex), "post_hash": gb.post_hash(post),
           "pow_bits_required": int(args.bits), "author": kp.pubkey_hex}
    if args.out:
        Path(args.out).write_text(json.dumps(out, indent=1, sort_keys=True))
    if args.json or not args.out:
        _print_json(out)
    return 0


def cmd_cairn_verify(args: argparse.Namespace) -> int:
    from swarm import graph_bus as gb
    raw = Path(args.post).read_text() if args.post and args.post != "-" else sys.stdin.read()
    try:
        obj = json.loads(raw)
        post = obj.get("post", obj)
        post = gb.verify_post(post, int(args.bits))
        cairn = json.loads(post["text"])
        prefix = gb.pow_prefix(post["text"], post["author"], post["sig"])
        out = {"ok": True, "kind": cairn.get("kind"), "author": post["author"], "hash": gb.cairn_hash(cairn, post["author"]), "post_hash": gb.post_hash(post), "pow_bits": gb.leading_zero_bits(gb.pow_digest(prefix, post["nonce"]))}
    except Exception as e:
        out = {"ok": False, "error": type(e).__name__ + ": " + str(e)}
        if args.json:
            _print_json(out)
        else:
            print(f"invalid: {out['error']}", file=sys.stderr)
        return 1
    if args.json:
        _print_json(out)
    else:
        _kv([(k, str(v)) for k, v in out.items()])
    return 0


def cmd_cairn_anchor(args: argparse.Namespace) -> int:
    import hashlib
    from swarm import graph_bus as gb
    hashes = []
    for f in args.posts:
        obj = json.loads(Path(f).read_text())
        post = obj.get("post", obj)
        gb.verify_post(post, int(args.bits))
        hashes.append(gb.post_hash(post))
    leaves = ["sha256:" + h for h in hashes]
    root = hashlib.sha256(("".join(sorted(leaves)) + ":" + gb.SCHEMA).encode()).hexdigest()
    out = {"schema": "holoio/cairn-anchor/1", "posts": len(hashes), "post_hashes": hashes,
           "merkle_root": root, "anchor_window_slots": args.window_slots,
           "note": "merkle root of signed qwg/cairn/1 posts; anchor via Solana memo for finality"}
    if args.json:
        _print_json(out)
    else:
        _kv([("posts", str(out["posts"])), ("merkle_root", root), ("window_slots", str(args.window_slots))])
    return 0


def cmd_cairn_submit(args: argparse.Namespace) -> int:
    raw = Path(args.post).read_text() if args.post and args.post != "-" else sys.stdin.read()
    body = json.loads(raw)
    try:
        d = _http_json(args.api.rstrip("/") + "/holoio/v1/cairns", body)
    except Exception as e:
        print(f"error: {e}", file=sys.stderr); return 1
    if args.json:
        _print_json(d)
    else:
        _kv([("ok", str(d.get("ok"))), ("verified", str(d.get("verified"))), ("kind", str(d.get("kind"))),
             ("post_hash", str(d.get("post_hash"))), ("post_count", str(d.get("post_count")))])
        ts = d.get("task_state") or {}
        _kv([("task", str(ts.get("task"))), ("status", str(ts.get("status"))), ("verifies", str(ts.get("verifies"))),
             ("canonical", str(ts.get("canonical")))])
    return 0 if d.get("ok") else 1


def cmd_cairn_state(args: argparse.Namespace) -> int:
    try:
        d = _http_json(args.api.rstrip("/") + "/holoio/v1/cairns/state")
    except Exception as e:
        print(f"error: {e}", file=sys.stderr); return 1
    if args.json:
        _print_json(d); return 0
    _kv([("tasks", str(d.get("task_count"))), ("posts", str(d.get("post_count"))), ("canonical", str(d.get("canonical")))])
    for tid, t in (d.get("tasks") or {}).items():
        print(f"  {tid[:16]} status={t.get('status')} claims={t.get('claims')} results={t.get('results')} verifies={t.get('verifies')} retracts={t.get('retracts')}")
    return 0


def cmd_cairn_engine(args: argparse.Namespace) -> int:
    from swarm import sdk as S
    api = args.api
    try:
        if args.action == "projects":
            d = S.cairn_engine_projects(api)
        elif args.action == "show":
            d = S.cairn_engine_project(args.id, api)
        elif args.action == "create":
            d = S.cairn_engine_create_project(args.title, args.origin, args.goal, api)
        elif args.action == "hint":
            d = S.cairn_engine_add_hint(args.id, args.content, args.creator, api)
        elif args.action == "intent":
            d = S.cairn_engine_add_intent(args.id, args.from_ids.split(","), args.description, args.creator, args.worker, api)
        elif args.action == "export":
            d = S.cairn_engine_export(args.id, api)
        else:
            raise ValueError("unknown action")
    except Exception as e:
        print(f"error: {e}", file=sys.stderr); return 1
    if args.json or isinstance(d, str):
        print(d if isinstance(d, str) else json.dumps(d, indent=2, sort_keys=True))
    else:
        _print_json(d)
    return 0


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

    graph = sub.add_parser("graph", help="live HoloWire graph models, Arrow route, chat")
    gsub = graph.add_subparsers(dest="action", required=True)
    gm = gsub.add_parser("models", help="list live graph-discovered models")
    gm.add_argument("--registry", default="https://rpc.holosol.xyz")
    gm.add_argument("--limit", type=int, default=40)
    gm.add_argument("--json", action="store_true")
    gm.set_defaults(func=cmd_graph_models)
    gr = gsub.add_parser("route", help="Arrow route a prompt on a live serve worker")
    gr.add_argument("--pod", default="https://n3vx92vid6irhx-19123.proxy.runpod.net")
    gr.add_argument("--prompt", required=True)
    gr.add_argument("--top-k", type=int, default=3)
    gr.add_argument("--json", action="store_true")
    gr.set_defaults(func=cmd_graph_route)
    gc = gsub.add_parser("chat", help="chat with a graph-discovered chat model through aichat.fyi")
    gc.add_argument("--prompt", required=True)
    gc.add_argument("--model", default="holowire-qwen4-35b-a3b")
    gc.add_argument("--key", default=None, help="Holosol prepaid key (2 credits per reply)")
    gc.add_argument("--endpoint", default=None)
    gc.add_argument("--max-tokens", type=int, default=None)
    gc.add_argument("--timeout", type=float, default=60.0)
    gc.add_argument("--json", action="store_true")
    gc.set_defaults(func=cmd_graph_chat)

    price = sub.add_parser("price", help="realtime bonding-curve charges (global/base/variant/node)")
    psub = price.add_subparsers(dest="action", required=True)
    pq = psub.add_parser("quote", help="quote effective price from scoped surge curves")
    pq.add_argument("--base-micro-usd", type=int, default=1000)
    pq.add_argument("--floor-micro-usd", type=int, default=100)
    pq.add_argument("--ceiling-micro-usd", type=int, default=50000)
    pq.add_argument("--global-bump-bps", type=int, default=50)
    pq.add_argument("--base-bump-bps", type=int, default=100)
    pq.add_argument("--variant-bump-bps", type=int, default=300)
    pq.add_argument("--node-bump-bps", type=int, default=700)
    pq.add_argument("--global-half-life", type=int, default=180)
    pq.add_argument("--base-half-life", type=int, default=120)
    pq.add_argument("--variant-half-life", type=int, default=60)
    pq.add_argument("--node-half-life", type=int, default=30)
    pq.add_argument("--uses", type=int, default=1)
    pq.add_argument("--age", type=int, default=0)
    pq.add_argument("--json", action="store_true")
    pq.set_defaults(func=cmd_price_quote)
    ps = psub.add_parser("simulate", help="run scoped realtime pricing simulation")
    ps.set_defaults(func=cmd_price_simulate)
    pl = psub.add_parser("live", help="fetch live scoped bonding-curve quotes from registry")
    pl.add_argument("--registry", default="https://rpc.holosol.xyz")
    pl.add_argument("--json", action="store_true")
    pl.set_defaults(func=cmd_price_live)

    cairn = sub.add_parser("cairn", help="qwg/cairn/1 signed+PoW coordination tools")
    csub = cairn.add_subparsers(dest="action", required=True)
    ck = csub.add_parser("keygen", help="derive/generate Ed25519 keypair for cairn posting")
    ck.add_argument("--seed", default=None)
    ck.add_argument("--name", default="key")
    ck.add_argument("--json", action="store_true")
    ck.set_defaults(func=cmd_cairn_keygen)
    cp = csub.add_parser("post", help="build, sign and mine a qwg/cairn/1 post")
    cp.add_argument("--seed", required=True)
    cp.add_argument("--name", default="key")
    cp.add_argument("--kind", required=True, choices=["claim", "result", "verify", "handoff", "retract", "bond"])
    cp.add_argument("--task", default="task")
    cp.add_argument("--prev", default="genesis")
    cp.add_argument("--slot", type=int, default=0)
    cp.add_argument("--body", default="body")
    cp.add_argument("--lease", type=int, default=None)
    cp.add_argument("--score-value", type=float, default=None)
    cp.add_argument("--eval-set", default=None)
    cp.add_argument("--bits", type=int, default=8)
    cp.add_argument("--out", default=None)
    cp.add_argument("--json", action="store_true")
    cp.set_defaults(func=cmd_cairn_post)
    cv = csub.add_parser("verify", help="verify envelope, Ed25519 signature, schema and PoW")
    cv.add_argument("--post", default="-")
    cv.add_argument("--bits", type=int, default=8)
    cv.add_argument("--json", action="store_true")
    cv.set_defaults(func=cmd_cairn_verify)
    ca = csub.add_parser("anchor", help="compute merkle root over verified cairn posts")
    ca.add_argument("posts", nargs="+")
    ca.add_argument("--bits", type=int, default=8)
    ca.add_argument("--window-slots", type=int, default=150)
    ca.add_argument("--json", action="store_true")
    ca.set_defaults(func=cmd_cairn_anchor)
    cs = csub.add_parser("submit", help="submit signed post to live cairn API (API verifies+derives state)")
    cs.add_argument("--api", default="https://rpc.holosol.xyz")
    cs.add_argument("--post", default="-")
    cs.add_argument("--json", action="store_true")
    cs.set_defaults(func=cmd_cairn_submit)
    cst = csub.add_parser("state", help="fetch API-derived cairn task state")
    cst.add_argument("--api", default="https://rpc.holosol.xyz")
    cst.add_argument("--json", action="store_true")
    cst.set_defaults(func=cmd_cairn_state)

    ce = csub.add_parser("engine", help="staccDOTsol/cairn fact-graph engine API (projects/facts/intents/hints)")
    ce.add_argument("action", choices=["projects", "show", "create", "hint", "intent", "export"])
    ce.add_argument("id", nargs="?", default=None)
    ce.add_argument("--api", default="https://rpc.holosol.xyz/cairn")
    ce.add_argument("--title", default=None)
    ce.add_argument("--origin", default=None)
    ce.add_argument("--goal", default=None)
    ce.add_argument("--content", default=None)
    ce.add_argument("--description", default=None)
    ce.add_argument("--from-ids", default="origin")
    ce.add_argument("--creator", default="holo-cli")
    ce.add_argument("--worker", default=None)
    ce.add_argument("--json", action="store_true")
    ce.set_defaults(func=cmd_cairn_engine)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "home") or args.home is None:
        args.home = None
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
