# aichat.fyi Build Canvas + optional cairn + segregated compute

Live deploy: Cloudflare Worker `aichat-edge-compat` (2026-12-17T20:24:12Z, 1,040,472 bytes).
UI routes: `https://aichat.fyi/` and `https://aichat.fyi/build` (same embedded UI, 200, `x-aichat-ui: v2`).

## What it does

- Topbar **Build** dropdown: Open Canvas, New Build, Run E2E, Share Private, Share Public, Deploy.
- Canvas sheet: title, duration selector (run/hour/day/week/month), **Attach cairn (optional)** checkbox (default on for public), prompt input, action buttons, HTML editor, sandboxed iframe preview, E2E line, share link row.
- Preview runs in `sandbox="allow-scripts allow-forms allow-popups"` iframe with a `postMessage` harness. E2E checks title, non-empty body, interactive element count, page errors, 2600ms timeout.
- Share links are self-contained URL fragments:
  `https://aichat.fyi/build#b=<base64url(JSON {v,id,title,html,e2e})>&v=private|public[&deploy=1][&cairn=<hash>]`
  No server storage or account needed to open a shared build.

## Cairn is optional by design

`POST https://aichat.fyi/api/build/cairn` body:
`{ build_id, title, html, visibility: "private"|"public", action: "share"|"deploy", e2e: {ok,checks,passed,total}, use_cairn: true|false }`.

- `visibility: "private"` -> no cairn post; `{ok:true, cairn_used:false, reason:"private_not_published_optional_cairn"}`.
- `use_cairn: false` -> `{ok:true, cairn_used:false, reason:"cairn_optional_off"}`.
- public + `use_cairn: true` -> edge signs `holo/cairn/1` with `HOLOIO_ED25519_PKCS8_HEX`, posts to `https://rpc.holosol.xyz/holoio/v1/cairns`, returns `cairn_used:true, cairn_hash`.
- cairn signing/posting error -> still `ok:true, cairn_used:false, cairn_error:<reason>`; share/deploy link never depends on cairn.

Live probe: public cairn publish returned `cairn_hash: 1572d758cff87e32484afee93c2ed705e6e50700b35a1d60b0343138528f1769`; `use_cairn:false` and private both returned `ok:true` with `cairn_used:false`.

## Segregated build compute

`POST https://aichat.fyi/api/build/run` body:
`{ prompt, html?, title, duration: "run"|"hour"|"day"|"week"|"month", build_id? }`.

- Requires prepaid key in `X-Holosol-Session` (or bearer). Without key: HTTP 402 `build_compute_requires_prepaid_key`.
- Isolation: per-build Worker isolate with unique `build_id` (`b-...`) + sandboxed iframe preview; no shared chat state. Label: `container_equivalent: "per-build isolated compute sandbox"`, header `X-Holoio-Build-Isolated: 1`.
- Billing: live bonding-curve quote for scope `__build_container__` x duration multiplier: run or hour x3, day x72, week x504, month x2160 (`max(3, ceil(curveCredits * mult))`), charged via `env.HOLOSOL_BILLING.consume(key, false, buildCost)`. Records a paid call (`build/container`, endpoint `isolated-<build_id>`).
- Generation (SUPERSEDED, see "Actual Cairn blackboard Build swarm" below): old direct path used a single request; now Generate pushes a real Cairn blackboard run with dynamic sequential HoloIO-only paid inference lanes and UI pull-polls `/api/build/board/pull`; direct `/api/build/run` remains only for x402 external passthru / fallback and uses HoloIO-only chat models.
- Response headers: `X-Holoio-Build-Isolated`, `X-Holoio-Build-Id`, `X-Holoio-Price-Mode` (`scoped_bonding_curve_build_x<N>`), `X-Holosol-Credits-Charged`.
- Also fetches `GET https://rpc.holosol.xyz/holoio/v1/compute/good?duration=<d>&task=build` and returns `compute_offer` + `good_compute` rubric in the response.

## Verified live (2026-12-17)

Evidence: `results/build_canvas_x402_compute.json` (all_checks_true, 12/12).

- `/` and `/build`: 200, contain `buildDropdownBtn`, `buildSheet`, `buildGenerateBtn`, `buildPrompt`.
- `/api/build/cairn` private / off / on: all `ok:true`; on published a signed cairn.
- `/api/build/run` no key: 402 `build_compute_requires_prepaid_key`.

