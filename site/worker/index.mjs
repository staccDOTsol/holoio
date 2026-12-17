const CACHE_TTL_SECONDS = 30;
const EMPTY_BENCH = "[]";
const EMPTY_MODELS = JSON.stringify({ data: [] });

const isDict = (value) => typeof value === "object" && value !== null && !Array.isArray(value);
const isNum = (value) => typeof value === "number" && Number.isFinite(value);
const asStr = (value) => (typeof value === "string" && value.trim() ? value.trim() : null);
const firstStr = (...values) => {
  for (const value of values) {
    const text = asStr(value);
    if (text) return text;
  }
  return null;
};
const firstNum = (...values) => {
  for (const value of values) if (isNum(value)) return value;
  return null;
};

function pairFromArray(value) {
  return Array.isArray(value) && value.length >= 2 && isNum(value[0]) && isNum(value[1]) ? [value[0], value[1]] : null;
}

function readTokens(row) {
  const flat = [
    [row.tokens_in, row.tokens_out],
    [row.tokensIn, row.tokensOut],
    [row.input_tokens, row.output_tokens],
    [row.prompt_tokens, row.completion_tokens],
    [row.tokens_in_per_item, row.tokens_out_per_item],
    [row.tokensInPerItem, row.tokensOutPerItem],
  ];
  for (const [a, b] of flat) if (isNum(a) && isNum(b)) return [a, b];
  for (const key of ["tokens_in_out", "tokensInOut", "tokens"]) {
    const pair = pairFromArray(row[key]);
    if (pair) return pair;
  }
  const containers = [row.tokens, row.usage, row.token_usage, row.tokenUsage, row.own, row.ours];
  for (const owner of [row.own, row.ours]) {
    if (isDict(owner)) containers.push(owner.tokens, owner.usage);
  }
  for (const container of containers) {
    const pair = pairFromArray(container);
    if (pair) return pair;
    if (!isDict(container)) continue;
    const a = firstNum(container.in, container.input, container.tokens_in, container.in_per_item, container.input_tokens, container.prompt, container.prompt_tokens);
    const b = firstNum(container.out, container.output, container.tokens_out, container.out_per_item, container.output_tokens, container.completion, container.completion_tokens);
    if (a !== null && b !== null) return [a, b];
  }
  return null;
}

function readTime(row) {
  const flat = [
    [row.time_p50, row.time_p95],
    [row.time_p50_ms, row.time_p95_ms],
    [row.time_p50_s, row.time_p95_s],
    [row.time_to_done_p50, row.time_to_done_p95],
    [row.time_to_done_p50_ms, row.time_to_done_p95_ms],
    [row.time_to_done_p50_s, row.time_to_done_p95_s],
    [row.timeToDoneP50, row.timeToDoneP95],
    [row.p50_ms, row.p95_ms],
    [row.p50_s, row.p95_s],
    [row.p50, row.p95],
    [row.latency_p50, row.latency_p95],
    [row.latency_p50_ms, row.latency_p95_ms],
    [row.ttd_p50, row.ttd_p95],
    [row.ttd_p50_ms, row.ttd_p95_ms],
  ];
  for (const [a, b] of flat) if (isNum(a) && isNum(b)) return [a, b];
  for (const key of ["time_p50_p95", "timeP50P95", "time", "time_to_done", "timeToDone", "latency", "timing"]) {
    const pair = pairFromArray(row[key]);
    if (pair) return pair;
  }
  const containers = [row.time, row.time_to_done, row.timeToDone, row.latency, row.timing, row.own, row.ours];
  for (const owner of [row.own, row.ours]) {
    if (isDict(owner)) containers.push(owner.time, owner.time_to_done, owner.latency);
  }
  for (const container of containers) {
    if (!isDict(container)) continue;
    for (const sub of [container.ms, container.s, container.seconds, container.milliseconds]) {
      if (!isDict(sub)) continue;
      const a = firstNum(sub.p50, sub.p50_ms, sub.p50_s, sub.median, sub["50"]);
      const b = firstNum(sub.p95, sub.p95_ms, sub.p95_s, sub["95"]);
      if (a !== null && b !== null) return [a, b];
    }
    const a = firstNum(container.p50, container.p50_ms, container.p50_s, container.median, container["50"], container.time_p50, container.time_p50_ms);
    const b = firstNum(container.p95, container.p95_ms, container.p95_s, container["95"], container.time_p95, container.time_p95_ms);
    if (a !== null && b !== null) return [a, b];
  }
  return null;
}

