import http from "node:http";
import { spawn } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { setTimeout as sleep } from "node:timers/promises";

import { validateBenchPayload, validateModelsPayload } from "../worker/index.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");

const results = [];
let failures = 0;
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail });
  if (!ok) {
    failures += 1;
    console.log(`FAIL  ${name}${detail ? ` :: ${detail}` : ""}`);
  } else {
    console.log(`ok    ${name}`);
  }
}

const VALID_CYCLE = {
  schema: "holoio/bench_cycle/1",
  cycle_id: "20261217T031244Z",
  model: "HoloIO-1",
  seed: 8501,
  self_run: true,
  not_a_win: true,
  summary: { protocol_ok: 396, protocol_n: 436 },
  rows: {
    echo: {
      suite: "echo",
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
      partial: false,
    },
  },
};
const WARES_404 = {
  discovery: "https://holosol.xyz/.well-known/x402.json",
  error: "not found",
  wares: { activeGames: [{ product: "lping" }], arena: "https://holosol.xyz/api/x402/arena" },
};

// --- Pure validation rules -------------------------------------------------
check("validateBenchPayload accepts holoio/bench_cycle/1 with rows object", validateBenchPayload(VALID_CYCLE) === true);
check("validateBenchPayload accepts cycle with empty rows object", validateBenchPayload({ schema: "holoio/bench_cycle/1", rows: {} }) === true);
check("validateBenchPayload rejects old array-of-rows body", validateBenchPayload([{ suite: "echo", model: "holoio-1" }]) === false);
check("validateBenchPayload rejects 404 wares object", validateBenchPayload(WARES_404) === false, JSON.stringify(WARES_404).slice(0, 80));
check("validateBenchPayload rejects missing schema", validateBenchPayload({ rows: {} }) === false);
check("validateBenchPayload rejects wrong schema", validateBenchPayload({ schema: "holoio/bench_cycle/0", rows: {} }) === false);
check("validateBenchPayload rejects rows as array", validateBenchPayload({ schema: "holoio/bench_cycle/1", rows: [] }) === false);
check("validateBenchPayload rejects rows null/missing", validateBenchPayload({ schema: "holoio/bench_cycle/1" }) === false && validateBenchPayload({ schema: "holoio/bench_cycle/1", rows: null }) === false);
check("validateBenchPayload rejects empty object", validateBenchPayload({}) === false);
check("validateModelsPayload accepts data list", validateModelsPayload({ data: [] }) === true);
check("validateModelsPayload rejects wares object", validateModelsPayload(WARES_404) === false);
check("validateModelsPayload rejects null", validateModelsPayload(null) === false);

// --- Integration: worker dev + mock upstream ------------------------------
let mode = "initial";
const hits = { bench: 0, models: 0 };
const upstream = http.createServer((req, res) => {
  if (req.url === "/holoio/v1/bench") {
    hits.bench += 1;
    if (mode === "initial") {
      res.writeHead(404, { "content-type": "application/json" });
      res.end(JSON.stringify(WARES_404));
    } else {
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify(VALID_CYCLE));
    }
    return;
  }
  if (req.url === "/v1/models") {
    hits.models += 1;
    if (mode === "initial") {
      res.writeHead(200, { "content-type": "application/json" });
      res.end(
        JSON.stringify({
          object: "list",
          data: [{ id: "holoio-1", holoio_id: "holoio-1", listed: true, canonical: false }],
        }),
      );
    } else {
      res.writeHead(404, { "content-type": "application/json" });
      res.end(JSON.stringify(WARES_404));
    }
    return;
  }
  res.writeHead(404, { "content-type": "text/plain" });
  res.end("not found");
});

await new Promise((resolveListen) => upstream.listen(0, "127.0.0.1", resolveListen));
const upstreamPort = upstream.address().port;
const workerPort = 8797;

const child = spawn("wrangler", ["dev", "--ip", "127.0.0.1", "--port", String(workerPort), "--var", `UPSTREAM_ORIGIN:http://127.0.0.1:${upstreamPort}`], {
  cwd: root,
  env: { ...process.env, WRANGLER_SEND_METRICS: "false", CI: "1" },
  stdio: ["ignore", "pipe", "pipe"],
  detached: true,
});
let workerLog = "";
child.stdout.on("data", (chunk) => {
  workerLog += chunk.toString();
});
child.stderr.on("data", (chunk) => {
  workerLog += chunk.toString();
});

async function stop() {
  try {
    process.kill(-child.pid, "SIGTERM");
  } catch {
    // already gone
  }
  await new Promise((resolveClose) => upstream.close(resolveClose));
}
process.on("exit", () => {
  try {
    process.kill(-child.pid, "SIGKILL");
  } catch {
    // already gone
  }
});

const workerBase = `http://127.0.0.1:${workerPort}`;
let ready = false;
for (let i = 0; i < 80; i += 1) {
  try {
    const res = await fetch(`${workerBase}/robots.txt`);
    if (res.status === 200) {
      ready = true;
      break;
    }
  } catch {
    // not up yet
  }
  await sleep(500);
}
if (!ready) {
  console.log(workerLog.slice(-2000));
  check("wrangler dev local server ready", false);
  await stop();
  process.exit(1);
}
check("wrangler dev local server ready (assets + worker)", true);