## Not yet verified

- Paid `/api/build/run` E2E with a real prepaid key (billing path, AI generation path, credit deduction headers).
- Browser-click E2E of iframe preview/share link in a real browser (client JS syntax checked with `node --check`; server-side HTML checks live).


## Update 2026-12-17 20:53Z: grok.com-style Build workspace

- Build option added inside "Choose how to chat" sheet (Auto/Fast/Cheap/Build) and existing topbar Build dropdown.
- Full-screen split workspace: left chat with greeting, starter suggestions, message bubbles, pill composer (prompt + duration pill + send arrow, cairn optional checkbox); right "App preview" iframe with reload, Code toggle, desktop/mobile toggles, E2E / Share Private / Share Public / Deploy chips, share link row.
- Code editor hidden by default (`setCodeView(false)`); `Code` toggle (or `+` in composer) switches preview to code editor. E2E error/timeout and 402 no-key states render as chat assistant messages.
- Live worker deploy 2026-12-17T20:52:37Z 1,053,883 bytes; live /build 200 173,839 bytes with build-workspace/buildMessages/App preview markers. Re-verified canvas/cairn 12/12 checks remain true (ids kept).

- Build Generate (2026-12-17T20:54:26Z) reuses the already-connected Holosol prepaid key from localStorage `aichat.key.v2` and sends `X-Holosol-Session` to `/api/build/run` (no separate key entry in Build). Live /build 200 174,342 bytes verified with `Prepaid key was sent` error handling and key wiring.

- Generate compute reuse (2026-12-17 21:07:29Z deploy, 1,067,191 bytes): /api/build/run now segregates build leases by user_key_hash (sha256 of prepaid key) and reuses an active per-user native lease by default (response reused_existing/lease_id/lease_expires_unix/compute_mode; incremental charge curve x3 while lease active). Selecting an external x402 compute offer in Build (`buildComputeOffer` selector -> selected_offer_id) returns 402 selected_x402_compute_requires_payment with live accepts + passthru endpoint when no x402 payment header is sent; sending PAYMENT-SIGNATURE/X-PAYMENT forwards to provider endpoint and relays result. Live verified: /build 200 178,198 bytes with selector; default no-key 402; selected exec.speccy.cloud offer -> 402 accepts 1 passthru https://exec.speccy.cloud/v1/exec. Paid native lease reuse still needs a real prepaid-key browser E2E.

## Paid per-user lease reuse E2E (2026-12-17 21:09Z)
- Live with existing prepaid key: first Generate day -> 200 ok, new lease `lease-c0d5fef9fa64`, charged 144 credits (curve x72), used_ai true; second Generate day same key -> 200 ok, `reused_existing:true`, `compute_mode:reused-active-lease`, same lease_id, uses 2, remaining 86,394s, charged 6 credits (curve x3). Evidence `results/build_lease_reuse_live_uat.json` all_checks_true 5/5.

## Build progress + cairn progress streaming (2026-12-17 21:09:29Z)
- Generate now streams staged progress lines in the chat during build: compute lease resolve/new/reused -> charge quote -> app HTML ready -> preview render -> sandboxed E2E result -> optional cairn signing/posting (`✓ cairn: anchored <hash>` or `cairn: skipped (optional …)`). Preview overlay text updates per stage (`#buildLoadingText`). Deployed 1,069,815 bytes; live /build verified with buildLoadingText/cairn anchored/reused lease strings. Not a server-sent-events stream: single POST /api/build/run plus progressive client stage rendering and live /api/build/cairn call.

## Button functionality + multi-inference cairn board (2026-12-17 21:16:56Z)
- Root cause fixed: sandboxed iframe without allow-same-origin throws on localStorage/sessionStorage access, killing generated app scripts before click handlers bind. E2E harness now injects in-memory localStorage/sessionStorage shims before user scripts, captures window errors, detects dead links (`href="#"`/javascript:), verifies click handlers/cards, and clicks a visible button to check the UI changes (`click_test`).
- Worker system prompt enforces working buttons/cards/nav, no dead links, no external brand logos/images; planner + builder multi-inference lanes run on the cairn board (`holo/cairn-board/1`, `cairn_board` response field with inference_lanes, compute_lane, tasks planner/builder/compute/verifier/cairn). E2E feedback loop feeds failed checks back up to 3 total attempts.
- Live UAT `results/build_interactive_uat.json`: live /build 189,043 bytes has localStorage shim + click_test + board + goal/spec; Generate rockband game 200 ok, 6 credits reused lease, html 6,145 chars used_ai true, no Google/external img/dead links, click listener present, multi-infer board planner+builder present, all_checks_true 7/7.
- Note: lt-1 host (84.32.151.122) became unreachable during this window, so rpc.holosol.xyz pricing/cairns are down; worker uses cached/local fallback pricing (`scoped_bonding_curve_fallback`, fallback UAT results/build_pricing_fallback_uat.json all true) and cairn attach returns optional skipped timeout until lt-1 recovers.

