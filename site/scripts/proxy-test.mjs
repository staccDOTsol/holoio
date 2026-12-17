import http from "node:http";
import { spawn } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { setTimeout as sleep } from "node:timers/promises";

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

const WARES_404 = {
  discovery: "https://holosol.xyz/.well-known/x402.json",
  error: "not found",
  wares: { activeGames: [{ product: "lping" }], arena: "https://holosol.xyz/api/x402/arena" },
};

const BENCH_CYCLE = {
  schema: "holoio/bench_cycle/1",
  status: "finished",
  cycle_id: "20261217T032155Z",
  model: "HoloIO-1",
  seed: 8601,
  self_run: true,
  not_a_win: true,
  summary: { protocol_ok: 396, protocol_n: 436 },
  rows: {
    echo: { suite: "echo", passed: 40, items: 40, score: 1.0, usd_per_item: 0.00003834, tokens_in_per_item: 32, tokens_out_per_item: 32 },
  },
};
const RUNNING_CYCLE = { schema: "holoio/bench_cycle/1", status: "running", cycle_id: "run1", model: "HoloIO-1", seed: 9001, rows: {} };
const FINISHED_CYCLE = { schema: "holoio/bench_cycle/1", status: "finished", cycle_id: "fin1", model: "HoloIO-1", seed: 9002, rows: {} };
const CYCLES = { cycles: [{ cycle_id: "fin1", status: "finished" }, { cycle_id: "run1", status: "running" }] };
const SERIES = [{ cycle_id: "fin1", seed: 9002, passed: "1/1" }];
const DIFF = { left: { cycle_id: "run1", seed: 9001 }, right: { cycle_id: "fin1", seed: 9002 }, sentence: "Seeds differ: 9001 vs 9002. Not a rung result.", rows: [{ suite: "echo", left: 1, right: 2 }] };
const MODELS = { object: "list", data: [{ id: "holoio-1", holoio_id: "holoio-1", listed: true, canonical: false }] };

let mode = "initial";
let eventsMode = "notfound";
const hits = { bench: 0, events: 0, cycles: 0, cycle: {}, items: {}, series: 0, diff: 0, models: 0 };

function bump(map, key) {
  map[key] = (map[key] ?? 0) + 1;
}

function sendJson(res, status, body) {
  res.writeHead(status, { "content-type": "application/json" });
  res.end(JSON.stringify(body));
}

