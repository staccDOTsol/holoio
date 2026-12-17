const CACHE_TTL_SECONDS = 30;
const EMPTY_BENCH = "{}";
const EMPTY_MODELS = JSON.stringify({ data: [] });

const isDict = (value) => typeof value === "object" && value !== null && !Array.isArray(value);

export function validateBenchPayload(payload) {
  return isDict(payload) && payload.schema === "holoio/bench_cycle/1" && isDict(payload.rows);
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
