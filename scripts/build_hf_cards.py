#!/usr/bin/env python3
"""Build truthful Hugging Face cards for new HoloIO artifacts from local evidence JSON.

Writes into hf_cards/<repo>/README.md (and config.json for HoloIO model rungs) so the
cards can be reviewed in git before upload. No network calls here.
"""
from __future__ import annotations

import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "hf_cards"
COLLECTION = "https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e"
GITHUB = "https://github.com/staccDOTsol/holoio"

MODELS_LINE = (
    "**Models:** [HoloIO-1](https://huggingface.co/staccs/HoloIO-1) · "
    "[HoloIO-2](https://huggingface.co/staccs/HoloIO-2) · "
    "[HoloIO-3](https://huggingface.co/staccs/HoloIO-3) · "
    "[HoloIO-4](https://huggingface.co/staccs/HoloIO-4) · "
    "[Qwen4 Specialists](https://huggingface.co/staccs/Qwen4-35B-A3B-HoloIO-Specialists) · "
    "[Qwen3.5 Specialists](https://huggingface.co/staccs/Qwen3.5-0.8B-HoloIO-Specialists) · "
    f"**Collection:** [HoloIO Lab]({COLLECTION})"
)


def write(repo: str, name: str, text: str) -> None:
    p = OUT / repo / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def table(headers: list[str], rows: list[tuple[str, ...]]) -> str:
    out = "| " + " | ".join(headers) + " |\n|" + "|".join(["---"] * len(headers)) + "|\n"
    out += "\n".join("| " + " | ".join(r) + " |" for r in rows)
    return out


def holoio_rung_card(rung: str, ckpt: pathlib.Path, eval_name: str, sha256: str, size_bytes: int, params: str, layers: str) -> str:
    d = json.loads((ROOT / "results" / eval_name).read_text())
    h = d["heldout_exact"]
    meta = d.get("meta", {})
    rows = []
    for task, v in sorted(h["per_task"].items()):
        rows.append((task, f"{v['ok']}/{v['n']} ({v['acc'] * 100:.2f}%)"))
    rows.append(("**Overall**", f"**{h['ok']}/{h['n']} = {h['overall'] * 100:.2f}%**"))
    baseline = meta.get("baseline", "")
    redesign = meta.get("redesign", "")
    step = meta.get("step", "20000")
    data_seed = meta.get("data_seed", "")
    cfg = json.loads(meta.get("config", "{}"))
    extra = ""
    if rung == "3":
        extra = (
            "\n## Relation to the ladder\n\n"
            "- HoloIO-3 v4 is the first rung to clear the HoloIO-2 seed-9109 baseline of 390/436 = 89.45%: "
            "432/436 = 99.08% (+42 items).\n"
            "- HoloIO-4 (143.8M params, next ~150M rung) was trained after this and measured 428/436 = 98.17% on the same seed, "
            "4 items below HoloIO-3 v4; HoloIO-3 v4 remains the rung that cleared the fresh-seed bar.\n"
            "- It is not exact: misses were ack 1/40, ctx 2/40 and echo 1/40.\n"
        )
    else:
        extra = (
            "\n## Config and ladder status\n\n"
            "- Params: 143,825,760 from `configs/holoio4.json`: vocab 272, dim 864, 16 layers, 12 heads, ff 2304, max_len 176. "
            "The ladder targets about 3x per rung (5.25M, 14.37M, 48.1M, ~150M, ~500M), so ~150M is the next rung after HoloIO-3.\n"
            "- Seed 9109 result: 428/436 = 98.17%, below HoloIO-3 v4 (432/436 = 99.08%) on the same seed by 4 items. "
            "It does not clear the publish requirement that a fresh seed result beats the previous rung.\n"
            "- Misses: bt_msg 1/36, dns_q 4/40, echo 1/40, http_req 1/40, http_resp 1/40.\n"
            "- Status: configured and measured rung; not promoted as a published base above HoloIO-3 v4.\n"
        )
    return f"""---
license: mit
tags: [holoio, byte-level, byte-native, transformer, ladder, rung, holoio-{rung}, protocol, safetensors]
library_name: custom
pipeline_tag: text-generation
---

<!-- holoio-bookend-top -->
> **HoloIO Lab - byte-native, verifiable I/O.** One live check: [`/holoio/v1/run?task=ack&src=000000070040`](https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040) - HoloIO-1 Ed25519 receipt, key pinned in Solana memo `4PQxcE6w...`.
> {MODELS_LINE} · **No outside verifier yet · Coin not minted**
<!-- /holoio-bookend-top -->

# HOLOIO-{rung} - {params} byte-native I/O model (final {step})

**Fresh held-out seed {d.get('heldout_seed')}: {h['ok']}/{h['n']} = {h['overall'] * 100:.2f}% exact** · {params} params · corpus v2 · **self-run, canonical false, no outside verifier**

Byte-native transformer ({layers}) trained on fresh data every step (`{redesign}`, data_seed {data_seed}). Checkpoint format is `holoio-1` safetensors.

## Fresh held-out result (seed {d.get('heldout_seed')}, eval backend `{d.get('backend')}`)

{table(["Task", "Exact"], rows)}

Baseline recorded in eval meta: {baseline}. Eval elapsed: {d.get('elapsed_s')} s.

## Training

- Final optimizer step: {step}
- Redesign / data: `{redesign}`, data_seed {data_seed}
- Overlap scope: {meta.get('overlap_scope', 'variable bytes strict 13-gram clean')}
- Eval seed set filtered clean: {meta.get('eval_seeds_filtered', '')}
- Eval seed: {d.get('heldout_seed')}

## Checkpoint

- `model.safetensors` - {size_bytes} bytes, sha256 `{sha256}`
- `config.json` - architecture + config from eval meta
- `evidence/{eval_name}` - self-run eval JSON
{extra}
## Honest limits

- All numbers here are self-run by the HoloIO project (chi-1, torch CPU reference) and have not been independently verified.
- `canonical: false` in the live registry; no outside verifier exists yet.
- HoloIO-1 remains the live receipt endpoint (`rpc.holosol.xyz/holoio/v1/run`); HoloIO-3 and HoloIO-4 are ladder checkpoints with self-run eval evidence.
- This card reports the measured result even where a larger rung scored lower than a smaller one.

## Links

- Code + evidence: {GITHUB}
- Collection: {COLLECTION}
- Live model registry: https://rpc.holosol.xyz/v1/models
"""


