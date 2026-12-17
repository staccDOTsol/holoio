import { mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";

const base = (process.env.BASE_URL ?? "http://127.0.0.1:4173").replace(/\/$/, "");
const shotDir = process.env.SHOT_DIR ?? "/tmp/holo-uat";
const chromePath = process.env.CHROME_PATH ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const hostResolve = process.env.HOST_RESOLVE;
const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const axeSource = readFileSync(resolve(root, "node_modules/axe-core/axe.min.js"), "utf8");

mkdirSync(shotDir, { recursive: true });

const results = [];
let failures = 0;
let checks = 0;

function record(id, ok, detail = "") {
  checks += 1;
  results.push({ id, ok: Boolean(ok), detail });
  if (!ok) {
    failures += 1;
    console.log(`FAIL  ${id}${detail ? ` :: ${detail}` : ""}`);
  }
}

function group(name) {
  console.log(`\n== ${name}`);
}

function finishGroup(name, before) {
  const failed = failures - before;
  console.log(`${failed === 0 ? "PASS" : "FAIL"}  ${name} (${checks - before} checks${failed ? `, ${failed} failed` : ""})`);
}

const norm = (value) => value.replace(/\s+/g, " ").trim();

const DEFAULT_MONEY = {
  service: "holoio-money/1",
  token: { mint: "CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump", name: "HoloWire", symbol: "WIRE", chain: "solana", pump_url: "https://pump.fun/coin/CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump", decimals: 6, status: "live" },
  live_status: "token live on pump.fun; Stripe live on holosol; buy-and-burn crank live",
  market: { price_usd: 0.000009433, market_cap_usd: 9434, liquidity_usd: 5191.72, volume_24h_usd: 106487.35, change_24h_pct: -57.41, dex: "pumpswap", pair: "B6Jajj4syqdCFUNLfWL5YGknzWxBn8AqA1wHRnwXHiz8" },
  supply: { wire: 964429098.867332, initial_wire: 1000000000, burned_from_initial_wire: 35570901.132668 },
  vault: { address: "iyS2ASZVYvW1FUBsuzbNeAmzCpxQXCavmGFBHL9zPxD", sol: 15.546, usd: 866.5 },
  sol_price_usd: 55.74,
  ledger: { obligations: 0, pending_burn_usd: 0, burned_verified_usd: 0, recent_burns: [] },
  checkout: { stripe_endpoint: "https://holosol.xyz/api/stripe/checkout", stripe_claim_endpoint: "https://holosol.xyz/api/stripe/claim", stripe_packs: ["micro", "try", "starter", "pro", "scale"], note: "reuses live holosol Stripe checkout" },
  burn_crank: { status: "live", venue: "pump.fun curve -> PumpSwap", route: "Jupiter quote/swap -> Pump.fun Amm (PumpSwap) -> Token-2022 burn", script: "swarm/burn_crank.py" },
  partial: false,
  updated_unix: 1797489000,
};

const DEFAULT_EARNINGS = {
  service: "holoio-earnings/1",
  ledger: { obligations: 0, paid_obligations: 0, paid_usd: 0, pending_burn_usd: 0, burned_verified_usd: 0, split_bps: { buy_and_burn: 2000, verified_work: 1500, experts_lineage: 5000, operator_treasury: 1500 } },
  bench: { cycle_id: "20261217T040000Z", model: "HoloIO-1", items_scored: 13969, suites_done: 17, total_suites: 71, protocol_ok: 396, protocol_n: 436, usd_so_far: null, counts: { harness_pending: 43, holoio_only: 11, not_matched: 17, outside: 0 }, runners: [{ box: "chi-1", last_heartbeat_unix: 1797490865 }, { box: "lt-1", last_heartbeat_unix: 1797490864 }] },
  listed_models: ["holoio-1", "holoio-2", "holoio-chat", "holoio-vision"],
  nodes: [
    { operator: "stacc", node: "chi-1", region: "US-Chicago", role: "gateway + CPU serving + bench", models: ["holoio-1", "holoio-2"], status: "active", paid_calls: 0, earned_verified_usd: 0, pending_burn_usd: 0 },
    { operator: "stacc", node: "lt-1", region: "LT-Siauliai", role: "gateway + CPU serving + bench", models: ["holoio-1", "holoio-2"], status: "active", paid_calls: 0, earned_verified_usd: 0, pending_burn_usd: 0 },
  ],
  models: [
    { id: "holoio-1", domain: "protocol codec", nodes: ["chi-1", "lt-1"], status: "served", operator: "stacc", paid_calls: 0, earned_verified_usd: 0, pending_burn_usd: 0, work: "396/436 protocol seed 8601 self-run" },
    { id: "holoio-2", domain: "byte-v2", nodes: ["chi-1", "lt-1"], status: "served", operator: "stacc", paid_calls: 0, earned_verified_usd: 0, pending_burn_usd: 0, work: "390/436 seed 9109 self-run" },
  ],
  note: "Payment ledger is real. 0 paid obligations so far, so every operator, node and model has earned $0 verified."
};

const DEFAULT_MODELS = {
  object: "list",
  data: [
    {
      id: "holoio-1",
      holoio_id: "holoio-1",
      listed: true,
      canonical: false,
    },
  ],
};

const UAT_NOW = Math.floor(Date.now() / 1000);
const END_TO_END_BASIS = "end-to-end wall-clock at caller to https://rpc.holosol.xyz/holoio/v1/run including DNS/TLS/HTTP";

const BENCH_CYCLE = {
  schema: "holoio/bench_cycle/1",
  status: "finished",
  cycle_id: "20261217T032155Z",
  model: "HoloIO-1",
  seed: 8601,
  harness_box: "holosol-chi-1",
  self_run: true,
  not_a_win: true,
  index_suites: 70,
  suites_done: 5,
  items_scored: 250,
  items_total: 10000,
  usd_so_far: 0.1516593,
  summary: { protocol_ok: 396, protocol_n: 436 },
  counts: { outside: 1, holoio_only: 2, harness_pending: 1, not_matched_yet: 1 },
  runners: [
    { box: "holosol-chi-1", last_item: "echo:12", heartbeat_unix: UAT_NOW - 4, last_restart: "2026-12-17T03:10:00Z" },
    { box: "holosol-lt-1", last_item: "frame:3", heartbeat_unix: UAT_NOW - 900, last_restart: null },
  ],
  caveats: ["First cycle proves the loop. HoloIO-1 scores near chance on general suites."],
  rows: {
    echo: {
      suite: "echo",
      category: "HoloIO protocol families",
      label: "holoio_only",
      score: 1.0,
      passed: 40,
      items: 40,
      usd_per_item: 3.834e-5,
      tokens_in_per_item: 32,
      tokens_out_per_item: 32,
      time_p50_ms: 413.27,
      time_p95_ms: 471.54,
      time_basis: END_TO_END_BASIS,
      harness: "HoloIO protocol exact-eval (byte compare)",
      harness_commit: "abc1234",
      shots: 5,
      overlap_13gram: 0,
      partial: false,
      replay_mismatches: 2,
      description: "Replays byte transcripts exactly.",
      other_side: "unmatched",
      other_side_note: "no published frontier protocol score",
      cost_basis: "chi-1 wall-clock machine hours x Cherry price; never 0.0",
      cairn_root: "deadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef",
      sig: "0xsig",
    },
    ctx: {
      suite: "ctx",
      category: "HoloIO protocol families",
      label: "holoio_only",
      score: 0.0,
      passed: 0,
      items: 40,
      usd_per_item: 3.831e-5,
      tokens_in_per_item: 11,
      tokens_out_per_item: 4,
      time_p50_ms: 430.39,
      time_p95_ms: 475.06,
      time_basis: END_TO_END_BASIS,
      harness: "HoloIO protocol exact-eval (byte compare)",
      harness_commit: "local",
      overlap_13gram: 2,
      partial: false,
      description: "In-context recall over byte sequences.",
      other_side: "unmatched",
    },
    mmlu_pro: {
      suite: "mmlu_pro",
      category: "Knowledge",
      label: "harness_pending",
      harness: "lm-evaluation-harness 0.4.13",
      score: null,
      passed: null,
      items: 0,
      usd_per_item: 0.0,
      tokens_in_per_item: 0,
      tokens_out_per_item: 0,
      harness_pending: true,
      other_side: "not matched yet",
      description: "Knowledge benchmark.",
    },
    gsm8k_lm_eval_smoke: {
      suite: "gsm8k",
      category: "Math",
      label: "not_matched",
      score: 0.0,
      passed: null,
      items: 10,
      usd_per_item: 0.00013933,
      tokens_in_per_item: 64,
      tokens_out_per_item: 64,
      time_p50_ms: 412.8,
      time_p95_ms: 478.6,
      harness: "lm-evaluation-harness 0.4.13",
      harness_commit: "pip lm-eval==0.4.13",
      shots: 5,
      partial: true,
      setting_differs_from_source: true,
      description: "Grade-school math word problems.",
      other_side: "unmatched",
    },
    humaneval_plus: {
      suite: "humaneval_plus",
      category: "Code",
      label: "outside",
      score: 0.75,
      passed: 120,
      items: 160,
      usd_per_item: 0.00092,
      tokens_in_per_item: 90,
      tokens_out_per_item: 35,
      harness: "evalplus",
      harness_commit: "def5678",
      shots: 0,
      overlap_13gram: 3,
      description: "Function-level code synthesis checks.",
      other_side: { score: 0.95, source: "GPT-4o", date: "2025-05-01" },
    },
  },
};

const BENCH_OLDER_CYCLE = {
  ...BENCH_CYCLE,
  cycle_id: "20261217T031244Z",
  seed: 8501,
  harness_box: "holosol-lt-1",
  runners: [
    { box: "holosol-lt-1", last_item: "echo:1", heartbeat_unix: UAT_NOW - 2, last_restart: null },
    { box: "holosol-chi-1", last_item: "ctx:2", heartbeat_unix: UAT_NOW - 950, last_restart: "2026-12-17T02:00:00Z" },
  ],
  rows: {
    echo: {
      ...BENCH_CYCLE.rows.echo,
      description: "Older cycle echo row.",
    },
  },
};

const BENCH_CYCLES_INDEX = ["20261217T032155Z", "20261217T031244Z"];

const BENCH_DIFF = {
  left: { cycle_id: "20261217T031244Z", seed: 8501, model: "HoloIO-1", settings: "seed 8501" },
  right: { cycle_id: "20261217T032155Z", seed: 8601, model: "HoloIO-1", settings: "seed 8601" },
  sentence: "Seeds differ: 8501 vs 8601. Not a rung result.",
  rows: [
    { suite: "echo", left: 40, right: 40 },
    { suite: "ctx", left: null, right: 0 },
  ],
};

const BENCH_SERIES = [
  {
    cycle_id: "20261217T031244Z",
    seed: 8501,
    passed: 396,
    items: 436,
    usd_per_item: 0.0,
    time_p50_ms: 0.23,
    time_basis: "compute only",
    overlap_13gram: 0,
  },
  {
    cycle_id: "20261217T032155Z",
    seed: 8601,
    passed: 396,
    items: 436,
    usd_per_item: 0.00004079,
    time_p50_ms: 413.27,
    time_basis: END_TO_END_BASIS,
    overlap_13gram: 0,
  },
];

const BENCH_ITEMS = {
  items: [
    { i: 1, t_unix: 1797477510, suite: "ctx", pass: false, ms: 430.39, usd: 3.831e-5, runner: "holosol-chi-1", replay: true, sig: "0xdeadbeef", cairn: "cairncairncairn" },
    { i: 0, t_unix: 1797477509, suite: "ctx", pass: false, ms: 415.2, usd: 0.0, runner: "holosol-lt-1", replay: true },
    { i: 2, t_unix: 1797477508, suite: "ctx", pass: true, ms: 410.0, usd: 0.000038, runner: "holosol-chi-1", replay: true },
    { i: 0, t_unix: 1797477507, suite: "echo", pass: true, ms: 413.0, usd: 0.000038, runner: "holosol-chi-1", replay: true },
    { i: 0, t_unix: 1797477506, suite: "echo", pass: false, ms: 411.0, usd: 0.000038, runner: "holosol-chi-1", replay: true },
  ],
};

const RUNNING_CYCLE = {
  ...BENCH_CYCLE,
  status: "running",
  cycle_id: "20261217T040000Z",
  suites_done: 1,
  items_scored: 40,
  items_total: 10000,
  rows: { echo: { ...BENCH_CYCLE.rows.echo, passed: 4, items: 40, score: 0.1 } },
  summary: { protocol_ok: 4, protocol_n: 40 },
};
const FINISHED_POLL_CYCLE = {
  ...BENCH_CYCLE,
  status: "finished",
  cycle_id: "20261217T040000Z",
  rows: { echo: BENCH_CYCLE.rows.echo },
  summary: { protocol_ok: 40, protocol_n: 40 },
};

const isLiveBase = !/^http:\/\/(?:127\.0\.0\.1|localhost)(?::\d+)?(?:\/|$)/i.test(base);

const PAGES = {
  "/": {
    title: "Holo",
    h1: "Holo",
    required: [
      "Run it. Specialize it.",
      "HoloIO-1 and HoloIO-2 return signed receipts. The key is on Solana.",
      "A receipt is not a check. Some models are self-run.",
      "network token on pump.fun",
    ],
    absent: ["aichat", "coin", "holoio.v1", "Stub", "Not yet", "Cherry", "ladder", "5.25M", "weights", "Scored", "You can rerun the answer"],
  },
  "/run": {
    title: "Run - Holo",
    h1: "Run",
    required: [
      "Two models. Signed receipts.",
      "HoloIO-1",
      "HoloIO-2",
      "rpc.holosol.xyz/holoio/v1/run",
      "rpc.holosol.xyz/holoio/v2/run",
      "exact-codec",
      "byte model · self-run",
      "Only responses carrying X-Holo-Receipt verify. HMAC-only headers are not receipts.",
      "Not shipped",
      "Not shipped. That verb is not in the published crate.",
      "HoloIO-1 probe",
      "HoloIO-2 probe",
      "You get",
      "a receipt",
      "a model_sha",
      "an output hash",
      "You do not get",
      "paid calls",
      "a listing",
      "a check",
      "The signing key is the node's memo.",
      "This page does not hold a copy.",
      "Two RPC witnesses have to agree, and they cannot both be the box being checked.",
    ],
    absent: ["aichat", "coin", "holoio.v1", "Stub", "Not yet", "Cherry", "ladder", "until the binary is public", "One machine. It serves HoloIO-1.", "Other paths send a clock", "Mac or AMD", "109 requests a second on Vulkan", "a process that answers", "a receipt on success", "nothing on error", "that node's memo"],
  },
  "/specialize": {
    title: "Specialize - Holo",
    h1: "Specialize",
    required: [
      "Examples in. An expert out. The base does not change.",
      "Save jsonl",
      "The browser form does not train; the file stays in the browser. The SDK trains, evaluates, and serves on your machine.",
      "pip install holoio-swarm",
      "cargo install holoio-swarm",
      "holo expert add ./data.jsonl --base <hash> --domain <name>",
      "holo expert status <id>",
      "holo expert pull <id>",
      "Real local training: a LoRA adapter is trained by gradient descent on verified examples only.",
      "Evaluation measures held-out, canary, and reference losses on the trained weights.",
      "Serving decodes completions from the pinned trained adapter. No network.",
      "holoio-swarm 0.4.0 on PyPI and crates.io.",
      "Same verbs in Python and Rust: add, status, pull.",
      "Will not take",
      "a quant",
      "the wrong base",
      "a paid answer that failed the check",
      "a check you signed yourself",
      "Local only",
      "Training, evaluation, and serving run on your machine.",
      "Verified examples only. Quantized artifacts, wrong base hashes, and failed checks are rejected.",
    ],
    absent: ["aichat", "coin", "holoio.v1", "HoloIO-2", "Stub", "Not yet", "Cherry", "ladder"],
  },
  "/receipt": {
    title: "Receipt - Holo",
    h1: "Receipt",
    required: [
      "On a successful call",
      "model_sha",
      "input_sha",
      "output_sha",
      "body",
      "slot",
      "signature",
      "HoloIO-1: exact-codec endpoints. HoloIO-2: byte model, self-run, not exact on every protocol item.",
      "The key is memo 4PQxcE… on Solana.",
      "Read it from two RPCs. Not from this page.",
      "Errors",
      "no receipt",
      "Replay",
      "HoloIO-1: swarm replay matched 320/320 mac, 600/600 AMD, 320/320 mac2 after one retry.",
      "HoloIO-2: outputs matched byte-for-byte on chi-1 (AMD Ryzen) and lt-1 (Intel Xeon), 3/3 probe tasks, self-run.",
      "Not this",
      "a check by someone else",
      "a router trace",
      "a signer-only HMAC from any other URL",
    ],
    absent: ["aichat", "coin", "holoio.v1", "%", "Tape", "Not yet", "Cherry", "ladder", "319/320", "On a successful HoloIO-1 call", "the swarm's run matched", "scheme hr1", "a stub or a signer-only"],
  },
  "/status": {
    title: "Status - Holo",
    h1: "Status",
    required: [
      "HoloIO-1 served",
      "HoloIO-1 on rpc.holosol.xyz/holoio/v1/run.",
      "Receipt on success",
      "Ed25519 on both served endpoints. Not a check.",
      "Key on Solana",
      "Two witnesses.",
      "HoloIO-2",
      "On Hugging Face",
      "Served",
      "Served at /holoio/v2/run. Not exact. Self-run.",
      "7007",
      "394/436",
      "8601",
      "397/436, beside HoloIO-1 396/436, self-run",
      "9109",
      "390/436",
      "None of these seeds is a check.",
      "/v1/models",
      "On.",
      "Bench",
      "Not yet",
      "Second verifier",
      "Audits",
      "Retrain",
      "Listing and paid traffic",
      "Stripe checkout live on holosol.xyz; paid traffic not yet.",
      "Payments",
      "Live",
      "Index + ledger at /holoio/v1/payments. Stripe checkout at holosol.xyz. Burn crank live.",
      "Coin",
      "Live",
      "HoloWire (WIRE) · CafNJD…pump",
      "aichat.fyi",
      "Lists HoloIO manifest models + payment index.",
      "a stale manifest slot returns 409. Memo 2XQFMZ7b… is a hash list, not a manifest.",
      "HoloWire money - follows the fees",
      "Recorded buy-and-burn executions",
      "Earnings and work by operator, node and model",
    ],
    staticRequired: [
      "HoloIO-1 served",
      "HoloIO-1 on rpc.holosol.xyz/holoio/v1/run.",
      "Receipt on success",
      "Ed25519 on both served endpoints. Not a check.",
      "Key on Solana",
      "Two witnesses.",
      "HoloIO-2",
      "On Hugging Face",
      "Served",
      "Served at /holoio/v2/run. Not exact. Self-run.",
      "7007",
      "394/436",
      "8601",
      "397/436, beside HoloIO-1 396/436, self-run",
      "9109",
      "390/436",
      "None of these seeds is a check.",
      "/v1/models",
      "On. Listed models: holoio-1, holoio-2.",
      "Bench",
      "Not yet",
      "Second verifier",
      "Audits",
      "Retrain",
      "Listing and paid traffic",
      "Stripe checkout live on holosol.xyz; paid traffic not yet.",
      "Payments",
      "Live",
      "Index + ledger at /holoio/v1/payments. Stripe checkout at holosol.xyz. Burn crank live.",
      "Coin",
      "Live",
      "HoloWire (WIRE) · CafNJD…pump",
      "aichat.fyi",
      "Lists HoloIO manifest models + payment index.",
      "a stale manifest slot returns 409. Memo 2XQFMZ7b… is a hash list, not a manifest.",
      "HoloWire money - follows the fees",
      "Recorded buy-and-burn executions",
      "Earnings and work by operator, node and model",
    ],
    absent: ["holoio.v1", "89.68", "90.37", "391/436", "seed 3003", "Tape", "7 days", "Stale slot returns 409", "Weights on a chain", "Theirs are", "Frontier", "families measured", "0 measured", "Not served. Not exact.", "HoloIO-1 Exact"],
  },
  "/bench": {
    title: "Bench - Holo",
    h1: "Bench",
    required: ["Not yet", "/api/bench/events", "/api/bench/diff", "/api/bench/cycles", "/api/bench/series"],
    staticRequired: ["Not yet"],
    absent: ["aichat", "coin", "holoio.v1", "wares"],
  },
  "/whitepaper": {
    title: "Whitepaper - Holo",
    h1: "Whitepaper",
    required: [
      "HoloIO: byte-native models, signed receipts, an open expert router, and an economics where every payment carries the HoloWire buy-and-burn.",
      "The elevator pitch",
      "the endstate is decentralized: anyone can train, serve, route, verify, and get paid, competing with frontier AI. Every option stays open, with no operator.",
      "Milestones",
      "0. In one page",
      "1. What HoloIO is building",
      "2. Architecture: byte-native stack",
      "3. Models and rungs",
      "4. Receipts and replay",
      "5. Arrow router and internet hops",
      "6. Bench and proof",
      "6b. Litmuses and stages",
      "7. Swarm economics and Anarcho-capitalist Darwinism",
      "8. Token and economics",
      "9. Local SDKs and training",
      "10. Payments, aichat.fyi and open base models",
      "11. Governance and trust bootstrap",
      "12. What is not live / honest limits",
      "13. Roadmap / next",
      "14. Further reading",
      "CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump",
      "fitness(expert, window) = verified_quality(expert) × demand_share(expert)",
      "authorized → paid → burn_pending → burned → finalized",
      "20% of N",
      "15% of N",
      "50% of N",
      "HoloWire",
      "WIRE",
    ],
    absent: ["qwencoin", "Stub"],
  },
  "/downloads": {
    title: "Downloads - Holo",
    h1: "Downloads",
    required: [
      "Torrent first. Tor mirror. GitHub release fallback.",
      "Tor mirror",
      "Desktop clients",
      "SDK packages",
      "Release artifacts",
      "Magnet",
      "Torrent",
      "Shards",
      "Onion",
      "GitHub",
    ],
    absent: ["aichat", "coin", "holoio.v1", "Stub", "Not yet", "Cherry", "ladder", "5.25M", "weights", "Scored"],
  },
  "/why": {
    title: "Why us - Holo",
    h1: "Why us",
    required: [
      "File on a chain",
      "Math in public txs",
      "GPU plus a slashable bond",
      "Brok, weights.sol",
      "Forever Magnet",
      "Dauntless",
      "Neuron",
      "HoloIO now",
      "HoloIO endgame",
      "Where weights live",
      "Where inference runs",
      "Answer tied to a model",
      "Execution verified",
      "Disputes",
      "Bootstrap trust",
      "Operators",
      "Upgrade control",
      "Models",
      "Learning",
      "Coin",
      "Fitness",
      "Privacy",
      "Speed",
      "Outside users",
      "Same seed, self-run, not a row in their table. Seed 8601: HoloIO-1 396/436, HoloIO-2 397/436. Seed 9109: HoloIO-2 390/436. Seed 7007: HoloIO-2 394/436. Different seeds are not a comparison.",
      "Now.",
      "One URL returns a receipt a stranger can replay, and only for HoloIO-1.",
      "The bench is running, 11 of 71 suites, 436 items, both boxes heartbeating, and it is not a check.",
      "The coin does not exist.",
      "Endgame.",
      "The weights stay off chain.",
      "None of the bond, the audit, or the router is live.",
    ],
    absent: ["aichat"],
  },
};

const ROUTES = Object.keys(PAGES);

const PITCH_LINE =
  "Privacy first. Abliterated first. No operator. No account. No tracking scripts. Models abliterated by default with signed receipts. Same site hosted on Tor: ngdvblcxyxatwwm453lijliu6kt5lekfieoil6qx6a45kakoncshczid.onion.";

const FORBIDDEN = [
  ["qwencoin", /\bqwencoin\b/i],
  ["qwen", /\bqwen\b/i],
  ["brok", /\bbrok\b/i],
  ["weights.sol", /weights\.sol/i],
  ["neuron", /\bneuron\b/i],
  ["frontier", /\bfrontier\b/i],
  ["on-chain", /on-chain/i],
  ["every token", /every token/i],
  ["fraud", /fraud/i],
  ["audited", /\baudited\b/i],
  ["decentralized", /\bdecentralized\b/i],
  ["faster than them", /faster than them/i],
  ["all three beaten", /all three beaten/i],
  ["no admin", /no admin/i],
  ["earn", /\bearn(?:s|ed|ing)?\b/i],
  ["your node earns", /your node earns/i],
  ["discount", /\bdiscount/i],
  ["priority", /\bpriority/i],
  ["pay in the coin", /pay in the coin/i],
  ["curl", /\bcurl\b/i],
  ["trace root", /trace root/i],
  ["http(s) link", /https?:\/\//i],
  ["cherry", /cherry/i],
  ["cherry servers", /cherry servers/i],
  ["model ladder", /model ladder/i],
  ["ladder", /\bladder\b/i],
  ["14.37M", /14\.37\s*M/i],
  ["15.7M", /15\.7\s*M/i],
  ["350M", /350\s*M\b/i],
  ["0.8B", /\b0\.8\s*B\b/i],
  ["gates passed", /gates?\s+passed/i],
  ["gate 4", /\bgate\s*4\b/i],
  ["public verifier", /public verifier/i],
  ["seed 3003", /seed\s*3003/i],
  ["391/436", /391\/436/],
  ["89.68", /89\.68/],
  ["90.37", /90\.37/],
  ["old stub header copy", /stub header from any other URL/i],
  ["old mac2 319/320 copy", /319\/320/],
  ["old UDP timeout/drop copy", /one UDP (?:timeout|drop)/i],
  ["condor", /condor/i],
  ["playstation", /playstation/i],
  ["runpod", /runpod/i],
  ["HoloIO-3", /holoio[-\s]?3/i],
  ["hfindex", /hfindex/i],
  ["forever magnet", /forever magnet/i],
  ["beats frontier claim", /beats?\s+(?:the\s+)?frontier/i],
  ["fleets", /\bfleets?\b/i],
  ["router that picks", /router that picks/i],
  ["refusal", /refusal/i],
  ["benchmark list", /benchmark (?:list|wishlist)/i],
  ["wishlist", /wishlist/i],
  ["beat or win language", /\b(?:beat|beats|win|wins|winner)\b/i],
  ["rpc bench path", /holoio\/v1\/bench/i],
  ["wares", /\bwares\b/i],
  ["zeroSdk", /zeroSdkClaim/i],
  ["activeGames", /activeGames/i],
  ["old Scheme is hr1", /scheme is hr1/i],
  ["until binary public", /until the binary is public/i],
  ["old still send clock", /still send a clock/i],
  ["scored one family", /scored one family/i],
  ["zero families measured", /0 families measured|0 measured/i],
  ["old stale slot note", /stale slot returns 409/i],
  ["weights on a chain old copy", /weights on a chain|theirs are|the weights are not on a chain/i],
  ["not a bigger model old copy", /not a bigger model/i],
  ["best word", /\bbest\b/i],
  ["proves word", /\bproves?\b|\bproved\b/i],
  ["upstream caveat near chance", /near chance/i],
  ["upstream caveat proves loop", /proves? the loop/i],
  ["upstream other side note", /no published frontier/i],
  ["0.0 printed", /\b0\.0\b/],
  ["harness_box key", /harness_box/i],
  ["caveats word", /\bcaveats?\b/i],
  ["cost_basis leak", /cost_basis|wall-clock machine hours|rental charge/i],
];

const NAV = [
  ["/run", "Run"],
  ["/specialize", "Specialize"],
  ["/receipt", "Receipt"],
  ["/status", "Status"],
  ["/bench", "Bench"],
  ["/why", "Why us"],
  ["/whitepaper", "Whitepaper"],
  ["/downloads", "Downloads"],
];

const browser = await chromium.launch({
  executablePath: chromePath,
  headless: true,
  args: hostResolve ? [`--host-resolver-rules=MAP holoio.app ${hostResolve}`] : [],
});

async function newPage(viewport, initScript, options = {}) {
  const context = await browser.newContext({ viewport, deviceScaleFactor: options.deviceScaleFactor ?? 1 });
  if (initScript) await context.addInitScript(initScript);
  if (options.interceptApis !== false) {
    const api = options.api ?? {};
    const state = { benchCalls: 0 };
    const respond = (route, value, status = 200, cacheControl = "public, max-age=5") =>
      route.fulfill({
        status,
        contentType: "application/json; charset=utf-8",
        headers: { "cache-control": cacheControl },
        body: typeof value === "string" ? value : JSON.stringify(value),
      });
    const absent = (route, cacheControl = "public, max-age=5") => respond(route, { error: "not found" }, 200, cacheControl);

    await context.route("**/api/**", async (route) => {
      const requestUrl = new URL(route.request().url());
      const p = requestUrl.pathname;

      if (p === "/api/bench") {
        state.benchCalls += 1;
        if (api.benchStatus !== undefined) {
          const body = typeof api.benchBody === "string" ? api.benchBody : JSON.stringify(api.bench ?? {});
          return route.fulfill({ status: api.benchStatus, contentType: "application/json; charset=utf-8", headers: { "cache-control": "public, max-age=5" }, body });
        }
        let benchValue = api.bench;
        if (api.benchSequence) benchValue = api.benchSequence[Math.min(state.benchCalls - 1, api.benchSequence.length - 1)];
        if (benchValue === "__absent__") return respond(route, { error: "not found" }, 404, "public, max-age=5");
        return respond(route, benchValue ?? {}, 200, "public, max-age=5");
      }
      if (p === "/api/holoio/token") {
        if (api.money === undefined || api.money === "__absent__") return respond(route, api.money ?? DEFAULT_MONEY, api.money === "__absent__" ? 404 : 200, "public, max-age=30");
        return respond(route, api.money, 200, "public, max-age=30");
      }
      if (p === "/api/holoio/earnings") {
        if (api.earnings === "__absent__") return respond(route, { error: "not found" }, 404, "public, max-age=20");
        return respond(route, api.earnings ?? DEFAULT_EARNINGS, 200, "public, max-age=20");
      }
      if (p === "/api/models") {
        if (api.modelsStatus !== undefined) {
          const body = typeof api.modelsBody === "string" ? api.modelsBody : JSON.stringify(api.models ?? DEFAULT_MODELS);
          return route.fulfill({ status: api.modelsStatus, contentType: "application/json; charset=utf-8", headers: { "cache-control": "public, max-age=30" }, body });
        }
        if (api.models === "__absent__") return respond(route, { error: "not found" }, 404, "public, max-age=30");
        return respond(route, api.models ?? DEFAULT_MODELS, 200, "public, max-age=30");
      }
      if (p === "/api/bench/events") {
        if (api.eventsSse !== undefined) {
          return route.fulfill({ status: 200, contentType: "text/event-stream; charset=utf-8", headers: { "cache-control": "no-store" }, body: api.eventsSse });
        }
        return absent(route, "no-store");
      }
      if (p === "/api/bench/cycles") {
        if (api.cycles === undefined || api.cycles === "__absent__") return absent(route, "public, max-age=5");
        return respond(route, api.cycles, 200, "public, max-age=5");
      }
      if (p === "/api/bench/diff") {
        if (api.diff === undefined || api.diff === "__absent__") return absent(route, "public, max-age=30");
        return respond(route, api.diff, 200, "public, max-age=30");
      }
      if (p === "/api/bench/series") {
        const suite = requestUrl.searchParams.get("suite");
        const value = suite ? api.seriesBySuite?.[suite] : api.series;
        if (value === undefined || value === "__absent__") return absent(route, "public, max-age=30");
        return respond(route, value, 200, "public, max-age=30");
      }
      let match = p.match(/^\/api\/bench\/cycles\/([^/]+)\/items$/);
      if (match) {
        const id = decodeURIComponent(match[1]);
        const suite = requestUrl.searchParams.get("suite");
        let value = api.itemsById?.[id];
        if (typeof value === "object" && value && Array.isArray(value.items) && suite) {
          value = { ...value, items: value.items.filter((item) => item.suite === suite) };
        }
        if (suite && api.itemsBySuite?.[`${id}|${suite}`] !== undefined) value = api.itemsBySuite[`${id}|${suite}`];
        if (value === undefined || value === "__absent__") return absent(route, "public, max-age=5");
        return respond(route, value, 200, "public, max-age=5");
      }
      match = p.match(/^\/api\/bench\/cycles\/([^/]+)$/);
      if (match) {
        const id = decodeURIComponent(match[1]);
        const value = api.cycleById?.[id];
        if (value === undefined || value === "__absent__") return absent(route, "public, max-age=5");
        return respond(route, value, 200, "public, max-age=5");
      }
      return respond(route, { error: "not found" }, 404, "no-store");
    });
  }
  const page = await context.newPage();
  const errors = [];
  const badResponses = [];
  const rpcRequests = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.text());
  });
  page.on("pageerror", (err) => errors.push(String(err)));
  page.on("request", (req) => {
    if (/^https:\/\/rpc\.holosol\.xyz(?:\/|$)/i.test(req.url())) rpcRequests.push(req.url());
  });
  page.on("response", (res) => {
    if (res.status() >= 400 && !new URL(res.url()).pathname.startsWith("/api/")) badResponses.push(`${res.status()} ${res.url()}`);
  });
  return { context, page, errors, badResponses, rpcRequests };
}