const upstream = http.createServer((req, res) => {
  const url = new URL(req.url, "http://127.0.0.1");
  const p = url.pathname;

  if (p === "/holoio/v1/bench") {
    hits.bench += 1;
    return sendJson(res, 200, BENCH_CYCLE);
  }
  if (p === "/holoio/v1/bench/events") {
    hits.events += 1;
    if (eventsMode === "sse") {
      res.writeHead(200, { "content-type": "text/event-stream" });
      res.write('data: {"type":"tick","items_done":1}\n\n');
      res.end();
      return;
    }
    if (eventsMode === "json") return sendJson(res, 200, { streaming: false });
    return sendJson(res, 404, WARES_404);
  }
  if (p === "/holoio/v1/bench/cycles") {
    hits.cycles += 1;
    if (mode === "initial") return sendJson(res, 404, WARES_404);
    return sendJson(res, 200, CYCLES);
  }
  let match = p.match(/^\/holoio\/v1\/bench\/cycles\/([^/]+)\/items$/);
  if (match) {
    const id = decodeURIComponent(match[1]);
    bump(hits.items, id);
    if (id === "run1") return sendJson(res, 200, { items: [{ t_unix: 1, pass: false, suite: "echo" }] });
    if (id === "fin1") return sendJson(res, 200, { items: [{ t_unix: 1, pass: true, suite: "echo" }] });
    return sendJson(res, 404, WARES_404);
  }
  match = p.match(/^\/holoio\/v1\/bench\/cycles\/([^/]+)$/);
  if (match) {
    const id = decodeURIComponent(match[1]);
    bump(hits.cycle, id);
    if (id === "run1") return sendJson(res, 200, RUNNING_CYCLE);
    if (id === "fin1") return sendJson(res, 200, FINISHED_CYCLE);
    return sendJson(res, 404, WARES_404);
  }
  if (p === "/holoio/v1/bench/series") {
    hits.series += 1;
    if (mode === "initial") return sendJson(res, 404, WARES_404);
    return sendJson(res, 200, SERIES);
  }
  if (p === "/holoio/v1/bench/diff") {
    hits.diff += 1;
    if (mode === "initial") return sendJson(res, 404, WARES_404);
    return sendJson(res, 200, DIFF);
  }
  if (p === "/v1/models") {
    hits.models += 1;
    return sendJson(res, 200, MODELS);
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

async function get(path, options = {}) {
  const res = await fetch(`${workerBase}${path}`, options);
  const text = await res.text();
  let json = null;
  try {
    json = JSON.parse(text);
  } catch {
    json = null;
  }
  return {
    status: res.status,
    cacheControl: res.headers.get("cache-control") ?? "",
    contentType: res.headers.get("content-type") ?? "",
    text,
    json,
  };
}

const canonicalAbsent = (res) => res.status === 404 && JSON.stringify(res.json) === JSON.stringify({ error: "not found" }) && !/wares|activeGames|discovery|zeroSdkClaim/i.test(res.text);

// --- Phase A: initial mix (bench/models live, other bench endpoints 404 wares) ---
const benchA = await get("/api/bench");
check("Phase A: /api/bench 200 cached public, max-age=5 (no stale)", benchA.status === 200 && benchA.json?.schema === "holoio/bench_cycle/1" && benchA.cacheControl === "public, max-age=5" && !/stale/i.test(benchA.cacheControl), benchA.cacheControl);
check("Phase A: upstream bench hit once", hits.bench === 1, `hits=${hits.bench}`);
await get("/api/bench");
check("Phase A: repeat /api/bench is cache hit", hits.bench === 1, `hits=${hits.bench}`);

const cyclesA = await get("/api/bench/cycles");
check("Phase A: 404 wares on cycles stored/returned as canonical absent 404, 5s", canonicalAbsent(cyclesA) && cyclesA.cacheControl === "public, max-age=5", JSON.stringify(cyclesA).slice(0, 260));
check("Phase A: upstream cycles hit once", hits.cycles === 1, `hits=${hits.cycles}`);
await get("/api/bench/cycles");
check("Phase A: absent cycles cached (upstream hits unchanged)", hits.cycles === 1, `hits=${hits.cycles}`);

const runCycle = await get("/api/bench/cycles/run1");
check("Phase A: running cycle cached 5s", runCycle.status === 200 && runCycle.json?.status === "running" && runCycle.cacheControl === "public, max-age=5", `${runCycle.status} ${runCycle.cacheControl}`);
const finCycle = await get("/api/bench/cycles/fin1");
check("Phase A: finished cycle cached 1 day", finCycle.status === 200 && finCycle.json?.status === "finished" && finCycle.cacheControl === "public, max-age=86400", `${finCycle.status} ${finCycle.cacheControl}`);
const runItems = await get("/api/bench/cycles/run1/items");
check("Phase A: items for running cycle cached 5s", runItems.status === 200 && Array.isArray(runItems.json?.items) && runItems.cacheControl === "public, max-age=5", `${runItems.status} ${runItems.cacheControl}`);
const finItems = await get("/api/bench/cycles/fin1/items");
check("Phase A: items for finished cycle cached 1 day", finItems.status === 200 && Array.isArray(finItems.json?.items) && finItems.cacheControl === "public, max-age=86400", `${finItems.status} ${finItems.cacheControl}`);
const unknownItems = await get("/api/bench/cycles/nope/items");
check("Phase A: 404 wares on items is canonical absent 404 (no wares)", canonicalAbsent(unknownItems) && !/wares/i.test(unknownItems.text), JSON.stringify(unknownItems).slice(0, 200));

const seriesA = await get("/api/bench/series");
check("Phase A: 404 wares on series is canonical absent 404, 30s", canonicalAbsent(seriesA) && seriesA.cacheControl === "public, max-age=30", JSON.stringify(seriesA).slice(0, 220));
const diffA = await get("/api/bench/diff");
check("Phase A: 404 wares on diff is canonical absent 404, 30s", canonicalAbsent(diffA) && diffA.cacheControl === "public, max-age=30", JSON.stringify(diffA).slice(0, 220));
const modelsA = await get("/api/models");
check("Phase A: /api/models 200 cached 30s", modelsA.status === 200 && modelsA.json?.data?.[0]?.id === "holoio-1" && modelsA.cacheControl === "public, max-age=30", modelsA.cacheControl);
check("Phase A: series/diff/models each hit upstream once", hits.series === 1 && hits.diff === 1 && hits.models === 1, `hits=${hits.series}/${hits.diff}/${hits.models}`);

const eventsA = await get("/api/bench/events");
check("Phase A: 404 wares on events returns canonical absent JSON, not cached, not SSE", canonicalAbsent(eventsA) && eventsA.cacheControl === "no-store" && !eventsA.contentType.includes("text/event-stream"), `${eventsA.status} ${eventsA.contentType} ${eventsA.cacheControl}`);
const eventsA2 = await get("/api/bench/events");
check("Phase A: events is never cached (upstream called again)", hits.events === 2 && canonicalAbsent(eventsA2), `hits=${hits.events}`);
eventsMode = "sse";
const eventsSse = await get("/api/bench/events");
check("Phase A: text/event-stream passes through streamed, no-store", eventsSse.status === 200 && eventsSse.contentType.includes("text/event-stream") && eventsSse.cacheControl === "no-store" && eventsSse.text.includes("data:"), `${eventsSse.status} ${eventsSse.contentType} ${eventsSse.cacheControl} ${eventsSse.text.slice(0, 60)}`);
eventsMode = "json";
const eventsJson = await get("/api/bench/events");
check("Phase A: non-SSE 200 on events becomes canonical absent (frontend polls)", canonicalAbsent(eventsJson) && eventsJson.cacheControl === "no-store" && !eventsJson.contentType.includes("text/event-stream"), `${eventsJson.status} ${eventsJson.contentType}`);
eventsMode = "notfound";

const unknown = await get("/api/nope");
check("Unknown /api path -> 404 canonical no-store", unknown.status === 404 && /no-store/i.test(unknown.cacheControl) && JSON.stringify(unknown.json) === JSON.stringify({ error: "not found" }), `${unknown.status} ${unknown.cacheControl}`);
const post = await get("/api/bench", { method: "POST" });
check("POST /api/bench -> 405 no-store", post.status === 405 && /no-store/i.test(post.cacheControl), `${post.status} ${post.cacheControl}`);

// --- Phase B: after 6s, 5s entries expire; 30s entries still cached ---
console.log("Waiting 6s for 5s cache entries to expire...");
await sleep(6000);
mode = "valid";

const benchB = await get("/api/bench");
check("Phase B: /api/bench refetched after 5s TTL", benchB.status === 200 && hits.bench === 2 && benchB.cacheControl === "public, max-age=5", `hits=${hits.bench}`);
const cyclesB = await get("/api/bench/cycles");
check("Phase B: /api/bench/cycles refetched after 5s TTL -> valid 200, max-age=5", cyclesB.status === 200 && Array.isArray(cyclesB.json?.cycles) && hits.cycles === 2 && cyclesB.cacheControl === "public, max-age=5", `status=${cyclesB.status} hits=${hits.cycles} cc=${cyclesB.cacheControl}`);
const seriesBStill = await get("/api/bench/series");
const diffBStill = await get("/api/bench/diff");
const modelsBStill = await get("/api/models");
check("Phase B: 30s entries not expired at 6s (still cached absent/valid)", canonicalAbsent(seriesBStill) && canonicalAbsent(diffBStill) && modelsBStill.status === 200 && hits.series === 1 && hits.diff === 1 && hits.models === 1, `hits=${hits.series}/${hits.diff}/${hits.models}`);

// --- Phase C: after 32s total, 30s entries expire and return valid data ---
console.log("Waiting 26s more for 30s cache entries to expire...");
await sleep(26000);
const seriesC = await get("/api/bench/series");
const diffC = await get("/api/bench/diff");
const modelsC = await get("/api/models");
check("Phase C: series refetched after 30s TTL -> 200 valid, max-age=30", seriesC.status === 200 && Array.isArray(seriesC.json) && hits.series === 2 && seriesC.cacheControl === "public, max-age=30", `status=${seriesC.status} hits=${hits.series} cc=${seriesC.cacheControl}`);
check("Phase C: diff refetched after 30s TTL -> 200 valid, max-age=30", diffC.status === 200 && diffC.json?.sentence && hits.diff === 2 && diffC.cacheControl === "public, max-age=30", `status=${diffC.status} hits=${hits.diff} cc=${diffC.cacheControl}`);
check("Phase C: models refetched after 30s TTL -> 200 valid, max-age=30", modelsC.status === 200 && modelsC.json?.data?.[0]?.id === "holoio-1" && hits.models === 2 && modelsC.cacheControl === "public, max-age=30", `hits=${hits.models} cc=${modelsC.cacheControl}`);

await stop();

console.log(`\n${failures === 0 ? "PROXY TEST PASS" : "PROXY TEST FAIL"} — ${results.length - failures}/${results.length} checks passed`);
if (failures > 0) {
  for (const r of results.filter((x) => !x.ok)) console.log(` - ${r.name}${r.detail ? ` :: ${r.detail}` : ""}`);
  process.exitCode = 1;
}
