const ABSENT_BODY = JSON.stringify({ error: "not found" });

const TTL = {
  bench: 5,
  cycles: 5,
  running: 5,
  finished: 86400,
  series: 30,
  diff: 30,
  models: 30,
};

const isDict = (value) => typeof value === "object" && value !== null && !Array.isArray(value);

function upstreamOrigin(env) {
  const raw = env && typeof env.UPSTREAM_ORIGIN === "string" && env.UPSTREAM_ORIGIN.trim() ? env.UPSTREAM_ORIGIN.trim() : "https://rpc.holosol.xyz";
  return raw.replace(/\/+$/, "");
}

function parseJsonSafe(text) {
  try {
    return JSON.parse(text);
  } catch {
    return undefined;
  }
}

const FINISHED_STATUSES = new Set(["finished", "complete", "completed", "done"]);

function isFinishedCycle(payload) {
  if (!isDict(payload)) return false;
  if (isDict(payload.cycle)) return isFinishedCycle(payload.cycle);
  const statusRaw = payload.status ?? payload.cycle_status ?? payload.state;
  if (typeof statusRaw === "string" && statusRaw.trim()) {
    return FINISHED_STATUSES.has(statusRaw.trim().toLowerCase());
  }
  if (payload.running === true) return false;
  if (payload.finished === true) return true;
  if (typeof payload.finished_unix === "number" && payload.finished_unix > 0) return true;
  return false;
}

function hasLifecycleSignal(payload) {
  if (!isDict(payload)) return false;
  return (
    "status" in payload ||
    "cycle_status" in payload ||
    "state" in payload ||
    "running" in payload ||
    "finished" in payload ||
    "finished_unix" in payload ||
    isDict(payload.cycle)
  );
}

function clientHeaders(ttl) {
  return {
    "content-type": "application/json; charset=utf-8",
    "cache-control": `public, max-age=${ttl}`,
  };
}

function absentResponse(ttl, cacheable = true) {
  return new Response(ABSENT_BODY, {
    status: 404,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": cacheable ? `public, max-age=${ttl}` : "no-store",
    },
  });
}

function jsonError(status, message) {
  return new Response(JSON.stringify({ error: message }), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
  });
}

async function storeCache(cache, key, bodyText, ttl, absent, cycleFinished) {
  if (!cache) return;
  const headers = {
    "content-type": "application/json; charset=utf-8",
    "cache-control": `public, max-age=${ttl}`,
    "x-holo-ttl": String(ttl),
    "x-holo-absent": absent ? "1" : "0",
  };
  if (cycleFinished !== null && cycleFinished !== undefined) {
    headers["x-holo-cycle-finished"] = cycleFinished ? "1" : "0";
  }
  try {
    await cache.put(key, new Response(bodyText, { status: 200, headers }));
  } catch {
    // Serving the fresh response still works if the cache rejects the entry.
  }
}

async function determineCycleFinished(env, cache, origin, cycleId) {
  const encoded = encodeURIComponent(cycleId);
  const cycleKey = new Request(new URL(`/api/bench/cycles/${encoded}`, origin).toString(), { method: "GET" });
  if (cache) {
    try {
      const hit = await cache.match(cycleKey);
      if (hit) {
        const flag = hit.headers.get("x-holo-cycle-finished");
        if (flag === "1") return true;
        if (flag === "0") return false;
      }
    } catch {
      // fall through to upstream check
    }
  }
  try {
    const upstream = await fetch(`${upstreamOrigin(env)}/holoio/v1/bench/cycles/${encoded}`, {
      method: "GET",
      headers: { accept: "application/json" },
    });
    if (!upstream.ok) {
      try {
        await upstream.body?.cancel();
      } catch {
        // ignore
      }
      return false;
    }
    const payload = await upstream.json();
    return isFinishedCycle(payload);
  } catch {
    return false;
  }
}