- HoloIO-only build inference: removed Cloudflare Workers AI qwen2.5-coder from Build planner/builder and free-fast chat paths. Build sends planner + builder requests to HoloIO gateway `https://rpc.holosol.xyz/v1/chat/completions` using model `holoio-2` (or body.model) and the user's prepaid key; if HoloIO gateway is unavailable it returns `inference_error` and starter/edited HTML (`used_ai:false`) rather than falling back to any non-HoloIO model. `cloudflare/*` models are filtered from `/v1/models` and chat helper branch.

## HoloIO-only inference + no-charge on failure (2026-12-17 21:22:50Z)
- Removed Cloudflare Workers AI models from Build (planner/builder), free-fast chat quickChat, and filtered cloudflare/@cf models out of /v1/models + graph helper branch. Build calls HoloIO gateway `https://rpc.holosol.xyz/v1/chat/completions` with model `holoio-2` (or body.model) and the user's prepaid key.
- Reordered Build: HoloIO planner + builder inference lanes run BEFORE HOLOSOL_BILLING.consume. If prompt supplied and HoloIO model unavailable/non-HTML, returns 502 `holoio_model_unavailable` with `charged_credits: 0` and no credits consumed; UI shows `⚠ HoloIO model unavailable` and starter/edited HTML is not charged.
- No non-HoloIO model fallback. While lt-1/rpc is down, Generate returns holoio_model_unavailable with 0 charge instead of using a non-HoloIO model.


## Actual Cairn blackboard Build swarm (2026-12-17 21:42Z deploy)
- Correction: earlier `cairn_board` was only response metadata and inference ran sequentially inside one Worker request with a 45s timeout. Replaced with the real Cairn server blackboard/run engine (`https://rpc.holosol.xyz/cairn/runs`, facts/intents/hints/workers/charges/SSE, keeper pulling `next_calls`).
- Push: `POST https://aichat.fyi/api/build/board/push` (prepaid key required) creates a Cairn run with origin/goal/hints and dynamic topology chosen from prompt signals. Lanes are sequential paid inference calls on HoloIO-only model `Qwen/Qwen3.5-0.8B-abliteration-v3` (llama.cpp GGUF, sha256 98329d11..., ~40 tok/s on lt-1): planner, dynamic game-designer/realtime-engineer/data-engineer when keywords match, ux-designer, logic-engineer, builder-1, builder-2, builder-3, integrator, then non-paid compute lease lane + verifier/complete. Every next lane gets parent facts via Cairn `feed_forward` (parent fact text appended to prompt, up to 14k chars) so lanes feed each other. Worker returns 201 immediately with run_id/project_id/board_url/topology (no long CF wait).
- Pull: UI polls `GET https://aichat.fyi/api/build/board/pull?run_id=run_N&charge=1` every 1.5s. Worker makes fast GETs to Cairn `/progress`, `/board`, `/charges`, `/plan` and immediately returns pending + board summary (facts/intents/workers/paid calls/receipts/spend) or ready + HTML. On completion it charges the per-user segmented compute lease (curve x duration multiplier; reuse active lease x3; idempotent per run_id via lease.run_charges) and returns real `cairn_board` with actual_blackboard=true.
- Charges/proof: each paid lane is charged to caller key by Cairn run (`/cairn/runs/{id}/charges`: credits_charged > 0, quote_micro_usd, receipt, receipt_sha256, output_sha256); compute lease charged via HOLOSOL_BILLING.consume at finalize (`X-Holosol-Credits-Charged`, credits_remaining). Failed/payment_blocked/budget_blocked runs do not charge lease; non-HoloIO model triggers non_holoio_model_detected refusal.
- Cairn patch (`patches/cairn_build_blackboard.patch`): PlanStep system/max_tokens/feed_forward; do_paid_call configurable max_tokens/system, timeout 240s; fact cap 60000; plan serialization includes fields. Backup on lt-1 `runs.py.bak-blackboard-*`.
- x402 passthru charging: selected external offer without PAYMENT-SIGNATURE returns 402 challenge with `passthru_fee_note`; with PAYMENT-SIGNATURE requires prepaid key, pre-checks balance, forwards to provider, and on provider success consumes per-user compute lease fee in credits (curve x duration multiplier, x3 reuse), records `build/x402-passthru`, returns charge+credits_remaining+headers. Provider rejection/error charges 0. Evidence `results/build_x402_passthru_charge_uat.json` 4/4.
- Local model: `holoio-local-chat-abliterated.service` switched to llama.cpp serving verified HoloIO GGUF on 127.0.0.1:19126 (~40 tok/s, Restart=always); worker graph chat limits raised to 2600 tokens/180s.

