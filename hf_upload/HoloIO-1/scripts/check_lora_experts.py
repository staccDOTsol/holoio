"""Independent check for results/lora_experts.json and saved LoRA adapters.

Verifies file hashes, adapter-only tensor keys, base_hash/rank metadata, frozen
base integrity, and recomputes base vs adapter held-out exact-match + CE loss
and Arrow fingerprint similarity from the saved weights.

Exit code 0 iff every check passes. Writes results/lora_experts_check.json.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np

from holoio.model import load_checkpoint
from holoio.st import load_file, load_metadata
from swarm.holoio_lora import (
    load_adapter, base_weights_unchanged, sha256_file, adapter_fingerprints,
    fingerprint_similarity, DEFAULT_TARGETS,
)
from scripts.run_lora_experts import (
    DOMAINS, build_domain_examples, eval_suite,
)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--result", default=str(ROOT / "results/lora_experts.json"))
    ap.add_argument("--out", default=str(ROOT / "results/lora_experts_check.json"))
    args = ap.parse_args()

    res = json.load(open(args.result))
    base_path = ROOT / res["base"]["file"]
    checks = []
    failures = []

    def check(name, cond, detail=""):
        checks.append({"check": name, "ok": bool(cond), "detail": detail})
        if not cond:
            failures.append(f"{name}: {detail}")

    # 1. base hash
    base_hash = sha256_file(str(base_path))
    check("base_sha256_matches", base_hash == res["base"]["sha256"],
          f"{base_hash[:16]} vs {res['base']['sha256'][:16]}")

    # 2. adapter files: hashes + adapter-only keys + metadata
    for key in DOMAINS:
        a = res["adapters"][key]
        path = ROOT / a["file"]
        check(f"{key}_file_exists", path.exists(), str(path))
        if not path.exists():
            continue
        h = sha256_file(str(path))
        check(f"{key}_sha256_matches", h == a["sha256"], f"{h[:16]} vs {a['sha256'][:16]}")
        tensors = load_file(str(path))
        bad = [k for k in tensors if not (k.endswith(".lora_a") or k.endswith(".lora_b"))]
        check(f"{key}_adapter_only_tensors", not bad and len(tensors) == 84,
              f"n={len(tensors)} bad={bad[:3]}")
        meta = load_metadata(str(path))
        check(f"{key}_metadata_base_hash", meta.get("base_hash") == base_hash,
              meta.get("base_hash", "")[:16])
        check(f"{key}_metadata_rank",
              int(meta.get("r", -1)) == res["lora_config"]["r"]
              and float(meta.get("alpha", -1)) == res["lora_config"]["alpha"],
              f"r={meta.get('r')} alpha={meta.get('alpha')}")
        check(f"{key}_metadata_targets",
              set(meta.get("targets", "").split(",")) == set(DEFAULT_TARGETS),
              meta.get("targets", ""))
        check(f"{key}_file_bytes", path.stat().st_size == a["bytes"],
              f"{path.stat().st_size} vs {a['bytes']}")
        # rank/ shapes sanity
        Ab = tensors["blocks.0.attn.q_proj.lora_a"]
        Bb = tensors["blocks.0.attn.q_proj.lora_b"]
        check(f"{key}_shapes_rank", Ab.shape[0] == res["lora_config"]["r"]
              and Bb.shape[1] == res["lora_config"]["r"],
              f"A={Ab.shape} B={Bb.shape}")
        # nonzero trained delta
        norms = [float(np.linalg.norm(v)) for k, v in tensors.items() if k.endswith(".lora_b")]
        check(f"{key}_lora_b_trained_nonzero", min(norms) > 1e-8, f"min||B||={min(norms):.3g}")

    # 3. same base + distinct adapters
    da = res["adapters"]["domain_a"]
    db = res["adapters"]["domain_b"]
    check("same_base_two_adapters",
          da["metadata"]["base_hash"] == db["metadata"]["base_hash"] == base_hash)
    check("adapters_distinct_files", da["sha256"] != db["sha256"],
          f"{da['sha256'][:12]} vs {db['sha256'][:12]}")

    # 4. recompute held-out eval base + adapters from saved files
    holdout = {}
    for key, d in DOMAINS.items():
        ds = res["datasets"][key]
        holdout[key] = build_domain_examples(
            d["tasks"], ds["heldout_examples"] // len(d["tasks"]), seed=ds["heldout_seed"])
        check(f"{key}_holdout_size",
              len(holdout[key]) == ds["heldout_examples"],
              f"n={len(holdout[key])}")

    base_model, _, _ = load_checkpoint(str(base_path))
    base_eval = eval_suite(base_model, holdout)
    for key in DOMAINS:
        rec = res["base_eval"][key]
        got = base_eval[key]
        check(f"base_{key}_exact_matches",
              abs(got["exact"]["overall_acc"] - rec["exact"]["overall_acc"]) < 1e-9,
              f"{got['exact']['overall_acc']} vs {rec['exact']['overall_acc']}")
        check(f"base_{key}_loss_matches",
              abs(got["loss"]["target_ce_loss"] - rec["loss"]["target_ce_loss"]) < 1e-6,
              f"{got['loss']['target_ce_loss']} vs {rec['loss']['target_ce_loss']}")

    recomputed = {}
    for key in DOMAINS:
        path = str(ROOT / res["adapters"][key]["file"])
        model, _ = load_adapter(path, str(base_path),
                                r=res["lora_config"]["r"],
                                alpha=res["lora_config"]["alpha"])
        check(f"{key}_base_unchanged_after_load",
              base_weights_unchanged(model, str(base_path)))
        ev = eval_suite(model, holdout)
        recomputed[key] = ev
        rec = res["adapters"][key]["eval"]
        for dkey in DOMAINS:
            check(f"{key}_adapter_on_{dkey}_exact_matches",
                  abs(ev[dkey]["exact"]["overall_acc"]
                      - rec[dkey]["exact"]["overall_acc"]) < 1e-9,
                  f"{ev[dkey]['exact']['overall_acc']} vs {rec[dkey]['exact']['overall_acc']}")
            check(f"{key}_adapter_on_{dkey}_loss_matches",
                  abs(ev[dkey]["loss"]["target_ce_loss"]
                      - rec[dkey]["loss"]["target_ce_loss"]) < 1e-6,
                  f"{ev[dkey]['loss']['target_ce_loss']} vs {rec[dkey]['loss']['target_ce_loss']}")

    # 5. delta table recomputation (exact)
    for key in DOMAINS:
        for dkey in DOMAINS:
            rec = res["delta_base_vs_adapter"][key][dkey]
            b = recomputed_base = res["base_eval"][dkey]
            a = recomputed[key][dkey]
            exp_exact_delta = round(a["exact"]["overall_acc"] - b["exact"]["overall_acc"], 4)
            exp_loss_delta = round(a["loss"]["target_ce_loss"] - b["loss"]["target_ce_loss"], 6)
            check(f"delta_{key}_on_{dkey}_exact",
                  abs(rec["exact_delta"] - exp_exact_delta) < 1e-9,
                  f"{rec['exact_delta']} vs {exp_exact_delta}")
            check(f"delta_{key}_on_{dkey}_loss",
                  abs(rec["ce_loss_delta"] - exp_loss_delta) <= 2e-6,
                  f"{rec['ce_loss_delta']} vs {exp_loss_delta}")

    # 6. fingerprints recomputed from saved adapters
    fps = {}
    for key in DOMAINS:
        path = str(ROOT / res["adapters"][key]["file"])
        fp = adapter_fingerprints(path)
        fps[key] = fp
        rec = res["adapters"][key]["fingerprints"]
        check(f"{key}_fingerprint_layers", set(fp["prototypes"]) == set(rec),
              f"{len(fp['prototypes'])} vs {len(rec)}")
        sample_layer = sorted(rec)[0]
        diff = np.max(np.abs(np.array(fp["prototypes"][sample_layer])
                             - np.array(rec[sample_layer])))
        check(f"{key}_fingerprint_values", diff < 1e-5, f"max_diff={diff:.2e}")
        check(f"{key}_fingerprint_unit_norm",
              all(abs(np.linalg.norm(v) - 1.0) < 1e-5 for v in fp["proto_arrays"].values()),
              f"norms={len(fp['proto_arrays'])}")
    sim = fingerprint_similarity({"proto_arrays": fps["domain_a"]["proto_arrays"]},
                                 {"proto_arrays": fps["domain_b"]["proto_arrays"]})
    rec_sim = res["fingerprint_similarity"]
    check("fingerprint_similarity_mean",
          abs(sim["mean_abs_cosine"] - rec_sim["mean_abs_cosine"]) < 1e-5,
          f"{sim['mean_abs_cosine']} vs {rec_sim['mean_abs_cosine']}")
    check("fingerprints_differ",
          sim["mean_abs_cosine"] < 0.95,
          f"mean |cos|={sim['mean_abs_cosine']:.4f}")

    # 7. budget + honesty fields
    budget = res["lora_config"]["train_budget"]["total_gpu_train_seconds"]
    check("train_budget_under_6min", budget <= 360.0, f"{budget}s")
    for key in DOMAINS:
        check(f"{key}_reload_eval_matches", res["adapters"][key]["reload_eval_matches"] is True)
        check(f"{key}_base_frozen_verified",
              res["adapters"][key]["training"]["base_unchanged"] is True)
    check("honest_notes_present", len(res.get("honest_notes", [])) >= 3)

    out = {
        "kind": "lora_experts_check",
        "result": os.path.relpath(args.result, ROOT),
        "n_checks": len(checks),
        "n_failed": len(failures),
        "ok": not failures,
        "failures": failures,
        "checks": checks,
        "recomputed_summary": {
            "base": {k: {"exact_acc": base_eval[k]["exact"]["overall_acc"],
                         "ce_loss": base_eval[k]["loss"]["target_ce_loss"]} for k in DOMAINS},
            "adapters": {k: {d: {"exact_acc": recomputed[k][d]["exact"]["overall_acc"],
                                 "ce_loss": recomputed[k][d]["loss"]["target_ce_loss"]}
                             for d in DOMAINS} for k in DOMAINS},
            "fingerprint_similarity": {
                "mean_abs_cosine": sim["mean_abs_cosine"],
                "max_abs_cosine": sim["max_abs_cosine"],
            },
        },
    }
    with open(args.out, "w") as f:
        json.dump(out, f, indent=1)
    print(f"CHECKS {len(checks)} ok={not failures} failed={len(failures)}")
    for fail in failures:
        print("FAIL", fail)
    print("WROTE", args.out)
    sys.exit(0 if not failures else 1)


if __name__ == "__main__":
    main()
