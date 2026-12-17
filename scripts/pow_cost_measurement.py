"""PoW cost measurement for the (proposed) qwencoin ``expert_hash`` header rule.

SCOPE (REBUILD v0.2 / STEER): measurement ONLY.  This script does NOT implement
or enable any header/consensus rule.  It models a qwencoin-style PoW tied to
expert hashes from a MOCK manifest(S) and measures:

  * hashes/sec and time per block for 10 experts and 100 experts,
  * per-expert overhead (manifest build, lookup, per-expert difficulty target
    derivation, one PoW per expert, verifier nonce check),
  * CPU / wall seconds as an energy proxy (no power meter is read),
  * two PoW digest variants, clearly labelled:
      1. ``sha256_stub``  - sha256(domain || expert_hash || prev_block || nonce).
         A fast hash stub standing in for a model forward.  It is NOT a model
         forward and proves nothing about weights.
      2. ``holoio_forward`` - sha256(preimage || quantized top-k logits of the
         real 5.25M HoloIO-1 byte model forward on MLX, 32-token seed derived
         from sha256(preimage)).  This is the realistic qwencoin-style cost
         (one hash == one model forward) but it STILL only proves work at
         mining time, never that a serving node uses those weights (SPEC 7
         stays the serving proof: slot-seeded challenge, top-k logit hash on
         pinned kernels, latency bound on the answering endpoint).

Two difficulty-scaling protocols are projected at a ~1 s/block baseline:
  * ``per_expert_fixed``: every expert PoW targets ~1 s of work -> block time
    grows linearly with the number of experts.
  * ``aggregate_fixed``: block target stays ~1 s, so each expert target is
    divided by N -> per-expert work (Sybil cost) shrinks 1/N.

Outputs results/pow_cost_measurement.json with checks, measurements,
projections and the keep/drop recommendation.  Deterministic given the seed;
randomness is only in the geometric nonce search (seeded manifest + fixed
nonce scan order).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import pathlib
import platform
import sys
import time
from typing import Callable, Dict, List, Optional

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

POW_DOMAIN = b"qwencoin-expert-pow-v1"
SEED_DEFAULT = 20261217
SLOT_DEFAULT = 350_000_000  # mock finalized Solana slot for manifest(S)
BASELINE_SECONDS_DEFAULT = 1.0  # target ~1 s/block baseline
HEADER_BYTES_PER_EXPERT = 32  # one sha256 expert_hash per manifest expert
DOMAINS = ["solana-idl", "ftl-tx", "bitcoin-script", "tor-onion", "http-parse"]

HONESTY = {
    "measurement_only": True,
    "header_rule_implemented": False,
    "manifest": "MOCK manifest(S): synthetic expert hashes (sha256 of mock adapter ids), not real HF commit hashes or signed manifests",
    "pow_variants": {
        "sha256_stub": "hashlib sha256 over domain||expert_hash||prev_block||nonce; a hash stub, NOT a model forward",
        "holoio_forward": "sha256(preimage||quantized top-k logits of the real HoloIO-1 5.25M byte model forward on MLX); realistic per-hash cost, still only proves work at mining time",
    },
    "serving_proof": "SPEC 7 remains the serving proof: slot-seeded challenge prompts, top-k logit hash at fixed layers on pinned kernels, latency bound, checked on the endpoint that answers users. PoW proves work at mining time, NOT that a server uses those weights.",
    "energy": "No power meter was read. CPU/wall seconds and GPU forward-seconds are reported as an energy proxy; joule figures are rough estimates from stated watt assumptions only.",
    "hardware": "single Apple M5 Pro (18 cores, MLX GPU); no cross-machine or multi-GPU attack measurement",
    "floats": "holoio_forward logits are float32 from MLX on this machine; cross-kernel/GPU logit drift means exact-hash PoW needs pinned kernels/quantization (same fragility as SPEC 7)",
    "statistics": "block times are geometric random variables; projections use expected work 2^bits/hashrate, real blocks vary exponentially",
}


# ---------------------------------------------------------------------------
# canonical helpers
# ---------------------------------------------------------------------------
def sha256_bytes(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def target_from_bits(bits: int) -> int:
    """Standard leading-zero-bits target: digest_int < 2^(256-bits)."""
    if bits <= 0:
        return 1 << 256
    if bits >= 256:
        return 1
    return 1 << (256 - bits)


def bits_for_budget(hashrate_hps: float, seconds: float, n_experts: int = 1, mode: str = "per_expert_fixed") -> int:
    """Budget-bounded difficulty calibration: 2^bits <= hashrate*seconds (work share)."""
    work = max(1.0, float(hashrate_hps) * float(seconds))
    if mode == "aggregate_fixed":
        work = max(1.0, work / max(1, int(n_experts)))
    elif mode != "per_expert_fixed":
        raise ValueError(f"unknown mode {mode!r}")
    return int(max(0, min(32, math.floor(math.log2(work)))))


# ---------------------------------------------------------------------------
# mock manifest(S)
# ---------------------------------------------------------------------------
def build_mock_manifest(n_experts: int, slot: int = SLOT_DEFAULT, seed: int = SEED_DEFAULT) -> Dict:
    """Deterministic mock manifest(S) with N experts on one base pool."""
    base_hash = sha256_hex(f"mock-base/holoio-1/{seed}".encode())
    experts: List[Dict] = []
    for i in range(n_experts):
        adapter_hash = sha256_hex(f"mock-adapter/{seed}/{i}".encode())
        experts.append(
            {
                "expert_id": f"mock-expert-{i:04d}",
                "expert_hash": adapter_hash,  # 32-byte repo-commit-hash stand-in
                "adapter_hash": adapter_hash,
                "base_hash": base_hash,
                "parent": None,
                "owner": sha256_hex(f"mock-owner/{i % 7}".encode())[:40],
                "domain": DOMAINS[i % len(DOMAINS)],
                "arrow_fp": sha256_hex(f"arrow-fp/{adapter_hash}".encode()),
                "trust": 0.5,
            }
        )
    core = {
        "schema": "holoio/manifest/1",
        "slot": int(slot),
        "f_version": "f0.5",
        "pool": "holoio-1",
        "experts": experts,
    }
    manifest_hash = sha256_hex(canonical_json(core))
    by_hash = {e["expert_hash"]: e for e in experts}
    return {
        "manifest": core,
        "manifest_hash": manifest_hash,
        "by_hash": by_hash,
        "n_experts": n_experts,
        "slot": int(slot),
        "seed": int(seed),
    }


def per_expert_target(manifest_hash_hex: str, expert_hash_hex: str, bits: int) -> Dict:
    """Derive a per-expert difficulty target record (deterministic, cheap)."""
    derived = sha256_hex(canonical_json({"manifest": manifest_hash_hex, "expert": expert_hash_hex, "bits": bits}))
    target_int = target_from_bits(bits)
    return {
        "expert_hash": expert_hash_hex,
        "bits": int(bits),
        "target_hex": f"{target_int:064x}",
        "derivation_hash": derived,
    }


# ---------------------------------------------------------------------------
# PoW digest variants
# ---------------------------------------------------------------------------
class Sha256StubHasher:
    name = "sha256_stub"
    kind = "hash_stub_not_model_forward"
    description = "sha256(domain||expert_hash||prev_block||nonce); hash stub, NOT a model forward"
    accelerator = "cpu"

    def preimage(self, expert_hash: bytes, prev_block: bytes, nonce: int) -> bytes:
        return POW_DOMAIN + expert_hash + prev_block + int(nonce).to_bytes(8, "big")

    def digest_preimage(self, pre: bytes) -> bytes:
        return sha256_bytes(pre)

    def digest(self, expert_hash: bytes, prev_block: bytes, nonce: int) -> bytes:
        return self.digest_preimage(self.preimage(expert_hash, prev_block, nonce))


def resolve_checkpoint(checkpoint: Optional[str] = None) -> Optional[str]:
    """Find a real HoloIO-1 checkpoint for the forward variant (read-only)."""
    candidates = [
        checkpoint,
        os.environ.get("HOLOIO_POW_CHECKPOINT"),
        str(ROOT / "model.safetensors"),
        "/Users/stacc/holoio/hf_upload/HoloIO-1/model.safetensors",
        "/Users/stacc/holoio/model.safetensors",
    ]
    for c in candidates:
        if c and pathlib.Path(c).is_file():
            return str(c)
    return None


class HoloioForwardHasher:
    """One PoW hash == one real HoloIO-1 byte-model forward (MLX) + sha256 of logits."""

    name = "holoio_forward"
    kind = "real_model_forward_plus_sha256_logits"
    description = (
        "real 5.25M HoloIO-1 forward on MLX: 32-token prompt seeded from sha256(preimage), "
        "last-position logits -> top-8 float32 + argmax -> sha256(preimage||logits payload)"
    )
    accelerator = "gpu"

    def __init__(self, checkpoint: str = None):
        import mlx.core as mx  # local import so stub-only runs work without MLX
        from holoio.model import load_checkpoint
        from holoio.st import load_metadata

        self.mx = mx
        ckpt = checkpoint or resolve_checkpoint()
        if not ckpt:
            raise FileNotFoundError("no HoloIO-1 checkpoint found (set HOLOIO_POW_CHECKPOINT)")
        self.checkpoint = ckpt
        meta = load_metadata(ckpt)
        cfg = json.loads(meta.get("config", "{}"))
        self.vocab_size = int(cfg.get("vocab_size", 272))
        self.model, _cfg, _meta = load_checkpoint(ckpt)
        self.top_k = 8
        self.max_len = 32

    def preimage(self, expert_hash: bytes, prev_block: bytes, nonce: int) -> bytes:
        return POW_DOMAIN + expert_hash + prev_block + int(nonce).to_bytes(8, "big")

    def digest_preimage(self, pre: bytes) -> bytes:
        mx = self.mx
        seed = hashlib.sha256(pre).digest()
        toks = [(b % (self.vocab_size - 1)) + 1 for b in seed[: self.max_len]]
        x = mx.array([toks], dtype=mx.int32)
        logits = self.model(x)
        mx.eval(logits)
        arr = np.asarray(logits[0, -1, :], dtype=np.float32)
        top = np.sort(arr)[-self.top_k:][::-1]
        payload = np.asarray(top, dtype="<f4").tobytes() + int(np.argmax(arr)).to_bytes(4, "big")
        return hashlib.sha256(pre + payload).digest()

    def digest(self, expert_hash: bytes, prev_block: bytes, nonce: int) -> bytes:
        return self.digest_preimage(self.preimage(expert_hash, prev_block, nonce))


# ---------------------------------------------------------------------------
# hashrate calibration + deterministic nonce search
# ---------------------------------------------------------------------------
def calibrate_hashrate(digest_fn: Callable[[bytes], bytes], n_hashes: int, prefix: bytes = b"cal") -> Dict:
    """Measure digests/sec over n_hashes deterministic inputs (wall + CPU time)."""
    payloads = [prefix + i.to_bytes(8, "big") for i in range(n_hashes)]
    # warm-up (MLX compiles kernels on first call)
    for p in payloads[: min(4, n_hashes)]:
        digest_fn(p)
    wall0 = time.perf_counter()
    cpu0 = time.process_time()
    for p in payloads:
        digest_fn(p)
    wall = time.perf_counter() - wall0
    cpu = time.process_time() - cpu0
    return {
        "hashes": n_hashes,
        "wall_s": round(wall, 6),
        "cpu_s": round(cpu, 6),
        "hashrate_hps": round(n_hashes / wall, 3) if wall > 0 else float("inf"),
        "hashrate_wall": round(wall / n_hashes, 9) if n_hashes else None,
    }


def pow_search(
    hasher,
    expert_hash: bytes,
    prev_block: bytes,
    bits: int,
    max_attempts: int = 1 << 24,
) -> Dict:
    """Deterministic nonce search: nonce = 0,1,2,... until digest_int < target."""
    target = target_from_bits(bits)
    wall0 = time.perf_counter()
    cpu0 = time.process_time()
    nonce = 0
    digest = b""
    while nonce < max_attempts:
        digest = hasher.digest(expert_hash, prev_block, nonce)
        if int.from_bytes(digest, "big") < target:
            attempts = nonce + 1
            return {
                "nonce": nonce,
                "attempts": attempts,
                "digest": digest.hex(),
                "bits": int(bits),
                "target_hex": f"{target:064x}",
                "wall_s": time.perf_counter() - wall0,
                "cpu_s": time.process_time() - cpu0,
            }
        nonce += 1
    raise RuntimeError(f"no nonce found within {max_attempts} attempts at bits={bits}")


def verify_pow(hasher, expert_hash: bytes, prev_block: bytes, nonce: int, bits: int) -> Dict:
    """Verifier path: one digest recomputation per expert (no search)."""
    target = target_from_bits(bits)
    wall0 = time.perf_counter()
    cpu0 = time.process_time()
    d = hasher.digest(expert_hash, prev_block, nonce)
    ok = int.from_bytes(d, "big") < target
    return {
        "valid": bool(ok),
        "digest": d.hex(),
        "wall_s": time.perf_counter() - wall0,
        "cpu_s": time.process_time() - cpu0,
    }


# ---------------------------------------------------------------------------
# overhead measurement (manifest build/lookup, per-expert target derivation)
# ---------------------------------------------------------------------------
def measure_overhead(n_experts: int, slot: int = SLOT_DEFAULT, seed: int = SEED_DEFAULT, bits: int = 20) -> Dict:
    wall0 = time.perf_counter()
    man = build_mock_manifest(n_experts, slot=slot, seed=seed)
    build_s = time.perf_counter() - wall0

    experts = man["manifest"]["experts"]
    man_hash = man["manifest_hash"]

    wall0 = time.perf_counter()
    looked = [man["by_hash"][e["expert_hash"]] for e in experts]
    lookup_s = time.perf_counter() - wall0

    wall0 = time.perf_counter()
    targets = [per_expert_target(man_hash, e["expert_hash"], bits) for e in experts]
    target_s = time.perf_counter() - wall0

    # worst-case stateless verifier: recompute canonical manifest hash per lookup
    wall0 = time.perf_counter()
    for e in experts:
        mh = sha256_hex(canonical_json(man["manifest"]))
        _ = per_expert_target(mh, e["expert_hash"], bits)
    stateless_s = time.perf_counter() - wall0

    return {
        "n_experts": n_experts,
        "manifest_build_ms": round(build_s * 1000.0, 4),
        "manifest_lookup_total_us": round(lookup_s * 1e6, 3),
        "manifest_lookup_per_expert_us": round(lookup_s * 1e6 / n_experts, 4),
        "target_derivation_total_us": round(target_s * 1e6, 3),
        "target_derivation_per_expert_us": round(target_s * 1e6 / n_experts, 4),
        "stateless_rebuild_per_lookup_total_ms": round(stateless_s * 1000.0, 4),
        "header_bytes": n_experts * HEADER_BYTES_PER_EXPERT,
        "lookup_ok": all(l is not None for l in looked) and len(targets) == n_experts,
        "manifest_hash": man_hash,
    }


# ---------------------------------------------------------------------------
# projections (pure, testable)
# ---------------------------------------------------------------------------
WATTS_ASSUMED = {"cpu_core_w": 10.0, "gpu_w": 20.0}  # rough only, no meter


def project_block_cost(
    n_experts: int,
    hashrate_hps: float,
    baseline_seconds: float = BASELINE_SECONDS_DEFAULT,
    mode: str = "per_expert_fixed",
    accelerator: str = "cpu",
    parallel_workers: int = 1,
) -> Dict:
    """Expected PoW cost per block at a calibrated ~1 s/block baseline.

    per_expert_fixed : each expert target = baseline work -> serial block = N * baseline.
    aggregate_fixed  : whole block budget = baseline work -> per-expert = baseline/N,
                       serial block = baseline, per-expert Sybil cost shrinks 1/N.
    """
    bits = bits_for_budget(hashrate_hps, baseline_seconds, n_experts=n_experts, mode=mode)
    expected_hashes_per_expert = float(2 ** bits)
    per_expert_seconds = expected_hashes_per_expert / hashrate_hps
    serial_block_seconds = n_experts * per_expert_seconds
    total_hashes = n_experts * expected_hashes_per_expert
    verifier_digests = n_experts  # one recomputation per expert per block
    verifier_seconds = verifier_digests / hashrate_hps
    watts = WATTS_ASSUMED["gpu_w"] if accelerator == "gpu" else WATTS_ASSUMED["cpu_core_w"]
    parallel = max(1, min(int(parallel_workers), n_experts))
    return {
        "n_experts": int(n_experts),
        "mode": mode,
        "accelerator": accelerator,
        "difficulty_bits_per_expert": int(bits),
        "expected_hashes_per_expert": expected_hashes_per_expert,
        "per_expert_seconds": round(per_expert_seconds, 6),
        "serial_block_seconds": round(serial_block_seconds, 6),
        "serial_block_time_multiplier_vs_baseline": round(serial_block_seconds / baseline_seconds, 4),
        "ideal_parallel_block_seconds": round(serial_block_seconds / parallel, 6),
        "ideal_parallel_workers": parallel,
        "total_expected_hashes_per_block": total_hashes,
        "verifier_digests_per_block": verifier_digests,
        "verifier_seconds_per_block": round(verifier_seconds, 6),
        "verifier_ok_under_10pct_block": bool(verifier_seconds <= 0.1 * baseline_seconds),
        "header_bytes": int(n_experts) * HEADER_BYTES_PER_EXPERT,
        "energy_proxy": {
            "basis": "accelerator-seconds per serial block",
            "accelerator_seconds_per_block": round(serial_block_seconds, 6),
            "assumed_watts": watts,
            "rough_joules_per_block": round(serial_block_seconds * watts, 4),
            "note": "estimate only; no power meter read",
        },
    }


def decide(
    projections: Dict[str, Dict[str, Dict]],
    overheads: Dict[str, Dict],
    baseline_seconds: float = BASELINE_SECONDS_DEFAULT,
    overhead_budget_ratio: float = 0.01,
    max_block_multiplier: float = 2.0,
    min_per_expert_sybil_seconds: float = 0.5,
) -> Dict:
    """Step-6 gate: does the expert_hash header rule scale to 100 experts?

    A variant/mode passes only if a serial block stays within
    max_block_multiplier x baseline AND each expert's PoW work is at least
    min_per_expert_sybil_seconds (so membership in manifest(S) is not free).
    """
    criteria: Dict[str, Dict] = {}
    for variant, modes in projections.items():
        for mode, per_n in modes.items():
            p100 = per_n[str(max(int(k) for k in per_n))]
            mult_ok = p100["serial_block_time_multiplier_vs_baseline"] <= max_block_multiplier
            sybil_ok = p100["per_expert_seconds"] >= min_per_expert_sybil_seconds
            criteria[f"{variant}:{mode}"] = {
                "n_experts": p100["n_experts"],
                "serial_block_seconds": p100["serial_block_seconds"],
                "serial_block_time_multiplier_vs_baseline": p100["serial_block_time_multiplier_vs_baseline"],
                "per_expert_seconds": p100["per_expert_seconds"],
                "block_time_criterion": {"max_multiplier": max_block_multiplier, "pass": bool(mult_ok)},
                "per_expert_sybil_criterion": {"min_seconds": min_per_expert_sybil_seconds, "pass": bool(sybil_ok)},
                "passes": bool(mult_ok and sybil_ok),
            }

    worst_overhead_ratio = 0.0
    for n_key, ov in overheads.items():
        ratio = (
            ov["manifest_build_ms"] / 1000.0
            + ov["manifest_lookup_total_us"] / 1e6
            + ov["target_derivation_total_us"] / 1e6
        ) / baseline_seconds
        worst_overhead_ratio = max(worst_overhead_ratio, ratio)
    overhead_ok = worst_overhead_ratio <= overhead_budget_ratio

    any_variant_scales = any(c["passes"] for c in criteria.values())
    keep = bool(overhead_ok and any_variant_scales)
    failing = [k for k, c in criteria.items() if not c["passes"]]
    reasons = []
    for k in failing:
        c = criteria[k]
        reasons.append(
            f"{k}: serial block {c['serial_block_seconds']:.2f}s "
            f"({c['serial_block_time_multiplier_vs_baseline']:.1f}x baseline), "
            f"per-expert work {c['per_expert_seconds']:.4f}s -> "
            f"block_time_pass={c['block_time_criterion']['pass']}, "
            f"sybil_pass={c['per_expert_sybil_criterion']['pass']}"
        )
    return {
        "decision": "keep_expert_hash_header_rule" if keep else "drop_expert_hash_header_rule",
        "step_6_header_rule_exists": keep,
        "overhead_ok": bool(overhead_ok),
        "overhead_ratio_of_block_budget": worst_overhead_ratio,
        "overhead_budget_ratio": overhead_budget_ratio,
        "any_variant_mode_scales": bool(any_variant_scales),
        "criteria": criteria,
        "failing_variant_modes": failing,
        "reasons": reasons,
    }


# ---------------------------------------------------------------------------
# measurement driver
# ---------------------------------------------------------------------------
def measure_variant(
    hasher,
    hashrate_info: Dict,
    expert_counts: List[int],
    baseline_seconds: float,
    seed: int,
    slot: int,
    measure_bits_cap: int,
    ideal_parallel_workers: int,
    manifest_hash: Optional[str] = None,
    prev_block: Optional[bytes] = None,
) -> Dict:
    """Run PoW for every expert at a reduced measurement difficulty, then project."""
    hashrate = hashrate_info["hashrate_hps"]
    calibrated_bits = bits_for_budget(hashrate, baseline_seconds, 1, "per_expert_fixed")
    meas_bits = int(min(calibrated_bits, measure_bits_cap))
    prev_block = prev_block or sha256_bytes(f"prev-block/{seed}/{slot}".encode())

    measured: Dict[str, Dict] = {}
    overheads: Dict[str, Dict] = {}
    all_valid = True

    for n in expert_counts:
        man = build_mock_manifest(n, slot=slot, seed=seed)
        experts = man["manifest"]["experts"]
        mhash_hex = man["manifest_hash"]
        overheads[str(n)] = measure_overhead(n, slot=slot, seed=seed, bits=calibrated_bits)

        per_expert = []
        total_attempts = 0
        wall0 = time.perf_counter()
        cpu0 = time.process_time()
        for e in experts:
            rec = pow_search(hasher, bytes.fromhex(e["expert_hash"]), prev_block, meas_bits)
            rec["expert_id"] = e["expert_id"]
            total_attempts += rec["attempts"]
            per_expert.append(rec)
        wall = time.perf_counter() - wall0
        cpu = time.process_time() - cpu0

        # verifier path: one digest recomputation per expert
        v_wall0 = time.perf_counter()
        v_ok = True
        for e, rec in zip(experts, per_expert):
            v = verify_pow(hasher, bytes.fromhex(e["expert_hash"]), prev_block, rec["nonce"], meas_bits)
            v_ok = v_ok and v["valid"]
        v_wall = time.perf_counter() - v_wall0
        all_valid = all_valid and v_ok

        wall_per = sorted(r["wall_s"] for r in per_expert)
        measured[str(n)] = {
            "n_experts": n,
            "difficulty_bits_measured": meas_bits,
            "difficulty_bits_calibrated_baseline": calibrated_bits,
            "pow_expected_attempts_geometric": float(2 ** meas_bits),
            "pow_wall_s_total": round(wall, 6),
            "pow_cpu_s_total": round(cpu, 6),
            "pow_mean_wall_s_per_expert": round(wall / n, 6),
            "pow_min_wall_s_per_expert": round(wall_per[0], 6),
            "pow_max_wall_s_per_expert": round(wall_per[-1], 6),
            "pow_total_attempts": total_attempts,
            "pow_mean_attempts_per_expert": round(total_attempts / n, 3),
            "pow_hashes_per_sec_effective": round(total_attempts / wall, 3) if wall > 0 else None,
            "verify_all_wall_s": round(v_wall, 6),
            "verify_one_digest_wall_us": round(v_wall * 1e6 / n, 3),
            "verify_all_valid": bool(v_ok),
            "header_bytes": n * HEADER_BYTES_PER_EXPERT,
            "samples": [
                {
                    "expert_id": r["expert_id"],
                    "nonce": r["nonce"],
                    "attempts": r["attempts"],
                    "wall_s": round(r["wall_s"], 6),
                    "digest_prefix": r["digest"][:16],
                }
                for r in per_expert[:3]
            ],
        }

    projections: Dict[str, Dict[str, Dict]] = {}
    for mode in ("per_expert_fixed", "aggregate_fixed"):
        projections[mode] = {}
        for n in expert_counts:
            projections[mode][str(n)] = project_block_cost(
                n,
                hashrate,
                baseline_seconds=baseline_seconds,
                mode=mode,
                accelerator=hasher.accelerator,
                parallel_workers=ideal_parallel_workers,
            )

    return {
        "name": hasher.name,
        "kind": hasher.kind,
        "description": hasher.description,
        "accelerator": hasher.accelerator,
        "hashrate": hashrate_info,
        "baseline_difficulty_bits_per_expert": calibrated_bits,
        "measured_difficulty_bits_cap": measure_bits_cap,
        "preimage": "domain||expert_hash||prev_block||nonce(8B big-endian)",
        "prev_block_hash": prev_block.hex(),
        "overhead": overheads,
        "measured": measured,
        "projections": projections,
        "all_pow_valid": bool(all_valid),
    }


def run_measurement(
    expert_counts: Optional[List[int]] = None,
    slot: int = SLOT_DEFAULT,
    seed: int = SEED_DEFAULT,
    baseline_seconds: float = BASELINE_SECONDS_DEFAULT,
    use_forward: bool = True,
    checkpoint: Optional[str] = None,
    stub_calibration_hashes: int = 120_000,
    forward_calibration_hashes: int = 96,
    stub_measure_bits_cap: int = 12,
    forward_measure_bits_cap: int = 5,
    ideal_cpu_workers: Optional[int] = None,
) -> Dict:
    """Full measurement; returns the results dict written to JSON."""
    expert_counts = sorted(expert_counts or [10, 100])
    prev_block = sha256_bytes(f"prev-block/{seed}/{slot}".encode())
    ideal_cpu_workers = ideal_cpu_workers or max(1, min(os.cpu_count() or 1, 18))

    stub = Sha256StubHasher()
    stub_hr = calibrate_hashrate(stub.digest_preimage, stub_calibration_hashes)
    variants: Dict[str, Dict] = {}
    variants[stub.name] = measure_variant(
        stub,
        stub_hr,
        expert_counts,
        baseline_seconds,
        seed,
        slot,
        measure_bits_cap=stub_measure_bits_cap,
        ideal_parallel_workers=ideal_cpu_workers,
        prev_block=prev_block,
    )

    forward_available = False
    forward_error = None
    if use_forward:
        try:
            fwd = HoloioForwardHasher(checkpoint=resolve_checkpoint(checkpoint))
            fwd_hr = calibrate_hashrate(fwd.digest_preimage, forward_calibration_hashes)
            variants[fwd.name] = measure_variant(
                fwd,
                fwd_hr,
                expert_counts,
                baseline_seconds,
                seed,
                slot,
                measure_bits_cap=forward_measure_bits_cap,
                ideal_parallel_workers=1,  # single GPU, MLX serializes forwards
                prev_block=prev_block,
            )
            forward_available = True
        except Exception as exc:  # honest fallback: stub-only results still valid
            forward_error = f"{type(exc).__name__}: {exc}"

    overheads = variants[stub.name]["overhead"]
    projections = {name: v["projections"] for name, v in variants.items()}
    decision = decide(projections, overheads, baseline_seconds=baseline_seconds)

    # --- checks -----------------------------------------------------------
    man_a = build_mock_manifest(max(expert_counts), slot=slot, seed=seed)
    man_b = build_mock_manifest(max(expert_counts), slot=slot, seed=seed)
    max_n = str(max(expert_counts))
    overhead_100 = overheads[max_n]

    checks = {
        "mock_manifest_deterministic": bool(man_a["manifest_hash"] == man_b["manifest_hash"]),
        "mock_manifest_lookup_all_experts": bool(
            all(variants[stub.name]["overhead"][str(n)]["lookup_ok"] for n in expert_counts)
        ),
        "manifest_overhead_negligible": bool(
            decision["overhead_ok"]
        ),
        "sha256_stub_pow_valid_all_experts": bool(variants["sha256_stub"]["all_pow_valid"]),
        "stub_hashrate_measured_positive": bool(stub_hr["hashrate_hps"] > 0),
        "stub_baseline_calibrated_within_factor_2": bool(
            0.5 <= (2 ** variants["sha256_stub"]["baseline_difficulty_bits_per_expert"]) / stub_hr["hashrate_hps"] <= 2.0
        ),
        "real_forward_variant_measured": bool(forward_available),
        "real_forward_pow_valid_all_experts": bool(
            forward_available and variants["holoio_forward"]["all_pow_valid"]
        ),
        "real_forward_baseline_calibrated_within_factor_2": bool(
            forward_available
            and 0.5
            <= (2 ** variants["holoio_forward"]["baseline_difficulty_bits_per_expert"])
            / variants["holoio_forward"]["hashrate"]["hashrate_hps"]
            <= 2.0
        ),
        "sequential_per_expert_block_scales_linearly_with_N": bool(
            projections["sha256_stub"]["per_expert_fixed"][max_n]["serial_block_seconds"]
            >= 0.5 * max(expert_counts) * baseline_seconds
            and abs(
                projections["sha256_stub"]["per_expert_fixed"][max_n]["serial_block_seconds"]
                - max(expert_counts) * projections["sha256_stub"]["per_expert_fixed"][max_n]["per_expert_seconds"]
            )
            < 1e-3
        ),
        "aggregate_fixed_per_expert_work_dilutes_1_over_N": bool(
            abs(
                variants["sha256_stub"]["projections"]["aggregate_fixed"][max_n]["per_expert_seconds"]
                * max(expert_counts)
                / baseline_seconds
                - 1.0
            )
            < 0.5
        ),
        "header_bytes_linear_in_experts": bool(
            overhead_100["header_bytes"] == max(expert_counts) * HEADER_BYTES_PER_EXPERT
        ),
        "verifier_cost_measured": bool(
            all(
                variants[name]["measured"][str(n)]["verify_all_valid"]
                for name in variants
                for n in expert_counts
            )
        ),
        "decision_computed": bool(decision["decision"] in ("keep_expert_hash_header_rule", "drop_expert_hash_header_rule")),
        "honesty_marks_stub_vs_real_forward": bool(
            "NOT a model forward" in HONESTY["pow_variants"]["sha256_stub"]
            and "mining time" in HONESTY["serving_proof"]
            and "SPEC 7" in HONESTY["serving_proof"]
        ),
    }

    # decision must be consistent with its own criteria (no hand-set flag)
    expected_keep = bool(decision["overhead_ok"] and decision["any_variant_mode_scales"])
    checks["decision_matches_criteria"] = bool((decision["decision"] == "keep_expert_hash_header_rule") == expected_keep)

    results = {
        "task": "w24_expert_hash_header / PoW cost measurement only (REBUILD v0.2 step 6 gate)",
        "generated_unix": int(time.time()),
        "environment": {
            "machine": platform.machine(),
            "platform": platform.platform(),
            "processor": _cpu_brand(),
            "cpu_count": os.cpu_count(),
            "python": sys.version.split()[0],
            "numpy": np.__version__,
            "mlx_forward_available": bool(forward_available),
            "mlx_forward_error": forward_error,
            "checkpoint": str(resolve_checkpoint(checkpoint)),
            "ideal_cpu_workers_for_projection": ideal_cpu_workers,
        },
        "parameters": {
            "manifest_slot": slot,
            "seed": seed,
            "baseline_seconds_per_block": baseline_seconds,
            "expert_counts": expert_counts,
            "header_bytes_per_expert": HEADER_BYTES_PER_EXPERT,
            "watt_assumptions": WATTS_ASSUMED,
            "stub_calibration_hashes": stub_calibration_hashes,
            "forward_calibration_hashes": forward_calibration_hashes,
            "stub_measure_bits_cap": stub_measure_bits_cap,
            "forward_measure_bits_cap": forward_measure_bits_cap,
        },
        "honesty": HONESTY,
        "variants": variants,
        "overhead_by_experts": overheads,
        "decision": decision,
        "recommendation": {
            "decision": decision["decision"],
            "step_6_header_rule_exists": decision["step_6_header_rule_exists"],
            "plain": (
                "DROP the expert_hash header rule; do not add step 6 to the qwencoin header at any height. "
                "Keep manifest(S) as the only anchor of expert hashes (Solana/cairn order) and SPEC 7 as the "
                "serving proof. An optional non-consensus expert_hash metadata field buys nothing the manifest "
                "does not already give."
                if decision["decision"] == "drop_expert_hash_header_rule"
                else "KEEP the expert_hash header rule: overhead is negligible, serial block time stays within 2x "
                "baseline at 100 experts and per-expert PoW work stays >= 0.5 s; activate at a named height."
            ),
            "numbers": {
                "stub_hashrate_hps": stub_hr["hashrate_hps"],
                "stub_baseline_bits": variants["sha256_stub"]["baseline_difficulty_bits_per_expert"],
                "forward_hashrate_hps": (
                    variants["holoio_forward"]["hashrate"]["hashrate_hps"] if forward_available else None
                ),
                "forward_baseline_bits": (
                    variants["holoio_forward"]["baseline_difficulty_bits_per_expert"] if forward_available else None
                ),
                "overhead_100_us": round(
                    overhead_100["manifest_build_ms"] * 1000.0
                    + overhead_100["manifest_lookup_total_us"]
                    + overhead_100["target_derivation_total_us"],
                    3,
                ),
                "header_bytes_100": overhead_100["header_bytes"],
                "serial_block_seconds_100_per_expert_fixed": {
                    k: v["per_expert_fixed"][max_n]["serial_block_seconds"] for k, v in projections.items()
                },
                "per_expert_seconds_100_aggregate_fixed": {
                    k: v["aggregate_fixed"][max_n]["per_expert_seconds"] for k, v in projections.items()
                },
                "verifier_seconds_100_per_block": {
                    k: v["aggregate_fixed"][max_n]["verifier_seconds_per_block"] for k, v in projections.items()
                },
            },
            "caveats": [
                "sha256_stub is a fast hash stub, NOT a model forward; it measures manifest/header/hash overhead only.",
                "holoio_forward runs the real 5.25M HoloIO-1 byte model on MLX (one PoW hash == one forward) so its hashrate is the realistic qwencoin cost; both variants still only prove work at mining time.",
                "PoW proves work at mining time, NOT that a serving node uses those weights. Serving proof stays SPEC 7 (slot-seeded challenge, top-k logit hash on pinned kernels, latency bound, checked on the answering endpoint).",
                "Exact-hash PoW over float logits is kernel/GPU dependent (SPEC 7 pinned-kernel issue); cross-machine reproducibility was not tested here.",
                "Single Apple M5 Pro only; multi-GPU / botnet parallel mining lowers effective per-block Sybil cost further (sequential per-expert projection is the miner-friendly upper bound).",
                "No power meter was read; CPU/wall/GPU seconds are the energy proxy and joule values are rough watt-assumption estimates.",
                "Mock manifest(S) uses synthetic expert hashes (sha256 of mock adapter ids), not real HF commit hashes or signed manifests.",
                "Block times are geometric random variables; projections use expected work 2^bits/hashrate.",
                "Verifier cost (1 forward per expert per block for holoio_forward) is feasible on one machine but forces every validator to run the expert model on matching kernels.",
            ],
        },
        "checks": checks,
        "passed": sum(1 for v in checks.values() if v),
        "total": len(checks),
        "all_checks_true": bool(all(checks.values())),
        "runtime_s": None,  # filled by main()
    }
    return results


def _cpu_brand() -> str:
    try:
        import subprocess

        out = subprocess.run(
            ["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, timeout=2
        )
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except Exception:
        pass
    return platform.processor() or "unknown"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Measure qwencoin-style expert_hash PoW cost at 10 vs 100 experts (measurement only)")
    ap.add_argument("--experts", default="10,100", help="comma-separated expert counts")
    ap.add_argument("--slot", type=int, default=SLOT_DEFAULT)
    ap.add_argument("--seed", type=int, default=SEED_DEFAULT)
    ap.add_argument("--baseline-seconds", type=float, default=BASELINE_SECONDS_DEFAULT)
    ap.add_argument("--out", default=str(ROOT / "results" / "pow_cost_measurement.json"))
    ap.add_argument("--stub-only", action="store_true", help="skip the real MLX forward variant")
    ap.add_argument("--checkpoint", default=None)
    ap.add_argument("--stub-calibration-hashes", type=int, default=120_000)
    ap.add_argument("--forward-calibration-hashes", type=int, default=96)
    ap.add_argument("--stub-measure-bits-cap", type=int, default=12)
    ap.add_argument("--forward-measure-bits-cap", type=int, default=5)
    args = ap.parse_args(argv)

    expert_counts = [int(x) for x in args.experts.split(",") if x.strip()]
    t0 = time.perf_counter()
    results = run_measurement(
        expert_counts=expert_counts,
        slot=args.slot,
        seed=args.seed,
        baseline_seconds=args.baseline_seconds,
        use_forward=not args.stub_only,
        checkpoint=args.checkpoint,
        stub_calibration_hashes=args.stub_calibration_hashes,
        forward_calibration_hashes=args.forward_calibration_hashes,
        stub_measure_bits_cap=args.stub_measure_bits_cap,
        forward_measure_bits_cap=args.forward_measure_bits_cap,
    )
    results["runtime_s"] = round(time.perf_counter() - t0, 3)

    out_path = pathlib.Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2) + "\n")
    print(f"wrote {out_path} in {results['runtime_s']}s")
    print(f"checks {results['passed']}/{results['total']} all_true={results['all_checks_true']}")
    d = results["decision"]
    print(f"decision: {d['decision']} (overhead_ok={d['overhead_ok']}, any_scales={d['any_variant_mode_scales']})")
    for line in d["reasons"]:
        print("  fail:", line)
    return 0 if results["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