const desktop = { width: 1440, height: 900 };
const mobile = { width: 375, height: 812 };

// ---------------------------------------------------------------------------
// 1. Content, invariants, static SSR, metadata
// ---------------------------------------------------------------------------
{
  const before = failures;
  group("Content & invariants (SSR + hydrated)");
  const { context, page, errors, rpcRequests } = await newPage(desktop);

  const nojsContext = await browser.newContext({ viewport: desktop, javaScriptEnabled: false });
  const staticPage = await nojsContext.newPage();

  for (const route of ROUTES) {
    const spec = PAGES[route];
    await page.goto(`${base}${route}`, { waitUntil: "load" });
    await page.waitForTimeout(160);

    const data = await page.evaluate(() => {
      const main = document.querySelector("main");
      const navLinks = [...document.querySelectorAll('nav[aria-label="Primary"] a')].map((a) => ({
        href: a.getAttribute("href"),
        text: a.textContent.trim(),
        current: a.getAttribute("aria-current") === "page",
        color: getComputedStyle(a).color,
      }));
      const anchors = [...document.querySelectorAll("a")].map((a) => ({
        href: a.getAttribute("href"),
        text: a.textContent.trim(),
        target: a.getAttribute("target"),
      }));
      const h1s = [...document.querySelectorAll("h1")].map((el) => el.textContent.trim());
      return {
        title: document.title,
        description: document.querySelector('meta[name="description"]')?.getAttribute("content"),
        lang: document.documentElement.lang,
        h1s,
        mainText: main ? main.innerText : "",
        bodyText: document.body.innerText,
        navLinks,
        anchors,
        bodyBg: getComputedStyle(document.body).backgroundColor,
        bodyColor: getComputedStyle(document.body).color,
      };
    });

    const mainNorm = norm(data.mainText);
    const bodyNorm = norm(data.bodyText);

    record(`${route}: title`, data.title === spec.title, `${data.title} != ${spec.title}`);
    record(`${route}: pitch in main`, mainNorm.includes(PITCH_LINE), "pitch missing from <main>");
    record(`${route}: metadata leads with pitch`, (data.description ?? "").startsWith(PITCH_LINE), data.description ?? "");
    record(`${route}: old pitch absent`, !bodyNorm.includes("Just use HoloIO"), "old pitch present");
    record(`${route}: single h1 = "${spec.h1}"`, data.h1s.length === 1 && data.h1s[0] === spec.h1, JSON.stringify(data.h1s));
    record(`${route}: html lang`, data.lang === "en", data.lang);
    record(`${route}: body background #0a0a0b`, data.bodyBg === "rgb(10, 10, 11)", data.bodyBg);
    record(`${route}: body text #f4f4f5`, data.bodyColor === "rgb(244, 244, 245)", data.bodyColor);

    for (const phrase of spec.required) {
      record(`${route}: copy "${phrase}"`, mainNorm.includes(phrase), "missing from <main>");
    }
    record(
      `${route}: unmistakable WIP warning`,
      mainNorm.includes("! Warning") && mainNorm.includes("WIP. Most of this is not proven yet."),
      "warning missing",
    );
    for (const phrase of spec.absent) {
      record(`${route}: absent "${phrase}"`, !bodyNorm.toLowerCase().includes(phrase.toLowerCase()), "unexpected in page");
    }

    const WHY_ALLOWED = new Set([
      "brok",
      "qwen",
      "weights.sol",
      "neuron",
      "forever magnet",
      "14.37M",
      "15.7M",
      "350M",
      "0.8B",
      "discount",
      "fraud",
      "no admin",
      "trace root",
    ]);
    const STATUS_ALLOWED = new Set(["qwen", "holoio-3", "HoloIO-3", "refusal", "cherry", "14.37M", "0.8B", "decentralized", "no admin", "earn", "discount", "priority", "best", "proves", "proved", "ladder", "model ladder", "runpod", "hfindex"]);
    const BENCH_ALLOWED = new Set(["qwen", "0.8B", "HoloIO-3", "14.37M", "391/436"]);
    const WHITEPAPER_ALLOWED = new Set(FORBIDDEN.map(([name]) => name));
    for (const [name, regex] of FORBIDDEN) {
      if (route === "/why" && WHY_ALLOWED.has(name)) continue;
      if (route === "/status" && STATUS_ALLOWED.has(name)) continue;
      if (route === "/bench" && BENCH_ALLOWED.has(name)) continue;
      if (route === "/whitepaper" && WHITEPAPER_ALLOWED.has(name)) continue;
      const match = bodyNorm.match(regex);
      record(`${route}: forbidden "${name}" absent`, !match, match ? `found "${match[0]}"` : "");
    }

    // "exact" may only occur in exact-codec, Not exact, and "not exact on every protocol item".
    const exactStripped = bodyNorm
      .replace(/exact-codec/gi, "")
      .replace(/Not exact\./gi, "")
      .replace(/not exact on every protocol item/gi, "");
    const badExact = [...exactStripped.matchAll(/\bexact\b/gi)];
    record(
      `${route}: "exact" only in exact-codec / Not exact / not exact on every protocol item`,
      (route === "/whitepaper" || route === "/status") || badExact.length === 0,
      `bad=${badExact.map((m) => m[0]).join(",")}`,
    );
    record(`${route}: stub header literal not demoed`, route === "/whitepaper" || !/holoio\.v1/i.test(bodyNorm));
    record(`${route}: no percent anywhere`, (route === "/whitepaper" || route === "/status") || !bodyNorm.includes("%"));
    record(`${route}: no "Tape" label`, route === "/whitepaper" || !/\btape\b/i.test(bodyNorm));
    record(
      `${route}: no embedded signing key`,
      !/f73172f01e65e259/i.test(bodyNorm) && !/[0-9a-f]{64}/i.test(bodyNorm) && !bodyNorm.includes("/pubkey"),
    );

    // Nav is exactly the five text links, no brand/logo mark.
    record(
      `${route}: nav links exact`,
      JSON.stringify(data.navLinks.map((l) => [l.href, l.text])) === JSON.stringify(NAV),
      JSON.stringify(data.navLinks),
    );
    const current = data.navLinks.find((l) => l.current);
    const currentCount = data.navLinks.filter((l) => l.current).length;
    if (route === "/") {
      record(
        "/: nav has no current link, all muted",
        currentCount === 0 && data.navLinks.every((l) => l.color === "rgb(161, 161, 170)"),
        JSON.stringify(data.navLinks.map((l) => [l.text, l.current, l.color])),
      );
    } else {
      record(`${route}: exactly one current nav link`, currentCount === 1, JSON.stringify(data.navLinks.filter((l) => l.current)));
      record(
        `${route}: current nav full text, others muted`,
        current?.href === route &&
          current?.color === "rgb(244, 244, 245)" &&
          data.navLinks.filter((l) => !l.current).every((l) => l.color === "rgb(161, 161, 170)"),
        JSON.stringify(data.navLinks.map((l) => [l.text, l.current, l.color])),
      );
    }

    // All links internal and safe.
    const PUMP_URL = "https://pump.fun/coin/CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump";
    const pumpAllowed = route === "/" || route === "/status";
    const allowedExternal = (href) => {
      if (href === PUMP_URL) return pumpAllowed || route === "/whitepaper";
      if (/^http:\/\/[a-z2-7]{56}\.onion(\/|$)/.test(href)) return true;
      if (route === "/downloads") {
        return /^https:\/\/github\.com\/staccDOTsol\/holoio\/releases\/(tag|download)\/holoio-ladder-20261217\//.test(href) ||
          href === "https://github.com/staccDOTsol/holoio/releases/tag/holoio-ladder-20261217" ||
          /^http:\/\/[a-z2-7]{56}\.onion(\/|$)/.test(href) ||
          /^magnet:\?/.test(href);
      }
      if (route === "/whitepaper") {
        return /^https:\/\/(github\.com\/staccDOTsol\/holoio|rpc\.holosol\.xyz\/(v1\/models|holoio\/v1\/payments)|aichat\.fyi\/v1\/models|pump\.fun\/coin\/|holoio\.app\/(bench|whitepaper))/.test(href);
      }
      if (route === "/status") return /^https:\/\/(aichat\.fyi\/v1\/models|rpc\.holosol\.xyz\/holoio\/v1\/payments|holoio\.app\/bench|solscan\.io\/tx\/[A-Za-z0-9]+|github\.com\/staccDOTsol\/holio\/releases\/tag\/holoio-ladder-20261217|github\.com\/staccDOTsol\/holoio\/releases\/tag\/holoio-ladder-20261217)$/.test(href);
      return false;
    };
    record(
      `${route}: links are internal except allowed external links`,
      data.anchors.every((a) =>
        allowedExternal(a.href) ? true : a.href && a.href.startsWith("/") && !/aichat/i.test(a.href) && !a.target,
      ) &&
        (pumpAllowed ? data.anchors.some((a) => a.href === PUMP_URL) : true),
      JSON.stringify(data.anchors),
    );

    record(
      `${route}: no RPC bench or proxy API anchor`,
      data.anchors.every((a) => !/\/holoio\/v1\/bench|\/api\//i.test(a.href)),
      JSON.stringify(data.anchors.filter((a) => /\/holoio\/v1\/bench|\/api\//i.test(a.href))),
    );

    // Static, no-JS render contains content (status fallback stays).
    const res = await staticPage.goto(`${base}${route}`, { waitUntil: "domcontentloaded" });
    const staticText = norm(await staticPage.evaluate(() => document.body.innerText));
    const staticH1 = await staticPage.evaluate(() => document.querySelector("h1")?.textContent?.trim());
    const staticRequired = spec.staticRequired ?? spec.required;
    record(`${route}: static SSR html 200`, res?.status() === 200, `status=${res?.status()}`);
    record(`${route}: static SSR has content (no JS)`, staticH1 === spec.h1 && staticRequired.every((p) => staticText.includes(p)));
    record(`${route}: static SSR pitch`, staticText.includes(PITCH_LINE), "pitch missing from static html");
  }

  // Page-specific structural invariants.
  await page.goto(`${base}/status`, { waitUntil: "load" });
  await page.waitForTimeout(160);
  const table = await page.evaluate(() => {
    const statusTable = document.querySelector("table.status-table");
    const rows = [...statusTable.querySelectorAll("tbody tr")].map((tr) => ({
      label: tr.querySelector("th")?.textContent?.trim(),
      value: tr.querySelector("td")?.innerText ?? "",
      badges: [...tr.querySelectorAll("td span.rounded-pill")].map((b) => b.textContent.trim()),
      text: tr.innerText,
    }));
    const cell = [...statusTable.querySelectorAll("tbody tr")].find((tr) => tr.querySelector("th")?.textContent?.trim() === "aichat.fyi");
    const seedTable = [...document.querySelectorAll("table.data-table")].find((t) => t.querySelector("caption")?.textContent?.trim() === "HoloIO-2 seeds");
    return {
      rows,
      tableCount: document.querySelectorAll("table").length,
      seedHeaders: seedTable ? [...seedTable.querySelectorAll("thead th")].map((th) => th.textContent.trim()) : [],
      seedRows: seedTable ? [...seedTable.querySelectorAll("tbody tr")].map((tr) => [...tr.querySelectorAll("td")].map((td) => td.innerText.trim())) : [],
      aichatLink: cell ? Boolean(cell.querySelector("a")) : null,
      ff: getComputedStyle(statusTable).fontVariantNumeric,
      tableFont: getComputedStyle(statusTable).fontFamily,
      note: [...document.querySelectorAll("main p")].map((p) => p.innerText.trim()),
    };
  });
  const expectedLabels = [
    "HoloIO-1 served",
    "Receipt on success",
    "Key on Solana",
    "HoloIO-2",
    "/v1/models",
    "Bench",
    "Second verifier",
    "Audits",
    "Retrain",
    "Listing and paid traffic",
    "Payments",
    "Coin",
    "aichat.fyi",
  ];
  record("/status: main status table + money + earnings + seeds tables", table.tableCount === 6, `tables=${table.tableCount}`);
  record("/status: 13 row labels in order", JSON.stringify(table.rows.map((r) => r.label)) === JSON.stringify(expectedLabels), JSON.stringify(table.rows.map((r) => r.label)));
  record(
    "/status: HoloIO-1 served On + endpoint line",
    table.rows[0].badges.join("|") === "On" && norm(table.rows[0].value).includes("HoloIO-1 on rpc.holosol.xyz/holoio/v1/run."),
    JSON.stringify(table.rows[0]),
  );
  record("/status: Receipt on success On + both endpoints Ed25519 + Not a check", table.rows[1].badges.join("|") === "On" && norm(table.rows[1].value).includes("Ed25519 on both served endpoints. Not a check."), JSON.stringify(table.rows[1]));
  record("/status: Key on Solana On + Two witnesses", table.rows[2].badges.join("|") === "On" && norm(table.rows[2].value).includes("Two witnesses."), JSON.stringify(table.rows[2]));
  record(
    "/status: HoloIO-2 on HF + Served, v2 endpoint, not exact, self-run",
    table.rows[3].badges.join("|") === "On Hugging Face|Served" &&
      norm(table.rows[3].value).includes("Served at /holoio/v2/run. Not exact. Self-run.") &&
      !table.rows[3].value.includes("%"),
    JSON.stringify(table.rows[3]),
  );
  record(
    "/status: HoloIO-2 seed table separate lines 7007 / 8601 pair / 9109, no lead",
    JSON.stringify(table.seedHeaders) === JSON.stringify(["Seed", "Score"]) &&
      JSON.stringify(table.seedRows) ===
        JSON.stringify([
          ["7007", "394/436"],
          ["8601", "397/436, beside HoloIO-1 396/436, self-run"],
          ["9109", "390/436"],
        ]) &&
      !/\blead\b/i.test(norm(table.note.join(" "))),
    JSON.stringify({ headers: table.seedHeaders, rows: table.seedRows }),
  );
  record(
    "/status: /v1/models row from proxy lists holoio-1, canonical false",
    norm(table.rows[4].value) === "On. Lists holoio-1. Canonical false." && table.rows[4].badges.length === 0,
    JSON.stringify(table.rows[4]),
  );
  record("/status: Bench row is Not yet", expectedLabels[5] === "Bench" && table.rows[5].badges.join("|") === "Not yet" && norm(table.rows[5].value) === "Not yet", JSON.stringify(table.rows[5]));
  for (const i of [5, 6, 7, 8]) {
    record(`/status: ${expectedLabels[i]} Not yet`, table.rows[i].badges.join("|") === "Not yet" && norm(table.rows[i].value) === "Not yet", JSON.stringify(table.rows[i]));
  }
  record(
    "/status: Listing and paid traffic Not yet + stripe checkout live subline",
    table.rows[9].badges.join("|") === "Not yet" &&
      norm(table.rows[9].value).includes("Not yet") &&
      norm(table.rows[9].value).includes("Stripe checkout live on holosol.xyz; paid traffic not yet."),
    JSON.stringify(table.rows[9]),
  );
  record(
    "/status: Payments Live row, index + ledger, stripe checkout, burn crank",
    table.rows[10].badges.join("|") === "Live" &&
      norm(table.rows[10].value).includes("Index + ledger at /holoio/v1/payments. Stripe checkout at holosol.xyz. Burn crank live."),
    JSON.stringify(table.rows[10]),
  );
  record(
    "/status: Coin Live row links HoloWire pump token",
    table.rows[11].badges.join("|") === "Live" &&
      norm(table.rows[11].value).includes("HoloWire (WIRE) · CafNJD…pump") &&
      !/tape|7 days/i.test(table.rows[11].value),
    JSON.stringify(table.rows[11]),
  );
  record(
    "/status: aichat lists manifest models + payment index, plain text",
    norm(table.rows[12].value) === "Lists HoloIO manifest models + payment index." && table.rows[12].badges.length === 0 && table.aichatLink === false,
    JSON.stringify(table.rows[12]),
  );
  const moneyInfo = await page.evaluate(() => {
    const sec = document.querySelector('section[aria-label="HoloWire money"]');
    const text = sec?.innerText ?? "";
    const links = [...(sec?.querySelectorAll("a") ?? [])].map((a) => a.getAttribute("href") ?? "");
    return { text, links };
  });
  const moneyFlat = moneyInfo.text.replace(/\s+/g, " ").trim();
  record("/status: HoloWire money section renders live mocked stats", moneyFlat.includes("$0.00000943") && moneyFlat.includes("964,429,098.87 WIRE") && moneyFlat.includes("35,570,901.13 WIRE") && moneyFlat.includes("15.5460 SOL") && moneyFlat.includes("Stripe live at holosol.xyz/api/stripe/checkout"), moneyFlat.slice(0, 420));
  record("/status: recorded buy-and-burn table links solscan buy + burn tx", moneyInfo.links.some((h) => h.includes("solscan.io/tx/5B8cxQaCBA2WYLjAmmNnPhV1d5dZHfngcGFSmgewf3uJwL3pdhyYqHZXvXTDQfP1WpHUAtRP4AedrLZk9TnGwnMg")) && moneyInfo.links.some((h) => h.includes("solscan.io/tx/ZRA9gVnt5DrgtHmjfRhg4yYcotkNPWdhoezXpesVNKWukJv6Xk1XefH4rpCEMepY8koJ83t6ZL9gXRpxvuPyoAi")), JSON.stringify(moneyInfo.links));
  const earnInfo = await page.evaluate(() => {
    const sec = document.querySelector('section[aria-label="HoloIO earnings and work"]');
    return (sec?.innerText ?? "").replace(/\s+/g, " ").trim();
  });
  record("/status: earnings section shows 0 paid obligations, $0 earned, bench work", earnInfo.includes("Paid obligations 0 of 0") && earnInfo.includes("$0.00") && earnInfo.includes("13,969 items scored, 17/71 suites") && earnInfo.includes("chi-1") && earnInfo.includes("holoio-1") && earnInfo.includes("396/436 protocol seed 8601 self-run") && earnInfo.includes("0 paid obligations so far"), earnInfo.slice(0, 420));
  const expectedNote = "a stale manifest slot returns 409. Memo 2XQFMZ7b… is a hash list, not a manifest.";
  record("/status: muted 409 + memo note under table", table.note.some((p) => p === expectedNote), JSON.stringify(table.note));
  record(
    "/status: no old Weights/Frontier rows; seed check note + 409 note",
    !table.rows.some((r) => /Weights on a chain|Frontier/i.test(r.label)) &&
      table.note.includes(expectedNote) &&
      table.note.some((p) => p === "None of these seeds is a check.") &&
      !table.note.some((p) => /^Stale /.test(p)),
    JSON.stringify({ labels: table.rows.map((r) => r.label), note: table.note }),
  );
  record("/status: tabular numbers + mono table", table.ff.includes("tabular-nums") && /mono/i.test(table.tableFont), `${table.ff} / ${table.tableFont}`);

  // Home: two doors, primary filled Run + ghost Specialize; no other primary fills site-wide.
  await page.goto(`${base}/`, { waitUntil: "load" });
  const homeDoors = await page.evaluate(() => {
    const main = document.querySelector("main");
    return [...main.querySelectorAll("a, button")]
      .filter((el) => !(el.getAttribute("href") ?? "").startsWith("https://pump.fun/"))
      .map((el) => {
        const cs = getComputedStyle(el);
        return { text: el.textContent.trim(), bg: cs.backgroundColor, color: cs.color, border: cs.borderTopColor, radius: cs.borderRadius, height: el.getBoundingClientRect().height };
      });
  });
  record("/: two doors Run + Specialize", homeDoors.length === 2 && homeDoors[0].text === "Run" && homeDoors[1].text === "Specialize", JSON.stringify(homeDoors));
  record("/: Run is filled primary (near-white/ink)", homeDoors[0].bg === "rgb(244, 244, 245)" && homeDoors[0].color === "rgb(10, 10, 11)", JSON.stringify(homeDoors[0]));
  record("/: Specialize is ghost (transparent, text)", homeDoors[1].bg === "rgba(0, 0, 0, 0)" && homeDoors[1].color === "rgb(244, 244, 245)" && homeDoors[1].border === "rgba(244, 244, 245, 0.22)", JSON.stringify(homeDoors[1]));
  record("/: buttons 44px+, radius 8px", homeDoors.every((d) => d.height >= 44 && d.radius === "8px"), JSON.stringify(homeDoors));
  for (const route of ROUTES) {
    await page.goto(`${base}${route}`, { waitUntil: "load" });
    const fills = await page.evaluate(() =>
      [...document.querySelectorAll("a, button")]
        .map((el) => ({ text: el.textContent.trim(), bg: getComputedStyle(el).backgroundColor, tag: el.tagName }))
        .filter((el) => el.bg === "rgb(244, 244, 245)" || el.bg === "rgb(255, 255, 255)" || el.bg === "rgb(248, 248, 248)"),
    );
    const expected = route === "/" ? 1 : 0;
    record(`${route}: filled primary actions = ${expected}`, fills.length === expected, JSON.stringify(fills));
  }

  // Specialize: real commands, no fake curl; Run: holo run only, no HoloIO-2.
  await page.goto(`${base}/specialize`, { waitUntil: "load" });
  const commands = await page.evaluate(() =>
    [...document.querySelectorAll("main .font-mono")].map((el) => el.textContent.replace(/\s+/g, " ").trim()),
  );
  record(
    "/specialize: exact package install and expert commands",
    JSON.stringify(commands) ===
      JSON.stringify([
        "pip install holoio-swarm",
        "cargo install holoio-swarm",
        "$ holo expert add ./data.jsonl --base <hash> --domain <name>",
        "$ holo expert status <id>",
        "$ holo expert pull <id>",
      ]),
    JSON.stringify(commands),
  );
  record("/specialize: no curl", !(await page.locator("main").innerText()).includes("curl"));

  await page.goto(`${base}/run`, { waitUntil: "load" });
  const runCommand = await page.evaluate(() => document.querySelector("main .rounded-card .font-mono")?.textContent.replace(/\s+/g, " ").trim());
  record("/run: command is exactly `$ holo run`", runCommand === "$ holo run", runCommand);
  const runProbeTexts = await page.evaluate(() => [...document.querySelectorAll("main button")].map((b) => b.textContent.trim()));
  record(
    "/run: two compact probe buttons present",
    runProbeTexts.includes("HoloIO-1 probe") && runProbeTexts.includes("HoloIO-2 probe"),
    JSON.stringify(runProbeTexts),
  );

  // Receipt: fields, memo, errors, replay, not-this.
  await page.goto(`${base}/receipt`, { waitUntil: "load" });
  const receipt = await page.evaluate(() => {
    const main = document.querySelector("main");
    const sections = [...main.querySelectorAll("section")].map((s) => ({
      heading: s.querySelector("h2")?.textContent.trim(),
      text: s.innerText,
      items: [...s.querySelectorAll("li")].map((li) => li.innerText.trim()),
    }));
    return { sections, html: main.innerText };
  });
  const receiptFields = receipt.sections.find((s) => s.heading === "On a successful call");
  record(
    "/receipt: six receipt fields in order",
    JSON.stringify(receiptFields?.items) ===
      JSON.stringify(["model_sha", "input_sha", "output_sha", "body", "slot", "signature"]),
    JSON.stringify(receiptFields?.items),
  );
  record(
    "/receipt: both model truth line present",
    receiptFields?.text.includes("HoloIO-1: exact-codec endpoints. HoloIO-2: byte model, self-run, not exact on every protocol item."),
    JSON.stringify(receiptFields?.text?.slice(0, 200)),
  );
  record(
    "/receipt: memo key + two RPCs, not embedded",
    receiptFields?.text.includes("The key is memo 4PQxcE… on Solana.") &&
      receiptFields?.text.includes("Read it from two RPCs. Not from this page.") &&
      !/f73172|[0-9a-f]{64}/i.test(receipt.html),
    JSON.stringify(receiptFields),
  );
  const receiptErrors = receipt.sections.find((s) => s.heading === "Errors");
  record("/receipt: errors return no receipt", JSON.stringify(receiptErrors?.items) === JSON.stringify(["no receipt"]), JSON.stringify(receiptErrors));
  const replay = receipt.sections.find((s) => s.heading === "Replay");
  record(
    "/receipt: replay has HoloIO-1 swarm line and HoloIO-2 byte-for-byte self-run line",
    replay?.text.includes("HoloIO-1: swarm replay matched 320/320 mac, 600/600 AMD, 320/320 mac2 after one retry.") &&
      replay?.text.includes("HoloIO-2: outputs matched byte-for-byte on chi-1 (AMD Ryzen) and lt-1 (Intel Xeon), 3/3 probe tasks, self-run.") &&
      !/319\/320|UDP (?:timeout|drop)|scheme is hr1/i.test(replay?.text ?? ""),
    JSON.stringify(replay),
  );
  const notThis = receipt.sections.find((s) => s.heading === "Not this");
  record(
    "/receipt: Not this lists check, trace, signer-only HMAC",
    JSON.stringify(notThis?.items) === JSON.stringify(["a check by someone else", "a router trace", "a signer-only HMAC from any other URL"]),
    JSON.stringify(notThis?.items),
  );
  record(
    "/receipt: no old stub demo / trace root promise / old stub header wording",
    !/holoio\.v1|trace root|when the holoio-1 url is up|stub header from any other URL/i.test(receipt.html),
  );

  // Cross-page checks for coin and aichat.
  for (const route of ["/", "/run", "/specialize", "/receipt", "/bench"]) {
    await page.goto(`${base}${route}`, { waitUntil: "load" });
    const text = norm(await page.locator("body").innerText());
    record(`${route}: coin not mentioned`, !/\bcoin\b/i.test(text));
  }
  for (const route of ["/", "/run", "/specialize", "/receipt", "/bench"]) {
    await page.goto(`${base}${route}`, { waitUntil: "load" });
    const text = norm(await page.locator("body").innerText());
    record(`${route}: aichat not mentioned`, !/aichat/i.test(text));
  }

  record("browser made zero RPC requests across content pass", rpcRequests.length === 0, rpcRequests.join(" | "));
  record("no console errors across content pass", errors.length === 0, errors.join(" | "));
  finishGroup("Content & invariants (SSR + hydrated)", before);
  await context.close();
  await nojsContext.close();
}

// ---------------------------------------------------------------------------
// 2. Navigation, history, keyboard
// ---------------------------------------------------------------------------
{
  const before = failures;
  group("Navigation, history & keyboard");
  const { context, page, errors, badResponses, rpcRequests } = await newPage(desktop);

  await page.goto(`${base}/`, { waitUntil: "load" });
  await page.getByRole("link", { name: "Run", exact: true }).last().click();
  await page.waitForURL("**/run");
  record("Home Run button -> /run", (await page.locator("h1").innerText()) === "Run" && (await page.title()) === "Run - Holo", `${page.url()} ${await page.title()}`);
  record("Run nav link current", (await page.locator('nav a[aria-current="page"]').innerText()) === "Run");

  for (const [href, label, h1] of [
    ["/specialize", "Specialize", "Specialize"],
    ["/receipt", "Receipt", "Receipt"],
    ["/status", "Status", "Status"],
    ["/bench", "Bench", "Bench"],
    ["/why", "Why us", "Why us"],
    ["/whitepaper", "Whitepaper", "Whitepaper"],
    ["/downloads", "Downloads", "Downloads"],
  ]) {
    await page.locator(`nav a[href="${href}"]`).click();
    await page.waitForURL(`**${href}`);
    record(`Nav ${label} -> ${href}`, (await page.locator("h1").innerText()) === h1 && (await page.locator('nav a[aria-current="page"]').innerText()) === label, `${page.url()} / ${await page.locator("h1").innerText()}`);
  }

  await page.locator('footer a[href="/"]').click();
  await page.waitForURL(`${base}/`);
  record("Footer Holo -> Home", (await page.locator("h1").innerText()) === "Holo" && (await page.locator("nav a[aria-current]").count()) === 0 && (await page.title()) === "Holo");

  await page.goBack();
  await page.waitForURL("**/downloads");
  record("Browser back returns to Downloads", (await page.locator("h1").innerText()) === "Downloads");
  await page.goForward();
  await page.waitForURL(`${base}/`);
  record("Browser back/forward", (await page.locator("h1").innerText()) === "Holo");

  await page.reload({ waitUntil: "load" });
  record("Reload home keeps content & styles", (await page.locator("h1").innerText()) === "Holo" && (await page.evaluate(() => getComputedStyle(document.body).backgroundColor)) === "rgb(10, 10, 11)");

  // Deep links load hydrated and match route.
  for (const route of ["/run", "/specialize", "/receipt", "/status", "/bench", "/why", "/whitepaper", "/downloads"]) {
    await page.goto(`${base}${route}`, { waitUntil: "load" });
    record(`Deep link ${route}`, (await page.locator("h1").innerText()) === PAGES[route].h1 && (await page.locator('nav a[aria-current="page"]').count()) === 1);
  }

  // Trailing slash.
  await page.goto(`${base}/status/`, { waitUntil: "load" });
  record("Trailing slash /status/ works", (await page.locator("h1").innerText()) === "Status");

  // Unknown path falls back to Holo home content (not a blank/500).
  const unknown = await page.goto(`${base}/definitely-not-a-page`, { waitUntil: "load" });
  record("Unknown path returns home content", unknown?.status() === 200 && (await page.locator("h1").innerText()) === "Holo", `status=${unknown?.status()}`);

  // Keyboard: Tab to main Run button on home and press Enter.
  await page.goto(`${base}/`, { waitUntil: "load" });
  await page.keyboard.press("Tab");
  const firstFocus = await page.evaluate(() => document.activeElement?.textContent?.trim());
  record("Keyboard: first Tab lands on Run nav link", firstFocus === "Run", firstFocus);
  for (let i = 0; i < NAV.length; i += 1) await page.keyboard.press("Tab");
  const focused = await page.evaluate(() => ({ text: document.activeElement?.textContent?.trim(), tag: document.activeElement?.tagName }));
  record("Keyboard: Tab after nav lands on primary Run button", focused.text === "Run" && focused.tag === "A", JSON.stringify(focused));
  await page.keyboard.press("Enter");
  await page.waitForURL("**/run");
  record("Keyboard: Enter activates Run", (await page.locator("h1").innerText()) === "Run");

  record("browser made zero RPC requests across navigation", rpcRequests.length === 0, rpcRequests.join(" | "));
  record("no console errors across navigation", errors.length === 0, errors.join(" | "));
  record("no failed network responses across navigation", badResponses.length === 0, badResponses.join(" | "));
  finishGroup("Navigation, history & keyboard", before);
  await context.close();
}

// ---------------------------------------------------------------------------
// 3. Copy button states (Specialize success/failure, Run disabled)
// ---------------------------------------------------------------------------
{
  const before = failures;
  group("Copy behavior (success, failure, disabled)");

  const successStub = () => {
    window.__copied = [];
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: {
        writeText: async (text) => {
          window.__copied.push(text);
        },
      },
    });
  };
  const { context, page } = await newPage(desktop, successStub);
  await page.goto(`${base}/specialize`, { waitUntil: "load" });
  const buttons = page.locator("main button[aria-label^='Copy ']");
  record("Specialize has five copy buttons", (await buttons.count()) === 5, `count=${await buttons.count()}`);

  await buttons.nth(2).click();
  record("Copy add: label changes to Copied", (await buttons.nth(2).innerText()) === "Copied", await buttons.nth(2).innerText());
  record(
    "Copy add: exact command on clipboard",
    (await page.evaluate(() => window.__copied))[0] === "holo expert add ./data.jsonl --base <hash> --domain <name>",
    JSON.stringify(await page.evaluate(() => window.__copied)),
  );
  await page.waitForTimeout(1650);
  record("Copy add: label returns to Copy after 1.5s", (await buttons.nth(2).innerText()) === "Copy", await buttons.nth(2).innerText());

  await buttons.nth(3).click();
  record("Copy status: label changes to Copied", (await buttons.nth(3).innerText()) === "Copied", await buttons.nth(3).innerText());
  record(
    "Copy status: exact command on clipboard",
    (await page.evaluate(() => window.__copied))[1] === "holo expert status <id>",
    JSON.stringify(await page.evaluate(() => window.__copied)),
  );
  await page.waitForTimeout(1650);
  record("Copy status: label returns to Copy after 1.5s", (await buttons.nth(3).innerText()) === "Copy", await buttons.nth(3).innerText());

  await buttons.nth(4).click();
  record(
    "Copy pull: exact command on clipboard",
    (await page.evaluate(() => window.__copied))[2] === "holo expert pull <id>",
    JSON.stringify(await page.evaluate(() => window.__copied)),
  );
  await page.waitForTimeout(1650);

  // Keyboard activation of copy button (Space).
  await buttons.nth(2).focus();
  await page.keyboard.press("Space");
  await page.waitForTimeout(100);
  record("Copy button works via keyboard", (await buttons.nth(2).innerText()) === "Copied" && (await page.evaluate(() => window.__copied.length)) === 4, await buttons.nth(2).innerText());

  // Run page: disabled copy, card stays, Not shipped.
  await page.goto(`${base}/run`, { waitUntil: "load" });
  const runCopy = page.locator("main button[aria-label*='Not shipped']");
  const runCard = page.locator("main .rounded-card");
  record("Run: copy button visible & disabled", (await runCopy.count()) === 1 && (await runCopy.isDisabled()), `count=${await runCopy.count()} disabled=${await runCopy.isDisabled()}`);
  record("Run: copy label is Copy, aria-label mentions Not shipped", (await runCopy.innerText()) === "Copy" && /Not shipped/.test((await runCopy.getAttribute("aria-label")) ?? ""), `${await runCopy.innerText()} / ${await runCopy.getAttribute("aria-label")}`);
  record(
    "Run: card stays, status reads Not shipped, no old helper",
    (await runCard.count()) === 1 &&
      (await runCard.innerText()).includes("Not shipped") &&
      !/until the binary is public/i.test(await runCard.innerText()),
  );
  const copiedBefore = await page.evaluate(() => window.__copied.length);
  await runCopy.click({ force: true });
  const copiedAfter = await page.evaluate(() => window.__copied.length);
  record("Run: disabled copy writes nothing", copiedBefore === 0 && copiedAfter === 0, `before=${copiedBefore} after=${copiedAfter}`);
  await context.close();

  // Failure state.
  const failStub = () => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: {
        writeText: async () => {
          throw new Error("denied");
        },
      },
    });
  };
  const { context: failContext, page: failPage } = await newPage(desktop, failStub);
  await failPage.goto(`${base}/specialize`, { waitUntil: "load" });
  const failButton = failPage.locator("main button[aria-label^='Copy ']").nth(0);
  await failButton.click();
  record("Copy fails: label becomes Copy failed", (await failButton.innerText()) === "Copy failed", await failButton.innerText());
  const toasts = await failPage.evaluate(() =>
    [...document.querySelectorAll('[role="status"], [role="alert"], .toast, [data-toast]')].filter((el) => {
      const r = el.getBoundingClientRect();
      return r.width > 2 || r.height > 2;
    }).length,
  );
  record("Copy fails: no visible toast stack", toasts === 0, `visible status elements=${toasts}`);
  await failPage.waitForTimeout(1650);
  record("Copy fails: label returns to Copy after 1.5s", (await failButton.innerText()) === "Copy", await failButton.innerText());
  await failContext.close();

  finishGroup("Copy behavior (success, failure, disabled)", before);
}