async function getJson(path) {
  const res = await fetch(`${workerBase}${path}`, { headers: { accept: "application/json" } });
  const text = await res.text();
  let json = null;
  try {
    json = JSON.parse(text);
  } catch {
    json = null;
  }
  return { status: res.status, cacheControl: res.headers.get("cache-control") ?? "", text, json };
}

// Phase 1: bench 404 wares -> empty {}; models 200 -> passed through.
const b1 = await getJson("/api/bench");
check("Phase 1: /api/bench 404 wares becomes 200 empty {}", b1.status === 200 && JSON.stringify(b1.json) === "{}" && !/wares|activeGames|discovery/i.test(b1.text), JSON.stringify(b1));
check("Phase 1: /api/bench Cache-Control public, max-age=30 (no stale)", b1.cacheControl === "public, max-age=30" && !/stale/i.test(b1.cacheControl), b1.cacheControl);
check("Phase 1: upstream bench fetched once", hits.bench === 1, `hits=${hits.bench}`);
const b1b = await getJson("/api/bench");
check("Phase 1: second /api/bench is a cache hit (upstream hits unchanged)", b1b.status === 200 && JSON.stringify(b1b.json) === "{}" && hits.bench === 1, `hits=${hits.bench}`);

const m1 = await getJson("/api/models");
check("Phase 1: /api/models passes through valid data list", m1.status === 200 && m1.json?.data?.[0]?.id === "holoio-1" && m1.json.data[0].canonical === false, JSON.stringify(m1.json).slice(0, 200));
check("Phase 1: /api/models Cache-Control public, max-age=30 (no stale)", m1.cacheControl === "public, max-age=30" && !/stale/i.test(m1.cacheControl), m1.cacheControl);
check("Phase 1: upstream models fetched once", hits.models === 1, `hits=${hits.models}`);
const m1b = await getJson("/api/models");
check("Phase 1: second /api/models is a cache hit", m1b.status === 200 && hits.models === 1, `hits=${hits.models}`);

const beforeStatic = hits.bench;
const staticBench = await fetch(`${workerBase}/bench`);
const staticHtml = await staticBench.text();
check("Static /bench returns HTML via assets, not upstream proxy", staticBench.status === 200 && /<title>Bench - Holo<\/title>/.test(staticHtml) && hits.bench === beforeStatic, `status=${staticBench.status}`);
const rpcBenchPath = await fetch(`${workerBase}/holoio/v1/bench`);
const rpcBenchText = await rpcBenchPath.text();
check("Worker does not proxy /holoio/v1/bench", hits.bench === beforeStatic && !/wares|activeGames/i.test(rpcBenchText), `hits=${hits.bench} status=${rpcBenchPath.status}`);
const unknown = await fetch(`${workerBase}/api/nope`);
check("Unknown /api path -> 404 no-store", unknown.status === 404 && /no-store/i.test(unknown.headers.get("cache-control") ?? ""), `${unknown.status} ${unknown.headers.get("cache-control")}`);
const post = await fetch(`${workerBase}/api/bench`, { method: "POST" });
check("POST /api/bench -> 405 no-store", post.status === 405 && /no-store/i.test(post.headers.get("cache-control") ?? ""), `${post.status} ${post.headers.get("cache-control")}`);

// Phase 2: wait for 30s cache expiry, flip upstream: bench valid cycle, models 404 wares.
console.log("Waiting 31s for the 30s proxy cache entries to expire...");
await sleep(31_000);
mode = "second";

const b2 = await getJson("/api/bench");
check(
  "Phase 2: after TTL, holoio/bench_cycle/1 object passes through",
  b2.status === 200 &&
    b2.json?.schema === "holoio/bench_cycle/1" &&
    b2.json?.cycle_id === "20261217T031244Z" &&
    b2.json?.rows &&
    typeof b2.json.rows === "object" &&
    !Array.isArray(b2.json.rows),
  JSON.stringify(b2.json).slice(0, 240),
);
check("Phase 2: /api/bench Cache-Control public, max-age=30", b2.cacheControl === "public, max-age=30" && !/stale/i.test(b2.cacheControl), b2.cacheControl);
check("Phase 2: upstream bench refetched after TTL (hits=2)", hits.bench === 2, `hits=${hits.bench}`);
const b2b = await getJson("/api/bench");
check("Phase 2: repeated /api/bench stays cached", b2b.status === 200 && hits.bench === 2, `hits=${hits.bench}`);

const m2 = await getJson("/api/models");
check("Phase 2: models 404 wares becomes 200 empty data list", m2.status === 200 && JSON.stringify(m2.json) === JSON.stringify({ data: [] }) && !/wares|activeGames|discovery/i.test(m2.text), JSON.stringify(m2));
check("Phase 2: /api/models Cache-Control public, max-age=30", m2.cacheControl === "public, max-age=30" && !/stale/i.test(m2.cacheControl), m2.cacheControl);
check("Phase 2: upstream models refetched after TTL (hits=2)", hits.models === 2, `hits=${hits.models}`);
const m2b = await getJson("/api/models");
check("Phase 2: repeated /api/models stays cached", m2b.status === 200 && hits.models === 2, `hits=${hits.models}`);

await stop();

console.log(`\n${failures === 0 ? "PROXY TEST PASS" : "PROXY TEST FAIL"} — ${results.length - failures}/${results.length} checks passed`);
if (failures > 0) {
  for (const r of results.filter((x) => !x.ok)) console.log(` - ${r.name}${r.detail ? ` :: ${r.detail}` : ""}`);
  process.exitCode = 1;
}
