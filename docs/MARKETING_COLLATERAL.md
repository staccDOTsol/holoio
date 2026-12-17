<!-- holoio-bookend-top -->
> **HoloIO Lab — byte-native, verifiable I/O.** One live check: [`/holoio/v1/run?task=ack&src=000000070040`](https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040) — Ed25519 receipt, key pinned in Solana memo `4PQxcE6w…`, verify with [`scripts/verify_holoio1.py`](scripts/verify_holoio1.py).
> **Models:** [HoloIO-1](https://huggingface.co/staccs/HoloIO-1) · [HoloIO-2](https://huggingface.co/staccs/HoloIO-2) · **Collection:** [HoloIO Lab](https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e) · **Gates:** 1–5 + 7 PASS (self-run), 6 measured/dropped · **No outside verifier yet · Coin not minted**
<!-- /holoio-bookend-top -->

# HoloIO marketing collateral (truth-checked)

> **Privacy first. Abliterated first. No operator.** No account. No tracking scripts. Models abliterated by default with signed receipts. Same site hosted on Tor: ngdvblcxyxatwwm453lijliu6kt5lekfieoil6qx6a45kakoncshczid.onion.

## One-liner
**Privacy first. Abliterated first. No operator.** No account. No tracking scripts. Models abliterated by default with signed receipts. Same site hosted on Tor: ngdvblcxyxatwwm453lijliu6kt5lekfieoil6qx6a45kakoncshczid.onion.

## Litmus (SPEC v0.38)
Every good public benchmark of every capability, run 24/7 in repeat on a Cherry box, published in real time: suite via lm-evaluation-harness (MMLU-Pro, GPQA Diamond, GSM8K, MATH-500, AIME, HumanEval+, MBPP+, LiveCodeBench, BBH, ARC-Challenge, IFEval, RULER, BFCL, MGSM, TruthfulQA, HellaSwag, WinoGrande, XSTest, OR-Bench-Hard-1K). Frontier score cached per model date; every training set deduplicated against suite items (13-gram overlap). Not yet running.

## Scoreboard & benchmark index (SPEC v0.39/v0.40)
17 capability rows from knowledge/math/code/reasoning/long-context/agents/factuality/domain/multimodal/games to over-refusal and HoloIO protocol families, each reporting score, USD cost per item, tokens, and time-to-done p50/p95. Every served model replays byte-exact on the integer CPU reference kernel. The swarm **never pays frontier API fees**: frontier numbers come only from published leaderboards, Epoch AI Benchmarking Hub, and model cards, each cited with date/harness; rows without a published frontier score are marked unmatched. Not yet running.

## Elevator pitch
**Privacy first. Abliterated first. No operator.** No account. No tracking scripts. Models abliterated by default with signed receipts. Same site hosted on Tor: ngdvblcxyxatwwm453lijliu6kt5lekfieoil6qx6a45kakoncshczid.onion.

## Pitch
**Condor maths by the Air Force with PlayStations.** In 2010 AFRL built the Condor Cluster from ~1,700 PS3s + 156 Tesla GPUs (~500 TFLOPS peak, 271.6 sustained, ~$2M). HoloIO does the cheap-fleet version with Macs, an AMD box, rented GPUs, a ladder of small byte-native bases and routed specialists. Frontier scoreboard (Dec 17): **0 families measured, 0 won** — scored family by family on same public benchmark items, fresh seed, same script. Ladder rungs ~3x bigger one at a time (HoloIO-3 48.1M training).

## Short bio
**Privacy first. Abliterated first. No operator.** No account. No tracking scripts. Models abliterated by default with signed receipts. Same site hosted on Tor: ngdvblcxyxatwwm453lijliu6kt5lekfieoil6qx6a45kakoncshczid.onion.
HoloIO Lab builds byte-native models (raw bits in, raw bits out) and verifiable receipts. HoloIO-1 is a 5.25M model served at `https://rpc.holosol.xyz/holoio/v1/run` with an Ed25519-signed receipt: model sha, input sha, output sha, finalized Solana slot, body sha. The signing key is pinned in Solana memo `4PQxcE6wfFTqwBiMgYLAiAXUNybx9SR5YgHz8u3wRM5cnYjW2oicpWgWVfB5Est2mj3PMsoxtjL4gVViYPARzdNk` and read through holosol + one independent RPC. HoloIO-2 is 14.37M, 394/436 = 90.37% on fresh held-out seed 7007 (not exact; ctx 19/40, dns_q 20/40). Gates 1–5 + 7 pass (self-run); no outside verifier yet; the coin is not minted.

## Launch post (truthful, post only the hit row)
> **Privacy first. Abliterated first. No operator.** No account. No tracking scripts. Models abliterated by default with signed receipts. Same site hosted on Tor: ngdvblcxyxatwwm453lijliu6kt5lekfieoil6qx6a45kakoncshczid.onion.
>
> **HoloIO-1 is live at one URL, and you can check the answer yourself.**
> `curl -sD- "https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040"`
> Ed25519 receipt over model sha, input sha, output sha and a finalized Solana slot. Key pinned in a Solana memo (read via two RPCs). Verify locally: `python scripts/verify_holoio1.py --task ack --src 000000070040 --checkpoint model.safetensors` — fetches, checks the signature, reruns HoloIO-1, compares output sha.
> 5.25M byte-native model. `payment: null`, `verification: unverified`. No audits live, no outside verifier yet, coin not launched. A replayable receipt ties an answer to a model; nothing else is claimed.

## X / degen post
> 5.25M params. Raw bytes only. One `curl` and an Ed25519 receipt you can verify against a key pinned on Solana.
> Not a roadmap — a running endpoint and a 20-line verifier. `payment: null`. No token required to call. Coin not launched.
> `/holoio/v1/run` · key memo `4PQxcE…` · verify: `scripts/verify_holoio1.py`

## Links
- Live HoloIO-1 endpoint: https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040
- Public key endpoint: https://rpc.holosol.xyz/holoio/v1/pubkey
- Manifest-gated `/v1/models`: https://rpc.holosol.xyz/v1/models (`listed: true`, `canonical: false`; signed hash list until f can assign verifiers; stale slot → 409)
- GitHub: https://github.com/staccDOTsol/holoio
- HF collection: https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e
- HF models: https://huggingface.co/staccs/HoloIO-1 · https://huggingface.co/staccs/HoloIO-2
- Verify docs: `docs/HOLOIO1_ENDPOINT.md`, `docs/HOLOIO1_PUBKEY.json`, `docs/HOLOIO_MANIFEST.json`

## Truth footnotes (must stay attached)
- Gates 1–5 and 7 pass on self-run evidence (`results/rebuild_gates.json`, `pass_count: 6`; Gate 6 was measured and dropped). No outside verifier has checked any of it.
- HoloIO-1 stress: 320/320 mac1, 600/600 AMD Vulkan, mac2 319/320 first pass with one UDP timeout whose retry matched.
- HoloIO-2: fresh seed 7007 394/436 = 90.37%; original seed 3003 re-eval 391/436 = 89.68%; not exact (weak ctx, dns_q).
- Manifest `/v1/models` is slot-pinned gating against a signed hash list, **not** a canonical manifest; canonical needs verify cairns from k distinct staked keys not the worker, impossible on day one with only Stacc's keys.
- Coin $HOLOIO is **not minted/launched**. Cherry budget read once: €649.84 balance, cap €324.92, 30-day live reserve €425.95, usable cap €223.89, recorded in cairn `4c784031af12…`.
- A replayable receipt moves one row: answer tied to a model. It does not move weights, operators, fraud proofs or the coin.

<!-- holoio-bookend-bottom -->
---
### HoloIO Lab — verify everything, trust nothing you can't replay
- **Live call:** `curl -sD- "https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040"` → hr1 Ed25519 receipt (`model_sha`, `input_sha`, `output_sha`, finalized `slot`, `f`, `body` hash)
- **Verify locally:** `python scripts/verify_holoio1.py --task ack --src 000000070040 --checkpoint model.safetensors` (checks pinned key from Solana memo via holosol + independent RPC, reruns HoloIO-1, compares output sha)
- **Models:** HoloIO-1 5.25M exact codec/byte model · HoloIO-2 14.37M fresh seed 7007 **394/436 = 90.37%** (not exact; original seed 3003 391/436 = 89.68%)
- **Truth:** Gates 1–5 + 7 PASS self-run, Gate 6 measured/dropped; `/v1/models` is slot-pinned `listed: true, canonical: false` signed hash list; no outside verifier yet; coin not minted.
- **Links:** [GitHub](https://github.com/staccDOTsol/holoio) · [Collection](https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e) · [HoloIO-1](https://huggingface.co/staccs/HoloIO-1) · [HoloIO-2](https://huggingface.co/staccs/HoloIO-2) · [endpoint brief](docs/HOLOIO1_ENDPOINT.md) · [marketing collateral](docs/MARKETING_COLLATERAL.md)
*MIT. Experimental research software — verify everything, trust nothing you can't replay.*
<!-- /holoio-bookend-bottom -->
