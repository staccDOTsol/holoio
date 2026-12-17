# Live Arrow routing on the specialist fleet

Implemented in `scripts/serve_holoio_ladder.py` + `swarm/router.py`.
Live endpoint: `POST https://n3vx92vid6irhx-19123.proxy.runpod.net/route` (serve-b).

## Pipeline

1. **Real fingerprints:** for every loaded LoRA adapter, Arrow prototype
   `v = top-right singular vector of B @ A` per module (`swarm.router.fingerprint`).
   114 modules for Qwen3.5-0.8B.
2. **GenKnowSub:** a general mixed-category adapter is trained on Qwen3.5-0.8B
   (300 steps, 114 modules, sha256 `77e9025e...`) and subtracted from each adapter
   update using exact concatenated low-rank factors
   `[B, -alpha*B_gen] @ [A; A_gen]` (no full `d_out x d_in` SVD).
3. **Gating before trust:** only manifest experts with a passing verification flag
   are routable (`legal` is gated because its v2 eval did not improve). Trust is
   applied after gating and cannot rescue an unverified expert.
4. **Two-hop hop-1 classifier:** Ridge classifier (`swarm.router.RidgeClassifier`)
   over 512-dim hashed prompt word/bigram features, trained on generated training
   prompts (120 per category, seed 8401). Confident prompts (top1-top2 margin >=
   0.35) narrow to a singleton verified bucket; ambiguous prompts narrow to top-2
   so Arrow decides inside the bucket.
5. **Arrow inside the bucket:** the base model forward pass captures token-level
   inputs to every adapted module. Per module, candidates are scored by
   `max_over_tokens |x . v|`; per-module z-scores are averaged across modules
   (x trust) to select inside the bucket. On singleton buckets the choice is
   already fixed; ambiguous buckets genuinely use Arrow.

## Auto routing in aichat.fyi

- Auto always calls the Arrow router first (`POST /route` on serve-b). If
  `two_hop.margin >= 0.35`, the chosen specialist category is served (Qwen4
  specialist entry preferred once live, else Qwen3.5-0.8B); otherwise Auto
  falls back to a graph-discovered chat model (code/complex prompts prefer
  Qwen4-35B-A3B, simple prompts prefer Qwen3.5-9B).
- Fast selects Qwen3.5-9B graph chat; Cheap selects Qwen4-35B-A3B graph chat;
  both still carry the Arrow probe result in receipts.
- Receipts include `holoio.arrow` (chosen, margin, candidates, gated, gks,
  method, specialist_used), `holoio.layers`, `holoio.specialists`,
  `holoio.value_add`, and live `holoio.pricing` bonding-curve quote headers.
- Low-confidence Arrow probes are explicitly labeled `< 0.35 -> graph chat`
  in the UI, not as an "Arrow pick".

## Evidence (self-run, not independently verified)

- `GET /health` on serve-b reports `arrow.method = "arrow+genknowsub+trust"`,
  `gks: true`, `modules: 114`, active experts 14, gated `legal`.
- Fresh-prompt evaluation (4 prompts per category, 15 categories = 60 prompts,
  `results/arrow_live_eval.json`, live endpoint):
  `56/60` routed correctly; all 56 prompts in non-gated categories were correct
  (14 categories x 4/4); the 4 legal prompts cannot be selected because legal is
  gated out. Note: for these generated prompts the classifier's active top1-top2
  margin was >= 0.82, so eligible prompts narrow to singleton buckets; Arrow
  arbitration is exercised on lower-margin/novel prompts.
- Live Auto spot checks: `test` -> Qwen3.5-9B graph chat (Arrow margin 0.098 <
  0.35); casual code-writing -> Qwen4-35B-A3B graph chat (margin 0.091 < 0.35);
  `Convert hex 0xff to decimal...` -> Arrow margin 0.847 -> crypto specialist
  (255); `Simple interest...` -> margin 0.867 -> finance specialist (40);
  `Classify payload <script>...` -> margin 0.948 -> security specialist (XSS).
- Unit tests: `tests/test_swarm_router.py` 29/29 pass (fingerprint, GenKnowSub,
  gating, trust, two-hop, batched grouped apply, synthetic benchmark).

## Honest limits

- Evaluation prompts come from the deterministic category generator, not
  independent traffic.
- Trust values are uniform 1.0 until verify cairns exist; gating uses self-run
  manifest eval flags, not independent verifiers.
- Router traces are not yet audit-replayable end-to-end; `canonical: false`.
