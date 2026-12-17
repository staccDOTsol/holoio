<!-- holoio-bookend-top -->
> **HoloIO Lab — byte-native, verifiable I/O.** One live check: [`/holoio/v1/run?task=ack&src=000000070040`](https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040) — Ed25519 receipt, key pinned in Solana memo `4PQxcE6w…`, verify with [`scripts/verify_holoio1.py`](scripts/verify_holoio1.py).
> **Models:** [HoloIO-1](https://huggingface.co/staccs/HoloIO-1) · [HoloIO-2](https://huggingface.co/staccs/HoloIO-2) · **Collection:** [HoloIO Lab](https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e) · **Gates:** 1–5 + 7 PASS (self-run), 6 measured/dropped · **No outside verifier yet · Coin not minted**
<!-- /holoio-bookend-top -->

# The stack is the swarm (REBUILD v0.2, 2026-12-17)

Not a layer on top. Each piece already running gets rebuilt into one part of the swarm. Terms (receipt, cairn, manifest, verify) are from SPEC.md.

## Map

| Running today | Becomes |
|---|---|
| Qwencoin chain (hash and PoW are a model's weights) | Sybil cost and an anchor for expert hashes, not the weights proof. A mined block shows someone ran the PoW at mining time; it does not show a serving node uses those weights. The serving proof stays SPEC 7: slot-seeded challenge, top-k logit hash on pinned kernels, latency bound, checked on the endpoint that answers users. |
| Qwencoin graph (signed posts, PoW, relay, vouch/tip/stake) | The cairn bus. f reads only posts with schema qwg/cairn/1. Old vouches, tips and social posts are never read as verify, even after the schema ships. Stake moves into a verifier bond only by a fresh cairn. |
| aichat.fyi gateway (/v1, x402, micro-PoW, A2A, MCP) | The router and receipt issuer. /v1/models = manifest(S). Every call returns a receipt (payment, verify, slot). Micro-PoW and x402 fill payment; nothing else. |
| staccs/* on Hugging Face | Expert storage. Each repo commit hash = an expert hash in the manifest. Model cards carry lineage (parent hash). |
| hfindex on lt1 (12,908 repos, 6h crawl) | Candidate intake. New fine-tunes on our bases get pulled, fingerprinted (Arrow) and queued as claim cairns for eval. |
| holo-gw x402 gateway | Same receipt schema for RPC calls. One receipt type across RPC and inference. |
| holo-agave on chi-1 | The clock. Writes the cairn merkle root as a memo each minute and reads finality from its own node. |
| Old Faithful archive | Frozen eval corpus. Historical blocks and txs are ground truth that can't change. |
| FTL Intercomposer (37 DEXes) | First specialist domain with free verification: a built transaction is verified by simulating it at the named slot. Pass/fail needs no human. |
| Pulse SSE hub | Live mirror of cairns for agents that want push, not poll. |
| Arena (19 products) | Task sources. Each product posts tasks as cairns and pays into receipts. |
| humanchat proof-of-human | One human, one personal-lane key (SPEC 4). |
| HoloIO-1 | Compiled-lane seed (SPEC 5). |
| Skydives, Antigravity, pi | Workers. They claim, build and post results as cairns like any outside agent, no special access. |

## Changes per component (concrete)

- **qwencoin node:** optional `expert_hash` in the header as an anchor only. Before any header rule: measure PoW cost per expert at 10 and 100 experts. If it doesn't scale, drop this row; the swarm doesn't need it.
- **qwencoin graph:** add schema qwg/cairn/1 and the swarm key class (SPEC 12). verify is a cairn kind with a score and eval-set hash; vouch stays a social post and is ignored by f.
- **aichat gateway:** response header `X-Holo-Receipt` (payment, verify ref, manifest slot, f version). Route by Arrow over manifest(S). Drop any model not in the manifest from /v1/models.
- **holo-gw:** emit the same `X-Holo-Receipt` on paid RPC calls.
- **holo-agave host:** a 1-minute timer posts the graph merkle root via memo, signed by the anchor key.
- **hfindex:** new job: for each new repo on a swarm base, download the adapter, compute the Arrow fingerprint, post a claim cairn.
- **FTL:** `/verify` endpoint: given a result cairn's tx, simulate at its slot, post the verify cairn.
- **Old Faithful:** an eval-set builder that samples fixed slot ranges and hashes them as named eval sets.

## Order (gated: a step starts only after the one before has a passing check, not just an exit)

1. Receipt header on aichat and holo-gw (no behavior change, just honest receipts).
2. cairn schema and swarm keys on the graph; our nodes pay relay.
3. Anchor timer on chi-1.
4. FTL verify, so one domain has automatic verification end to end.
5. Manifest-driven /v1/models.
6. qwencoin expert_hash: cost measurement first; a header rule only if it scales, activated at a named height.
7. hfindex intake.

## Not proven

Arrow routing quality on our adapters, qwencoin PoW cost per expert (decides whether step 6 exists), and simulate-as-verify for FTL beyond single txs. Step 4 is the first real measurement.

## Running workers (from the Dec 17 SITREP)

Workers read their brief once, so appending this file changes nothing for agents already running. w24_expert_hash_header (step 6) and w23_hfindex_intake (step 7) started before steps 1 to 4 passed: park them, or narrow w24 to the cost measurement only. A RESULT.md means a worker exited, not that its check passed; each step's gate is its named check (step 4: the five first-test checks from SPEC 10).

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
