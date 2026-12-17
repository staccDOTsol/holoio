"""SPEC v0.29 model-ladder helpers: config/params, fresh-seed rule, exact replay rule, Cherry budget cap."""
from __future__ import annotations
import json

def load_config(path="configs/holoio3.json"):
    return json.loads(open(path).read())

def param_count(cfg: dict) -> int:
    V=cfg["vocab_size"]; D=cfg["dim"]; L=cfg["n_layers"]; H=cfg["n_heads"]; KV=cfg["n_kv_heads"]; F=cfg["ff_dim"]
    hd=D//H
    attn = D*(H*hd) + 2*D*(KV*hd) + D*(H*hd)
    ffn = 3*D*F
    norms = 2*D
    return V*D + V*D + D + L*(attn+ffn+norms)

def validate_fresh_seed(seed: int, cfg: dict) -> None:
    if seed in set(cfg.get("used_seeds_forbidden", [])):
        raise ValueError(f"seed {seed} was used in training/tuning; fresh seed required")
    if cfg.get("fresh_eval_seed") is not None and seed != cfg["fresh_eval_seed"]:
        raise ValueError(f"seed {seed} != configured fresh_eval_seed {cfg['fresh_eval_seed']}")

def beats_previous(overall: float, previous: float) -> bool:
    return float(overall) > float(previous)

def replay_verdict(runs: list[dict], families=("apple_metal","amd_vulkan")) -> dict:
    """Each run: {case, family, member, event:'ok'|'timeout', sha256}. Transport timeout may retry same case;
    counts only if retry returns identical bytes. A returned output that differs fails the rung."""
    by = {}
    for r in runs:
        by.setdefault((r["case"], r["family"]), []).append(r)
    cases = sorted({r["case"] for r in runs}); issues=[]; decided={}
    for case in cases:
        shas_by_family={}
        for fam in families:
            attempts=by.get((case,fam),[])
            oks=[a for a in attempts if a.get("event")=="ok"]
            if not oks:
                issues.append(f"{case}:{fam}:no returned output"); continue
            vals={a["sha256"] for a in oks}
            if len(vals)!=1:
                issues.append(f"{case}:{fam}:returned outputs differ"); continue
            shas_by_family[fam]=next(iter(vals))
        if len(shas_by_family)==len(families):
            if len(set(shas_by_family.values()))!=1:
                issues.append(f"{case}:families differ {shas_by_family}")
            else:
                decided[case]=next(iter(shas_by_family.values()))
    ok = not issues and len(decided)==len(cases)
    return {"ok": ok, "cases": decided, "issues": issues, "families": list(families)}

def budget_cap(balance_eur: float, live_hourly_eur: float, days: int = 30) -> dict:
    reserve = float(live_hourly_eur) * 24.0 * days
    half = float(balance_eur) / 2.0
    cap = min(half, float(balance_eur) - reserve)
    return {"balance_eur": round(float(balance_eur),2), "live_reserve_eur": round(reserve,2),
            "half_balance_eur": round(half,2), "cap_eur": round(max(0.0,cap),2)}

def enforce_budget(current_spend_eur: float, hours: float, hourly_eur: float, balance_eur: float, live_hourly_eur: float) -> dict:
    b = budget_cap(balance_eur, live_hourly_eur)
    cost = float(hours) * float(hourly_eur)
    total = float(current_spend_eur) + cost
    allowed = total <= b["cap_eur"] + 1e-9
    return {"allowed": allowed, "current_spend_eur": round(current_spend_eur,2), "proposed_cost_eur": round(cost,2),
            "new_total_eur": round(total,2), "cap_eur": b["cap_eur"],
            "reason": "ok" if allowed else f"would pass cap {b['cap_eur']} EUR (total {round(total,2)})"}

def publish_ok(evidence: dict, cfg: dict) -> dict:
    checks = {
        "fresh_seed_valid": evidence.get("fresh_seed") == cfg.get("fresh_eval_seed") and evidence.get("fresh_seed") not in set(cfg.get("used_seeds_forbidden", [])),
        "beats_previous": beats_previous(evidence.get("overall", 0), cfg["previous_rung"]["overall"]),
        "replay_exact_two_families": bool(evidence.get("replay", {}).get("ok")),
        "served_receipt_model_sha": bool(evidence.get("served_receipt_model_sha")),
        "listed_new_manifest_slot": bool(evidence.get("listed_new_manifest_slot")),
        "pinned_solana_two_witnesses": bool(evidence.get("pinned_two_witnesses")),
        "hf_and_github_pushed": bool(evidence.get("hf_pushed") and evidence.get("github_pushed")),
    }
    return {"ok": all(checks.values()), "checks": checks}
