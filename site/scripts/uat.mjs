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

const BENCH_CYCLE = {
  schema: "holoio/bench_cycle/1",
  status: "finished",
  cycle_id: "20261217T031244Z",
  model: "HoloIO-1",
  seed: 8501,
  self_run: true,
  not_a_win: true,
  harness_box: "holosol-chi-1",
  summary: { protocol_ok: 396, protocol_n: 436 },
  caveats: ["First cycle proves the loop. HoloIO-1 scores near chance on general suites."],
  rows: {
    echo: {
      suite: "echo",
      score: 1.0,
      passed: 40,
      items: 40,
      usd_per_item: 0.0,
      tokens_in_per_item: 32.0,
      tokens_out_per_item: 32.0,
      time_p50_ms: 0.23,
      time_p95_ms: 0.31,
      harness: "HoloIO protocol exact-eval (byte compare)",
      harness_commit: "local",
      other_side: "unmatched",
      other_side_note: "no published frontier protocol score",
      partial: false,
    },
    ctx: {
      suite: "ctx",
      score: 0.0,
      passed: 0,
      items: 40,
      usd_per_item: 0.0,
      tokens_in_per_item: 11.0,
      tokens_out_per_item: 4.0,
      time_p50_ms: 0.16,
      time_p95_ms: 0.23,
      harness: "HoloIO protocol exact-eval (byte compare)",
      harness_commit: "local",
      other_side: "unmatched",
      partial: false,
    },
    paid_suite: {
      suite: "paid_suite",
      passed: 18,
      items: 20,
      usd_per_item: 0.00012,
      tokens_in_per_item: 10.5,
      tokens_out_per_item: 20.25,
      time_p50_ms: 12.5,
      time_p95_ms: 30.0,
      time_basis: "end-to-end wall-clock at caller (chi-1) to public URL, including DNS/TLS/HTTP",
      harness: { name: "inspect", commit: "abc1234" },
      other_side: { score: 0.95, model: "GPT-4o", date: "2025-05-01" },
      overlap_13gram: 3,
      partial: false,
    },
    gsm8k_lm_eval_smoke: {
      suite: "gsm8k",
      score: 0.0,
      passed: null,
      items: 10,
      usd_per_item: 0.0,
      tokens_in_per_item: 64.0,
      tokens_out_per_item: 64.0,
      time_p50_ms: 0.27,
      time_p95_ms: 0.52,
      harness: "lm-evaluation-harness 0.4.13",
      harness_commit: "pip lm-eval==0.4.13",
      other_side: "unmatched",
      partial: true,
    },
  },
};

const isLiveBase = !/^http:\/\/(?:127\.0\.0\.1|localhost)(?::\d+)?(?:\/|$)/i.test(base);

const PAGES = {
  "/": {
    title: "Holo",
    h1: "Holo",
    required: [
      "Run it. Specialize it.",
      "HoloIO-1 returns a receipt. You can rerun the answer. The key is on Solana.",
      "A receipt is not a check.",
    ],
    absent: ["aichat", "coin", "holoio.v1", "HoloIO-2", "Stub", "Not yet", "Cherry", "ladder", "5.25M", "weights", "Scored"],
  },
  "/run": {
    title: "Run - Holo",
    h1: "Run a node",
    required: [
      "One machine. It serves HoloIO-1.",
      "The URL that returns a receipt is rpc.holosol.xyz/holoio/v1/run.",
      "Other paths send a clock or an HMAC only the signer can check. Ignore them.",
      "Not shipped",
      "Mac or AMD. The model is small. 109 requests a second on Vulkan.",
      "You get",
      "a process that answers",
      "a receipt on success",
      "nothing on error",
      "You do not get",
      "paid calls",
      "a listing",
      "a check",
      "The signing key is that node's memo.",
      "This page does not hold a copy.",
      "Two RPC witnesses have to agree, and they cannot both be the box being checked.",
    ],
    absent: ["aichat", "coin", "holoio.v1", "HoloIO-2", "Stub", "Not yet", "Cherry", "ladder", "until the binary is public"],
  },
  "/specialize": {
    title: "Specialize - Holo",
    h1: "Specialize",
    required: [
      "Examples in. An expert out. The base does not change.",
      "Same verbs in Python and TypeScript: add, status, pull.",
      "Will not take",
      "a quant",
      "the wrong base",
      "a paid answer that failed the check",
      "a check you signed yourself",
      "Local only",
      "Nothing you train is served until a verifier is assigned.",
      "Until then it stays on your machine.",
    ],
    absent: ["aichat", "coin", "holoio.v1", "HoloIO-2", "Not shipped", "Stub", "Not yet", "Cherry", "ladder"],
  },
  "/receipt": {
    title: "Receipt - Holo",
    h1: "Receipt",
    required: [
      "On a successful HoloIO-1 call",
      "model hash",
      "input hash",
      "output hash",
      "body hash",
      "finalized slot",
      "Ed25519 signature",
      "scheme hr1",
      "The key is memo 4PQxcE… on Solana.",
      "Read it from two RPCs. Not from this page.",
      "Errors",
      "no receipt",
      "Replay",
      "the swarm's run matched",
      "320/320 mac",
      "600/600 AMD",
      "320/320 mac2 after one retry",
      "Not this",
      "a check by someone else",
      "a router trace",
      "a stub or a signer-only HMAC from any other URL",
    ],
    absent: ["aichat", "coin", "HoloIO-2", "exact", "holoio.v1", "%", "Tape", "Not yet", "Cherry", "ladder", "319/320"],
  },
  "/status": {
    title: "Status - Holo",
    h1: "Status",
    required: [
      "HoloIO-1 served",
      "5.25M. One URL. Exact.",
      "Receipt on success",
      "Not a check.",
      "Key on Solana",
      "Two witnesses.",
      "HoloIO-2",
      "On Hugging Face",
      "Not served. Not exact. 394/436 on seed 7007.",
      "/v1/models",
      "holoio-1, canonical false.",
      "Bench",
      "Not yet",
      "Second verifier",
      "Audits",
      "Retrain",
      "Listing and paid traffic",
      "Coin",
      "aichat.fyi",
      "A different model.",
      "a stale manifest slot returns 409. Memo 2XQFMZ7b… is a hash list, not a manifest.",
    ],
    staticRequired: [
      "HoloIO-1 served",
      "5.25M. One URL. Exact.",
      "Receipt on success",
      "Not a check.",
      "Key on Solana",
      "Two witnesses.",
      "HoloIO-2",
      "On Hugging Face",
      "Not served. Not exact. 394/436 on seed 7007.",
      "/v1/models",
      "Bench",
      "Not yet",
      "Second verifier",
      "Audits",
      "Retrain",
      "Listing and paid traffic",
      "Coin",
      "aichat.fyi",
      "A different model.",
      "a stale manifest slot returns 409. Memo 2XQFMZ7b… is a hash list, not a manifest.",
    ],
    absent: ["holoio.v1", "qwen", "%", "89.68", "90.37", "391/436", "seed 3003", "Tape", "7 days", "Stale slot returns 409", "Weights on a chain", "Theirs are", "Frontier", "families measured", "0 measured", "Cherry", "ladder"],
  },
  "/bench": {
    title: "Bench - Holo",
    h1: "Bench",
    required: ["Not yet"],
    absent: ["aichat", "coin", "holoio.v1", "wares", "qwen", "HoloIO-1", "HoloIO-2", "Unmatched", "Saturated", "harness"],
  },
};