async function handleCached(request, env, spec) {
  const url = new URL(request.url);
  const cacheKey = new Request(new URL(url.pathname + url.search, url.origin).toString(), { method: "GET" });
  const fallbackTtl = spec.baseTtl;

  let cache = null;
  try {
    cache = caches.default;
    const hit = await cache.match(cacheKey);
    if (hit) {
      const ttlRaw = Number(hit.headers.get("x-holo-ttl") ?? "");
      const ttl = Number.isFinite(ttlRaw) && ttlRaw > 0 ? ttlRaw : fallbackTtl;
      const absent = hit.headers.get("x-holo-absent") === "1";
      const bodyText = await hit.text();
      if (absent) return absentResponse(ttl);
      return new Response(bodyText, { status: 200, headers: clientHeaders(ttl) });
    }
  } catch {
    cache = null;
  }

  const upstreamUrl = `${upstreamOrigin(env)}${spec.upstreamPath}${url.search}`;
  let upstream = null;
  try {
    upstream = await fetch(upstreamUrl, { method: "GET", headers: { accept: "application/json" } });
  } catch {
    upstream = null;
  }

  if (!upstream || !upstream.ok) {
    if (upstream) {
      try {
        await upstream.body?.cancel();
      } catch {
        // The 404 body (for example a wares catalog) is discarded and never stored.
      }
    }
    const ttl = spec.dynamic ? TTL.running : fallbackTtl;
    await storeCache(cache, cacheKey, ABSENT_BODY, ttl, true, spec.dynamic === "cycle" ? false : null);
    return absentResponse(ttl);
  }

  let bodyText = "";
  try {
    bodyText = await upstream.text();
  } catch {
    bodyText = "";
  }
  const parsed = parseJsonSafe(bodyText);
  if (parsed === undefined) {
    const ttl = spec.dynamic ? TTL.running : fallbackTtl;
    await storeCache(cache, cacheKey, ABSENT_BODY, ttl, true, spec.dynamic === "cycle" ? false : null);
    return absentResponse(ttl);
  }

  let ttl = fallbackTtl;
  let finishedFlag = null;
  if (spec.dynamic === "cycle") {
    finishedFlag = isFinishedCycle(parsed);
    ttl = finishedFlag ? TTL.finished : TTL.running;
  } else if (spec.dynamic === "items") {
    if (hasLifecycleSignal(parsed)) {
      finishedFlag = isFinishedCycle(parsed);
    } else {
      finishedFlag = await determineCycleFinished(env, cache, url.origin, spec.cycleId);
    }
    ttl = finishedFlag ? TTL.finished : TTL.running;
  }

  const normalizedBody = JSON.stringify(parsed);
  await storeCache(cache, cacheKey, normalizedBody, ttl, false, finishedFlag);
  return new Response(normalizedBody, { status: 200, headers: clientHeaders(ttl) });
}

async function handleEvents(request, env) {
  const url = new URL(request.url);
  let upstream = null;
  try {
    upstream = await fetch(`${upstreamOrigin(env)}/holoio/v1/bench/events${url.search}`, {
      method: "GET",
      headers: { accept: "text/event-stream" },
    });
  } catch {
    upstream = null;
  }
  if (!upstream) return absentResponse(0, false);
  const contentType = (upstream.headers.get("content-type") ?? "").toLowerCase();
  if (!upstream.ok || !contentType.includes("text/event-stream") || !upstream.body) {
    try {
      await upstream.body?.cancel();
    } catch {
      // discard error body (including wares catalog) — never rendered
    }
    return absentResponse(0, false);
  }
  return new Response(upstream.body, {
    status: 200,
    headers: {
      "content-type": "text/event-stream; charset=utf-8",
      "cache-control": "no-store",
    },
  });
}

function safeDecode(segment) {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
}


const WIRE_MINT = "CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump";
const VAULT_ADDRESS = "iyS2ASZVYvW1FUBsuzbNeAmzCpxQXCavmGFBHL9zPxD";
const INITIAL_WIRE = 1000000000;