function readUsd(row) {
  const direct = firstNum(
    row.usd_per_item,
    row.usdPerItem,
    row.usd_item,
    row.usdItem,
    row.cost_usd_per_item,
    row.costUsdPerItem,
    row.cost_per_item_usd,
    row.cost_per_item,
    row.costPerItem,
    row.usd_per_item_usd,
    row.usdPerItemUsd,
  );
  if (direct !== null) return direct;
  const containers = [row.cost, row.cost_usd, row.costUsd, row.usd, row.own, row.ours];
  for (const container of containers) {
    if (isNum(container)) return container;
    if (!isDict(container)) continue;
    const value = firstNum(container.usd_per_item, container.usdPerItem, container.per_item, container.perItem, container.usd, container.value, container.usd_cost, container.cost);
    if (value !== null) return value;
    for (const nested of [container.cost, container.usd, container.cost_usd]) {
      if (isNum(nested)) return nested;
      if (isDict(nested)) {
        const inner = firstNum(nested.usd_per_item, nested.per_item, nested.usd, nested.value);
        if (inner !== null) return inner;
      }
    }
  }
  return null;
}

function readScore(row) {
  return firstNum(
    row.score,
    row.accuracy,
    isDict(row.own) ? row.own.score : undefined,
    isDict(row.ours) ? row.ours.score : undefined,
  );
}

function readSuite(row) {
  const raw = row.suite ?? row.suite_name ?? row.suiteName;
  if (isDict(raw)) return firstStr(raw.name, raw.suite, raw.id, raw.title);
  return asStr(raw);
}

function readModel(row) {
  const raw = row.model ?? row.model_name ?? row.modelName ?? row.served_model ?? row.model_id;
  if (isDict(raw)) return firstStr(raw.name, raw.id, raw.model);
  return asStr(raw);
}

export function isValidBenchRow(row) {
  if (!isDict(row)) return false;
  return Boolean(readSuite(row) && readModel(row) && readScore(row) !== null && readUsd(row) !== null && readTokens(row) && readTime(row));
}

export function validateBenchPayload(payload) {
  return Array.isArray(payload) && payload.every(isValidBenchRow);
}

export function validateModelsPayload(payload) {
  return isDict(payload) && Array.isArray(payload.data);
}

function upstreamOrigin(env) {
  const raw = env && typeof env.UPSTREAM_ORIGIN === "string" && env.UPSTREAM_ORIGIN.trim() ? env.UPSTREAM_ORIGIN.trim() : "https://rpc.holosol.xyz";
  return raw.replace(/\/+$/, "");
}

async function fetchUpstreamBody(kind, env) {
  const empty = kind === "bench" ? EMPTY_BENCH : EMPTY_MODELS;
  const path = kind === "bench" ? "/holoio/v1/bench" : "/v1/models";
  try {
    const upstream = await fetch(`${upstreamOrigin(env)}${path}`, {
      method: "GET",
      headers: { accept: "application/json" },
    });
    if (!upstream.ok) {
      try {
        await upstream.body?.cancel?.();
      } catch {
        // The 404 body (for example a wares catalog) is discarded and never stored.
      }
      return empty;
    }
    let payload;
    try {
      payload = await upstream.json();
    } catch {
      return empty;
    }
    if (kind === "bench") {
      return validateBenchPayload(payload) ? JSON.stringify(payload) : EMPTY_BENCH;
    }
    return validateModelsPayload(payload) ? JSON.stringify(payload) : EMPTY_MODELS;
  } catch {
    return empty;
  }
}

function proxyHeaders() {
  return {
    "content-type": "application/json; charset=utf-8",
    "cache-control": `public, max-age=${CACHE_TTL_SECONDS}`,
  };
}

async function handleProxy(request, env, kind) {
  const url = new URL(request.url);
  const cacheKey = new Request(new URL(url.pathname, url.origin).toString(), { method: "GET" });
  let cache = null;
  try {
    cache = caches.default;
    const hit = await cache.match(cacheKey);
    if (hit) {
      const cachedBody = await hit.text();
      return new Response(cachedBody, { status: 200, headers: proxyHeaders() });
    }
  } catch {
    cache = null;
  }

  const body = await fetchUpstreamBody(kind, env);
  const response = new Response(body, { status: 200, headers: proxyHeaders() });
  if (cache) {
    try {
      await cache.put(cacheKey, response.clone());
    } catch {
      // Serving the fresh response still works if the cache rejects the entry.
    }
  }
  return response;
}

function jsonError(status, message) {
  return new Response(JSON.stringify({ error: message }), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (url.pathname === "/api/bench" || url.pathname === "/api/models") {
      if (request.method !== "GET") return jsonError(405, "method not allowed");
      return handleProxy(request, env, url.pathname === "/api/bench" ? "bench" : "models");
    }

    if (url.pathname.startsWith("/api/")) return jsonError(404, "not found");

    return env.ASSETS.fetch(request);
  },
};