def main() -> None:
    # HoloIO-3
    h3 = json.loads((ROOT / "results/eval_holoio3_v4_seed9109.json").read_text())
    cfg3 = json.loads(h3["meta"]["config"])
    write("HoloIO-3", "README.md", holoio_rung_card("3", ROOT / "results/holoio3_v4_final.safetensors", "eval_holoio3_v4_seed9109.json", "7bdf916fbbdf7239f69984ffdf8255eb815d9884a6ae07311b2ea0bff164523c", (ROOT / "results/holoio3_v4_final.safetensors").stat().st_size, "48,103,488", "12 layers, dim 576, 9 heads, ff 1536, max_len 176, 272-token vocab"))
    write("HoloIO-3", "config.json", json.dumps({"schema": "holoio/ladder_config/1", "rung": "holoio-3", "checkpoint_sha256": "7bdf916fbbdf7239f69984ffdf8255eb815d9884a6ae07311b2ea0bff164523c", "checkpoint_bytes": (ROOT / "results/holoio3_v4_final.safetensors").stat().st_size, **cfg3}, indent=2) + "\n")

    # HoloIO-4
    h4 = json.loads((ROOT / "results/eval_holoio4_seed9109.json").read_text())
    cfg4 = json.loads(h4["meta"]["config"])
    write("HoloIO-4", "README.md", holoio_rung_card("4", pathlib.Path("/tmp/release_ev/holoio4.safetensors"), "eval_holoio4_seed9109.json", "abe0c2e2a644eef5ecd81eba7807ab8b6928e8fed208561d14f09de1914602a2", 575317984, "143,825,760", "16 layers, dim 864, 12 heads, ff 2304, max_len 176, 272-token vocab"))
    write("HoloIO-4", "config.json", json.dumps({"schema": "holoio/ladder_config/1", "rung": "holoio-4", "checkpoint_sha256": "abe0c2e2a644eef5ecd81eba7807ab8b6928e8fed208561d14f09de1914602a2", "checkpoint_bytes": 575317984, **cfg4}, indent=2) + "\n")

    # Qwen4 specialists
    q4 = json.loads((ROOT / "results/qwen4_specialists_summary.json").read_text())
    rows4 = []
    for s in sorted(q4["specialists"], key=lambda x: x["category"]):
        eb, ea = s["eval_base"], s["eval_after"]
        rows4.append((s["category"], str(eb["ok"]), f"{ea['ok']}/{ea['n']} ({ea['acc']:.1f})", "yes" if s["improved"] else "no", s["adapter_sha256"][:12]))
    improved4 = sum(1 for s in q4["specialists"] if s["improved"])
    ones = sum(1 for s in q4["specialists"] if s["eval_after"]["acc"] == 1.0)
    q4_card = f"""---
license: apache-2.0
base_model: Qwen/Qwen4-35B-A3B
library_name: peft
tags: [holoio, specialists, peft, lora, qwen4, mixture-of-experts, arrow-router, hfindex]
pipeline_tag: text-generation
---

<!-- holoio-bookend-top -->
> **HoloIO Lab - byte-native, verifiable I/O.** {MODELS_LINE}
> **Status:** self-run exact-match eval (10 held-out items per category), canonical false, no independent verifier yet.
<!-- /holoio-bookend-top -->

# Qwen4-35B-A3B HoloIO Specialists - 15 category LoRA adapters

**15/15 category adapters improved over base** on self-run exact-match eval: {ones} categories at 1.0, retrieval-embedding 0.9, coding 0.9, structured-output 0.7. Base `Qwen/Qwen4-35B-A3B` scored 0/10 on every category's held-out slice before training.

This repo contains 15 PEFT LoRA adapters (rank 8, alpha 16) for `Qwen/Qwen4-35B-A3B` (Qwen4 MoE), one per specialist category, plus manifests, serving/training code, and evidence. They are served live and routed by the HoloIO Arrow router.

## Categories and self-run eval

{table(["Category", "Base", "After", "Improved", "Adapter sha256"], rows4)}

Each category used 200 generated training examples (seed 8401), 10 held-out eval items, 140 optimizer steps, lr 2e-4, bf16 on 2x RTX PRO 6000 Blackwell. The first 9 categories trained at batch 4; the remaining 6 trained at batch 2 to avoid a MoE backward OOM. Each category manifest records the exact batch and adapter sha256.

## Repository layout

- `<category>/adapter_model.safetensors` - PEFT LoRA adapter
- `<category>/adapter_config.json` - PEFT config (r=8, alpha=16, 14 target module patterns)
- `<category>/manifest.json` - training + eval manifest, base_samples/after_samples, adapter sha256
- `summary.json` - nested summary across all 15 categories
- `evidence/qwen4_specialists_summary.json` - flat evidence summary
- `evidence/arrow_live_eval.json` - live Arrow router eval (56/60 fresh prompts, 14 non-gated categories 4/4, legal gated)
- `scripts/train_qwen4_specialists.py`, `scripts/serve_qwen4_specialists.py` - trainer and multi-adapter server
- `docs/QWEN4_FLEET.md` - fleet notes

## Live serving

- Specialist server: `https://ntbpoovu0bv5o9-19123.proxy.runpod.net`
  - `GET /health`, `GET /models`
  - `POST /specialist` with `{{"specialist": "crypto", "prompt": "Convert hex 0xff to decimal. Answer with the integer only.", "max_new_tokens": 16}}` -> returns `output: "255"`, `adapter_sha256`, `eval_base`, `eval_after`
- Registry: `https://rpc.holosol.xyz/v1/models` lists 37 models / 30 specialists (15 Qwen3.5-0.8B + 15 Qwen4-35B-A3B).
- Auto routing: Arrow two-hop classifier + GenKnowSub/trust on serve-b picks a confident category, then the Qwen4 specialist executes. Example live traces: crypto margin 0.847 -> `qwen4-35b-a3b/crypto` -> `255`; structured-output margin 0.909 -> exact JSON; security margin 0.948 -> `XSS`. The live Arrow router gates `legal` out of confident category routing; explicit legal specialist calls still work.

## Loading with PEFT

```python
from peft import PeftModel

model = PeftModel.from_pretrained(
    base_model,
    "staccs/Qwen4-35B-A3B-HoloIO-Specialists",
    subfolder="crypto",
)
```

The `adapter_config.json` maps to `Qwen4MoeForConditionalGeneration`; 14 target module patterns include attention projections, MoE expert projections, `shared_expert_gate` and `index_qk_proj`.

## Honest limits

- 10 held-out items per category is a small self-run eval slice; the base scored 0 on these exact-match single-answer items, but that does not mean the adapters solve the category in general.
- The eval data is generated category-template data (`train_hfindex_specialists.gen_example`), not held-out human/benchmark data. After training, first-line output truncation is applied in the server, matching the eval scoring rule.
- Novel prompts outside the template style can still be verbose, malformed, or wrong. A live smoke test of a coding prompt returned a multiple-choice-looking line; finance returned a long number string on a simple-interest prompt.
- Legal is gated out of Arrow category routing on the live router, so Auto does not select the legal specialist; explicit specialist requests work.
- Self-run only: `canonical: false`, no outside verifier, no independent benchmark validation yet.

## Links

- Code + evidence: {GITHUB}
- Collection: {COLLECTION}
- Dataset card for the cairn coordination set: https://huggingface.co/datasets/staccs/holoio-cairns
"""
    write("Qwen4-35B-A3B-HoloIO-Specialists", "README.md", q4_card)
    # save nested summary + evidence
    write("Qwen4-35B-A3B-HoloIO-Specialists", "summary.json", json.dumps({"schema": "holoio/specialist_speedrun/1", "base": "Qwen/Qwen4-35B-A3B", "seed": 8401, "total": len(q4["specialists"]), "improved_count": improved4, "categories": sorted(s["category"] for s in q4["specialists"])}, indent=2) + "\n")
    write("Qwen4-35B-A3B-HoloIO-Specialists", "evidence/qwen4_specialists_summary.json", json.dumps(q4, indent=2) + "\n")
    write("Qwen4-35B-A3B-HoloIO-Specialists", "evidence/arrow_live_eval.json", (ROOT / "results/arrow_live_eval.json").read_text())

    # Qwen3.5 specialists
    q35 = json.loads((ROOT / "results/specialist_speedrun_v2.json").read_text())
    rows35 = []
    improved35 = 0
    for r in sorted(q35["results"], key=lambda x: x["hfindex_category"]):
        eb, ea = r["eval_base"], r["eval_after"]
        if r["improved"]:
            improved35 += 1
        rows35.append((r["hfindex_category"], f"{eb['acc']:.3f}", f"{ea['acc']:.3f} ({ea['ok']}/{ea['n']})", "yes" if r["improved"] else "no", r["adapter_sha256"][:12]))
    q35_card = f"""---
license: apache-2.0
base_model: Qwen/Qwen3.5-0.8B
library_name: custom
tags: [holoio, specialists, lora, qwen3.5, arrow-router, hfindex]
pipeline_tag: text-generation
---

<!-- holoio-bookend-top -->
> **HoloIO Lab - byte-native, verifiable I/O.** {MODELS_LINE}
> **Status:** self-run exact-match eval (60 held-out items per category), canonical false, no independent verifier yet.
<!-- /holoio-bookend-top -->

# Qwen3.5-0.8B HoloIO Specialists - 15 category LoRA adapters (v2)

**{improved35}/15 categories improved over base** on 60 self-run held-out items per category. Legal was unchanged at 1.0 -> 1.0 and is gated out of live Arrow routing. Weak categories are reported honestly: crypto 0.05, coding 0.567, science-medical 0.617.

Each category is a custom low-rank adapter (rank 8, alpha 16, scale 2.0, 114 target modules across 8 projection types: q/k/v/o/out/gate/up/down), stored as `adapter.safetensors` + `manifest.json`. This is HoloIO's own MultiLoRA format used by `scripts/serve_holoio_ladder.py`, not PEFT `adapter_model.safetensors` format.

## Categories and self-run eval (v2)

{table(["Category", "Base acc", "After acc", "Improved", "Adapter sha256"], rows35)}

Training per category: 260 generated training items, 60 held-out eval items, seed 8401, 220 optimizer steps, batch 4, lr 2e-4, rank 8, alpha 16, scale 2.0. The adapter files in this repo match the v2 speedrun sha256 values recorded in `evidence/specialist_speedrun_v2.json`.

## Repository layout

- `<category>/adapter.safetensors` - custom HoloIO LoRA tensors (`<module>.a`, `<module>.b`)
- `<category>/manifest.json` - modules, hyperparameters, eval_base/after, adapter sha256
- `evidence/specialist_speedrun_v2.json` - full v2 speedrun evidence
- `scripts/train_hfindex_specialists.py`, `scripts/serve_holoio_ladder.py` - trainer and router/server

## Live serving

- Registered in `https://rpc.holosol.xyz/v1/models` as `qwen3.5-0.8b/<category>` (30 specialists total: 15 Qwen3.5 + 15 Qwen4).
- Served by `https://n3vx92vid6irhx-19123.proxy.runpod.net` (Arrow router live on serve-b).
- Auto routing prefers the live Qwen4 specialist entry for a category, with Qwen3.5-0.8B specialists available as explicit/fallback entries.

## Honest limits

- 60 self-run held-out items per category, generated category-template data (`train_hfindex_specialists.gen_example`), not independent benchmarks.
- Weak categories: crypto 0.05 (3/60), coding 0.567 (34/60), science-medical 0.617 (37/60).
- Legal did not improve (1.0 -> 1.0) and is gated out of Arrow routing; explicit legal calls still work.
- Custom adapter format: load with HoloIO's script; PEFT `PeftModel` will not read `adapter.safetensors` directly.
- Self-run only: `canonical: false`, no outside verifier.

## Links

- Code + evidence: {GITHUB}
- Collection: {COLLECTION}
- Live model registry: https://rpc.holosol.xyz/v1/models
"""
    write("Qwen3.5-0.8B-HoloIO-Specialists", "README.md", q35_card)
    write("Qwen3.5-0.8B-HoloIO-Specialists", "evidence/specialist_speedrun_v2.json", json.dumps(q35, indent=1) + "\n")

    # Cairn dataset card
    cairn_card = f"""---
license: cc0-1.0
tags: [holoio, cairn, coordination, receipts, solana, ed25519, protocol]
---

<!-- holoio-bookend-top -->
> **HoloIO Lab - byte-native, verifiable I/O.** {MODELS_LINE}
> **Status:** live coordination API + engine deployed; canonical false until k distinct independently staked verifiers exist.
<!-- /holoio-bookend-top -->

# HoloIO Cairns - signed coordination posts on any transport

This dataset mirrors canonical `holo/cairn/1` cairn posts and merkle leaf batches used by the HoloIO swarm. Posts are signed JSON (Ed25519) with sorted keys and no whitespace, <=2000 bytes, fields kind/task/prev/slot/body/lease/score/key/sig. The dataset is a transport mirror; a merkle root is anchored to Solana as a memo.

## Live endpoints

- Protocol API (auto-verifies signature + PoW, dedupes, derives task state):
  - `POST/GET https://rpc.holosol.xyz/holoio/v1/cairns`
  - `GET https://rpc.holosol.xyz/holoio/v1/cairns/state` (live: 2 tasks, 5 posts)
  - `POST https://rpc.holosol.xyz/holoio/v1/cairns/anchor` (merkle root)
- Live anchored batch: Solana memo tx `2z8h9NR9DCGZ17H1mTv5cEAWYit2HJMxrcmS8VRkNVKAWkRoWevwBNiYp9qapuELhoqqVh7Wd5TvFA5MX3ihGBH5` at slot `482534125` (receipt slots 482534118/119, max delta 7 <= 150 window).
- Fact-graph engine (vendored `staccDOTsol/cairn`): `https://rpc.holosol.xyz/cairn/` with projects, facts, intents, hints, reason/claim/heartbeat/release, complete/reopen, export, settings and UI. Live project `proj_001` ("HoloIO Cairn", origin -> ship all spec items).
- CLI: `holo cairn keygen|post|verify|anchor|submit|state`, `holo cairn engine projects|show|create|hint|intent|export`.
- Python SDK: `cairn_make_post`, `cairn_verify_post`, `cairn_submit`, `cairn_state`, `cairn_engine_projects`, `cairn_engine_project`, `cairn_engine_create_project`, `cairn_engine_add_hint`, `cairn_engine_add_intent`, `cairn_engine_export`.

## Contents

- `cairns/` - individual signed cairn JSON posts keyed by content hash
- `leaves/` - merkle leaves used for Solana anchor batches

## Honest limits

- Derived task state can reach `verified_unconfirmed` with a distinct verifier key, but `canonical: false` until k distinct independently staked verifiers exist.
- No independent outside auditor yet; spec section 15 item 3 (live spot-check audits at p_audit) remains false.
- Live anchored batch evidence is self-run and recorded in the GitHub repo (`results/live_anchored_cairn_batch.json`, `results/rebuild_gates.json`).

## Links

- Code + evidence: {GITHUB}
- Collection: {COLLECTION}
"""
    write("holoio-cairns", "README.md", cairn_card)
    print("wrote cards to", OUT)


if __name__ == "__main__":
    main()