// ---------------------------------------------------------------------------
// 4. Design tokens, typography, radii, motion
// ---------------------------------------------------------------------------
{
  const before = failures;
  group("Design tokens, typography, radii & motion");
  const { context, page } = await newPage(desktop);
  const cssFile = readdirSync(resolve(root, "dist/assets")).find((f) => f.endsWith(".css"));
  const builtCss = readFileSync(resolve(root, "dist/assets", cssFile), "utf8");

  record("CSS: no gradients", !/gradient\(/i.test(builtCss));
  record("CSS: no backdrop-filter", !/backdrop-filter/i.test(builtCss));
  record("CSS: no transition-all", !/transition(?:-property)?:\s*all/i.test(builtCss));
  record("CSS: transitions only transform/opacity", !/transition-property:\s*(?!transform,\s*opacity|transform|opacity)[a-z-]+/i.test(builtCss.replace(/transition-property:\s*transform,\s*opacity/g, "transition-property: transform, opacity")));
  record("CSS: reduced-motion rule present", /prefers-reduced-motion:\s*reduce/.test(builtCss));
  record("CSS: no animation/keyframes/blink", !/@keyframes|animation-name:|animation:\s*(?!none)/i.test(builtCss));
  record("CSS: no transition: all", !/transition:\s*all/.test(builtCss));

  // Token values from CSS custom properties.
  await page.goto(`${base}/`, { waitUntil: "load" });
  const vars = await page.evaluate(() => {
    const cs = getComputedStyle(document.documentElement);
    return {
      bg: cs.getPropertyValue("--bg").trim(),
      elevated: cs.getPropertyValue("--elevated").trim(),
      subtle: cs.getPropertyValue("--subtle").trim(),
      text: cs.getPropertyValue("--text").trim(),
      muted: cs.getPropertyValue("--muted").trim(),
      faint: cs.getPropertyValue("--faint").trim(),
      border: cs.getPropertyValue("--border").trim().replace("0.", "."),
      borderStrong: cs.getPropertyValue("--border-strong").trim().replace("0.", "."),
      accent: cs.getPropertyValue("--accent").trim(),
    };
  });
  record(
    "Tokens match spec",
    vars.bg === "#0a0a0b" && vars.elevated === "#121214" && vars.subtle === "#1a1a1e" && vars.text === "#f4f4f5" && vars.muted === "#a1a1aa" && vars.faint === "#71717a" && vars.border === "rgba(244, 244, 245, .12)" && vars.borderStrong === "rgba(244, 244, 245, .22)" && vars.accent === "#c8ccd4",
    JSON.stringify(vars),
  );

  for (const route of ROUTES) {
    await page.goto(`${base}${route}`, { waitUntil: "load" });
    await page.waitForTimeout(160);
    const audit = await page.evaluate(() => {
      const visible = (el) => {
        const cs = getComputedStyle(el);
        const r = el.getBoundingClientRect();
        return cs.display !== "none" && cs.visibility !== "hidden" && r.width > 0 && r.height > 0 && !el.closest(".sr-only");
      };
      const directText = [...document.querySelectorAll("body *")].filter((el) => visible(el) && [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim()));
      const sizes = [...new Set(directText.map((el) => getComputedStyle(el).fontSize))].sort((a, b) => parseFloat(a) - parseFloat(b));
      const monoText = directText.filter((el) => /mono/i.test(getComputedStyle(el).fontFamily));
      const sansText = directText.filter((el) => !/mono/i.test(getComputedStyle(el).fontFamily));
      const badMono = monoText.filter((el) => !(el.closest("table") || el.closest(".font-mono") || el.tagName === "CODE"));
      const monoInProse = sansText.filter((el) => ["P", "H1", "H2", "DT", "DD", "LI", "BUTTON", "A"].includes(el.tagName) && /mono/i.test(getComputedStyle(el).fontFamily));
      const gradients = [...document.querySelectorAll("body *")].filter((el) => visible(el) && getComputedStyle(el).backgroundImage !== "none");
      const shadows = [...document.querySelectorAll("body *")].filter((el) => visible(el) && getComputedStyle(el).boxShadow !== "none");
      const blurs = [...document.querySelectorAll("body *")].filter((el) => visible(el) && getComputedStyle(el).backdropFilter && getComputedStyle(el).backdropFilter !== "none");
      const weights = [...new Set(directText.map((el) => getComputedStyle(el).fontWeight))].sort();
      const h1 = document.querySelector("h1");
      const h1cs = getComputedStyle(h1);
      const bodyCs = getComputedStyle(document.body);
      const bodyP = document.querySelector("main p");
      const pcs = bodyP ? getComputedStyle(bodyP) : bodyCs;
      return {
        sizes,
        badMono: badMono.map((el) => el.textContent.trim().slice(0, 40)),
        monoInProse: monoInProse.map((el) => el.textContent.trim().slice(0, 40)),
        gradients: gradients.map((el) => el.tagName),
        shadows: shadows.map((el) => el.tagName),
        blurs: blurs.map((el) => el.tagName),
        weights,
        hero: { size: h1cs.fontSize, letterSpacing: h1cs.letterSpacing, lineHeight: h1cs.lineHeight, weight: h1cs.fontWeight },
        body: { size: bodyCs.fontSize, lineHeight: bodyCs.lineHeight, weight: bodyCs.fontWeight, family: bodyCs.fontFamily },
        pLineHeight: pcs.lineHeight,
        pSize: pcs.fontSize,
      };
    });

    record(`${route}: at most three type sizes (${audit.sizes.join(", ")})`, audit.sizes.length <= 3, JSON.stringify(audit.sizes));
    record(`${route}: hero tracking ~ -0.03em, tight leading`, parseFloat(audit.hero.letterSpacing) < 0 && parseFloat(audit.hero.lineHeight) / parseFloat(audit.hero.size) < 1.12, JSON.stringify(audit.hero));
    const bodyRatio = parseFloat(audit.body.lineHeight) / parseFloat(audit.body.size);
    record(`${route}: body 17px / 1.5 / 400`, audit.body.size === "17px" && Math.abs(bodyRatio - 1.5) < 0.01 && audit.body.weight === "400" && (audit.hero.weight === "600" || audit.hero.weight === "500"), `${JSON.stringify(audit.body)} hero=${audit.hero.weight}`);
    record(`${route}: only weights 400/500/600`, audit.weights.every((w) => ["400", "500", "600"].includes(w)), JSON.stringify(audit.weights));
    record(`${route}: mono limited to command/hash/table`, audit.badMono.length === 0 && audit.monoInProse.length === 0, JSON.stringify({ badMono: audit.badMono, monoInProse: audit.monoInProse }));
    record(`${route}: no gradients/shadows/blur`, audit.gradients.length === 0 && audit.shadows.length === 0 && audit.blurs.length === 0, JSON.stringify({ gradients: audit.gradients, shadows: audit.shadows, blurs: audit.blurs }));
  }

  // Concentric radii and card surface.
  await page.goto(`${base}/specialize`, { waitUntil: "load" });
  const radii = await page.evaluate(() => {
    const card = document.querySelector("main .rounded-card");
    const btn = card.querySelector("button");
    const cs = getComputedStyle(card);
    const bs = getComputedStyle(btn);
    return {
      cardRadius: cs.borderRadius,
      cardPad: cs.paddingTop,
      cardBg: cs.backgroundColor,
      cardBorder: cs.borderTopColor,
      btnRadius: bs.borderRadius,
      btnHeight: btn.getBoundingClientRect().height,
    };
  });
  record("Concentric card: 16px padding + 8px control = 24px radius", radii.cardRadius === "24px" && radii.cardPad === "16px" && radii.btnRadius === "8px", JSON.stringify(radii));
  record("Card surface #121214, border text 12%", radii.cardBg === "rgb(18, 18, 20)" && radii.cardBorder === "rgba(244, 244, 245, 0.12)", `${radii.cardBg} ${radii.cardBorder}`);
  const pillAudit = [];
  let milestoneCount = 0;
  for (const route of ROUTES) {
    await page.goto(`${base}${route}`, { waitUntil: "load" });
    await page.waitForTimeout(160);
    if (route === "/status") milestoneCount = await page.locator('section[aria-label="Milestones"] > ol > li').count();
    const pills = await page.evaluate(() =>
      [...document.querySelectorAll("body *")]
        .filter((el) => getComputedStyle(el).borderRadius === "9999px")
        .map((el) => ({ tag: el.tagName, text: el.textContent.trim(), height: el.getBoundingClientRect().height })),
    );
    for (const pill of pills) pillAudit.push({ route, ...pill });
  }
  const expectedPill = (p) => p.tag === "SPAN" && p.height < 32;
  const warningOn = ROUTES.every((route) => pillAudit.some((p) => p.route === route && p.text === "! Warning"));
  const runPills = pillAudit.filter((p) => p.route === "/run").map((p) => p.text);
  const statusPills = pillAudit.filter((p) => p.route === "/status");
  const paperPills = pillAudit.filter((p) => p.route === "/whitepaper");
  record(
    "Pills only for small status badges: ! Warning every route, Run badges, Status + Milestones, Whitepaper milestones",
    milestoneCount > 0 &&
      pillAudit.length === ROUTES.length + 1 + 12 + 2 * milestoneCount &&
      pillAudit.every(expectedPill) &&
      warningOn &&
      runPills.length === 2 &&
      runPills.includes("Not shipped") &&
      statusPills.length === 13 + milestoneCount &&
      paperPills.length === 1 + milestoneCount,
    JSON.stringify(pillAudit),
  );

  // Status badges: colour only on small badges, quiet surfaces.
  await page.goto(`${base}/status`, { waitUntil: "load" });
  await page.waitForTimeout(160);
  const statusColors = await page.evaluate(() => {
    const allowed = new Set(["rgb(244, 244, 245)", "rgb(161, 161, 170)", "rgb(130, 199, 157)", "rgb(216, 179, 108)", "rgb(220, 143, 143)"]);
    const els = [...document.querySelectorAll("main *")].filter((el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    });
    const textColors = [...new Set(els.map((el) => getComputedStyle(el).color).filter((c) => c !== "rgba(0, 0, 0, 0)"))];
    const bgColors = [...new Set(els.map((el) => getComputedStyle(el).backgroundColor).filter((c) => c !== "rgba(0, 0, 0, 0)"))];
    const coloredBadgesOnly = els
      .filter((el) => ["rgb(130, 199, 157)", "rgb(216, 179, 108)", "rgb(220, 143, 143)"].includes(getComputedStyle(el).color))
      .every((el) => el.classList.contains("rounded-pill"));
    return { textColors, bgColors, coloredBadgesOnly, unknown: textColors.filter((c) => !allowed.has(c)) };
  });
  record("Status: status colours only on small badges", statusColors.coloredBadgesOnly, JSON.stringify(statusColors));
  record("Status: no unexpected text colours", statusColors.unknown.length === 0, JSON.stringify(statusColors.unknown));

  finishGroup("Design tokens, typography, radii & motion", before);
  await context.close();
}

// ---------------------------------------------------------------------------
// 5. Responsive: widths 320..1920, overflow, tap targets, screenshots
// ---------------------------------------------------------------------------
{
  const before = failures;
  group("Responsive mobile/tablet/desktop sweep");
  const widths = [320, 360, 375, 390, 414, 768, 1024, 1440, 1920];
  const { context, page, errors } = await newPage(desktop);
  for (const width of widths) {
    await page.setViewportSize({ width, height: width < 640 ? 760 : 900 });
    for (const route of ROUTES) {
      await page.goto(`${base}${route}`, { waitUntil: "load" });
      if (route === "/status" || route === "/bench") await page.waitForTimeout(160);
      const layout = await page.evaluate(() => {
        const vw = window.innerWidth;
        const de = document.documentElement;
        const targets = [...document.querySelectorAll("a, button")].map((el) => {
          const r = el.getBoundingClientRect();
          return { text: (el.textContent ?? "").trim().slice(0, 24), w: r.width, h: r.height };
        });
        const small = targets.filter((t) => t.w < 43.5 || t.h < 43.5);
        const overflowing = [...document.querySelectorAll("body *")]
          .filter((el) => {
            const cs = getComputedStyle(el);
            if (cs.position === "absolute" && el.classList.contains("sr-only")) return false;
            if (el.closest(".overflow-x-auto")) return false;
            const r = el.getBoundingClientRect();
            return r.width > 0 && (r.right > vw + 0.5 || r.left < -0.5);
          })
          .map((el) => `${el.tagName}.${String(el.className).slice(0, 40)}[${Math.round(el.getBoundingClientRect().right)}]`);
        return {
          scrollW: de.scrollWidth,
          bodyScrollW: document.body.scrollWidth,
          vw,
          small,
          overflowing: overflowing.slice(0, 5),
        };
      });
      record(`${width}px ${route}: no horizontal scroll`, layout.scrollW <= layout.vw && layout.bodyScrollW <= layout.vw, `scrollW=${layout.scrollW}/${layout.bodyScrollW} vw=${layout.vw}`);
      record(`${width}px ${route}: nothing clipped past viewport`, layout.overflowing.length === 0, layout.overflowing.join(", "));
      record(`${width}px ${route}: tap targets >= 44px`, layout.small.length === 0, JSON.stringify(layout.small));
    }
  }
  record("responsive sweep: no console errors", errors.length === 0, errors.join(" | "));

  // Full-page screenshots for visual UAT (desktop, tablet, mobile, small).
  const shotViewports = [
    ["desktop", 1440, 900, 2],
    ["tablet", 768, 1024, 1],
    ["mobile", 375, 812, 2],
    ["small", 320, 700, 2],
  ];
  for (const [name, width, height, dpr] of shotViewports) {
    const shotContext = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: dpr });
    await shotContext.route("**/api/bench", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json; charset=utf-8",
        headers: { "cache-control": "public, max-age=30" },
        body: JSON.stringify([]),
      }),
    );
    await shotContext.route("**/api/models", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json; charset=utf-8",
        headers: { "cache-control": "public, max-age=30" },
        body: JSON.stringify(DEFAULT_MODELS),
      }),
    );
    const shotPage = await shotContext.newPage();
    await shotPage.addInitScript(() => {
      Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: async () => {} } });
    });
    for (const route of ROUTES) {
      await shotPage.goto(`${base}${route}`, { waitUntil: "load" });
      const file = `${shotDir}/${name}-${route === "/" ? "home" : route.slice(1)}.png`;
      await shotPage.screenshot({ path: file, fullPage: true });
    }
    await shotContext.close();
  }
  finishGroup("Responsive mobile/tablet/desktop sweep", before);
  await context.close();
}

