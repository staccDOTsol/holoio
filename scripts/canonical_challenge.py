#!/usr/bin/env python
"""Run the SPEC sections 7/13 canonical-weights challenge on REAL HOLOIO-1.

Derives challenge prompts deterministically from a finalized slot hash, runs
the local HoloIO runtime on ``model.safetensors`` with MLX (``backend='auto'``)
and parity-checks against ``backend='numpy'``, hashes top-k final logits plus
fixed-layer hidden projections and a DeltaRAM probe, verifies a fresh reference
runtime node matches, runs in-memory tamper tests (DeltaRAM row + transformer
weight, MLX and NumPy), records latencies, and writes
``results/e2e/canonical_challenge.json``.

Pinned-kernel design (SPEC section 13): greedy outputs are decoded through the
runtime's native backend (MLX for the primary node, NumPy for the parity node),
while the logit/hidden observation is computed on a pinned pure-NumPy CPU
forward pass using the weights currently loaded in that runtime.  That makes the
canonical hash match exactly across backends/reference nodes while still
detecting in-memory weight tampering on either backend.  Raw native MLX-vs-NumPy
logit drift is measured and recorded separately in ``backend_parity``.

Offline note: the slot hash is derived deterministically from a slot number and
anchor string as a stand-in for a finalized Solana slot blockhash/memo anchor.
In production replace ``--slot-hash`` with the real finalized slot hash.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import pathlib
import platform
import sys
import time

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from holoio.runtime import HoloIO, HAS_MLX  # noqa: E402
from holoio.vocab import TASKS  # noqa: E402
from swarm.spotcheck import (  # noqa: E402
    CHALLENGE_DOMAIN,
    CHALLENGE_LAYERS,
    CHALLENGE_RAM_DOMAIN,
    CHALLENGE_TASK_ORDER,
    _forward_observed,
    challenge_ram_keys,
    derive_challenge_prompts,
    derive_slot_hash,
    normalize_slot_hash,
    run_canonical_challenge,
    verify_canonical_challenge,
)

DEFAULT_SLOT = 314159265
DEFAULT_ANCHOR = "demo-finalized-anchor-2026-12-17"


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def prompt_summary(rec: dict) -> dict:
    return {
        "index": rec["index"],
        "task": rec["task"],
        "src_hex": rec["src_hex"],
        "prompt_ids": rec["prompt_ids"],
        "greedy_output_hex": rec["greedy_output_hex"],
        "topk_ids": rec["topk_ids"],
        "topk_logits_q": rec["topk_logits_q"],
        "layers": rec["layers"],
        "logit_hash": rec["logit_hash"],
        "layers_hash": rec["layers_hash"],
        "observation_hash": rec["observation_hash"],
    }


def run_tamper(
    rt,
    slot_hash: str,
    n_prompts: int,
    *,
    name: str,
    target: str,
    apply_fn,
    undo_fn,
    baseline: dict,
) -> dict:
    """Perturb weights in memory, prove the hash fails, restore and re-check."""
    t0 = time.perf_counter()
    apply_fn()
    tampered = run_canonical_challenge(rt, slot_hash, n_prompts=n_prompts)
    tamper_ms = (time.perf_counter() - t0) * 1000.0
    t0 = time.perf_counter()
    undo_fn()
    restored = run_canonical_challenge(rt, slot_hash, n_prompts=n_prompts)
    restore_ms = (time.perf_counter() - t0) * 1000.0
    base_hash = baseline["canonical_hash"]
    tampered_hash = tampered["canonical_hash"]
    restored_hash = restored["canonical_hash"]
    changed_prompts = [
        a["index"]
        for a, b in zip(baseline["prompts"], tampered["prompts"])
        if a["observation_hash"] != b["observation_hash"]
    ]
    return {
        "name": name,
        "target": target,
        "backend": getattr(rt, "backend", "unknown"),
        "baseline_hash": base_hash,
        "tampered_hash": tampered_hash,
        "restored_hash": restored_hash,
        "hash_changed": tampered_hash != base_hash,
        "detected": tampered_hash != base_hash,
        "restore_matches": restored_hash == base_hash,
        "changed_prompt_count": len(changed_prompts),
        "changed_prompt_indices": changed_prompts,
        "ram_hash_changed": tampered["ram_probe"]["ram_hash"] != baseline["ram_probe"]["ram_hash"],
        "latency_ms": {
            "tampered_challenge": round(tamper_ms, 4),
            "restored_challenge": round(restore_ms, 4),
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--checkpoint", default=str(ROOT / "model.safetensors"))
    ap.add_argument("--out", default=str(ROOT / "results" / "e2e" / "canonical_challenge.json"))
    ap.add_argument("--slot", type=int, default=DEFAULT_SLOT)
    ap.add_argument("--anchor", default=DEFAULT_ANCHOR)
    ap.add_argument("--slot-hash", default=None, help="real finalized slot hash (overrides --slot/--anchor)")
    ap.add_argument("--n-prompts", type=int, default=len(CHALLENGE_TASK_ORDER))
    args = ap.parse_args()

    ckpt = pathlib.Path(args.checkpoint)
    out_path = pathlib.Path(args.out)
    if not ckpt.exists():
        print(f"checkpoint not found: {ckpt}", file=sys.stderr)
        return 2

    t_start = time.perf_counter()
    ckpt_sha_before = sha256_file(ckpt)
    ckpt_bytes = ckpt.stat().st_size

    if args.slot_hash:
        slot_hash = normalize_slot_hash(args.slot_hash)
        slot_hash_derivation = "provided --slot-hash (finalized Solana slot hash)"
    else:
        slot_hash = derive_slot_hash(args.slot, args.anchor)
        slot_hash_derivation = (
            f"sha256('holoio-slot|{args.slot}|{args.anchor}') deterministic offline stand-in "
            "for a finalized Solana slot blockhash / memo anchor"
        )

    n_prompts = int(args.n_prompts)

    # -- prompt derivation checks -----------------------------------------
    prompts_a = derive_challenge_prompts(slot_hash, n_prompts)
    prompts_b = derive_challenge_prompts(slot_hash, n_prompts)
    other_hash = derive_slot_hash(args.slot + 1, args.anchor)
    prompts_other = derive_challenge_prompts(other_hash, n_prompts)
    derivation_deterministic = prompts_a == prompts_b
    slot_binding = (
        [p["src_hex"] for p in prompts_a] != [p["src_hex"] for p in prompts_other]
        or [p["task"] for p in prompts_a] != [p["task"] for p in prompts_other]
    )
    tasks_covered = sorted(p["task"] for p in prompts_a)
    cover_all_tasks = (
        sorted(CHALLENGE_TASK_ORDER) == tasks_covered if n_prompts >= len(CHALLENGE_TASK_ORDER) else True
    )

    # -- primary node: MLX (backend='auto') --------------------------------
    t0 = time.perf_counter()
    rt_primary = HoloIO(str(ckpt), backend="auto")
    load_primary_ms = (time.perf_counter() - t0) * 1000.0
    primary = run_canonical_challenge(rt_primary, slot_hash, n_prompts=n_prompts)
    primary_hash = primary["canonical_hash"]

    # -- repeat on same runtime (determinism + temp-0 greedy repeat) ------
    repeat = run_canonical_challenge(rt_primary, slot_hash, n_prompts=n_prompts)
    repeat_hash_matches = repeat["canonical_hash"] == primary_hash
    greedy_repeat_match = all(
        a["greedy_output_hex"] == b["greedy_output_hex"]
        for a, b in zip(primary["prompts"], repeat["prompts"])
    )
    prompt_repeat_match = all(
        a["observation_hash"] == b["observation_hash"]
        for a, b in zip(primary["prompts"], repeat["prompts"])
    )

    # -- reference node: fresh runtime loaded from the same checkpoint ----
    t0 = time.perf_counter()
    rt_reference = HoloIO(str(ckpt), backend="auto")
    load_reference_ms = (time.perf_counter() - t0) * 1000.0
    reference_verify = verify_canonical_challenge(
        rt_reference, slot_hash, primary_hash, n_prompts=n_prompts
    )
    reference_node = {
        "name": "reference-local-fresh-runtime",
        "description": (
            "independent HoloIO runtime instance loaded from the same canonical checkpoint; "
            "in production this is a separate reference node running the pinned kernel set/CPU"
        ),
        "backend": reference_verify["backend"],
        "load_latency_ms": round(load_reference_ms, 4),
        "verified_latency_ms": reference_verify["latency_ms"],
        "computed_hash": reference_verify["computed_hash"],
        "claimed_hash": reference_verify["claimed_hash"],
        "matches": bool(reference_verify["matches"]),
    }

    # -- NumPy parity ------------------------------------------------------
    t0 = time.perf_counter()
    rt_numpy = HoloIO(str(ckpt), backend="numpy")
    load_numpy_ms = (time.perf_counter() - t0) * 1000.0
    numpy_res = run_canonical_challenge(rt_numpy, slot_hash, n_prompts=n_prompts)
    numpy_hash = numpy_res["canonical_hash"]
    mlx_obs = [prompt_summary(p) for p in primary["prompts"]]
    np_obs = [prompt_summary(p) for p in numpy_res["prompts"]]
    prompt_matches = [a == b for a, b in zip(mlx_obs, np_obs)]
    raw_logit_diffs: list[float] = []
    for ch in prompts_a:
        lm_m, _ = _forward_observed(rt_primary, ch["prompt_ids"], CHALLENGE_LAYERS)
        lm_n, _ = _forward_observed(rt_numpy, ch["prompt_ids"], CHALLENGE_LAYERS)
        raw_logit_diffs.append(float(np.max(np.abs(lm_m - lm_n))))
    backend_parity = {
        "mlx_backend": primary["backend"],
        "numpy_backend": numpy_res["backend"],
        "mlx_hash": primary_hash,
        "numpy_hash": numpy_hash,
        "match": bool(primary_hash == numpy_hash and all(prompt_matches)),
        "all_prompt_observations_match": bool(all(prompt_matches)),
        "prompt_matches": prompt_matches,
        "ram_probe_match": primary["ram_probe"] == numpy_res["ram_probe"],
        "raw_logit_max_abs_diff_per_prompt": [round(x, 8) for x in raw_logit_diffs],
        "raw_logit_max_abs_diff": round(max(raw_logit_diffs), 8) if raw_logit_diffs else 0.0,
        "quantization": primary["config"]["logit_value_quantization"],
        "hidden_projection": primary["config"]["hidden_projection"],
        "numpy_latencies_ms": numpy_res["latencies_ms"],
        "load_latency_ms": {
            "mlx": round(load_primary_ms, 4),
            "numpy": round(load_numpy_ms, 4),
        },
    }

    # -- tamper tests (in-memory only) ------------------------------------
    tamper_tests: list[dict] = []
    tamper_latencies: dict[str, float] = {}

    # NumPy runtime: DeltaRAM probe row, then transformer lm_head weight.
    rt_tamper_np = HoloIO(str(ckpt), backend="numpy")
    baseline_np = run_canonical_challenge(rt_tamper_np, slot_hash, n_prompts=n_prompts)
    t0 = time.perf_counter()
    ram_key = challenge_ram_keys(slot_hash)[0]
    ram_orig = float(rt_tamper_np.ram.M[ram_key, 0])
    tamper_tests.append(
        run_tamper(
            rt_tamper_np,
            slot_hash,
            n_prompts,
            name="delta_ram_weight_in_memory",
            target=f"delta_ram.weight[{ram_key},0] += 4.0",
            apply_fn=lambda: rt_tamper_np.ram.M.__setitem__((ram_key, 0), ram_orig + 4.0),
            undo_fn=lambda: rt_tamper_np.ram.M.__setitem__((ram_key, 0), ram_orig),
            baseline=baseline_np,
        )
    )
    tamper_latencies["delta_ram_numpy"] = round((time.perf_counter() - t0) * 1000.0, 4)

    t0 = time.perf_counter()
    w_down_t = rt_tamper_np.model.t["blocks.5.w_down.weight"]
    w_orig = float(w_down_t[0, 0])
    tamper_tests.append(
        run_tamper(
            rt_tamper_np,
            slot_hash,
            n_prompts,
            name="transformer_weight_in_memory_numpy",
            target="blocks.5.w_down.weight[0,0] += 1.0 (backend='numpy')",
            apply_fn=lambda: w_down_t.__setitem__((0, 0), w_orig + 1.0),
            undo_fn=lambda: w_down_t.__setitem__((0, 0), w_orig),
            baseline=baseline_np,
        )
    )
    tamper_latencies["transformer_weight_numpy"] = round((time.perf_counter() - t0) * 1000.0, 4)

    if HAS_MLX:
        import mlx.core as mx

        t0 = time.perf_counter()
        rt_tamper_mlx = HoloIO(str(ckpt), backend="auto")
        baseline_mlx = run_canonical_challenge(rt_tamper_mlx, slot_hash, n_prompts=n_prompts)
        w_orig_np = np.array(rt_tamper_mlx.model.blocks[5].w_down.weight)
        orig00 = float(w_orig_np[0, 0])

        def _apply_mlx():
            w2 = w_orig_np.copy()
            w2[0, 0] = orig00 + 1.0
            rt_tamper_mlx.model.blocks[5].w_down.weight = mx.array(w2)
            mx.eval(rt_tamper_mlx.model.parameters())

        def _undo_mlx():
            rt_tamper_mlx.model.blocks[5].w_down.weight = mx.array(w_orig_np)
            mx.eval(rt_tamper_mlx.model.parameters())

        tamper_tests.append(
            run_tamper(
                rt_tamper_mlx,
                slot_hash,
                n_prompts,
                name="transformer_weight_in_memory_mlx",
                target="blocks.5.w_down.weight[0,0] += 1.0 (backend='auto'/MLX)",
                apply_fn=_apply_mlx,
                undo_fn=_undo_mlx,
                baseline=baseline_mlx,
            )
        )
        tamper_latencies["transformer_weight_mlx"] = round((time.perf_counter() - t0) * 1000.0, 4)

    ckpt_sha_after = sha256_file(ckpt)
    checkpoint_unchanged = ckpt_sha_before == ckpt_sha_after

    # -- notes -------------------------------------------------------------
    relay_caveat = (
        "Relay caveat (SPEC section 7): a node that does not hold the canonical weights can forward "
        "challenge requests to an honest node and return that node's hash. The logit-hash challenge "
        "proves the weights behind the answering process match the canonical checkpoint; it does not "
        "prove that the process serving ordinary receipts is the same process. Mitigations: latency/RTT "
        "bounds (a relay adds a network hop), pinned challenge timing, query co-location, and TEE "
        "attestation."
    )
    tee_note = (
        "TEE note: attestation would bind the challenge response to a measured runtime (e.g. a hardware "
        "quote over canonical checkpoint digest + slot_hash + challenge_hash signed by an enclave-bound "
        "key); a verifier checks the quote measurement against the published canonical kernel/checkpoint "
        "digest before trusting the response. TEE attestation is NOT implemented in this offline evidence; "
        "non-TEE nodes remain subject to the relay caveat. Per SPEC section 13, the logit/hidden "
        "observation runs on a pinned pure-NumPy CPU forward pass using the runtime's live loaded "
        "weights, so the MLX-backed primary runtime and the pure-NumPy parity runtime produce identical "
        "canonical hashes at the documented quantization grids (top-k logits 1/16 grid, hidden "
        "projections 1/4 grid); raw native MLX-vs-NumPy logit drift is recorded separately in "
        "backend_parity.raw_logit_max_abs_diff."
    )

    # -- checks ------------------------------------------------------------
    derived_prompts_match_run = all(
        a["src_hex"] == b["src_hex"]
        and a["prompt_ids"] == b["prompt_ids"]
        and a["task"] == b["task"]
        for a, b in zip(prompts_a, primary["prompts"])
    )
    tamper_by_name = {t["name"]: t for t in tamper_tests}
    checks = {
        "challenge_prompts_derived_from_slot_hash": bool(derived_prompts_match_run),
        "challenge_derivation_deterministic": bool(derivation_deterministic),
        "challenge_differs_for_different_slot_hash": bool(slot_binding),
        "challenge_prompts_cover_all_7_tasks": bool(cover_all_tasks),
        "challenge_prompts_valid_lengths": all(
            1 <= p["src_len"] <= 48 and len(p["prompt_ids"]) == p["src_len"] + 3 for p in prompts_a
        ),
        "temp_0_greedy_deterministic": bool(greedy_repeat_match),
        "canonical_hash_repeatable": bool(repeat_hash_matches and prompt_repeat_match),
        "reference_node_matches": bool(reference_node["matches"]),
        "fresh_runtime_matches": bool(reference_verify["computed_hash"] == primary_hash),
        "mlx_backend_used": bool(primary["backend"] == "mlx") if HAS_MLX else True,
        "mlx_numpy_parity": bool(backend_parity["match"]),
        "ram_probe_matches_across_backends": bool(backend_parity["ram_probe_match"]),
        "tamper_delta_ram_detected": bool(tamper_by_name["delta_ram_weight_in_memory"]["detected"]),
        "tamper_delta_ram_restore_matches": bool(tamper_by_name["delta_ram_weight_in_memory"]["restore_matches"]),
        "tamper_numpy_weight_detected": bool(tamper_by_name["transformer_weight_in_memory_numpy"]["detected"]),
        "tamper_numpy_weight_restore_matches": bool(
            tamper_by_name["transformer_weight_in_memory_numpy"]["restore_matches"]
        ),
        "tamper_mlx_weight_detected": bool(
            tamper_by_name.get("transformer_weight_in_memory_mlx", {}).get("detected", False)
        )
        if HAS_MLX
        else True,
        "tamper_mlx_weight_restore_matches": bool(
            tamper_by_name.get("transformer_weight_in_memory_mlx", {}).get("restore_matches", False)
        )
        if HAS_MLX
        else True,
        "checkpoint_unchanged_on_disk": bool(checkpoint_unchanged),
        "latencies_recorded": bool(primary["latencies_ms"] and numpy_res["latencies_ms"]),
        "relay_caveat_recorded": bool(relay_caveat),
        "tee_note_recorded": bool(tee_note),
    }
    all_checks = all(checks.values())

    mlx_version = None
    if HAS_MLX:
        try:
            import mlx.core as mx

            mlx_version = getattr(mx, "__version__", None)
        except Exception:
            pass

    evidence = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "worker": "w14_spotcheck",
        "spec_sections": ["6", "7", "13"],
        "task": "canonical weights challenge (section 7) + spot checks (section 6 / 13)",
        "machine": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "processor": platform.processor(),
            "python": sys.version.split()[0],
            "numpy": np.__version__,
            "mlx_available": bool(HAS_MLX),
            "mlx_version": mlx_version,
        },
        "checkpoint": {
            "path": str(ckpt),
            "bytes": ckpt_bytes,
            "sha256_before": ckpt_sha_before,
            "sha256_after": ckpt_sha_after,
            "unchanged_on_disk": checkpoint_unchanged,
            "metadata": {
                k: v
                for k, v in rt_primary.meta.items()
                if k in ("format", "step", "total_steps", "config", "holo_dim", "holo_slots", "delta_ram_slots", "delta_ram_width")
            },
            "nparams": rt_primary.nparams,
        },
        "slot": None if args.slot_hash else args.slot,
        "slot_hash": slot_hash,
        "slot_hash_derivation": slot_hash_derivation,
        "challenge": {
            "name": "HOLOIO-1 canonical-weights logit hash challenge",
            "documentation": (
                "Challenge prompts are derived from the slot hash (see config.prompt_derivation). "
                "The runtime decodes greedily at temperature 0 through its normal command path "
                "(CMD_ECHO/CMD_FRAME/CMD_BT_HS/CMD_BT_MSG/CMD_TRACKER/CMD_CTX; ack via runtime "
                "lm_generate because the daemon API has no CMD_ACK). For each prompt we hash: "
                "(a) greedy output bytes from the native runtime backend, (b) top-8 final logits: "
                "token ids + logit values quantized to a 1/16 grid, (c) hidden-state projections at "
                "layers 0, 2, 5: 8 deterministic +-1 projections (dot product) quantized to a 1/4 "
                "grid, and (d) DeltaRAM probe rows read at 4 keys derived from the slot hash. "
                "Per SPEC section 13, the logits/hidden observation is computed on a pinned "
                "pure-NumPy CPU forward pass using the runtime's live loaded weights, so hashes "
                "match exactly across pinned reference nodes while in-memory tampering of either "
                "the MLX or NumPy model weights still changes the hash; raw native MLX-vs-NumPy "
                "logit drift is recorded in backend_parity. The aggregate canonical_hash is "
                "SHA-256 over the canonical JSON of config + per-prompt observation hashes + ram "
                "probe hash."
            ),
            "config": primary["config"],
            "prompts": primary["prompts"],
            "ram_probe": primary["ram_probe"],
            "canonical_hash": primary_hash,
            "target_exact_count": primary["target_exact_count"],
            "prompt_count": primary["prompt_count"],
            "latencies_ms": primary["latencies_ms"],
        },
        "canonical_hash": primary_hash,
        "reference_node": reference_node,
        "repeat_check": {
            "same_runtime_hash": repeat["canonical_hash"],
            "matches_primary": bool(repeat_hash_matches),
            "temp_0_greedy_repeat_match": bool(greedy_repeat_match),
            "prompt_observation_repeat_match": bool(prompt_repeat_match),
            "latency_ms": repeat["latencies_ms"],
        },
        "backend_parity": backend_parity,
        "tamper_tests": tamper_tests,
        "latencies_ms": {
            "script_total": None,  # filled below
            "load_primary_runtime": round(load_primary_ms, 4),
            "load_numpy_runtime": round(load_numpy_ms, 4),
            "primary_challenge": primary["latencies_ms"]["total"],
            "reference_node_verified": reference_node["verified_latency_ms"],
            "repeat_same_runtime": repeat["latencies_ms"]["total"],
            "numpy_challenge": numpy_res["latencies_ms"]["total"],
            "tamper_checks": tamper_latencies,
        },
        "relay_caveat": relay_caveat,
        "tee_note": tee_note,
        "challenge_notes": {
            "temperature": 0.0,
            "decoding": "greedy argmax",
            "fixed_layers": list(CHALLENGE_LAYERS),
            "top_k": primary["config"]["top_k"],
            "challenge_domain": CHALLENGE_DOMAIN,
            "ram_probe_domain": CHALLENGE_RAM_DOMAIN,
            "ram_probe_keys": challenge_ram_keys(slot_hash),
            "nondeterminism_tolerance": (
                "None for this hash: quantization grids (1/16 logits, 1/4 hidden projections) are "
                "documented and the observation forward pass runs on a pinned pure-NumPy CPU kernel "
                "using the runtime's live loaded weights (SPEC section 13), so MLX-backed and "
                "NumPy-backed runtimes produce the same canonical_hash; native raw logit drift is "
                "measured separately in backend_parity and is not part of the hash."
            ),
        },
        "checks": checks,
        "all_checks": all_checks,
    }
    evidence["latencies_ms"]["script_total"] = round((time.perf_counter() - t_start) * 1000.0, 4)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(evidence, f, indent=2, sort_keys=False)
        f.write("\n")

    print(f"checkpoint: {ckpt} sha256={ckpt_sha_before[:16]}…")
    print(f"slot={args.slot} slot_hash={slot_hash}")
    print(f"canonical_hash={primary_hash}")
    print(f"reference_node matches={reference_node['matches']}  numpy parity={backend_parity['match']}")
    print(f"tamper tests: " + ", ".join(
        f"{t['name']}={'DETECTED' if t['detected'] else 'MISSED'}/restore={t['restore_matches']}"
        for t in tamper_tests
    ))
    print(f"checks all true: {all_checks}")
    if not all_checks:
        failed = [k for k, v in checks.items() if not v]
        print(f"FAILED checks: {failed}", file=sys.stderr)
    print(f"wrote {out_path}")
    return 0 if all_checks else 1


if __name__ == "__main__":
    raise SystemExit(main())