async function handleMoney(request, env) {
  const url = new URL(request.url);
  let cache = null;
  const cacheKey = new Request(new URL("/api/holoio/token", url.origin).toString(), { method: "GET" });
  try {
    cache = caches.default;
    const hit = await cache.match(cacheKey);
    if (hit) return new Response(await hit.text(), { status: 200, headers: clientHeaders(30) });
  } catch {
    cache = null;
  }
  const origin = upstreamOrigin(env);
  const getJson = async (target, init = {}, ms = 7000) => {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), ms);
    try {
      const r = await fetch(target, {
        ...init,
        headers: { accept: "application/json", "user-agent": "Mozilla/5.0 holoio-site/1", ...(init.headers || {}) },
        signal: ctrl.signal,
      });
      if (!r.ok) return null;
      return await r.json();
    } catch {
      return null;
    } finally {
      clearTimeout(timer);
    }
  };
  const rpc = (method, params) => getJson("https://api.mainnet-beta.solana.com", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }),
  });
  const [index, dex, supplyR, balR, priceR] = await Promise.all([
    getJson(origin + "/holoio/v1/payments"),
    getJson("https://api.dexscreener.com/latest/dex/tokens/" + WIRE_MINT),
    rpc("getTokenSupply", [WIRE_MINT]),
    rpc("getBalance", [VAULT_ADDRESS]),
    getJson("https://lite-api.jup.ag/price/v3?ids=So11111111111111111111111111111111111111112"),
  ]);
  const pairs = Array.isArray(dex?.pairs) ? dex.pairs : [];
  const best = pairs.slice().sort((a, b) => ((b?.liquidity?.usd || 0) - (a?.liquidity?.usd || 0)))[0] || null;
  const supplyRaw = supplyR?.result?.value?.amount ? Number(supplyR.result.value.amount) : null;
  const decimals = supplyR?.result?.value?.decimals ?? 6;
  const supply = supplyRaw === null ? null : supplyRaw / Math.pow(10, decimals);
  const vaultLamports = typeof balR?.result?.value === "number" ? balR.result.value : null;
  const solPrice = Number(priceR?.["So11111111111111111111111111111111111111112"]?.usdPrice || 0) || null;
  const vaultSol = vaultLamports === null ? null : vaultLamports / 1e9;
  const payload = {
    service: "holoio-money/1",
    token: index?.token || { mint: WIRE_MINT, name: "HoloWire", symbol: "WIRE", chain: "solana", pump_url: "https://pump.fun/coin/" + WIRE_MINT },
    live_status: index?.live_status || null,
    market: best
      ? {
          price_usd: Number(best.priceUsd) || null,
          market_cap_usd: Number(best.marketCap) || null,
          liquidity_usd: Number(best?.liquidity?.usd) || null,
          volume_24h_usd: Number(best?.volume?.h24) || null,
          change_24h_pct: Number(best?.priceChange?.h24) || null,
          dex: best.dexId || null,
          pair: best.pairAddress || null,
        }
      : null,
    supply: supply === null ? null : { wire: supply, initial_wire: INITIAL_WIRE, burned_from_initial_wire: Math.max(0, INITIAL_WIRE - supply) },
    vault: { address: VAULT_ADDRESS, sol: vaultSol, usd: vaultSol !== null && solPrice ? vaultSol * solPrice : null },
    sol_price_usd: solPrice,
    ledger: index?.ledger || null,
    checkout: index?.checkout || null,
    burn_crank: index?.burn_crank || null,
    partial: !(index && best && supply !== null && vaultSol !== null),
    updated_unix: Math.floor(Date.now() / 1000),
  };
  const body = JSON.stringify(payload);
  await storeCache(cache, cacheKey, body, 30, false, null);
  return new Response(body, { status: 200, headers: clientHeaders(30) });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (!url.pathname.startsWith("/api/")) return env.ASSETS.fetch(request);
    if (request.method !== "GET") return jsonError(405, "method not allowed");

    const pathname = url.pathname;

    if (pathname === "/api/bench/events") return handleEvents(request, env);
    if (pathname === "/api/bench") {
      return handleCached(request, env, { upstreamPath: "/holoio/v1/bench", baseTtl: TTL.bench });
    }
    if (pathname === "/api/bench/cycles") {
      return handleCached(request, env, { upstreamPath: "/holoio/v1/bench/cycles", baseTtl: TTL.cycles });
    }
    if (pathname === "/api/bench/series") {
      return handleCached(request, env, { upstreamPath: "/holoio/v1/bench/series", baseTtl: TTL.series });
    }
    if (pathname === "/api/bench/diff") {
      return handleCached(request, env, { upstreamPath: "/holoio/v1/bench/diff", baseTtl: TTL.diff });
    }
    if (pathname === "/api/models") {
      return handleCached(request, env, { upstreamPath: "/v1/models", baseTtl: TTL.models });
    }
    if (pathname === "/api/holoio/token") {
      return handleMoney(request, env);
    }

    let match = pathname.match(/^\/api\/bench\/cycles\/([^/]+)\/items$/);
    if (match) {
      const cycleId = safeDecode(match[1]);
      return handleCached(request, env, {
        upstreamPath: `/holoio/v1/bench/cycles/${encodeURIComponent(cycleId)}/items`,
        baseTtl: TTL.running,
        dynamic: "items",
        cycleId,
      });
    }

    match = pathname.match(/^\/api\/bench\/cycles\/([^/]+)$/);
    if (match) {
      const cycleId = safeDecode(match[1]);
      return handleCached(request, env, {
        upstreamPath: `/holoio/v1/bench/cycles/${encodeURIComponent(cycleId)}`,
        baseTtl: TTL.running,
        dynamic: "cycle",
        cycleId,
      });
    }

    return jsonError(404, "not found");
  },
};