// ---------------------------------------------------------------------------
// 6. Accessibility (axe-core WCAG 2.0/2.1 A & AA) desktop + mobile
// ---------------------------------------------------------------------------
{
  const before = failures;
  group("Accessibility (axe-core WCAG A/AA)");
  for (const [vpName, viewport] of [
    ["desktop", desktop],
    ["mobile", mobile],
  ]) {
    const { context, page } = await newPage(viewport);
    for (const route of ROUTES) {
      await page.goto(`${base}${route}`, { waitUntil: "load" });
      if (route === "/status" || route === "/bench") await page.waitForTimeout(160);
      await page.addScriptTag({ content: axeSource });
      const axe = await page.evaluate(async () => {
        const result = await window.axe.run(document, {
          runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"] },
        });
        return {
          violations: result.violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length, help: v.help, targets: v.nodes.slice(0, 3).map((n) => n.target.join(" ")) })),
          passes: result.passes.length,
          incomplete: result.incomplete.map((v) => v.id),
        };
      });
      record(`${vpName} ${route}: axe violations = 0`, axe.violations.length === 0, JSON.stringify(axe.violations));
    }
    await context.close();
  }
  finishGroup("Accessibility (axe-core WCAG A/AA)", before);
}

// ---------------------------------------------------------------------------
// 7. HTTP endpoints & assets (live/local)
// ---------------------------------------------------------------------------
{
  const before = failures;
  group("HTTP endpoints & assets");
  const { context, page } = await newPage(desktop);
  await page.goto(`${base}/`, { waitUntil: "load" });
  const paths = ["/", "/run", "/specialize", "/receipt", "/status", "/bench", "/why", "/whitepaper", "/status/", "/robots.txt", "/favicon.svg"];
  const httpResults = await page.evaluate(async (urls) => {
    const out = {};
    for (const path of urls) {
      const res = await fetch(path, { cache: "no-store" });
      out[path] = { status: res.status, type: res.headers.get("content-type") ?? "", text: await res.text() };
    }
    return out;
  }, paths);
  for (const path of paths) {
    const res = httpResults[path];
    record(`GET ${path} -> 200`, res.status === 200, `status=${res.status}`);
    if (path === "/status" || path === "/" || path === "/bench") {
      record(`GET ${path} content-type text/html`, res.type.includes("text/html"), res.type);
    }
  }
  const assetPaths = await page.evaluate(() =>
    [...new Set([...document.querySelectorAll('script[src^="/assets/"], link[rel="stylesheet"][href^="/assets/"]')].map((el) => el.getAttribute("src") ?? el.getAttribute("href")))],
  );
  record("Home HTML references hashed JS + CSS assets", assetPaths.some((a) => a.endsWith(".js")) && assetPaths.some((a) => a.endsWith(".css")), JSON.stringify(assetPaths));
  const assetResults = await page.evaluate(async (urls) => {
    const out = {};
    for (const path of urls) {
      const res = await fetch(path, { cache: "no-store" });
      out[path] = { status: res.status, bytes: (await res.text()).length };
    }
    return out;
  }, assetPaths);
  for (const asset of assetPaths) {
    record(`Asset ${asset} -> 200`, assetResults[asset].status === 200 && assetResults[asset].bytes > 1000, JSON.stringify(assetResults[asset]));
  }
  await context.close();
  finishGroup("HTTP endpoints & assets", before);
}

