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
