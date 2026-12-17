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
    detail: "HoloIO-first /v1/models order; /holoio/v1/manifest, /holoio/v1/payments, /quote and /run proxies; signed HoloIO receipts passthrough; x402 discovery carries holoio.primary.",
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
    title: "HoloIO-3 clean retrain v4 training",
    state: "active",
    detail: "RTX 4090 pod; fixed protocol-template filter so all 11 tasks train; watcher copies 20k checkpoint and runs seed-9109 eval vs HoloIO-2 390/436. Not published yet.",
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
    id: "abliteration-v2",
    date: "2026-12-17",
    title: "Qwen3.5-0.8B abliteration v2 gate",
    state: "failed",
    detail: "Refusal gate failed: 0.865 → 0.88 refused on held-out 200 prompts. Ship gate requires refusal drop + general eval hold; not shipped.",
  },
  {
    id: "outside-verifier",
    date: "next",
    title: "Outside verifier, audits, canonical listing",
    state: "pending",
    detail: "No outside verify cairns yet; canonical=false for all listed models; audits do not run; HoloIO-3 v3 failed baseline 234/436 vs 390/436 and is not published.",
  },
];