// ---------------------------------------------------------------------------
// 8. Proxy-backed UI states (Bench v3, Status, absent blobs, polling/SSE)
// ---------------------------------------------------------------------------
{
  const before = failures;
  group("Proxy-backed UI states (Bench digest/runners/diff/time/suites/series/items, Status, absent blobs)");

  const readBench = (target) =>
    target.evaluate(() => {
      const main = document.querySelector("main");
      const headings = [...document.querySelectorAll("main h2")].map((h) => h.textContent.trim());
      const timeButtons = [...document.querySelectorAll("main button")]
        .filter((b) => {
          const t = b.textContent.trim();
          return t === "Now" || /^\d{8}T\d{6}Z$/.test(t);
        })
        .map((b) => ({ text: b.textContent.trim(), color: getComputedStyle(b).color }));
      const suiteTable = document.querySelector("table.bench-table");
      const suite = suiteTable
        ? {
            headers: [...suiteTable.querySelectorAll("thead th")].map((th) => th.textContent.trim()),
            rows: [...suiteTable.querySelectorAll("tbody tr.bench-row")].map((tr) => [...tr.querySelectorAll("td")].map((td) => td.innerText.trim())),
            notes: [...suiteTable.querySelectorAll("tbody tr.bench-notes")].map((tr) => tr.innerText.replace(/\s+/g, " ").trim()),
          }
        : { headers: [], rows: [], notes: [] };
      const dataTables = [...document.querySelectorAll("main table.data-table")].map((t) => ({
        caption: t.querySelector("caption")?.textContent?.trim() ?? "",
        headers: [...t.querySelectorAll("thead th")].map((th) => th.textContent.trim()),
        rows: [...t.querySelectorAll("tbody tr")].map((tr) => [...tr.querySelectorAll("td")].map((td) => td.innerText.trim())),
        colors: [...new Set([...t.querySelectorAll("tbody td")].map((td) => getComputedStyle(td).color))],
      }));
      const badges = [...document.querySelectorAll("main .rounded-pill")]
        .filter((b) => b.textContent.trim() !== "! Warning")
        .map((b) => ({ text: b.textContent.trim(), color: getComputedStyle(b).color }));
      const anchors = [...document.querySelectorAll("main a")].map((a) => ({ text: a.textContent.trim(), href: a.getAttribute("href") ?? "" }));
      const dataLabels = [...document.querySelectorAll("main th[data-label], main td[data-label]")].map((el) => el.getAttribute("data-label"));
      return { main: main?.innerText ?? "", headings, timeButtons, suite, dataTables, badges, anchors, dataLabels };
    });

  const readStatusRows = (page) =>
    page.evaluate(() =>
      [...(document.querySelector("table.status-table")?.querySelectorAll("tbody tr") ?? [])].map((tr) => ({
        label: tr.querySelector("th")?.textContent?.trim(),
        value: tr.querySelector("td")?.innerText.replace(/\s+/g, " ").trim() ?? "",
        badges: [...tr.querySelectorAll("td .rounded-pill")].map((b) => b.textContent.trim()),
      })),
    );

  const cycleApi = {
    bench: BENCH_CYCLE,
    cycles: { cycles: BENCH_CYCLES_INDEX.map((id) => ({ cycle_id: id })) },
    diff: BENCH_DIFF,
    series: { series: [] },
    seriesBySuite: { ctx: { series: BENCH_SERIES }, echo: { series: BENCH_SERIES } },
    cycleById: { "20261217T031244Z": BENCH_OLDER_CYCLE },
    itemsById: { "20261217T032155Z": BENCH_ITEMS },
  };

  // Full cycle page: digest, runners, diff, time control, suite table, failed items, series.
  {
    const { context, page, rpcRequests } = await newPage(desktop, null, { api: cycleApi });
    await page.goto(`${base}/bench`, { waitUntil: "load" });
    await page.waitForSelector("table.bench-table tbody tr.bench-row", { timeout: 5000 });
    await page.waitForTimeout(250);
    const bench = await readBench(page);
    const main = norm(bench.main);

    const digestLines = [
      "Cycle 20261217T032155Z. Finished.",
      "5 of 70 suites. 250 of 10000 items scored.",
      "HoloIO-1. Seed 8601. Box holosol-chi-1. USD 0.1516593.",
      "Self-run. Not a check.",
      "396/436 on the protocol rows in summary.",
      "Outside 1. HoloIO only 2. Harness pending 1. Not matched yet 1.",
    ];
    record("Bench digest: six plain lines from cycle JSON", digestLines.every((line) => main.includes(line)), main.slice(0, 500));
    record(
      "Bench order: digest -> Runners -> Diff -> time control -> Suites -> Series -> Aggregate -> by node/base/variant -> Recorded results",
      JSON.stringify(bench.headings) === JSON.stringify(["Runners", "Diff", "Suites", "Series", "Aggregate", "By node", "By base and variant", "Recorded results"]) &&
        main.indexOf(digestLines[0]) < main.indexOf("Runners") &&
        main.indexOf("Runners") < main.indexOf("Diff") &&
        main.indexOf("Diff") < main.indexOf("Now") &&
        main.indexOf("Now") < main.indexOf("Suites") &&
        main.indexOf("Suites") < main.indexOf("Series") &&
        main.indexOf("Series") < main.indexOf("Aggregate") &&
        main.indexOf("Aggregate") < main.indexOf("By node") &&
        main.indexOf("By node") < main.indexOf("By base and variant") &&
        main.indexOf("By base and variant") < main.indexOf("Recorded results"),
      JSON.stringify({ headings: bench.headings, main: main.slice(0, 400) }),
    );
    record(
      "Bench rollups: aggregate, node, base/variant and recorded tables present",
      main.includes("Recorded self-run protocol evals:") &&
        main.includes("By node") &&
        main.includes("By base and variant") &&
        main.includes("Recorded results") &&
        main.includes("Pooled protocol:") &&
        main.includes("Specialist categories:"),
      main.slice(0, 500),
    );

    // Runners
    record(
      "Bench runners: one line each with box, last item, seconds since heartbeat, last restart",
      main.includes("holosol-chi-1") &&
        main.includes("last item echo:12") &&
        main.includes("last restart 2026-12-17T03:10:00Z") &&
        main.includes("holosol-lt-1") &&
        main.includes("last item frame:3") &&
        main.includes("last restart none") &&
        bench.badges.length === 2 &&
        bench.badges.every((b) => /^\d+s since heartbeat$/.test(b.text)),
      JSON.stringify(bench.badges),
    );
    record(
      "Bench runners: fresh badge green, heartbeat older than 10 minutes amber",
      bench.badges[0]?.color === "rgb(130, 199, 157)" && bench.badges[1]?.color === "rgb(216, 179, 108)",
      JSON.stringify(bench.badges),
    );

    // Diff
    const diffTable = bench.dataTables.find((t) => t.caption === "Bench diff");
    record(
      "Bench diff: non-comparable sentence above two columns; null side blank; no delta colour",
      main.includes("Seeds differ: 8501 vs 8601. Not a rung result.") &&
        main.indexOf("Seeds differ: 8501 vs 8601. Not a rung result.") < main.indexOf("Now") &&
        diffTable &&
        JSON.stringify(diffTable.rows) === JSON.stringify([["echo", "40", "40"], ["ctx", "", "0"]]) &&
        diffTable.headers.slice(1).join("|") === "20261217T031244Z|20261217T032155Z" &&
        diffTable.colors.every((c) => c === "rgb(244, 244, 245)" || c === "rgb(161, 161, 170)"),
      JSON.stringify(diffTable),
    );

    // Time control
    record(
      "Bench time control: Now selected full text, cycle ids muted",
      JSON.stringify(bench.timeButtons) ===
        JSON.stringify([
          { text: "Now", color: "rgb(244, 244, 245)" },
          { text: "20261217T031244Z", color: "rgb(161, 161, 170)" },
        ]),
      JSON.stringify(bench.timeButtons),
    );

    // Suite table
    const expectedHeaders = ["Suite", "Passed", "USD / item", "Tokens in, out", "Time p50, p95", "Other side"];
    record("Bench suites: six columns in order", JSON.stringify(bench.suite.headers) === JSON.stringify(expectedHeaders), JSON.stringify(bench.suite.headers));
    const expectedRows = [
      ["humaneval_plus", "120/160 (75%)", "0.00092", "90, 35", "", "0.95 (GPT-4o, 2025-05-01)"],
      ["echo", "40/40 (100%)", "0.00003834", "32, 32", "413.27, 471.54", "HoloIO only"],
      ["ctx", "0/40 (0%)", "0.00003831", "11, 4", "430.39, 475.06", "HoloIO only"],
      ["gsm8k", "not scored", "0.00013933", "64, 64", "", "Not matched yet"],
      ["mmlu_pro", "harness pending", "", "0, 0", "", "Harness pending"],
    ];
    record("Bench suites: richest data rows first (humaneval, echo, ctx), unscored keep payload order, labels/percent/pending text", JSON.stringify(bench.suite.rows) === JSON.stringify(expectedRows), JSON.stringify(bench.suite.rows));
    record(
      "Bench notes: descriptions, harness/shots/sha/overlap/Partial/setting/replay tokens",
      bench.suite.notes.length === 5 &&
        bench.suite.notes[0].includes("Function-level code synthesis checks.") &&
        bench.suite.notes[0].includes("evalplus @ def5678") &&
        bench.suite.notes[0].includes("shots 0") &&
        bench.suite.notes[0].includes("overlap 3") &&
        bench.suite.notes[1].includes("Replays byte transcripts exactly.") &&
        bench.suite.notes[1].includes("HoloIO protocol exact-eval (byte compare) @ abc1234") &&
        bench.suite.notes[1].includes("shots 5") &&
        bench.suite.notes[1].includes("overlap 0") &&
        bench.suite.notes[1].includes("replay mismatches 2") &&
        bench.suite.notes[2].includes("In-context recall over byte sequences.") &&
        bench.suite.notes[2].includes("overlap 2") &&
        !bench.suite.notes[2].includes("@ local") &&
        bench.suite.notes[3].includes("Grade-school math word problems.") &&
        bench.suite.notes[3].includes("lm-evaluation-harness 0.4.13") &&
        bench.suite.notes[3].includes("shots 5") &&
        bench.suite.notes[3].includes("overlap unchecked") &&
        bench.suite.notes[3].includes("Partial") &&
        bench.suite.notes[3].includes("setting differs from source") &&
        !bench.suite.notes[3].includes("pip lm-eval") &&
        bench.suite.notes[4].includes("Knowledge benchmark.") &&
        bench.suite.notes[4].includes("overlap unchecked"),
      JSON.stringify(bench.suite.notes),
    );
    record(
      "Bench never renders caveats, cost_basis, cairn/sig, chance sentence, banned words, 0.0",
      !/proves? the loop|near chance|no published frontier|cost_basis|wall-clock machine hours|rental charge|caveats?|harness_box|deadbeef|0xsig|cairncairncairn/i.test(main) &&
        !/\b(?:beat|beats|win|wins|winner|frontier|best|proves?)\b/i.test(main) &&
        !/\b0\.0\b/.test(main) &&
        !main.includes("%!") &&
        bench.anchors.every((a) => !/cairn|sig/i.test(a.href)),
      main.slice(0, 400),
    );
    record("Bench cycle: browser made zero RPC requests", rpcRequests.length === 0, rpcRequests.join(" | "));
    await page.screenshot({ path: `${shotDir}/desktop-bench-cycle.png`, fullPage: true });

    // Time control: select older cycle via /api/bench/cycles/:id.
    await page.getByRole("button", { name: "20261217T031244Z", exact: true }).click();
    await page.waitForFunction(() => document.querySelector("main")?.innerText.includes("Cycle 20261217T031244Z. Finished."), null, { timeout: 5000 });
    await page.waitForTimeout(150);
    const older = await readBench(page);
    record(
      "Bench time control: selecting cycle id loads /api/bench/cycles/:id, selected full text, table updates",
      norm(older.main).includes("Cycle 20261217T031244Z. Finished.") &&
        older.suite.rows.length === 1 &&
        older.suite.rows[0][0] === "echo" &&
        older.suite.notes[0].includes("Older cycle echo row.") &&
        older.timeButtons[0].color === "rgb(161, 161, 170)" &&
        older.timeButtons[1]?.color === "rgb(244, 244, 245)",
      JSON.stringify({ buttons: older.timeButtons, rows: older.suite.rows }),
    );
    await page.getByRole("button", { name: "Now", exact: true }).click();
    await page.waitForFunction(() => document.querySelector("main")?.innerText.includes("Cycle 20261217T032155Z. Finished."), null, { timeout: 5000 });
    await page.waitForSelector("table.bench-table tbody tr.bench-row", { timeout: 5000 });

    // Failed items: click ctx row.
    await page.locator("table.bench-table tbody tr.bench-notes").nth(2).getByRole("button", { name: "failed items" }).click();
    await page.waitForFunction(() => document.querySelector("main")?.innerText.includes("Failed items: ctx") && document.querySelector("main")?.innerText.includes("415.2"), null, { timeout: 5000 });
    const withItems = await readBench(page);
    const failedTable = withItems.dataTables.find((t) => t.caption === "Failed items");
    record(
      "Bench failed items: opens pass=false for row, sorted by t_unix, six columns, index from item i, no sig/cairn",
      JSON.stringify(withItems.headings).includes("Failed items: ctx") &&
        withItems.headings.indexOf("Failed items: ctx") > withItems.headings.indexOf("Suites") &&
        withItems.headings.some((h) => h === "Series: ctx") &&
        withItems.headings.indexOf("Failed items: ctx") < withItems.headings.indexOf("Series: ctx") &&
        failedTable &&
        JSON.stringify(failedTable.headers) === JSON.stringify(["#", "t", "pass", "ms", "usd", "runner"]) &&
        JSON.stringify(failedTable.rows) ===
          JSON.stringify([
            ["0", "1797477509", "false", "415.2", "", "holosol-lt-1"],
            ["1", "1797477510", "false", "430.39", "0.00003831", "holosol-chi-1"],
          ]) &&
        JSON.stringify(withItems.dataTables.find((t) => t.caption === "Bench series")).includes("20261217T031244Z") &&
        !/deadbeef|cairncairncairn|cairn/i.test(norm(withItems.main)) &&
        withItems.anchors.every((a) => !/cairn|sig/i.test(a.href)),
      JSON.stringify(failedTable),
    );
    // Open an item to show its signature (not a column).
    await page.getByRole("button", { name: "1", exact: true }).click();
    await page.waitForFunction(() => document.querySelector("main")?.innerText.includes("sig 0xdeadbeef"), null, { timeout: 3000 });
    record("Bench items: signature is shown on the opened item, not a column", norm(await page.locator("main").innerText()).includes("sig 0xdeadbeef"));
    await page.screenshot({ path: `${shotDir}/desktop-bench-items.png`, fullPage: true });

    // Series
    const seriesTable = withItems.dataTables.find((t) => t.caption === "Bench series");
    record(
      "Bench series: oldest first, six columns, blank USD/time for null/compute rows",
      seriesTable &&
        JSON.stringify(seriesTable.headers) === JSON.stringify(["Cycle", "Seed", "Passed", "USD / item", "Time p50", "Overlap"]) &&
        JSON.stringify(seriesTable.rows) ===
          JSON.stringify([
            ["20261217T031244Z", "8501", "396/436", "", "", "0"],
            ["20261217T032155Z", "8601", "396/436", "0.00004079", "413.27", "0"],
          ]),
      JSON.stringify(seriesTable),
    );

    // Axe on populated cycle page (with failed items open) desktop.
    await page.addScriptTag({ content: axeSource });
    const axe = await page.evaluate(async () => {
      const result = await window.axe.run(document, { runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"] } });
      return result.violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length, targets: v.nodes.slice(0, 3).map((n) => n.target.join(" ")) }));
    });
    record("desktop /bench cycle: axe violations = 0", axe.length === 0, JSON.stringify(axe));
    await context.close();
  }

  // Cycle page responsive widths + mobile screenshot + axe.
  {
    const { context, page, errors } = await newPage(desktop, null, { api: cycleApi });
    for (const width of [320, 375, 768, 900, 1024, 1440]) {
      await page.setViewportSize({ width, height: width < 640 ? 760 : 900 });
      await page.goto(`${base}/bench`, { waitUntil: "load" });
      await page.waitForSelector("table.bench-table tbody tr.bench-row", { timeout: 5000 });
      await page.waitForTimeout(150);
      if (width === 375) await page.screenshot({ path: `${shotDir}/mobile-bench-cycle.png`, fullPage: true });
      const layout = await page.evaluate(() => {
        const vw = window.innerWidth;
        const de = document.documentElement;
        const small = [...document.querySelectorAll("a, button")]
          .map((el) => {
            const r = el.getBoundingClientRect();
            return { text: (el.textContent ?? "").trim().slice(0, 24), w: r.width, h: r.height };
          })
          .filter((t) => t.w < 43.5 || t.h < 43.5);
        const overflowing = [...document.querySelectorAll("main *")]
          .filter((el) => {
            const cs = getComputedStyle(el);
            if (cs.position === "absolute" && el.classList.contains("sr-only")) return false;
            if (el.closest(".overflow-x-auto")) return false;
            const r = el.getBoundingClientRect();
            return r.width > 0 && (r.right > vw + 0.5 || r.left < -0.5);
          })
          .map((el) => `${el.tagName}.${String(el.className).slice(0, 30)}[${Math.round(el.getBoundingClientRect().right)}]`);
        return { scrollW: de.scrollWidth, bodyScrollW: document.body.scrollWidth, vw, small, overflowing: overflowing.slice(0, 5) };
      });
      record(`${width}px /bench cycle: no horizontal page scroll`, layout.scrollW <= layout.vw && layout.bodyScrollW <= layout.vw, `scrollW=${layout.scrollW}/${layout.bodyScrollW} vw=${layout.vw}`);
      record(`${width}px /bench cycle: nothing clipped outside scroll containers`, layout.overflowing.length === 0, layout.overflowing.join(", "));
      record(`${width}px /bench cycle: tap targets >= 44px`, layout.small.length === 0, JSON.stringify(layout.small));
    }
    record("responsive /bench cycle: no console errors", errors.length === 0, errors.join(" | "));
    await context.close();

    const mobileCtx = await newPage(mobile, null, { api: cycleApi });
    await mobileCtx.page.goto(`${base}/bench`, { waitUntil: "load" });
    await mobileCtx.page.waitForSelector("table.bench-table tbody tr.bench-row", { timeout: 5000 });
    await mobileCtx.page.locator("table.bench-table tbody tr.bench-notes").nth(2).getByRole("button", { name: "failed items" }).click();
    await mobileCtx.page.waitForFunction(() => document.querySelector("main")?.innerText.includes("415.2"), null, { timeout: 5000 });
    await mobileCtx.page.addScriptTag({ content: axeSource });
    const mobileAxe = await mobileCtx.page.evaluate(async () => {
      const result = await window.axe.run(document, { runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"] } });
      return result.violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length, targets: v.nodes.slice(0, 3).map((n) => n.target.join(" ")) }));
    });
    record("mobile /bench cycle: axe violations = 0", mobileAxe.length === 0, JSON.stringify(mobileAxe));
    await mobileCtx.context.close();
  }

  // Absent endpoints show their paths in muted text; invalid 200 stays Not yet.
  {
    const { context, page } = await newPage(desktop);
    await page.goto(`${base}/bench`, { waitUntil: "load" });
    await page.waitForTimeout(250);
    const paths = ["/api/bench/events", "/api/bench/diff", "/api/bench/cycles", "/api/bench/series"];
    const state = await page.evaluate((wanted) => {
      const main = document.querySelector("main");
      const colors = {};
      for (const path of wanted) {
        const el = [...document.querySelectorAll("main p, main span")].find((node) => node.textContent.trim() === path);
        colors[path] = el ? getComputedStyle(el).color : null;
      }
      return { text: main?.innerText ?? "", colors };
    }, paths);
    const text = norm(state.text);
    record("Absent endpoints: paths shown muted, invalid bench body stays Not yet", text.includes("Not yet") && paths.every((p) => text.includes(p) && state.colors[p] === "rgb(161, 161, 170)"), JSON.stringify(state.colors));
    await context.close();

    const absent = await newPage(desktop, null, { api: { bench: "__absent__" } });
    await absent.page.goto(`${base}/bench`, { waitUntil: "load" });
    await absent.page.waitForTimeout(250);
    const absentText = norm(await absent.page.locator("main").innerText());
    record("Absent /api/bench: digest and suite blocks show /api/bench muted", (absentText.match(/\/api\/bench/g) ?? []).length >= 2 && absentText.includes("/api/bench/events"), absentText.slice(0, 300));
    await absent.context.close();

    const invalid = await newPage(desktop, null, { api: { bench: [{ suite: "echo", passed: 1, items: 1 }] } });
    await invalid.page.goto(`${base}/bench`, { waitUntil: "load" });
    await invalid.page.waitForTimeout(250);
    const invalidText = norm(await invalid.page.locator("main").innerText());
    record("Invalid 200 bench body (old array shape) stays Not yet, no rows", (invalidText.match(/Not yet/g) ?? []).length >= 2 && (await invalid.page.locator("table.bench-row").count()) === 0, invalidText.slice(0, 220));
    await invalid.context.close();
  }

  // Status dynamic states.
  {
    const { context, page } = await newPage(desktop, null, { api: { bench: {}, models: { data: [] } } });
    await page.goto(`${base}/status`, { waitUntil: "load" });
    await page.waitForTimeout(180);
    const rows = await readStatusRows(page);
    record(
      "Status mock empty: /v1/models row falls back to On listed models",
      rows[4]?.label === "/v1/models" && rows[4].badges.length === 0 && rows[4].value === "On. Listed models: holoio-1, holoio-2.",
      JSON.stringify(rows[4]),
    );
    record("Status mock empty: Bench row is Not yet", rows[5]?.label === "Bench" && rows[5].badges.join("|") === "Not yet" && rows[5].value === "Not yet", JSON.stringify(rows[5]));
    const note = norm(await page.locator("main p").filter({ hasText: "a stale manifest slot" }).innerText());
    record("Status mock empty: note keeps 409 + memo sentence", note === "a stale manifest slot returns 409. Memo 2XQFMZ7b… is a hash list, not a manifest.", note);
    await context.close();
  }

  {
    const { context, page } = await newPage(desktop, null, { api: { bench: BENCH_CYCLE, models: DEFAULT_MODELS } });
    await page.goto(`${base}/status`, { waitUntil: "load" });
    await page.waitForTimeout(180);
    const rows = await readStatusRows(page);
    const statusText = norm(await page.locator("main").innerText());
    record(
      "Status mock populated: /v1/models row lists holoio-1, canonical false",
      rows[4]?.label === "/v1/models" && rows[4].badges.length === 0 && rows[4].value === "On. Lists holoio-1. Canonical false.",
      JSON.stringify(rows[4]),
    );
    record(
      "Status mock populated: Bench row shows cycle id, status, both runner heartbeats, Self-run",
      rows[5]?.label === "Bench" &&
        /^20261217T032155Z\. Finished\. holosol-chi-1 \d+s, holosol-lt-1 \d+s\. Self-run\.$/.test(rows[5].value),
      JSON.stringify(rows[5]),
    );
    record(
      "Status mock populated: seed table shows 7007 / 8601 pair / 9109 without lead or bench score row",
      statusText.includes("Served at /holoio/v2/run. Not exact. Self-run.") &&
        statusText.includes("7007 394/436") &&
        statusText.includes("397/436, beside HoloIO-1 396/436, self-run") &&
        statusText.includes("9109 390/436") &&
        !/\blead\b/i.test(statusText),
      statusText.slice(0, 400),
    );
    await context.close();
  }

  {
    const { context, page } = await newPage(desktop, null, {
      api: { bench: {}, models: { data: [{ id: "holoio-1", listed: true, canonical: true }] } },
    });
    await page.goto(`${base}/status`, { waitUntil: "load" });
    await page.waitForTimeout(180);
    const rows = await readStatusRows(page);
    record(
      "Status mock canonical true: does not claim canonical false",
      rows[4]?.badges.length === 0 && rows[4].value === "On. Lists holoio-1." && !rows[4].value.includes("Canonical false"),
      JSON.stringify(rows[4]),
    );
    await context.close();
  }

  // 404 wares body must never render.
  {
    const waresBody = JSON.stringify({
      discovery: "https://holosol.xyz/.well-known/x402.json",
      error: "not found",
      wares: { activeGames: [{ product: "lping" }], arena: "https://holosol.xyz/api/x402/arena" },
    });
    const { context, page } = await newPage(desktop, null, {
      api: { benchStatus: 404, benchBody: waresBody, modelsStatus: 404, modelsBody: waresBody },
    });
    await page.goto(`${base}/bench`, { waitUntil: "load" });
    await page.waitForTimeout(250);
    const benchText = norm(await page.locator("body").innerText());
    record("Mock 404 wares on bench/models: Bench shows absent paths, no wares body", benchText.includes("/api/bench") && !/wares|activeGames|discovery|zeroSdkClaim/i.test(benchText), benchText.slice(0, 240));
    await page.goto(`${base}/status`, { waitUntil: "load" });
    await page.waitForTimeout(180);
    const statusText = norm(await page.locator("body").innerText());
    record(
      "Mock 404 wares on models: Status /v1/models falls back to On listed models, no wares body",
      !/wares|activeGames|discovery|zeroSdkClaim/i.test(statusText) &&
        (await readStatusRows(page))[4].value === "On. Listed models: holoio-1, holoio-2.",
      statusText.slice(0, 240),
    );
    await context.close();
  }

  // Polling fallback: events not SSE -> /api/bench every 5s; running digest reads Running.
  {
    const { context, page } = await newPage(desktop, null, { api: { benchSequence: [RUNNING_CYCLE, FINISHED_POLL_CYCLE] } });
    await page.goto(`${base}/bench`, { waitUntil: "load" });
    await page.waitForFunction(() => document.querySelector("main")?.innerText.includes("Running."), null, { timeout: 5000 });
    const runningText = norm(await page.locator("main").innerText());
    record(
      "Running cycle: first digest line is Running.; counts from cycle JSON",
      runningText.startsWith("Bench Running. 1 of 70 suites. 40 of 10000 items scored.") || (runningText.includes("Running.") && runningText.includes("1 of 70 suites. 40 of 10000 items scored.")),
      runningText.slice(0, 220),
    );
    await page.waitForFunction(() => document.querySelector("main")?.innerText.includes("Cycle 20261217T040000Z. Finished."), null, { timeout: 7000 });
    record("Poll fallback: after 5s /api/bench poll, digest updates to finished cycle", norm(await page.locator("main").innerText()).includes("Cycle 20261217T040000Z. Finished."));
    await context.close();
  }

  // SSE event stream updates counts while running.
  {
    const eventsSse = 'data: {"items_done":7,"items_total":10,"suites_done":2,"index_suites":3,"status":"running"}\n\ndata: {"runners":[{"box":"holosol-chi-1","last_item":"echo:7","heartbeat_unix":' + UAT_NOW + ',"last_restart":null}]}\n\n';
    const { context, page } = await newPage(desktop, null, { api: { bench: RUNNING_CYCLE, eventsSse } });
    await page.goto(`${base}/bench`, { waitUntil: "load" });
    await page.waitForFunction(() => document.querySelector("main")?.innerText.includes("2 of 3 suites. 7 of 10 items scored."), null, { timeout: 4000 });
    const sseText = norm(await page.locator("main").innerText());
    record(
      "SSE event stream: counts tick live, first line stays Running., runner event renders",
      sseText.includes("Running.") && sseText.includes("2 of 3 suites. 7 of 10 items scored.") && sseText.includes("last item echo:7"),
      sseText.slice(0, 400),
    );
    await context.close();
  }

  finishGroup("Proxy-backed UI states (Bench digest/runners/diff/time/suites/series/items, Status, absent blobs)", before);
}