const ROUTES = Object.keys(PAGES);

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
  ["old combined replay line", /320\/320 mac,\s*600\/600 AMD/i],
  ["old Scheme is hr1", /scheme is hr1/i],
  ["until binary public", /until the binary is public/i],
  ["old still send clock", /still send a clock/i],
  ["scored one family", /scored one family/i],
  ["zero families measured", /0 families measured|0 measured/i],
  ["old stale slot note", /stale slot returns 409/i],
  ["weights on a chain old copy", /weights on a chain|theirs are|the weights are not on a chain/i],
  ["not a bigger model old copy", /not a bigger model/i],
  ["box name", /holosol-chi-1|chi-1/i],
  ["upstream caveat near chance", /near chance/i],
  ["upstream caveat proves loop", /proves the loop/i],
  ["upstream other side note", /no published frontier/i],
  ["0.0 printed", /\b0\.0\b/],
  ["harness_box key", /harness_box/i],
];

const NAV = [
  ["/run", "Run"],
  ["/specialize", "Specialize"],
  ["/receipt", "Receipt"],
  ["/status", "Status"],
  ["/bench", "Bench"],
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
    const benchStatus = api.benchStatus ?? 200;
    const benchBody = typeof api.benchBody === "string" ? api.benchBody : JSON.stringify(api.bench ?? {});
    const modelsStatus = api.modelsStatus ?? 200;
    const modelsBody = typeof api.modelsBody === "string" ? api.modelsBody : JSON.stringify(api.models ?? DEFAULT_MODELS);
    await context.route("**/api/bench", (route) =>
      route.fulfill({
        status: benchStatus,
        contentType: "application/json; charset=utf-8",
        headers: { "cache-control": "public, max-age=30" },
        body: benchBody,
      }),
    );
    await context.route("**/api/models", (route) =>
      route.fulfill({
        status: modelsStatus,
        contentType: "application/json; charset=utf-8",
        headers: { "cache-control": "public, max-age=30" },
        body: modelsBody,
      }),
    );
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
    if (res.status() >= 400) badResponses.push(`${res.status()} ${res.url()}`);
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
    record(`${route}: single h1 = "${spec.h1}"`, data.h1s.length === 1 && data.h1s[0] === spec.h1, JSON.stringify(data.h1s));
    record(`${route}: html lang`, data.lang === "en", data.lang);
    record(`${route}: body background #0a0a0b`, data.bodyBg === "rgb(10, 10, 11)", data.bodyBg);
    record(`${route}: body text #f4f4f5`, data.bodyColor === "rgb(244, 244, 245)", data.bodyColor);

    for (const phrase of spec.required) {
      record(`${route}: copy "${phrase}"`, mainNorm.includes(phrase), "missing from <main>");
    }
    for (const phrase of spec.absent) {
      record(`${route}: absent "${phrase}"`, !bodyNorm.toLowerCase().includes(phrase.toLowerCase()), "unexpected in page");
    }

    for (const [name, regex] of FORBIDDEN) {
      const match = bodyNorm.match(regex);
      record(`${route}: forbidden "${name}" absent`, !match, match ? `found "${match[0]}"` : "");
    }

    // "exact" may only occur in Status "One URL. Exact." or "Not exact."
    const exactMatches = [...bodyNorm.matchAll(/\bexact\b/gi)];
    const badExact = exactMatches.filter((m) => {
      const notExact = bodyNorm.slice(Math.max(0, m.index - 4), m.index + 6) === "Not exact.";
      const exact = bodyNorm.slice(Math.max(0, m.index - 9), m.index + 6) === "One URL. Exact.";
      return !notExact && !exact;
    });
    record(
      `${route}: "exact" only in Status "One URL. Exact." and "Not exact."`,
      badExact.length === 0 && exactMatches.length === (route === "/status" ? 2 : 0),
      `occurrences=${exactMatches.length}`,
    );
    record(`${route}: stub header literal not demoed`, !/holoio\.v1/i.test(bodyNorm));
    record(`${route}: no percent anywhere`, !bodyNorm.includes("%"));
    record(`${route}: no "Tape" label`, !/\btape\b/i.test(bodyNorm));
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
    record(
      `${route}: no external or aichat links`,
      data.anchors.every((a) => a.href && a.href.startsWith("/") && !/aichat/i.test(a.href) && !a.target),
      JSON.stringify(data.anchors.filter((a) => !a.href || !a.href.startsWith("/"))),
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
  }

  // Page-specific structural invariants.
  await page.goto(`${base}/status`, { waitUntil: "load" });
  await page.waitForTimeout(160);
  const table = await page.evaluate(() => {
    const rows = [...document.querySelectorAll("table tbody tr")].map((tr) => ({
      label: tr.querySelector("th")?.textContent?.trim(),
      value: tr.querySelector("td")?.innerText ?? "",
      badges: [...tr.querySelectorAll("td span.rounded-pill")].map((b) => b.textContent.trim()),
      text: tr.innerText,
    }));
    const cell = [...document.querySelectorAll("table tbody tr")].find((tr) => tr.querySelector("th")?.textContent?.trim() === "aichat.fyi");
    return {
      rows,
      tableCount: document.querySelectorAll("table").length,
      aichatLink: cell ? Boolean(cell.querySelector("a")) : null,
      ff: getComputedStyle(document.querySelector("table")).fontVariantNumeric,
      tableFont: getComputedStyle(document.querySelector("table")).fontFamily,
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
    "Coin",
    "aichat.fyi",
  ];
  record("/status: exactly one table", table.tableCount === 1, `tables=${table.tableCount}`);
  record("/status: 12 row labels in order", JSON.stringify(table.rows.map((r) => r.label)) === JSON.stringify(expectedLabels), JSON.stringify(table.rows.map((r) => r.label)));
  record("/status: HoloIO-1 served On + 5.25M + One URL + Exact", table.rows[0].badges.join("|") === "On" && norm(table.rows[0].value).includes("5.25M. One URL. Exact."), JSON.stringify(table.rows[0]));
  record("/status: Receipt on success On + Not a check", table.rows[1].badges.join("|") === "On" && norm(table.rows[1].value).includes("Not a check."), JSON.stringify(table.rows[1]));
  record("/status: Key on Solana On + Two witnesses", table.rows[2].badges.join("|") === "On" && norm(table.rows[2].value).includes("Two witnesses."), JSON.stringify(table.rows[2]));
  record(
    "/status: HoloIO-2 on HF, not served, not exact, 394/436 on seed 7007 only",
    table.rows[3].badges.join("|") === "On Hugging Face" &&
      norm(table.rows[3].value).includes("Not served. Not exact. 394/436 on seed 7007.") &&
      !table.rows[3].value.includes("%") &&
      !/391\/436|3003/.test(table.rows[3].value),
    JSON.stringify(table.rows[3]),
  );
  record(
    "/status: /v1/models row from proxy is holoio-1, canonical false",
    norm(table.rows[4].value) === "holoio-1, canonical false." && table.rows[4].badges.length === 0,
    JSON.stringify(table.rows[4]),
  );
  record("/status: Bench row is Not yet", expectedLabels[5] === "Bench" && table.rows[5].badges.join("|") === "Not yet" && norm(table.rows[5].value) === "Not yet", JSON.stringify(table.rows[5]));
  for (const i of [5, 6, 7, 8, 9, 10]) {
    record(`/status: ${expectedLabels[i]} Not yet`, table.rows[i].badges.join("|") === "Not yet" && norm(table.rows[i].value) === "Not yet", JSON.stringify(table.rows[i]));
  }
  record(
    "/status: Coin is Not yet only (no Tape, no 7 days)",
    !/tape|7 days|verifier/i.test(table.rows[10].value) && norm(table.rows[10].value) === "Not yet",
    JSON.stringify(table.rows[10]),
  );
  record(
    "/status: aichat different model, plain text, not a link",
    norm(table.rows[11].value) === "A different model." && table.rows[11].badges.length === 0 && table.aichatLink === false,
    JSON.stringify(table.rows[11]),
  );
  const expectedNote = "a stale manifest slot returns 409. Memo 2XQFMZ7b… is a hash list, not a manifest.";
  record("/status: muted 409 + memo note under table", table.note.some((p) => p === expectedNote), JSON.stringify(table.note));
  record(
    "/status: no old Weights/Frontier rows; new note only",
    !table.rows.some((r) => /Weights on a chain|Frontier/i.test(r.label)) &&
      table.note.length === 1 &&
      table.note[0] === expectedNote &&
      !table.note.some((p) => /^Stale /.test(p)),
    JSON.stringify({ labels: table.rows.map((r) => r.label), note: table.note }),
  );
  record("/status: tabular numbers + mono table", table.ff.includes("tabular-nums") && /mono/i.test(table.tableFont), `${table.ff} / ${table.tableFont}`);

  // Home: two doors, primary filled Run + ghost Specialize; no other primary fills site-wide.
  await page.goto(`${base}/`, { waitUntil: "load" });
  const homeDoors = await page.evaluate(() => {
    const main = document.querySelector("main");
    return [...main.querySelectorAll("a, button")].map((el) => {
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
    "/specialize: exact real binaries in command block",
    commands.length >= 2 && commands[0] === "$ holo expert add ./data.jsonl --base <hash> --domain <name>" && commands[1] === "$ holo expert status <id>",
    JSON.stringify(commands),
  );
  record("/specialize: no curl", !(await page.locator("main").innerText()).includes("curl"));

  await page.goto(`${base}/run`, { waitUntil: "load" });
  const runCommand = await page.evaluate(() => document.querySelector("main .font-mono")?.textContent.replace(/\s+/g, " ").trim());
  record("/run: command is exactly `$ holo run`", runCommand === "$ holo run", runCommand);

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
  const receiptFields = receipt.sections.find((s) => s.heading === "On a successful HoloIO-1 call");
  record(
    "/receipt: seven receipt fields in order",
    JSON.stringify(receiptFields?.items) ===
      JSON.stringify(["model hash", "input hash", "output hash", "body hash", "finalized slot", "Ed25519 signature", "scheme hr1"]),
    JSON.stringify(receiptFields?.items),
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
    "/receipt: replay matched + three stress lines incl. retry, never exact",
    replay?.text.includes("the swarm's run matched") &&
      JSON.stringify(replay?.items) === JSON.stringify(["320/320 mac", "600/600 AMD", "320/320 mac2 after one retry"]) &&
      !/\bexact\b/i.test(replay?.text ?? "") &&
      !/319\/320|UDP (?:timeout|drop)|scheme is hr1|320\/320 mac,\s*600\/600 AMD/i.test(replay?.text ?? ""),
    JSON.stringify(replay),
  );
  const notThis = receipt.sections.find((s) => s.heading === "Not this");
  record(
    "/receipt: Not this lists check, trace, stub or signer-only HMAC",
    JSON.stringify(notThis?.items) === JSON.stringify(["a check by someone else", "a router trace", "a stub or a signer-only HMAC from any other URL"]),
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
  record("Home Run button -> /run", (await page.locator("h1").innerText()) === "Run a node" && (await page.title()) === "Run - Holo", `${page.url()} ${await page.title()}`);
  record("Run nav link current", (await page.locator('nav a[aria-current="page"]').innerText()) === "Run");

  for (const [href, label, h1] of [
    ["/specialize", "Specialize", "Specialize"],
    ["/receipt", "Receipt", "Receipt"],
    ["/status", "Status", "Status"],
    ["/bench", "Bench", "Bench"],
  ]) {
    await page.locator(`nav a[href="${href}"]`).click();
    await page.waitForURL(`**${href}`);
    record(`Nav ${label} -> ${href}`, (await page.locator("h1").innerText()) === h1 && (await page.locator('nav a[aria-current="page"]').innerText()) === label, `${page.url()} / ${await page.locator("h1").innerText()}`);
  }

  await page.locator('footer a[href="/"]').click();
  await page.waitForURL(`${base}/`);
  record("Footer Holo -> Home", (await page.locator("h1").innerText()) === "Holo" && (await page.locator("nav a[aria-current]").count()) === 0 && (await page.title()) === "Holo");

  await page.goBack();
  await page.waitForURL("**/bench");
  await page.goForward();
  await page.waitForURL(`${base}/`);
  record("Browser back/forward", (await page.locator("h1").innerText()) === "Holo");

  await page.reload({ waitUntil: "load" });
  record("Reload home keeps content & styles", (await page.locator("h1").innerText()) === "Holo" && (await page.evaluate(() => getComputedStyle(document.body).backgroundColor)) === "rgb(10, 10, 11)");

  // Deep links load hydrated and match route.
  for (const route of ["/run", "/specialize", "/receipt", "/status", "/bench"]) {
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
  for (let i = 0; i < 5; i += 1) await page.keyboard.press("Tab");
  const focused = await page.evaluate(() => ({ text: document.activeElement?.textContent?.trim(), tag: document.activeElement?.tagName }));
  record("Keyboard: sixth Tab lands on primary Run button", focused.text === "Run" && focused.tag === "A", JSON.stringify(focused));
  await page.keyboard.press("Enter");
  await page.waitForURL("**/run");
  record("Keyboard: Enter activates Run", (await page.locator("h1").innerText()) === "Run a node");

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
  const buttons = page.locator("main button");
  record("Specialize has two copy buttons", (await buttons.count()) === 2, `count=${await buttons.count()}`);

  await buttons.nth(0).click();
  record("Copy add: label changes to Copied", (await buttons.nth(0).innerText()) === "Copied", await buttons.nth(0).innerText());
  record(
    "Copy add: exact command on clipboard",
    (await page.evaluate(() => window.__copied))[0] === "holo expert add ./data.jsonl --base <hash> --domain <name>",
    JSON.stringify(await page.evaluate(() => window.__copied)),
  );
  await page.waitForTimeout(1650);
  record("Copy add: label returns to Copy after 1.5s", (await buttons.nth(0).innerText()) === "Copy", await buttons.nth(0).innerText());

  await buttons.nth(1).click();
  record("Copy status: label changes to Copied", (await buttons.nth(1).innerText()) === "Copied", await buttons.nth(1).innerText());
  record(
    "Copy status: exact command on clipboard",
    (await page.evaluate(() => window.__copied))[1] === "holo expert status <id>",
    JSON.stringify(await page.evaluate(() => window.__copied)),
  );
  await page.waitForTimeout(1650);
  record("Copy status: label returns to Copy after 1.5s", (await buttons.nth(1).innerText()) === "Copy", await buttons.nth(1).innerText());

  // Keyboard activation of copy button (Space).
  await buttons.nth(0).focus();
  await page.keyboard.press("Space");
  await page.waitForTimeout(100);
  record("Copy button works via keyboard", (await buttons.nth(0).innerText()) === "Copied" && (await page.evaluate(() => window.__copied.length)) === 3, await buttons.nth(0).innerText());

  // Run page: disabled copy, card stays, Not shipped.
  await page.goto(`${base}/run`, { waitUntil: "load" });
  const runCopy = page.locator("main button");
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
  const failButton = failPage.locator("main button").nth(0);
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
  for (const route of ROUTES) {
    await page.goto(`${base}${route}`, { waitUntil: "load" });
    await page.waitForTimeout(160);
    const pills = await page.evaluate(() =>
      [...document.querySelectorAll("body *")]
        .filter((el) => getComputedStyle(el).borderRadius === "9999px")
        .map((el) => ({ tag: el.tagName, text: el.textContent.trim(), height: el.getBoundingClientRect().height })),
    );
    for (const pill of pills) pillAudit.push({ route, ...pill });
  }
  const expectedPill = (p) => p.tag === "SPAN" && p.height < 32 && (["/run", "/status"].includes(p.route));
  record(
    "Pills only for small status badges (10 on Status, 1 Not shipped on Run)",
    pillAudit.length === 11 && pillAudit.every(expectedPill) && pillAudit.filter((p) => p.route === "/run").map((p) => p.text).join("|") === "Not shipped" && pillAudit.filter((p) => p.route === "/status").length === 10,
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
  const paths = ["/", "/run", "/specialize", "/receipt", "/status", "/bench", "/status/", "/robots.txt", "/favicon.svg"];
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
// 8. Proxy-backed UI states (mocked /api responses, deterministic)
// ---------------------------------------------------------------------------
{
  const before = failures;
  group("Proxy-backed UI states (Bench cycle, Status models/bench, wares isolation)");

  const readBench = (page) =>
    page.evaluate(() => {
      const main = document.querySelector("main");
      const table = document.querySelector("table.bench-table");
      if (!table) return { hasTable: false, headerLines: [], headers: [], rows: [], notes: [], main: main?.innerText ?? "" };
      const headerEl = table.parentElement?.previousElementSibling;
      return {
        hasTable: true,
        headerLines: headerEl ? headerEl.innerText.split("\n").map((s) => s.trim()).filter(Boolean) : [],
        headers: [...table.querySelectorAll("thead th")].map((th) => th.textContent.trim()),
        rows: [...table.querySelectorAll("tbody tr.bench-row")].map((tr) => [...tr.querySelectorAll("td")].map((td) => td.innerText.trim())),
        notes: [...table.querySelectorAll("tbody tr.bench-notes")].map((tr) => tr.innerText.replace(/\s+/g, " ").trim()),
        main: main?.innerText ?? "",
      };
    });

  // Valid cycle from /api/bench renders the header, blanks, harnesses and Partial.
  {
    const { context, page, rpcRequests } = await newPage(desktop, null, { api: { bench: BENCH_CYCLE, models: DEFAULT_MODELS } });
    await page.goto(`${base}/bench`, { waitUntil: "load" });
    await page.waitForSelector("table.bench-table tbody tr.bench-row", { timeout: 5000 });
    const bench = await readBench(page);
    const expectedHeaderLines = ["20261217T031244Z", "HoloIO-1", "seed 8501", "Self-run. Not a check.", "396/436"];
    record("Bench cycle: header lines (cycle, model, seed, self-run, score)", JSON.stringify(bench.headerLines) === JSON.stringify(expectedHeaderLines), JSON.stringify(bench.headerLines));
    const expectedHeaders = ["Suite", "Passed", "USD / item", "Tokens in, out", "Time p50, p95", "Other side"];
    record("Bench cycle: one table with six headers", bench.hasTable && JSON.stringify(bench.headers) === JSON.stringify(expectedHeaders), JSON.stringify(bench.headers));
    const expectedRows = [
      ["echo", "40/40", "", "32, 32", "", "Unmatched"],
      ["ctx", "0/40", "", "11, 4", "", "Unmatched"],
      ["paid_suite", "18/20 (13-gram overlap 3)", "0.00012", "10.5, 20.25", "12.5, 30", "0.95 (GPT-4o, 2025-05-01)"],
      ["gsm8k", "", "", "64, 64", "", "Unmatched"],
    ];
    record("Bench cycle: rows only from proxy; USD/time blanks, overlap, Partial, order preserved (ctx 0/40 second)", JSON.stringify(bench.rows) === JSON.stringify(expectedRows), JSON.stringify(bench.rows));
    record(
      "Bench cycle: harness names under rows; non-git commits omitted; Partial stays Partial",
      bench.notes.length === 4 &&
        bench.notes[0] === "HoloIO protocol exact-eval (byte compare)" &&
        bench.notes[1] === "HoloIO protocol exact-eval (byte compare)" &&
        bench.notes[2] === "inspect @ abc1234" &&
        bench.notes[3] === "lm-evaluation-harness 0.4.13 Partial" &&
        bench.notes.every((n) => !/local|pip lm-eval/i.test(n)),
      JSON.stringify(bench.notes),
    );
    const benchMain = norm(bench.main);
    record(
      "Bench cycle: no caveat paragraph, no box name, no upstream notes, no chance sentence, no 0.0",
      !/proves the loop|near chance|no published frontier|holosol-chi-1|chi-1|other_side_note|harness_box|caveats/i.test(benchMain) &&
        !/\b0\.0\b/.test(benchMain) &&
        !benchMain.includes("0.23") &&
        !benchMain.includes("0.31") &&
        !benchMain.includes("0.16"),
      benchMain.slice(0, 300),
    );
    record(
      "Bench cycle: no HoloIO-2/seed-7007 cross-seed comparison, no beat/win/frontier wording",
      !/HoloIO-2|394\/436|seed 7007|\b(?:beat|beats|win|wins|winner|frontier)\b/i.test(benchMain),
      benchMain.slice(0, 300),
    );
    record("Bench cycle: no percent sign invented", !benchMain.includes("%"));
    const benchStyle = await page.evaluate(() => {
      const table = document.querySelector("table.bench-table");
      const cells = [...table.querySelectorAll("th, td")];
      return {
        colors: [...new Set(cells.map((el) => getComputedStyle(el).color))],
        badges: document.querySelectorAll("main .rounded-pill").length,
        statusColored: [...document.querySelectorAll("main *")].filter((el) => ["rgb(130, 199, 157)", "rgb(216, 179, 108)", "rgb(220, 143, 143)"].includes(getComputedStyle(el).color)).length,
        mono: /mono/i.test(getComputedStyle(table).fontFamily),
        tabular: getComputedStyle(table).fontVariantNumeric.includes("tabular-nums"),
        weights: [...new Set(cells.map((el) => getComputedStyle(el).fontWeight))],
      };
    });
    record(
      "Bench cycle: no winner colours or badges, mono tabular table",
      benchStyle.badges === 0 &&
        benchStyle.statusColored === 0 &&
        benchStyle.colors.every((c) => c === "rgb(244, 244, 245)" || c === "rgb(161, 161, 170)") &&
        benchStyle.mono &&
        benchStyle.tabular &&
        benchStyle.weights.every((w) => ["400", "500", "600"].includes(w)),
      JSON.stringify(benchStyle),
    );
    await page.screenshot({ path: `${shotDir}/desktop-bench-cycle.png`, fullPage: true });

    // Responsive cycle table at phone, tablet, desktop widths.
    for (const width of [320, 375, 768, 900, 1024, 1440]) {
      await page.setViewportSize({ width, height: width < 640 ? 760 : 900 });
      await page.goto(`${base}/bench`, { waitUntil: "load" });
      await page.waitForSelector("table.bench-table tbody tr.bench-row", { timeout: 5000 });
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
            const r = el.getBoundingClientRect();
            return r.width > 0 && (r.right > vw + 0.5 || r.left < -0.5);
          })
          .map((el) => `${el.tagName}.${String(el.className).slice(0, 30)}[${Math.round(el.getBoundingClientRect().right)}]`);
        return { scrollW: de.scrollWidth, bodyScrollW: document.body.scrollWidth, vw, small, overflowing: overflowing.slice(0, 5) };
      });
      record(`${width}px /bench cycle: no horizontal scroll`, layout.scrollW <= layout.vw && layout.bodyScrollW <= layout.vw, `scrollW=${layout.scrollW}/${layout.bodyScrollW} vw=${layout.vw}`);
      record(`${width}px /bench cycle: nothing clipped past viewport`, layout.overflowing.length === 0, layout.overflowing.join(", "));
      record(`${width}px /bench cycle: tap targets >= 44px`, layout.small.length === 0, JSON.stringify(layout.small));
    }
    record("Bench cycle: browser made zero RPC requests", rpcRequests.length === 0, rpcRequests.join(" | "));
    await context.close();
  }

  // Axe on the populated Bench table, desktop + mobile.
  for (const [vpName, viewport] of [
    ["desktop", desktop],
    ["mobile", mobile],
  ]) {
    const { context, page } = await newPage(viewport, null, { api: { bench: BENCH_CYCLE, models: DEFAULT_MODELS } });
    await page.goto(`${base}/bench`, { waitUntil: "load" });
    await page.waitForSelector("table.bench-table tbody tr.bench-row", { timeout: 5000 });
    if (vpName === "mobile") await page.screenshot({ path: `${shotDir}/mobile-bench-cycle.png`, fullPage: true });
    await page.addScriptTag({ content: axeSource });
    const axe = await page.evaluate(async () => {
      const result = await window.axe.run(document, { runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"] } });
      return result.violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length, targets: v.nodes.slice(0, 3).map((n) => n.target.join(" ")) }));
    });
    record(`${vpName} /bench cycle: axe violations = 0`, axe.length === 0, JSON.stringify(axe));
    await context.close();
  }

  // Status dynamic states.
  const readStatusRows = (page) =>
    page.evaluate(() =>
      [...document.querySelectorAll("table tbody tr")].map((tr) => ({
        label: tr.querySelector("th")?.textContent?.trim(),
        value: tr.querySelector("td")?.innerText.replace(/\s+/g, " ").trim() ?? "",
        badges: [...tr.querySelectorAll("td .rounded-pill")].map((b) => b.textContent.trim()),
      })),
    );

  {
    const { context, page } = await newPage(desktop, null, { api: { bench: {}, models: { data: [] } } });
    await page.goto(`${base}/status`, { waitUntil: "load" });
    await page.waitForTimeout(180);
    const rows = await readStatusRows(page);
    record("Status mock empty: /v1/models row is Not yet", rows[4]?.label === "/v1/models" && rows[4].badges.join("|") === "Not yet" && rows[4].value === "Not yet", JSON.stringify(rows[4]));
    record("Status mock empty: Bench row is Not yet", rows[5]?.label === "Bench" && rows[5].badges.join("|") === "Not yet" && rows[5].value === "Not yet", JSON.stringify(rows[5]));
    const note = norm(await page.locator("main p").innerText());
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
      "Status mock populated: /v1/models row says holoio-1, canonical false",
      rows[4]?.label === "/v1/models" && rows[4].badges.length === 0 && rows[4].value === "holoio-1, canonical false.",
      JSON.stringify(rows[4]),
    );
    record(
      "Status mock populated: Bench row shows cycle id + Self-run",
      rows[5]?.label === "Bench" && rows[5].badges.length === 0 && rows[5].value === "20261217T031244Z. Self-run.",
      JSON.stringify(rows[5]),
    );
    record(
      "Status mock populated: no bench score from seed 8501 next to HoloIO-2 seed 7007",
      !/396\/436|seed 8501/i.test(statusText) && statusText.includes("394/436 on seed 7007"),
      statusText.slice(0, 300),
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
    record("Status mock canonical true: does not claim canonical false", rows[4]?.badges.join("|") === "Not yet" && rows[4].value === "Not yet", JSON.stringify(rows[4]));
    await context.close();
  }

  for (const [name, invalidBench] of [
    ["array rows", [{ suite: "echo", passed: 1, items: 1 }]],
    ["wrong schema", { schema: "holoio/bench_cycle/0", rows: { echo: { suite: "echo" } } }],
    ["rows is array", { schema: "holoio/bench_cycle/1", rows: [] }],
    ["empty object", {}],
  ]) {
    const { context, page } = await newPage(desktop, null, { api: { bench: invalidBench, models: DEFAULT_MODELS } });
    await page.goto(`${base}/bench`, { waitUntil: "load" });
    await page.waitForTimeout(180);
    const bench = await readBench(page);
    record(`Invalid bench payload (${name}) stays Not yet`, !bench.hasTable && norm(bench.main).includes("Not yet"), JSON.stringify(bench).slice(0, 240));
    await context.close();
  }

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
    await page.waitForTimeout(180);
    const benchText = norm(await page.locator("body").innerText());
    record("Mock 404 wares on /api/bench: Bench page stays Not yet, no wares body", benchText.includes("Not yet") && !/wares|activeGames|discovery|https?:\/\//i.test(benchText), benchText.slice(0, 240));
    await page.goto(`${base}/status`, { waitUntil: "load" });
    await page.waitForTimeout(180);
    const statusText = norm(await page.locator("body").innerText());
    record("Mock 404 wares on /api/models: Status rows stay Not yet, no wares body", !/wares|activeGames|discovery|https?:\/\//i.test(statusText) && (await readStatusRows(page))[4].value === "Not yet", statusText.slice(0, 240));
    await context.close();
  }

  finishGroup("Proxy-backed UI states (Bench cycle, Status models/bench, wares isolation)", before);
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
      const table = document.querySelector("table.bench-table");
      if (!table) return { hasTable: false, headerLines: [], headers: [], rows: [], notes: [], main: main?.innerText ?? "" };
      const headerEl = table.parentElement?.previousElementSibling;
      return {
        hasTable: true,
        headerLines: headerEl ? headerEl.innerText.split("\n").map((s) => s.trim()).filter(Boolean) : [],
        headers: [...table.querySelectorAll("thead th")].map((th) => th.textContent.trim()),
        rows: [...table.querySelectorAll("tbody tr.bench-row")].map((tr) => [...tr.querySelectorAll("td")].map((td) => td.innerText.trim())),
        notes: [...table.querySelectorAll("tbody tr.bench-notes")].map((tr) => tr.innerText.replace(/\s+/g, " ").trim()),
        main: main?.innerText ?? "",
      };
    });

  for (const route of ["/", "/run", "/specialize", "/receipt", "/status", "/bench"]) {
    await page.goto(`${base}${route}`, { waitUntil: "load" });
    if (route === "/status" || route === "/bench") await page.waitForTimeout(700);
  }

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
      return { status: res.status, cacheControl: res.headers.get("cache-control") ?? "", text, body };
    };
    return {
      bench: await get("/api/bench"),
      models: await get("/api/models"),
      unknown: await get("/api/unknown"),
      postBench: await get("/api/bench", { method: "POST" }),
    };
  });

  const benchBody = apis.bench.body;
  const liveCycle =
    benchBody &&
    typeof benchBody === "object" &&
    !Array.isArray(benchBody) &&
    benchBody.schema === "holoio/bench_cycle/1" &&
    benchBody.rows &&
    typeof benchBody.rows === "object" &&
    !Array.isArray(benchBody.rows)
      ? benchBody
      : null;
  record(
    "Live /api/bench 200 cycle schema holoio/bench_cycle/1 with rows object (never 404 wares)",
    apis.bench.status === 200 && liveCycle !== null && !/wares|zeroSdkClaim|activeGames|discovery/i.test(apis.bench.text),
    `status=${apis.bench.status} body=${apis.bench.text.slice(0, 200)}`,
  );
  record("Live /api/bench cache-control public, max-age=30, no stale-while-revalidate", apis.bench.cacheControl === "public, max-age=30", apis.bench.cacheControl);
  record(
    "Live /api/models 200 with data list",
    apis.models.status === 200 && typeof apis.models.body === "object" && apis.models.body !== null && Array.isArray(apis.models.body.data),
    `status=${apis.models.status} body=${apis.models.text.slice(0, 160)}`,
  );
  record("Live /api/models cache-control public, max-age=30, no stale-while-revalidate", apis.models.cacheControl === "public, max-age=30", apis.models.cacheControl);
  const modelsListed =
    apis.models.status === 200 &&
    apis.models.body &&
    Array.isArray(apis.models.body.data) &&
    apis.models.body.data.some((m) => m && (m.id === "holoio-1" || m.holoio_id === "holoio-1") && m.canonical === false && m.listed !== false);
  record("Live /api/models lists holoio-1, canonical false", modelsListed, apis.models.text.slice(0, 240));
  record("Live unknown API -> 404 no-store JSON", apis.unknown.status === 404 && /no-store/i.test(apis.unknown.cacheControl), JSON.stringify(apis.unknown));
  record("Live POST /api/bench -> 405 no-store", apis.postBench.status === 405 && /no-store/i.test(apis.postBench.cacheControl), JSON.stringify(apis.postBench));

  // Live Bench page reflects the live cached cycle.
  await page.goto(`${base}/bench`, { waitUntil: "load" });
  await page.waitForTimeout(700);
  const liveBench = await readBench(page);
  const liveMain = norm(liveBench.main);
  if (liveCycle) {
    const rowKeys = Object.keys(liveCycle.rows);
    const rowSuites = rowKeys.map((k) => liveCycle.rows[k]?.suite ?? k);
    record(
      "Live Bench: cycle header (id, model, seed, Self-run. Not a check., 396/436)",
      liveBench.headerLines.includes(String(liveCycle.cycle_id)) &&
        liveBench.headerLines.includes(String(liveCycle.model)) &&
        liveBench.headerLines.includes(`seed ${liveCycle.seed}`) &&
        liveBench.headerLines.includes("Self-run. Not a check.") &&
        liveBench.headerLines.includes(`${liveCycle.summary.protocol_ok}/${liveCycle.summary.protocol_n}`),
      JSON.stringify(liveBench.headerLines),
    );
    record("Live Bench: six columns, one row per payload row in upstream order", JSON.stringify(liveBench.headers) === JSON.stringify(["Suite", "Passed", "USD / item", "Tokens in, out", "Time p50, p95", "Other side"]) && JSON.stringify(liveBench.rows.map((r) => r[0])) === JSON.stringify(rowSuites), JSON.stringify({ headers: liveBench.headers, suites: liveBench.rows.map((r) => r[0]) }));

    const liveTimeEndToEnd = (row) => {
      const text = Object.entries(row)
        .filter(([k, v]) => typeof v === "string" && /time|clock|timing|basis|scope|source|mode|path|window|caller|end.?to.?end|public/i.test(k))
        .map(([, v]) => v)
        .join(" ")
        .toLowerCase();
      return /caller/.test(text) && /public/.test(text) && /(url|uri|endpoint|http)/.test(text) && /end[-\s_]*to[-\s_]*end|\be2e\b/.test(text);
    };
    const expectedUsd = (row) => {
      const raw = row.usd_per_item;
      const num = typeof raw === "number" ? raw : typeof raw === "string" && raw.trim() !== "" ? Number(raw) : NaN;
      return Number.isFinite(num) && num !== 0 ? String(num) : "";
    };
    const expectedTime = (row) => {
      if (!liveTimeEndToEnd(row)) return "";
      return typeof row.time_p50_ms === "number" && typeof row.time_p95_ms === "number" ? `${row.time_p50_ms}, ${row.time_p95_ms}` : "";
    };
    const expectedPassed = (row) => {
      if (typeof row.passed !== "number" || typeof row.items !== "number") return "";
      const overlap = typeof row.overlap_13gram === "number" ? row.overlap_13gram : typeof row.overlap_count === "number" ? row.overlap_count : null;
      const base = `${row.passed}/${row.items}`;
      return overlap !== null ? `${base} (13-gram overlap ${overlap})` : base;
    };
    const expectedTokens = (row) =>
      typeof row.tokens_in_per_item === "number" && typeof row.tokens_out_per_item === "number" ? `${row.tokens_in_per_item}, ${row.tokens_out_per_item}` : "";
    const expectedOther = (row) => {
      const raw = row.other_side;
      if (typeof raw === "string" && raw.trim() && !/^unmatched$/i.test(raw.trim())) return raw.trim();
      if (typeof raw === "number") return String(raw);
      return "Unmatched";
    };
    const cellMismatches = liveBench.rows
      .map((cells, index) => ({ cells, row: liveCycle.rows[rowKeys[index]] ?? {} }))
      .filter(({ cells, row }) => {
        if (cells[1] !== expectedPassed(row)) return true;
        if (cells[2] !== expectedUsd(row) || cells[2] === "0" || cells[2] === "0.0") return true;
        if (cells[3] !== expectedTokens(row)) return true;
        if (cells[4] !== expectedTime(row)) return true;
        if (cells[5] !== expectedOther(row)) return true;
        return false;
      })
      .map(({ cells }) => cells);
    record(
      "Live Bench: cells follow row data — Passed, USD blank iff 0 (never 0.0), Tokens, Time only when caller/public-URL/end-to-end, Other side",
      cellMismatches.length === 0 && !/\b0\.0\b/.test(liveMain),
      JSON.stringify(cellMismatches),
    );
    const ctxRow = liveBench.rows.find((r) => r[0] === "ctx");
    const ctxIndex = rowSuites.indexOf("ctx");
    record("Live Bench: ctx prints 0/40 and stays at its upstream position (not sorted down)", ctxRow?.[1] === "0/40" && liveBench.rows[ctxIndex]?.[0] === "ctx", JSON.stringify({ ctxRow, ctxIndex, order: liveBench.rows.map((r) => r[0]) }));
    const gsmIndex = rowSuites.indexOf("gsm8k");
    record(
      "Live Bench: gsm8k row is Partial with harness; non-git commits omitted",
      gsmIndex >= 0 &&
        liveBench.rows[gsmIndex]?.[1] === "" &&
        liveMain.includes("lm-evaluation-harness 0.4.13 Partial") &&
        !/@ local|pip lm-eval/.test(liveMain),
      JSON.stringify({ gsmIndex, row: liveBench.rows[gsmIndex], notes: liveBench.notes.slice(-2) }),
    );
    record(
      "Live Bench: every other side Unmatched; no caveat paragraph, box name, or upstream note",
      liveBench.rows.every((r) => r[5] === "Unmatched") &&
        !/proves the loop|near chance|no published frontier|holosol-chi-1|chi-1|harness_box|caveats/i.test(liveMain) &&
        liveBench.notes.length === rowKeys.length,
      liveMain.slice(0, 300),
    );
    record(
      "Live Bench: no HoloIO-2 seed 7007 comparison, no percent, no HoloIO-3/box text",
      !/HoloIO-2|394\/436|seed 7007|%|HoloIO-3/i.test(liveMain),
      liveMain.slice(0, 200),
    );
    record(
      "Live Bench: no winner colors or badges",
      await page.evaluate(() => {
        const main = document.querySelector("main");
        const colored = [...main.querySelectorAll("*")].filter((el) => ["rgb(130, 199, 157)", "rgb(216, 179, 108)", "rgb(220, 143, 143)"].includes(getComputedStyle(el).color)).length;
        return main.querySelectorAll(".rounded-pill").length === 0 && colored === 0;
      }),
    );
  } else {
    record("Live Bench: empty/invalid proxy renders Not yet, no table rows", norm(liveBench.main).includes("Not yet") && liveBench.rows.length === 0, JSON.stringify(liveBench).slice(0, 240));
  }

  // Live Status reflects /api/models and /api/bench.
  await page.goto(`${base}/status`, { waitUntil: "load" });
  await page.waitForTimeout(800);
  const liveRows = await page.evaluate(() =>
    [...document.querySelectorAll("table tbody tr")].map((tr) => ({
      label: tr.querySelector("th")?.textContent?.trim(),
      value: tr.querySelector("td")?.innerText.replace(/\s+/g, " ").trim() ?? "",
      badges: [...tr.querySelectorAll("td .rounded-pill")].map((b) => b.textContent.trim()),
    })),
  );
  record(
    "Live Status /v1/models row reflects /api/models (holoio-1, canonical false)",
    modelsListed ? liveRows[4]?.value === "holoio-1, canonical false." : liveRows[4]?.value === "Not yet",
    JSON.stringify(liveRows[4]),
  );
  record(
    "Live Status Bench row reflects /api/bench cycle id + Self-run",
    liveCycle ? liveRows[5]?.value === `${liveCycle.cycle_id}. Self-run.` && liveRows[5]?.badges.length === 0 : liveRows[5]?.value === "Not yet",
    JSON.stringify(liveRows[5]),
  );
  const liveStatusMain = norm(await page.locator("main").innerText());
  record(
    "Live Status keeps 409 + memo, and does not put seed-8501 bench score beside HoloIO-2 seed 7007",
    /a stale manifest slot returns 409\. Memo 2XQFMZ7b… is a hash list, not a manifest\./.test(liveStatusMain) &&
      !/396\/436|seed 8501/i.test(liveStatusMain) &&
      liveStatusMain.includes("394/436 on seed 7007"),
    liveStatusMain.slice(0, 320),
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
