export type MilestoneState = "done" | "active" | "pending" | "failed" | "blocked";

export type Milestone = {
  id: string;
  date: string;
  title: string;
  state: MilestoneState;
  detail: string;
  href?: string;
  hrefLabel?: string;
};

// Update this list as milestones land; Status and Whitepaper render it directly.
export const MILESTONES: Milestone[] = [
  {
    id: "holowire-live",
    date: "2026-12-17",
    title: "HoloWire (WIRE) live on pump.fun",
    state: "done",
    detail: "Verified Token-2022 mint CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump · 1B supply · authorities null · creator fees configured 90% vault / 10% operator.",
    href: "https://pump.fun/coin/CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump",
    hrefLabel: "pump.fun",
  },
  {
    id: "aichat-migration",
    date: "2026-12-17",
    title: "aichat.fyi migrated to HoloIO manifest + payment index",
    state: "done",
    detail: "HoloIO-first /v1/models order; /holoio/v1/manifest, /holoio/v1/payments, /quote and /run proxies; signed HoloIO receipts passthrough; x402 manifest carries holoio.primary.",
    href: "https://aichat.fyi/v1/models",
    hrefLabel: "aichat.fyi/v1/models",
  },
  {
    id: "payment-index",
    date: "2026-12-17",
    title: "Payment index draft live on Cherry nodes",
    state: "done",
    detail: "holoio-payments/1 v0.51-draft · 20% burn / 15% verified work / 50% experts+lineage / 15% operator treasury · 7 rails, 5 plans · creator fees 90/10 configured.",
    href: "https://rpc.holosol.xyz/holoio/v1/payments",
    hrefLabel: "/holoio/v1/payments",
  },
  {
    id: "lm-eval-runner",
    date: "2026-12-17",
    title: "Dedicated lm-eval bench runner deployed",
    state: "active",
    detail: "Systemd runners on chi-1 + lt-1; per-item signed publishes streaming into cycle 20261217T040000Z. Protocol 11 suites done; lm-eval suites running/harness_pending marked honestly.",
    href: "https://holoio.app/bench",
    hrefLabel: "Bench",
  },
  {
    id: "holoio3-v4",
    date: "2026-12-17",
    title: "HoloIO-3 48.1M clean retrain v4 scores 432/436 on seed 9109",
    state: "done",
    detail: "Scores 432/436 on seed 9109 vs HoloIO-2 390/436 (+42; 0.9908); 10 tasks 40/40, bt_msg 36/36, echo 39/40, ctx 38/40, ack 39/40. Clean variable-byte 13-gram filter; fixed protocol template constants exempt and disclosed. Checkpoint sha256 7bdf916f…; self-run chi-1 CPU eval, not canonical; replay/outside verifier and HF/manifest publish pending.",
    href: "https://github.com/staccDOTsol/holoio/releases/tag/holoio-ladder-20261217",
    hrefLabel: "release",
  },
  {
    id: "holoio2-served",
    date: "2026-12-17",
    title: "HoloIO-2 14.37M served with signed receipts",
    state: "done",
    detail: "Served at /holoio/v2/run on chi-1 + lt-1; seed 9109 390/436 · seed 8601 397/436 · seed 7007 394/436; byte-exact on AMD + Intel probes; not exact on every protocol item; self-run.",
    href: "/run",
    hrefLabel: "Run",
  },
  {
    id: "holoio1-served",
    date: "2026-12-17",
    title: "HoloIO-1 5.25M exact-codec served with Ed25519 receipts",
    state: "done",
    detail: "/holoio/v1/run returns signed hr1 receipt; key pinned by Solana memo 4PQxcE…; seed 8601 396/436; replayable reference kernel; self-run.",
    href: "/receipt",
    hrefLabel: "Receipt",
  },
  {
    id: "payment-checkout",
    date: "next",
    title: "HoloIO checkout + automated buy-and-burn",
    state: "pending",
    detail: "Checkout, Stripe/card integration, burn crank and burn-proof receipts are not live yet; index is draft only.",
  },
  {
    id: "npm-020",
    date: "blocked",
    title: "TypeScript SDK 0.2.0 npm publish",
    state: "blocked",
    detail: "Package source ready and tests pass; npm publish requires OTP / automation token. Published npm 0.1.0 remains old.",
  },
  {
    id: "abliteration-v3",
    date: "2026-12-17",
    title: "Qwen3.5-0.8B abliteration v3 per-layer result",
    state: "done",
    detail: "Per-layer refusal directions: held-out refusal 0.865 (173/200) -> 0.065 (13/200) on the same 200 harmful prompts. Full lm-eval ARC-Easy acc_norm 0.615 -> 0.606 and GSM8K flexible 0.343 -> 0.318 (small drops within ~1.4 stderr). Adapter + logs on release holoio-ladder-20261217; self-run, not canonical.",
    href: "https://github.com/staccDOTsol/holoio/releases/tag/holoio-ladder-20261217",
    hrefLabel: "release",
  },
  {
    id: "hfindex-specialists",
    date: "2026-12-17",
    title: "10 hfindex-category Qwen3.5-0.8B LoRA specialists trained",
    state: "done",
    detail: "Categories from live hfindex counts: reasoning-decision 615, coding 309, language 171, agent-harness 123, science-medical 48, structured-output 45, crypto 44, finance 25, security 13, knowledge-citation 2. Held-out exact eval improved 10/10, aggregate 0.217 -> 0.815 (structured-output 0 -> 1.0, finance 0.017 -> 0.917, coding 0.017 -> 0.567, reasoning 0.433 -> 1.0). Synthetic exact tasks, seed 8401, self-run, not canonical; adapters on release holoio-ladder-20261217.",
    href: "https://github.com/staccDOTsol/holoio/releases/tag/holoio-ladder-20261217",
    hrefLabel: "release",
  },
  {
    id: "holoio4-v1",
    date: "2026-12-17",
    title: "HoloIO-4 143.8M clean training in progress",
    state: "active",
    detail: "Next rung ~3x HoloIO-3: dim 864, 16 layers, 12 heads, ff 2304, 143,825,760 params; clean eval-filter fresh data, prefetch workers; RTX 4090 pod; seed-9109 eval against HoloIO-3 v4 432/436 planned; 6000-step snapshot held for early eval; not published.",
  },
  {
    id: "runpod-serving",
    date: "2026-12-17",
    title: "Two RunPod serving pods live and verified",
    state: "done",
    detail: "holoio-serve-a (eeh7waiwnanwy6, EU-RO-1 RTX 4000 Ada) and holoio-serve-b (n3vx92vid6irhx, EU-RO-1 RTX 4090), restarts always, bootstrap from release holoio-ladder-20261217. Both verified: /health, /models, holoio-3 /run echo + ctx exact, /specialist structured-output, coding and finance exact. HoloIO-4 late-load pending.",
  },
  {
    id: "outside-verifier",
    date: "next",
    title: "Outside verifier, audits, canonical listing",
    state: "pending",
    detail: "No outside verify cairns yet; canonical=false for all listed models; audits do not run; HoloIO-3 v4 clean retrain scores 432/436 self-run on seed 9109 (prior v3 234/436); independent replay and outside verifier pending.",
  },
];