// ---------------------------------------------------------------------------
// 9. Live proxy + browser-never-calls-RPC checks (production only)
// ---------------------------------------------------------------------------
if (isLiveBase) {
  const before = failures;
  group("Live proxy & browser network");
  const { context, page, rpcRequests } = await newPage(desktop, null, { interceptApis: false });

  const readBench = (target) =>
    target.evaluate(() => {
      const main = document.querySelector("main");
      const headings = [...document.querySelectorAll("main h2")].map((h) => h.textContent.trim());
      const suiteTable = document.querySelector("table.bench-table");
      const suite = suiteTable
        ? {
            headers: [...suiteTable.querySelectorAll("thead th")].map((th) => th.textContent.trim()),
            rows: [...suiteTable.querySelectorAll("tbody tr.bench-row")].map((tr) => [...tr.querySelectorAll("td")].map((td) => td.innerText.trim())),
            notes: [...suiteTable.querySelectorAll("tbody tr.bench-notes")].map((tr) => tr.innerText.replace(/\s+/g, " ").trim()),
          }
        : { headers: [], rows: [], notes: [] };
      const dataTables = [...document.querySelectorAll("main table.data-table")].map((t) => ({
        caption: t.querySelector("caption")?.textContent?.trim() ?? "",
        headers: [...t.querySelectorAll("thead th")].map((th) => th.textContent.trim()),
        rows: [...t.querySelectorAll("tbody tr")].map((tr) => [...tr.querySelectorAll("td")].map((td) => td.innerText.trim())),
      }));
      return { main: main?.innerText ?? "", headings, suite, dataTables };
    });

  await page.goto(`${base}/`, { waitUntil: "load" });
  const apis = await page.evaluate(async () => {
    const get = async (url, options) => {
      const res = await fetch(url, { cache: "no-store", ...(options ?? {}) });
      const text = await res.text();
      let body = null;
      try {
        body = JSON.parse(text);
      } catch {
        body = null;
      }
      return { status: res.status, cacheControl: res.headers.get("cache-control") ?? "", contentType: res.headers.get("content-type") ?? "", text, body };
    };
    return {
      bench: await get("/api/bench"),
      models: await get("/api/models"),
      cycles: await get("/api/bench/cycles"),
      series: await get("/api/bench/series"),
      diff: await get("/api/bench/diff"),
      events: await (async () => {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 2500);
        try {
          const res = await fetch("/api/bench/events", { cache: "no-store", signal: controller.signal });
          const out = {
            status: res.status,
            cacheControl: res.headers.get("cache-control") ?? "",
            contentType: res.headers.get("content-type") ?? "",
            text: "",
            body: null,
          };
          const reader = res.body?.getReader();
          if (reader) {
            const first = await Promise.race([
              reader.read(),
              new Promise((resolve) => setTimeout(() => resolve({ done: true, value: null }), 1200)),
            ]);
            if (first && !first.done && first.value) out.text = new TextDecoder().decode(first.value).slice(0, 400);
            try {
              await reader.cancel();
            } catch {
              // ignore
            }
          }
          return out;
        } catch (error) {
          return { status: 0, cacheControl: "", contentType: "", text: String(error), body: null };
        } finally {
          clearTimeout(timer);
          controller.abort();
        }
      })(),
      unknown: await get("/api/unknown"),
      postBench: await get("/api/bench", { method: "POST" }),
    };
  });

  const canonicalAbsent = (res) => res.status === 404 && JSON.stringify(res.body) === JSON.stringify({ error: "not found" }) && !/wares|zeroSdkClaim|activeGames|discovery/i.test(res.text);
  const validOrAbsent = (res, cacheSeconds) =>
    (res.status === 200 && res.cacheControl === `public, max-age=${cacheSeconds}` && !/wares|zeroSdkClaim|activeGames|discovery/i.test(res.text)) ||
    (canonicalAbsent(res) && res.cacheControl === `public, max-age=${cacheSeconds}`);

  const liveCycle =
    apis.bench.status === 200 && apis.bench.body && typeof apis.bench.body === "object" && !Array.isArray(apis.bench.body) && apis.bench.body.schema === "holoio/bench_cycle/1" && apis.bench.body.rows && typeof apis.bench.body.rows === "object" && !Array.isArray(apis.bench.body.rows)
      ? apis.bench.body
      : null;
  record(
    "Live /api/bench 200 cycle schema holoio/bench_cycle/1 with rows object (never 404 wares)",
    apis.bench.status === 200 && liveCycle !== null && !/wares|zeroSdkClaim|activeGames|discovery/i.test(apis.bench.text),
    `status=${apis.bench.status} body=${apis.bench.text.slice(0, 200)}`,
  );
  record("Live /api/bench cache-control public, max-age=5, no stale-while-revalidate", apis.bench.cacheControl === "public, max-age=5", apis.bench.cacheControl);
  record(
    "Live /api/models 200 with data list",
    apis.models.status === 200 && typeof apis.models.body === "object" && apis.models.body !== null && Array.isArray(apis.models.body.data),
    `status=${apis.models.status} body=${apis.models.text.slice(0, 160)}`,
  );
  record("Live /api/models cache-control public, max-age=30, no stale-while-revalidate", apis.models.cacheControl === "public, max-age=30", apis.models.cacheControl);
  const liveModels = Array.isArray(apis.models.body?.data) ? apis.models.body.data.filter((m) => m && m.listed !== false) : [];
  const modelsListed = liveModels.some((m) => (m.id === "holoio-1" || m.holoio_id === "holoio-1") && m.canonical === false);
  const liveModelsBoth = ["holoio-1", "holoio-2"].every((id) => liveModels.some((m) => (m.id === id || m.holoio_id === id) && m.canonical === false));
  record("Live /api/models lists holoio-1 + holoio-2, canonical false", modelsListed && liveModelsBoth, apis.models.text.slice(0, 260));
  record("Live /api/bench/cycles is valid 200 or canonical absent 404, max-age=5", validOrAbsent(apis.cycles, 5), JSON.stringify(apis.cycles).slice(0, 240));
  record("Live /api/bench/series is valid 200 or canonical absent 404, max-age=30", validOrAbsent(apis.series, 30), JSON.stringify(apis.series).slice(0, 240));
  record("Live /api/bench/diff is valid 200 or canonical absent 404, max-age=30", validOrAbsent(apis.diff, 30), JSON.stringify(apis.diff).slice(0, 240));
  const eventsOk =
    (apis.events.status === 200 && apis.events.contentType.toLowerCase().includes("text/event-stream") && /no-store/i.test(apis.events.cacheControl)) ||
    (canonicalAbsent(apis.events) && /no-store/i.test(apis.events.cacheControl) && !apis.events.contentType.includes("text/event-stream"));
  record("Live /api/bench/events streams SSE no-store or is canonical absent JSON no-store", eventsOk, JSON.stringify(apis.events).slice(0, 240));
  record("Live unknown API -> 404 no-store JSON", apis.unknown.status === 404 && /no-store/i.test(apis.unknown.cacheControl), JSON.stringify(apis.unknown));
  record("Live POST /api/bench -> 405 no-store", apis.postBench.status === 405 && /no-store/i.test(apis.postBench.cacheControl), JSON.stringify(apis.postBench));

  // Live Bench page with real proxy.
  await page.goto(`${base}/bench`, { waitUntil: "load" });
  await page.waitForTimeout(900);
  let liveBench = await readBench(page);
  let liveMain = norm(liveBench.main);
  if (liveCycle && Array.isArray(liveCycle.runners) && liveCycle.runners.length > 0) {
    const runnersSlice = liveMain.slice(liveMain.indexOf("Runners"), liveMain.indexOf("Diff"));
    if (!liveCycle.runners.every((r) => runnersSlice.includes(String(r.box)))) {
      await page.reload({ waitUntil: "load" });
      await page.waitForTimeout(1100);
      liveBench = await readBench(page);
      liveMain = norm(liveBench.main);
    }
  }
  if (liveCycle) {
    const rowKeys = Object.keys(liveCycle.rows);
    const rowSuites = rowKeys.map((k) => liveCycle.rows[k]?.suite ?? k);
    const counts = liveCycle.counts ?? {};
    const notMatched = counts.not_matched_yet ?? counts.not_matched ?? counts.notMatchedYet ?? 0;
    const modelLabel = String(liveCycle.model ?? "");
    const seedText = liveCycle.seed !== null && liveCycle.seed !== undefined ? `Seed ${liveCycle.seed}.` : "";
    const boxText = liveCycle.harness_box ? `Box ${liveCycle.harness_box}.` : "";
    const statusWord = `${String(liveCycle.status ?? "finished").charAt(0).toUpperCase()}${String(liveCycle.status ?? "finished").slice(1)}.`;
    const itemsScored = liveCycle.items_scored ?? liveCycle.items_done ?? 0;
    const itemsTotal = liveCycle.items_total;
    const itemsText = itemsTotal !== null && itemsTotal !== undefined && itemsTotal !== itemsScored ? `${itemsScored} of ${itemsTotal} items scored.` : `${itemsScored} items scored.`;
    const suitesDone = liveCycle.suites_done ?? rowKeys.length;
    const indexSuites = liveCycle.index_suites ?? rowKeys.length;
    const protocolOk = liveCycle.summary?.protocol_ok ?? liveCycle.protocol_ok;
    const protocolN = liveCycle.summary?.protocol_n ?? liveCycle.protocol_n;
    const usdFar = liveCycle.usd_so_far;
    const usdAbsent = usdFar === null || usdFar === undefined || Number(usdFar) <= 0;
    const digestPrefix = liveMain.slice(0, liveMain.indexOf("Self-run. Not a check."));
    const countsLine = `Outside ${counts.outside ?? 0}. HoloIO only ${counts.holoio_only ?? counts.holoioOnly ?? 0}. Harness pending ${counts.harness_pending ?? counts.harnessPending ?? 0}. Not matched yet ${notMatched}.`;
    record(
      "Live Bench digest: cycle/status, model/seed/box, USD only when usd_so_far set, Self-run. Not a check., protocol line, counts",
      (liveMain.includes(`Cycle ${liveCycle.cycle_id}. ${statusWord}`) || (liveMain.includes("Running.") && String(liveCycle.status).toLowerCase() === "running")) &&
        liveMain.includes(modelLabel) &&
        liveMain.includes(seedText) &&
        liveMain.includes(boxText) &&
        (usdAbsent ? !/ USD /.test(digestPrefix) : /USD [0-9.]+\./.test(digestPrefix)) &&
        liveMain.includes("Self-run. Not a check.") &&
        /\d+\/\d+ on the protocol rows in summary\./.test(liveMain) &&
        /\d+ of \d+ suites\. \d+(?: of \d+)? items scored\./.test(liveMain) &&
        /Outside \d+\. HoloIO only \d+\. Harness pending \d+\. Not matched yet \d+\./.test(liveMain),
      liveMain.slice(0, 560),
    );
    const liveRunners = Array.isArray(liveCycle.runners) ? liveCycle.runners : [];
    if (liveRunners.length > 0) {
      record(
        "Live Bench runners: each box, heartbeat age badge, last item blank rather than invented",
        liveRunners.every((r) => liveMain.includes(String(r.box))) &&
          (liveMain.match(/since heartbeat/g) ?? []).length >= liveRunners.length &&
          !liveMain.includes("last item none"),
        liveMain.slice(liveMain.indexOf("Runners"), liveMain.indexOf("Diff")).slice(0, 360),
      );
    }
    const renderedSuites = liveBench.suite.rows.map((r) => r[0]);
    const dataFirst = (() => {
      let seenBlank = false;
      for (const row of liveBench.suite.rows) {
        const hasData = row[1] !== "" || row[2] !== "" || row[4] !== "";
        if (!hasData) seenBlank = true;
        else if (seenBlank) return false;
      }
      return true;
    })();
    record(
      "Live Bench suites: six columns, every payload row, richest data rows first",
      JSON.stringify(liveBench.suite.headers) === JSON.stringify(["Suite", "Passed", "USD / item", "Tokens in, out", "Time p50, p95", "Other side"]) &&
        renderedSuites.length === rowSuites.length &&
        rowSuites.every((s) => renderedSuites.includes(s)) &&
        dataFirst &&
        liveBench.suite.notes.length === rowKeys.length,
      JSON.stringify({ headers: liveBench.suite.headers, suites: renderedSuites.slice(0, 14) }),
    );
    const ctxIndex = renderedSuites.indexOf("ctx");
    if (ctxIndex >= 0 && liveCycle.rows[rowKeys[ctxIndex]]?.passed === 0 && liveCycle.rows[rowKeys[ctxIndex]]?.items === 40) {
      record("Live Bench: ctx prints 0/40 (0%) in place (not sorted down)", liveBench.suite.rows[ctxIndex]?.[1] === "0/40 (0%)", JSON.stringify({ ctxIndex, row: liveBench.suite.rows[ctxIndex] }));
    }
    const expectedSide = (row) => {
      const label = String(row.label ?? "").toLowerCase();
      if (label === "holoio_only") return "HoloIO only";
      if (label === "harness_pending") return "Harness pending";
      if (label.startsWith("not_matched")) return "Not matched yet";
      return null;
    };
    const labelsMatch = rowKeys.every((key) => {
      const expected = expectedSide(liveCycle.rows[key]);
      if (expected === null) return true;
      const index = renderedSuites.indexOf(liveCycle.rows[key]?.suite ?? key);
      return index >= 0 && liveBench.suite.rows[index]?.[5] === expected;
    });
    record("Live Bench: Other side uses server row.label (HoloIO only / Harness pending / Not matched yet)", labelsMatch, JSON.stringify(liveBench.suite.rows.slice(0, 4).map((r) => r[5])));
    const pendingKey = rowKeys.find((key) => liveCycle.rows[key]?.harness_pending === true);
    const pendingIndex = pendingKey ? renderedSuites.indexOf(liveCycle.rows[pendingKey]?.suite ?? pendingKey) : -1;
    if (pendingIndex >= 0 && pendingKey) {
      const pendingRow = liveCycle.rows[pendingKey];
      record(
        "Live Bench: harness-pending row blank passed, shows harness name and overlap token",
        liveBench.suite.rows[pendingIndex]?.[1] === "" &&
          liveBench.suite.notes[pendingIndex]?.includes(String(pendingRow.harness ?? "")) &&
          /overlap (unchecked|\d+)/.test(liveBench.suite.notes[pendingIndex] ?? ""),
        JSON.stringify({ row: liveBench.suite.rows[pendingIndex], note: liveBench.suite.notes[pendingIndex] }),
      );
    }
    const timeKey = rowKeys.find((key) => {
      const row = liveCycle.rows[key];
      return typeof row?.time_p50_ms === "number" && typeof row?.time_p95_ms === "number" && /end[-\s_]*to[-\s_]*end/i.test(String(row?.time_basis ?? "")) && /caller/i.test(String(row?.time_basis ?? ""));
    });
    const timeIndex = timeKey ? renderedSuites.indexOf(liveCycle.rows[timeKey]?.suite ?? timeKey) : -1;
    if (timeIndex >= 0 && timeKey) {
      const row = liveCycle.rows[timeKey];
      record(
        "Live Bench: end-to-end caller time renders p50, p95",
        liveBench.suite.rows[timeIndex]?.[4] === `${row.time_p50_ms}, ${row.time_p95_ms}`,
        JSON.stringify({ cell: liveBench.suite.rows[timeIndex]?.[4], basis: row.time_basis }),
      );
    }
    record(
      "Live Bench: no caveats/cost_basis/chance, no inferred caveat, banned words absent, no 0.0",
      !/proves? the loop|near chance|no published frontier|cost_basis|wall-clock machine hours|rental charge|caveats?|harness_box|cairn_root|item_cairns_root/i.test(liveMain) &&
        !/\b(?:beat|beats|win|wins|winner|frontier|best|proves?)\b/i.test(liveMain) &&
        !/\b0\.0\b/.test(liveMain),
      liveMain.slice(0, 300),
    );
    record(
      "Live Bench: no HoloIO-2 seed 7007 comparison, no HoloIO-3",
      !/HoloIO-2|394\/436|seed 7007|HoloIO-3/i.test(liveMain),
      liveMain.slice(0, 200),
    );
    // Time control: Now plus earlier cycle ids, or "No earlier cycle." when none.
    const cyclesBody = apis.cycles.status === 200 ? apis.cycles.body : null;
    const cycleList = cyclesBody && Array.isArray(cyclesBody.cycles) ? cyclesBody.cycles : null;
    if (cycleList) {
      const earlier = cycleList
        .map((c) => (typeof c === "string" ? c : c?.cycle_id))
        .filter((id) => typeof id === "string" && id && id !== liveCycle.cycle_id);
      record(
        "Live Bench time control: Now + earlier cycles, or No earlier cycle.",
        liveMain.includes("Now") && (earlier.length === 0 ? liveMain.includes("No earlier cycle.") : earlier.every((id) => liveMain.includes(id))),
        JSON.stringify(earlier),
      );
    }
    // Endpoints absent -> paths; present -> content. Conditional on live proxy responses.
    const cyclesAbsent = canonicalAbsent(apis.cycles);
    const diffAbsent = canonicalAbsent(apis.diff);
    const seriesAbsent = canonicalAbsent(apis.series);
    const eventsAbsent = canonicalAbsent(apis.events);
    record(
      "Live Bench absent blocks show their endpoint paths muted (conditional on live proxy)",
      (!cyclesAbsent || liveMain.includes("/api/bench/cycles")) &&
        (!diffAbsent || liveMain.includes("/api/bench/diff")) &&
        (!seriesAbsent || liveMain.includes("/api/bench/series")) &&
        (!eventsAbsent || liveRunners.length > 0 || liveMain.includes("/api/bench/events")),
      JSON.stringify({ cyclesAbsent, diffAbsent, seriesAbsent, eventsAbsent, headings: liveBench.headings }),
    );
    if (!diffAbsent) {
      record("Live Bench diff table renders when endpoint is present", liveBench.dataTables.some((t) => t.caption === "Bench diff"));
    }
    // Suite opens items, then its series.
    if (!seriesAbsent) {
      const targetSuite = rowKeys.includes("ctx") ? "ctx" : rowSuites[0];
      const targetRow = page.locator("table.bench-table tbody tr.bench-row").filter({ has: page.getByRole("button", { name: targetSuite, exact: true }) }).first();
      await targetRow.getByRole("button", { name: targetSuite, exact: true }).click();
      await page.waitForFunction((suite) => document.querySelector("main")?.innerText.includes(`Series: ${suite}`), targetSuite, { timeout: 5000 });
      await page.waitForTimeout(700);
      const detailBench = await readBench(page);
      const detailHeadings = detailBench.headings;
      const itemsTable = detailBench.dataTables.find((t) => t.caption === "Items" || t.caption === "Failed items");
      const seriesTable = detailBench.dataTables.find((t) => t.caption === "Bench series");
      const detailMain = norm(detailBench.main);
      record(
        "Live Bench: a suite opens items, then its series; items sorted by t_unix, six columns, no sig column",
        detailHeadings.includes(`Items: ${targetSuite}`) &&
          detailHeadings.includes(`Series: ${targetSuite}`) &&
          detailHeadings.indexOf(`Items: ${targetSuite}`) < detailHeadings.indexOf(`Series: ${targetSuite}`) &&
          (!itemsTable ||
            (JSON.stringify(itemsTable.headers) === JSON.stringify(["#", "t", "pass", "ms", "usd", "runner"]) &&
              itemsTable.rows.every((r, i) => i === 0 || Number(r[1]) >= Number(itemsTable.rows[i - 1][1])))) &&
          (!seriesAbsent ? Boolean(seriesTable) : detailMain.includes("/api/bench/series")) &&
          !/cairncairncairn/i.test(detailMain),
        JSON.stringify({ headings: detailHeadings, itemsHeaders: itemsTable?.headers, series: Boolean(seriesTable) }),
      );
      if (seriesTable) {
        record(
          "Live Bench series table: Cycle | Seed | Passed | USD / item | Time p50 | Overlap",
          JSON.stringify(seriesTable.headers) === JSON.stringify(["Cycle", "Seed", "Passed", "USD / item", "Time p50", "Overlap"]),
          JSON.stringify(seriesTable.headers),
        );
      }
      await page.screenshot({ path: `${shotDir}/live-bench-suite.png`, fullPage: true });
    }
  } else {
    record("Live Bench absent/invalid proxy renders absent paths or Not yet", liveMain.includes("/api/bench"), liveMain.slice(0, 240));
  }

  // Live Status reflects /api/models and /api/bench, including status + runner heartbeats.
  await page.goto(`${base}/status`, { waitUntil: "load" });
  await page.waitForTimeout(800);
  const liveRows = await page.evaluate(() =>
    [...(document.querySelector("table.status-table")?.querySelectorAll("tbody tr") ?? [])].map((tr) => ({
      label: tr.querySelector("th")?.textContent?.trim(),
      value: tr.querySelector("td")?.innerText.replace(/\s+/g, " ").trim() ?? "",
      badges: [...tr.querySelectorAll("td .rounded-pill")].map((b) => b.textContent.trim()),
    })),
  );
  const liveSlot = apis.models.body?.manifest?.slot;
  const liveIds = [...new Set(liveModels.map((m) => String(m.id ?? m.holoio_id ?? "")))].filter(Boolean);
  const liveModelsExpected =
    liveModels.length > 0
      ? ["On.", typeof liveSlot === "number" ? `Slot ${liveSlot}.` : "", liveIds.length ? `Lists ${liveIds.join(" + ")}.` : "", liveModels.every((m) => m.canonical === false) ? "Canonical false." : ""]
          .filter(Boolean)
          .join(" ")
      : "On. Listed models: holoio-1, holoio-2.";
  record(
    "Live Status /v1/models row reflects live models + slot + canonical false",
    liveRows[4]?.value === liveModelsExpected && liveRows[4]?.badges.length === 0,
    JSON.stringify({ got: liveRows[4], expected: liveModelsExpected }),
  );
  record(
    "Live Status HoloIO-2 row: On Hugging Face + Served, v2 endpoint, not exact, self-run",
    liveRows[3]?.badges.join("|") === "On Hugging Face|Served" &&
      liveRows[3]?.value.includes("Served at /holoio/v2/run. Not exact. Self-run."),
    JSON.stringify(liveRows[3]),
  );
  record(
    "Live Status Payments Live row and Listing subline",
    liveRows[10]?.badges.join("|") === "Live" &&
      liveRows[10]?.value.includes("Index + ledger at /holoio/v1/payments. Stripe checkout at holosol.xyz. Burn crank live.") &&
      liveRows[11]?.badges.join("|") === "Live" &&
      liveRows[11]?.value.includes("HoloWire (WIRE) · CafNJD…pump") &&
      liveRows[9]?.badges.join("|") === "Not yet" &&
      liveRows[9]?.value.includes("Stripe checkout live on holosol.xyz; paid traffic not yet."),
    JSON.stringify({ listing: liveRows[9], payments: liveRows[10] }),
  );
  if (liveCycle) {
    const statusText = `${String(liveCycle.status ?? "finished").charAt(0).toUpperCase()}${String(liveCycle.status ?? "finished").slice(1)}`;
    const benchValue = liveRows[5]?.value ?? "";
    const liveRunnerBoxes = Array.isArray(liveCycle.runners) ? liveCycle.runners.map((r) => String(r.box)) : [];
    record(
      "Live Status Bench row shows cycle id, status, runner heartbeats if present, Self-run.",
      benchValue.includes(String(liveCycle.cycle_id)) &&
        benchValue.includes(statusText) &&
        liveRunnerBoxes.every((box) => benchValue.includes(box)) &&
        benchValue.includes("Self-run.") &&
        benchValue.endsWith("Self-run."),
      JSON.stringify(liveRows[5]),
    );
  }
  const liveStatusMain = norm(await page.locator("main").innerText());
  record(
    "Live Status keeps 409 + memo, shows served HoloIO-2, seed rows without lead, payments draft, no bench protocol score row",
    /a stale manifest slot returns 409\. Memo 2XQFMZ7b… is a hash list, not a manifest\./.test(liveStatusMain) &&
      liveStatusMain.includes("Served at /holoio/v2/run. Not exact. Self-run.") &&
      liveStatusMain.includes("394/436") &&
      liveStatusMain.includes("397/436, beside HoloIO-1 396/436, self-run") &&
      liveStatusMain.includes("390/436") &&
      liveStatusMain.includes("Payments") &&
      liveStatusMain.includes("Payments") &&
      liveStatusMain.includes("Index + ledger at /holoio/v1/payments. Stripe checkout at holosol.xyz. Burn crank live.") &&
      liveStatusMain.includes("HoloWire (WIRE) · CafNJD…pump") &&
      !/\blead\b/i.test(liveStatusMain) &&
      !/396\/436 on the protocol rows/.test(liveStatusMain),
    liveStatusMain.slice(0, 480),
  );
  record("Live browser made zero requests to rpc.holosol.xyz", rpcRequests.length === 0, rpcRequests.join(" | "));

  finishGroup("Live proxy & browser network", before);
  await context.close();
}

await browser.close();

const summary = {
  base,
  when: new Date().toISOString(),
  checks,
  passed: checks - failures,
  failed: failures,
  failures: results.filter((r) => !r.ok),
  results,
};
writeFileSync(resolve(shotDir, "uat-report.json"), JSON.stringify(summary, null, 2));

console.log(`\n${failures === 0 ? "UAT PASS" : "UAT FAIL"} — ${checks - failures}/${checks} checks passed against ${base}`);
if (failures > 0) {
  console.log("Failed checks:");
  for (const f of summary.failures) console.log(` - ${f.id}${f.detail ? ` :: ${f.detail}` : ""}`);
  process.exitCode = 1;
}