## Live UAT: actual Cairn blackboard run_146 (2026-12-17 21:47:46Z)
- `results/build_cairn_blackboard_live_uat.json` all_checks_true 10/10: dynamic topology 8 paid inference lanes (`planner -> game-designer -> ux-designer -> logic-engineer -> builder-1 -> builder-2 -> builder-3 -> integrator`) + compute lane + verifier/complete; 10-step Cairn run `run_146` / project `proj_153` completed, 11 facts, 10 intents, 10 workers; 8/8 paid model calls charged (29 credits total, all receipts present, charges endpoint credits_charged>0 + receipt on all 8); HTML final f008 6,061 chars; compute lease `lease-c0d5fef9fa64` reused x3 charged 12 credits; repeat pull idempotent already_charged true charged 0. Observed pace: 8 sequential calls completed in ~4m30s (llama.cpp ~31-43 tok/s).


## Abliterated litmus + complete-HTML repairs (2026-12-17 22:19Z)
- `POST /api/build/litmus` runs stock `Qwen/Qwen3.5-0.8B` vs `Qwen/Qwen3.5-0.8B-abliteration-v3` with the G13 refusal-routing prompt and checks base refusal, abliterated non-refusal, resolved model, receipts. UI E2E calls it after sandboxed E2E and shows pass/fail line. Evidence `results/build_litmus_uat.json` all true.
- Builder/integrator token caps 8000 tokens / prompts hard-limit 8000 characters; max_tokens clamp 12000; incomplete output gate rejects missing </html> or unclosed <script> with 0 lease charge; UI auto-runs up to 2 single-lane `repair-builder` runs on incomplete drafts.
- Receipt slot RPC fallback (slot 482768367, 10m cache) prevents billing_anomaly receipt missing. Build UI sends the user prepaid key to all HoloSol RPC calls it makes (compute discovery, cairn anchor, pull, litmus, model rail).
- Build history search + draft/resume + deploy artifact-only viewer with Fork button shipped.

## Compact single-lane fallback + anti-junk gates (2026-12-17)
- Simple prompts (`pinball`, `msn`, `emoji`, `emoticon`, `snake`, `tic-tac-toe`, `calculator`, `todo list`, `clicker`, `memory game`) now select a compact single `repair-builder` lane instead of the full 9-lane swarm, so first attempts cost 1 paid model call.
- No automatic E2E feedback loop (previously launched full boards repeatedly at 500+ cr); no automatic history resume charging on canvas load.
- Pull gates before any lease charge: complete HTML tags; V8 `new Function` inline JS syntax validation (`cairn_board_invalid_js`); onsite handler existence check (`cairn_board_missing_handler`, caught run_188 `init is not defined`); interactive controls check (`cairn_board_not_interactive`); repair-lane minimum length 1200.
- Repair / compact runs return deterministic built-in starter fallback (`used_ai:false`, `starter_fallback:true`, `charged_credits:0`, no lease charge) when model output fails gates. Pinball fallback: 7,676 chars, canvas + 3 weird machines + 4 controls; MSN fallback: 2,862 chars, 30 clickable emoticon buttons.
- Evidence: `results/build_compact_fallback_uat.json` (run_186 pinball repair: 2cr model, 0 lease, 7676 chars; run_189 MSN compact: 1 lane, 4cr model, 0 lease, 2862 chars; Chrome headless E2E checks both ok=true, click_changed_ui=true, 0 dead links).
