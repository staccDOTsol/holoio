#!/usr/bin/env python3
"""AC2 live diversity monitoring conformance: /holoio/v1/diversity tracks per-pool semantic diversity vs held-out external docs and matches local recomputation."""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import random
import sys
import time
import urllib.error
import urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
URL = "https://rpc.holosol.xyz/holoio/v1/diversity"
PAD = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731


def fetch(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "holoio-ac2-diversity-conformance/1", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()
    except Exception as e:
        return 0, {}, str(e).encode()


def verify(hdr, raw, pub):
    out = {"ok": False}
    if not hdr or not hdr.startswith("hr1."):
        out["reason"] = "missing or not hr1"
        return out
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        payload = json.loads(base64.urlsafe_b64decode(PAD(pb64)))
        sig = base64.urlsafe_b64decode(PAD(sb64))
        pub.verify(sig, f"hr1.{kid}.{pb64}".encode("ascii"))
        out.update({"ok": True, "kid": kid, "sig_len": len(sig), "sig_ok": True,
                    "body_ok": payload.get("body") == hashlib.sha256(raw).hexdigest(),
                    "slot": payload.get("slot"), "f": payload.get("f"), "payload": payload})
    except Exception as e:
        out["reason"] = f"{type(e).__name__}: {str(e)[:120]}"
    return out


def local_recompute():
    import train_hfindex_specialists as T
    from swarm import diversity as D
    snap = json.loads((ROOT / "results" / "diversity_external_snapshot.json").read_text())
    external = [str(t) for rec in snap["sets"].values() for t in (rec.get("texts") or [])]
    ext_stats = D.measure_pool(external, external)
    pools = {}
    def build(pool_id, seeds, per):
        texts = []
        for seed in seeds:
            for cat in T.CATEGORIES:
                rng = random.Random(seed + (sum(map(ord, cat)) * 1009))
                for _ in range(per):
                    p, a = T.gen_example(rng, cat)
                    texts.append(str(p) + " " + str(a))
        m = D.measure_pool(texts, external)
        ok, reason = D.should_train(m, ext_stats, D.DEFAULT_THRESHOLDS)
        return {"n": len(texts), "metrics": m, "should_train": bool(ok), "reason": reason}
    pools["qwen3.5-0.8b-specialists"] = build("qwen3.5-0.8b-specialists", [8401, 8402, 8403], 4)
    pools["qwen4-35b-a3b-specialists"] = build("qwen4-35b-a3b-specialists", [8401], 6)
    return snap, external, ext_stats, pools


def main() -> int:
    ev = {"schema": "holoio/ac2-diversity-conformance/1", "generated_unix": int(time.time()), "url": URL, "checks": {}, "details": {}}
    c = ev["checks"]
    pub_hex = json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]
    pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex))
    st, h, raw = fetch(URL)
    rr = verify(h.get("x-holo-receipt"), raw, pub)
    c["diversity_endpoint_http_200_signed_receipt"] = bool(
        st == 200 and rr.get("ok") and rr.get("sig_ok") and rr.get("body_ok") and int(rr.get("slot") or 0) > 0 and rr.get("f") == "holo-f/1"
    )
    try:
        j = json.loads(raw) if st == 200 else {}
    except Exception:
        j = {}
    ev["details"]["http"] = {"status": st, "bytes": len(raw), "receipt": {k: rr.get(k) for k in ("ok", "kid", "sig_len", "body_ok", "slot", "f", "reason")}}
    c["schema_and_live_monitoring"] = bool(j.get("schema") == "holoio/diversity-monitor/1" and j.get("live_monitoring") is True and j.get("cache_ttl_s", 0) > 0)
    c["external_held_out_sets_present"] = bool((j.get("external") or {}).get("n", 0) >= 100 and len((j.get("external") or {}).get("sets") or {}) >= 3)
    c["market_traffic_not_assumed"] = bool(j.get("market_traffic_assumed") is False and "market traffic" in str(j.get("train_policy") or "").lower())
    req_metric_keys = ("n", "external_n", "mean_pairwise_cosine", "effective_rank", "effective_rank_norm", "semantic_entropy", "duplicate_rate", "bigram_novelty", "trigram_novelty")
    live_pools = {p.get("pool"): p for p in (j.get("pools") or []) if isinstance(p, dict)}
    pools_ok = bool(len(live_pools) >= 2 and all(all(k in (p.get("metrics") or {}) for k in req_metric_keys) and int(p.get("n") or 0) > 0 and isinstance(p.get("should_train"), bool) and p.get("should_train_reason") for p in live_pools.values()))
    c["per_pool_metrics_and_gate_status"] = pools_ok

    snap, external, ext_stats, locals_ = local_recompute()
    comparable = True
    mismatch = []
    for pool_id, lp in locals_.items():
        liv = live_pools.get(pool_id)
        if not liv:
            comparable = False
            mismatch.append(f"missing pool {pool_id}")
            continue
        if int(liv.get("n") or 0) != lp["n"]:
            comparable = False
            mismatch.append(f"{pool_id} n {liv.get('n')} != {lp['n']}")
        if bool(liv.get("should_train")) != bool(lp["should_train"]):
            comparable = False
            mismatch.append(f"{pool_id} should_train mismatch")
        ml = liv.get("metrics") or {}
        for k, v in lp["metrics"].items():
            if isinstance(v, (int, float)):
                if abs(float(ml.get(k, -999)) - float(v)) > 1e-9:
                    comparable = False
                    mismatch.append(f"{pool_id} metric {k} live={ml.get(k)} local={v}")
            elif ml.get(k) != v:
                comparable = False
                mismatch.append(f"{pool_id} metric {k} live={ml.get(k)} local={v}")
    for k, v in ext_stats.items():
        if isinstance(v, (int, float)):
            if abs(float((j.get("external_stats") or {}).get(k, -999)) - float(v)) > 1e-9:
                comparable = False
                mismatch.append(f"external_stats {k} mismatch")
        elif (j.get("external_stats") or {}).get(k) != v:
            comparable = False
            mismatch.append(f"external_stats {k} mismatch")
    if (j.get("external") or {}).get("sha256") != snap.get("sha256"):
        comparable = False
        mismatch.append("external sha256 mismatch")
    c["live_reproducible_locally"] = bool(comparable)
    ev["details"]["external"] = {"n": len(external), "sha256": snap.get("sha256"), "sets": {k: v.get("n") for k, v in snap["sets"].items()}}
    ev["details"]["pools"] = {
        pid: {"n": p.get("n"), "base_model": p.get("base_model"), "should_train": p.get("should_train"),
              "reason": p.get("should_train_reason"), "metrics": p.get("metrics")}
        for pid, p in live_pools.items()
    }
    ev["details"]["all_pools_diverse"] = j.get("all_pools_diverse")
    ev["details"]["blocked_pools"] = j.get("blocked_pools")
    ev["details"]["mismatches"] = mismatch
    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "ac2_diversity_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all_checks_true": ev["all_checks_true"]}, indent=2))
    print(json.dumps({"external": ev["details"]["external"], "all_pools_diverse": ev["details"]["all_pools_diverse"], "blocked_pools": ev["details"]["blocked_pools"],
                      "pools": {k: {"n": v["n"], "should_train": v["should_train"], "reason": v["reason"]} for k, v in ev["details"]["pools"].items()}, "mismatches": mismatch}, indent=1))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
