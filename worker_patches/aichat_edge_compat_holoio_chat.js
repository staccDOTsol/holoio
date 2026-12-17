var __defProp = Object.defineProperty;
var __name = (target, value) => __defProp(target, "name", { value, configurable: true });

// src/worker-directory.js
var websocket = "wss://aichat.fyi/v1/workers/connect";
var count = /* @__PURE__ */ __name((n) => Number.isSafeInteger(n) && n >= 0 ? n : null, "count");
function supportsCommunityRouting(report) {
  const auth = report?.worker_auth;
  const lane = auth?.community_lane;
  return report?.ok === true && report.service === "qwencoin-hosted-gateway" && auth?.fail_closed === true && lane?.auth === "bip340_signed_self_enroll" && lane.routing === "explicit_opt_in" && lane.signed_hello_required === true;
}
__name(supportsCommunityRouting, "supportsCommunityRouting");
async function workerDirectory(request, fetchOrigin = fetch) {
  const headers2 = {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
    Allow: "GET, HEAD, OPTIONS"
  };
  const reply3 = /* @__PURE__ */ __name((status, data) => new Response(
    request.method === "HEAD" || status === 204 ? null : JSON.stringify(data),
    { status, headers: headers2 }
  ), "reply");
  if (request.method === "OPTIONS") return reply3(204);
  if (!["GET", "HEAD"].includes(request.method)) {
    return reply3(405, {
      error: "websocket_required",
      message: "Check GET /v1/workers/enroll, then sign the WebSocket upgrade and registration. Never send a private key.",
      connect: websocket
    });
  }
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 2500);
  try {
    const res = await fetchOrigin(new URL("/health", request.url), {
      headers: { Accept: "application/json", "X-Aichat-Edge-Origin": "1", "Cache-Control": "no-cache" },
      signal: controller.signal
    });
    if (!res.ok) throw new Error();
    const report = await res.json();
    const auth = report?.worker_auth;
    const lane = auth?.community_lane;
    const pool = report?.pool;
    if (report?.ok !== true || report.service !== "qwencoin-hosted-gateway" || typeof lane?.enabled !== "boolean" || !Array.isArray(pool?.workers)) throw new Error();
    const workers = pool.workers.map((w) => ({
      models: Array.isArray(w.models) ? w.models.filter((m) => typeof m === "string" && /^staccs\/[a-z0-9_.-]{1,128}$/i.test(m)) : [],
      active_jobs: count(w.active_jobs),
      max_concurrent: count(w.max_concurrent),
      lane: ["trusted", "community"].includes(w.lane) ? w.lane : null,
      state: ["trusted", "verified", "degraded", "probation", "quarantined"].includes(w.state) ? w.state : null
    }));
    const cap = count(lane.max_workers);
    const connected = workers.filter((w) => w.lane === "community").length;
    const ready = supportsCommunityRouting(report);
    const state = !lane.enabled ? "disabled" : !ready ? "unverified" : cap !== null && connected >= cap ? "full" : "open";
    return reply3(200, {
      ok: true,
      source: "/health",
      workers,
      count: workers.length,
      http_upstreams: count(pool.http_upstreams),
      community_lane: {
        enabled: lane.enabled,
        state,
        accepting: state === "open",
        max_workers: cap,
        connected: workers.some((w) => !w.lane) ? null : connected,
        auth: "bip340_signed_self_enroll",
        routing: ready ? "explicit_opt_in" : null
      },
      enrollment: {
        transport: "websocket",
        connect: websocket,
        command: state === "open" ? "uvx qwencoin share --community" : null,
        message: state === "open" ? "Start an OpenAI-compatible local model, then run the command. The client signs the upgrade and registration locally." : state === "disabled" ? "Community enrollment is disabled on this gateway." : state === "full" ? "All community slots are occupied. Check again later." : "Community routing isolation is unconfirmed. Enrollment instructions are paused.",
        ...ready && lane.enabled ? {
          models: "https://aichat.fyi/v1/models?community=1",
          ...report.community_origin?.transport === "edge_websocket" ? {
            self_check: websocket + "?check=1",
            checked: count(report.community_origin.self_checks_passed) || 0,
            verified: count(lane.verified_workers),
            text_only: true
          } : {},
          consent: (report.community_origin ? "Independent providers can read the messages you send." : "Independent providers can read messages and tools.") + " Set community to true in each chat request to permit this. Listing models does not opt in."
        } : {},
        disclosure: "A public worker can receive model requests and verification tasks. No guaranteed jobs or earnings. Keep signing keys private."
      }
    });
  } catch {
    return reply3(503, { ok: false, error: "worker_status_unavailable", community_lane: { state: "unknown", accepting: false } });
  } finally {
    clearTimeout(timeout);
  }
}
__name(workerDirectory, "workerDirectory");

// src/pools.js
function communityPool(env) {
  return env.COMMUNITY_ORIGIN.getByName("community-v1");
}
__name(communityPool, "communityPool");
function quota(env, path, body) {
  return env.EDGE_QUOTA.getByName("edge-v1").fetch(
    "https://quota.internal/" + path,
    body ? { method: "POST", body: JSON.stringify(body) } : {}
  );
}
__name(quota, "quota");
async function challenge(request, env) {
  const res = await fetch(new URL("/v1/pow-challenge", request.url), {
    headers: { "X-Aichat-Edge-Origin": "1", "Cache-Control": "no-store", Accept: "application/json" }
  });
  if (!res.ok) return res;
  const { challenge: challenge3, bits, expires_at, free_max_tokens } = await res.json();
  const body = { challenge: challenge3, bits, expires_at, free_max_tokens };
  try {
    const gate = await quota(env, "remember", { challenge: challenge3, bits, expires_at });
    body.edge_ready = gate.ok;
  } catch {
    body.edge_ready = false;
  }
  return Response.json(body, { headers: { "Cache-Control": "no-store", "Access-Control-Allow-Origin": "*" } });
}
__name(challenge, "challenge");
function connect(request, env) {
  const headers2 = new Headers({ Upgrade: "websocket" });
  for (const name of ["cf-connecting-ip", "x-worker-pubkey", "x-worker-ts", "x-worker-nonce", "x-worker-sig", "sec-websocket-key", "sec-websocket-version"]) {
    const value = request.headers.get(name);
    if (value) headers2.set(name, value);
  }
  const check = new URL(request.url).searchParams.get("check") === "1";
  return communityPool(env).fetch("https://community.internal/v1/workers/connect" + (check ? "?check=1" : ""), { headers: headers2 });
}
__name(connect, "connect");
async function poolState(env) {
  if (!env?.COMMUNITY_ORIGIN) return null;
  try {
    const res = await communityPool(env).fetch("https://community.internal/health");
    const state = res.ok && await res.json();
    if (!supportsCommunityRouting(state) || !state.worker_auth.community_lane.enabled) return null;
    return state;
  } catch {
    return null;
  }
}
__name(poolState, "poolState");
async function combinedHealth(request, env) {
  const [origin, edge] = await Promise.all([
    fetch(new URL("/health", request.url), {
      headers: { "X-Aichat-Edge-Origin": "1", Accept: "application/json" },
      signal: AbortSignal.timeout(3200)
    }).then((r) => r.ok ? r.json() : null).catch(() => null),
    poolState(env)
  ]);
  if (!edge) return origin?.ok ? Response.json(origin) : Response.json({ ok: false }, { status: 503 });
  const trusted = (origin?.pool?.workers || []).filter((w) => w.lane !== "community").map((w) => ({ ...w, lane: "trusted", state: "trusted" }));
  const workers = [...trusted, ...edge.pool.workers];
  return Response.json({
    ...origin,
    service: edge.service,
    ok: true,
    trusted_origin_up: origin?.ok === true,
    pool: { ...origin?.pool, workers, ws_workers: workers.length, http_upstreams: origin?.pool?.http_upstreams || 0 },
    worker_auth: { ...origin?.worker_auth, ...edge.worker_auth },
    community_origin: {
      transport: "edge_websocket",
      ...edge.totals,
      automatic_worker_payout: false,
      verified_workers: edge.worker_auth.community_lane.verified_workers,
      per_reply_hardware_attestation: false
    }
  });
}
__name(combinedHealth, "combinedHealth");
async function scopedSnapshot(env, trusted) {
  try {
    const [health, resp] = await Promise.all([
      poolState(env),
      communityPool(env).fetch("https://community.internal/v1/models?community=1")
    ]);
    const extra = resp.ok && await resp.json();
    if (!health || extra.community !== true || !Array.isArray(extra.data)) return [trusted, null];
    const rows = /* @__PURE__ */ new Map();
    if (trusted?.community !== true && Array.isArray(trusted?.data)) {
      for (const row of trusted.data) {
        const n = row.trusted_workers ?? (row.requires_community_consent ? 0 : row.live_workers);
        rows.set(row.id, { ...row, trusted_workers: n, live_workers: n, community_workers: 0 });
      }
    }
    for (const entry of extra.data) {
      if (!entry.available || !(entry.community_workers > 0)) continue;
      const row = rows.get(entry.id);
      const n = row?.trusted_workers || 0;
      rows.set(entry.id, {
        ...row,
        id: entry.id,
        available: true,
        trusted_workers: n,
        community_workers: entry.community_workers,
        live_workers: n + entry.community_workers,
        idle_workers: (row?.idle_workers || 0) + entry.idle_workers,
        community_idle: entry.idle_workers,
        community_origin: "edge",
        community_text_only: true,
        max_community_bytes: 24576
      });
    }
    return [{ data: [...rows.values()], community: true }, health];
  } catch {
    return [trusted, null];
  }
}
__name(scopedSnapshot, "scopedSnapshot");
function supportedText(messages, req) {
  if (req.tools?.length || req.tool_choice || req.functions || req.function_call || !Array.isArray(messages) || !messages.length || messages.length > 32 || req.temperature != null && (!Number.isFinite(req.temperature) || req.temperature < 0 || req.temperature > 2)) return false;
  return messages.some((m) => m?.role === "user" && typeof m.content === "string" && m.content.trim()) && messages.every((m) => ["system", "assistant", "user"].includes(m?.role) && typeof m.content === "string" && m.content.length <= 16384 && !m.tool_calls) && new TextEncoder().encode(JSON.stringify(messages)).length <= 24576;
}
__name(supportedText, "supportedText");
function inferCommunity(env, input, signal) {
  if (input.community !== true) return Response.json({ error: { code: "community_opt_in_required" } }, { status: 403 });
  const { model, messages, max_tokens, temperature, stream } = input;
  return communityPool(env).fetch("https://community.internal/v1/chat/completions", {
    method: "POST",
    headers: { "content-type": "application/json" },
    signal,
    body: JSON.stringify({
      model,
      messages: messages.map(({ role, content }) => ({ role, content })),
      community: true,
      max_tokens,
      temperature,
      stream
    })
  });
}
__name(inferCommunity, "inferCommunity");

// src/generated_assets.js
var BASE_URL = "https://aichat.fyi";
var HOME_HTML = '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8" />\n<meta name="viewport" content="width=device-width,initial-scale=1" />\n<title>aichat.fyi</title>\n<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 32 32\'%3E%3Ccircle cx=\'16\' cy=\'16\' r=\'14\' fill=\'%2307080d\'/%3E%3Ccircle cx=\'16\' cy=\'16\' r=\'8\' fill=\'%2322d3ee\'/%3E%3Ccircle cx=\'16\' cy=\'16\' r=\'4\' fill=\'%2334d399\'/%3E%3C/svg%3E" />\n<meta name="description" content="Chat free with a live model, up to 512 output tokens per response. Connect desktop apps with a local proxy or bring your own provider key." />\n<meta property="og:site_name" content="aichat.fyi" />\n<meta property="og:type" content="website" />\n<meta property="og:title" content="aichat.fyi \xB7 Free AI chat \xB7 Free AI + Localhost Desktop Proxy" />\n<meta property="og:description" content="Chat free with a live model, up to 512 output tokens per response. Connect desktop apps with a local proxy or bring your own provider key." />\n<meta property="og:url" content="https://aichat.fyi/" />\n<meta property="og:image" content="https://aichat.fyi/og.svg" />\n<meta property="og:image:width" content="1200" />\n<meta property="og:image:height" content="630" />\n<meta name="twitter:card" content="summary_large_image" />\n<meta name="twitter:title" content="aichat.fyi \xB7 Free AI chat \xB7 Free AI + Localhost Desktop Proxy" />\n<meta name="twitter:description" content="Chat free with a live model, up to 512 output tokens per response. Connect desktop apps with a local proxy or bring your own provider key." />\n<meta name="twitter:image" content="https://aichat.fyi/og.svg" />\n<style>\n  @property --halo-angle {\n    syntax: "<angle>";\n    inherits: false;\n    initial-value: 0deg;\n  }\n  :root {\n    --bg:#07080d; --surface:rgba(16,18,26,0.78); --composer:rgba(14,16,24,0.92);\n    --hover:rgba(34,38,54,0.88); --line:rgba(255,255,255,0.09); --line-hi:rgba(255,255,255,0.22);\n    --fg:#ffffff; --subtle:#d1d5db; --muted:#8b93a7;\n    --cyan:#22d3ee; --violet:#a78bfa; --amber:#f59e0b; --emerald:#34d399; --rose:#fb7185;\n    --spring:cubic-bezier(0.34, 1.56, 0.64, 1);\n  }\n  * { box-sizing:border-box; }\n  html, body {\n    height:100%; width:100%; margin:0; background:var(--bg); color:var(--fg);\n    font-family:-apple-system,BlinkMacSystemFont,"Inter","Segoe UI",sans-serif;\n    -webkit-font-smoothing:antialiased; overflow:hidden;\n  }\n  body { display:flex; flex-direction:column; position:relative; }\n\n  /* Deep obsidian ambient aurora + 60fps interactive constellation canvas */\n  .bg-aurora {\n    position:fixed; inset:0; z-index:0; pointer-events:none; overflow:hidden;\n    background:\n      radial-gradient(62% 52% at 18% 18%, rgba(34,211,238,0.09), transparent 70%),\n      radial-gradient(56% 48% at 84% 22%, rgba(167,139,250,0.09), transparent 70%),\n      radial-gradient(52% 46% at 52% 86%, rgba(245,158,11,0.065), transparent 72%),\n      radial-gradient(48% 42% at 78% 76%, rgba(52,211,153,0.06), transparent 70%),\n      #07080d;\n  }\n  canvas#fx { position:fixed; inset:0; width:100%; height:100%; z-index:0; pointer-events:none; }\n\n  header, main { position:relative; z-index:2; }\n  header {\n    height:52px; flex-shrink:0; display:flex; align-items:center; justify-content:space-between; gap:12px;\n    padding:0 22px; border-bottom:1px solid var(--line);\n    background:rgba(7,8,13,0.58); backdrop-filter:blur(14px);\n    max-width:100%; overflow:hidden;\n  }\n  .brand {\n    display:inline-flex; align-items:center; gap:8px; flex-shrink:0;\n    font-weight:600; font-size:14.5px; letter-spacing:-0.015em; color:var(--fg); text-decoration:none;\n  }\n  .orb {\n    width:8px; height:8px; border-radius:999px; background:var(--emerald);\n    box-shadow:0 0 10px rgba(52,211,153,0.85), 0 0 22px rgba(52,211,153,0.35);\n    animation:orbPulse 2.8s ease-in-out infinite;\n    transition:background 200ms ease, box-shadow 200ms ease;\n  }\n  body.is-pow .orb {\n    background:var(--amber);\n    box-shadow:0 0 12px rgba(245,158,11,0.95), 0 0 26px rgba(245,158,11,0.45);\n    animation:orbFast 0.65s ease-in-out infinite;\n  }\n  body.is-streaming .orb {\n    background:var(--cyan);\n    box-shadow:0 0 12px rgba(34,211,238,0.95), 0 0 28px rgba(34,211,238,0.5);\n    animation:orbFast 0.8s ease-in-out infinite;\n  }\n  nav {\n    display:flex; align-items:center; gap:18px; min-width:0;\n    overflow-x:auto; scrollbar-width:none; white-space:nowrap;\n  }\n  nav::-webkit-scrollbar { display:none; }\n  nav a {\n    color:var(--muted); text-decoration:none; font-size:13.5px; flex-shrink:0;\n    transition:color 140ms ease, text-shadow 140ms ease;\n  }\n  nav a:hover { color:var(--fg); text-shadow:0 0 14px rgba(34,211,238,0.45); }\n\n  main {\n    flex:1; min-height:0; display:flex; flex-direction:column; align-items:center;\n    width:100%; max-width:780px; margin:0 auto; padding:0 18px 14px; overflow:hidden;\n  }\n  #chat {\n    flex:1; width:100%; min-height:0; overflow-y:auto; overflow-x:hidden; padding:22px 4px 14px;\n    display:flex; flex-direction:column;\n  }\n  #chat.is-empty { justify-content:center; align-items:center; }\n\n  .hero-mark {\n    display:flex; flex-direction:column; align-items:center; gap:12px; user-select:none;\n  }\n  .hero-orb-ring {\n    width:40px; height:40px; border-radius:999px; display:flex; align-items:center; justify-content:center;\n    background:radial-gradient(circle, rgba(34,211,238,0.18), rgba(167,139,250,0.08) 55%, transparent 72%);\n    border:1px solid rgba(255,255,255,0.12);\n    box-shadow:0 0 36px rgba(34,211,238,0.2), inset 0 0 14px rgba(167,139,250,0.2);\n  }\n  .hero-orb-core {\n    width:11px; height:11px; border-radius:999px;\n    background:linear-gradient(135deg, var(--emerald), var(--cyan));\n    box-shadow:0 0 16px rgba(34,211,238,0.9), 0 0 30px rgba(52,211,153,0.45);\n    animation:orbPulse 2.6s ease-in-out infinite;\n  }\n  .empty-mark {\n    margin:0; font-size:38px; font-weight:700; letter-spacing:-0.04em; line-height:1.05;\n    background:linear-gradient(100deg, #ffffff 0%, #a5f3fc 26%, #c4b5fd 52%, #fde68a 76%, #ffffff 100%);\n    background-size:240% 100%;\n    -webkit-background-clip:text; background-clip:text; color:transparent;\n    animation:shimmerText 7.5s linear infinite;\n    filter:drop-shadow(0 0 24px rgba(167,139,250,0.22));\n  }\n\n  #log { width:100%; display:flex; flex-direction:column; gap:16px; }\n  #chat.is-empty #log { display:none; }\n\n  .msg {\n    max-width:100%; line-height:1.62; font-size:15px; word-break:break-word; overflow-wrap:anywhere;\n    animation:msgIn 240ms var(--spring) both;\n  }\n  .msg.user {\n    align-self:flex-end; max-width:84%;\n    background:linear-gradient(180deg, rgba(36,40,56,0.92), rgba(24,27,39,0.92));\n    color:var(--fg); padding:10px 15px; border-radius:18px;\n    border:1px solid rgba(255,255,255,0.12);\n    box-shadow:0 6px 24px rgba(0,0,0,0.28);\n    display:flex; flex-direction:column; gap:8px;\n  }\n  .msg.user .msg-body { white-space:pre-wrap; }\n  .msg-atts { display:flex; flex-wrap:wrap; gap:7px; align-items:center; }\n  .msg-att-img {\n    min-width:48px; min-height:48px; max-width:168px; max-height:112px; border-radius:10px; object-fit:cover;\n    border:1px solid rgba(255,255,255,0.16); background:rgba(7,8,13,0.82); display:block;\n  }\n  .msg-att-file {\n    display:inline-flex; align-items:center; gap:6px; font-size:12px; color:#e5e7eb;\n    background:rgba(7,8,13,0.68); border:1px solid rgba(34,211,238,0.28);\n    border-radius:8px; padding:4px 9px; max-width:100%; overflow:hidden;\n  }\n  .msg-att-file span:last-child { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }\n\n  .msg.assistant {\n    align-self:flex-start; width:100%; color:#f3f4f6;\n    padding:4px 2px; border-radius:12px; transition:background 420ms ease;\n  }\n  .msg.assistant.just-done { animation:doneFlash 720ms ease-out; }\n  .msg-body { white-space:normal; }\n  .reply-progress {font-size:13px;color:var(--subtle);font-variant-numeric:tabular-nums}\n  .msg.assistant.is-streaming .msg-body::after {\n    content:""; display:inline-block; width:7px; height:15px; margin-left:4px; vertical-align:-2px;\n    border-radius:2px; background:linear-gradient(180deg, var(--cyan), var(--emerald));\n    box-shadow:0 0 12px rgba(34,211,238,0.9);\n    animation:caretBlink 0.72s steps(2, start) infinite;\n  }\n\n  /* Safe DOM Markdown styling (desktop + mobile) */\n  .md-root { display:flex; flex-direction:column; gap:10px; min-width:0; }\n  .md-p { margin:0; line-height:1.65; color:#f3f4f6; }\n  .md-h1, .md-h2, .md-h3, .md-h4 {\n    margin:6px 0 2px; font-weight:650; letter-spacing:-0.02em; color:#ffffff; line-height:1.3;\n  }\n  .md-h1 { font-size:1.28em; }\n  .md-h2 { font-size:1.15em; color:#e0f2fe; }\n  .md-h3 { font-size:1.05em; color:#ddd6fe; }\n  .md-h4 { font-size:0.98em; color:#d1d5db; }\n  .md-ul, .md-ol { margin:0; padding-left:22px; display:flex; flex-direction:column; gap:5px; }\n  .md-ul li, .md-ol li { line-height:1.6; color:#f3f4f6; }\n  .md-ul li::marker { color:var(--cyan); }\n  .md-ol li::marker { color:var(--violet); font-weight:600; }\n  .md-code {\n    font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; font-size:0.86em;\n    color:#a5f3fc; background:rgba(34,211,238,0.09); border:1px solid rgba(34,211,238,0.2);\n    padding:1px 5px; border-radius:6px; overflow-wrap:anywhere;\n  }\n  .md-pre-wrap {\n    width:100%; border-radius:12px; overflow:hidden;\n    background:rgba(10,12,19,0.92); border:1px solid rgba(255,255,255,0.11);\n    box-shadow:0 6px 20px rgba(0,0,0,0.32);\n  }\n  .md-pre-head {\n    display:flex; align-items:center; justify-content:space-between; gap:8px;\n    padding:6px 11px; border-bottom:1px solid rgba(255,255,255,0.08);\n    background:rgba(255,255,255,0.03); font-size:11.5px; color:var(--muted);\n  }\n  .md-pre-lang { font-family:ui-monospace,SFMono-Regular,Menlo,monospace; text-transform:lowercase; }\n  .md-pre-copy {\n    font:inherit; font-size:11px; color:var(--subtle); background:rgba(255,255,255,0.04);\n    border:1px solid var(--line); border-radius:6px; padding:2px 8px; cursor:pointer;\n    transition:color 140ms ease, border-color 140ms ease, background 140ms ease;\n  }\n  .md-pre-copy:hover { color:#ffffff; border-color:rgba(34,211,238,0.5); background:rgba(34,211,238,0.1); }\n  .md-pre-copy.copied { color:#6ee7b7; border-color:rgba(52,211,153,0.65); background:rgba(52,211,153,0.14); }\n  .md-pre {\n    margin:0; padding:11px 13px; overflow-x:auto; -webkit-overflow-scrolling:touch;\n    font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; font-size:12.5px;\n    line-height:1.55; color:#e5e7eb; white-space:pre;\n  }\n  .md-quote {\n    margin:0; padding:6px 12px; border-left:2.5px solid rgba(167,139,250,0.65);\n    background:rgba(167,139,250,0.06); border-radius:0 8px 8px 0; color:#d1d5db;\n  }\n  .md-link {\n    color:#67e8f9; text-decoration:none; border-bottom:1px solid rgba(103,232,249,0.38);\n    transition:color 140ms ease, border-color 140ms ease;\n  }\n  .md-link:hover { color:#ffffff; border-color:#22d3ee; }\n  .md-hr { border:none; border-top:1px solid var(--line); margin:4px 0; }\n\n  .footer-cta {\n    margin-top:9px; display:flex; align-items:center; gap:8px; flex-wrap:wrap;\n    font-size:12px; color:var(--muted);\n  }\n  .footer-cta button, .footer-cta a {\n    font:inherit; font-size:11.5px; color:var(--subtle); background:rgba(255,255,255,0.03);\n    border:1px solid var(--line); border-radius:999px; padding:3px 10px;\n    text-decoration:none; cursor:pointer;\n    transition:transform 180ms var(--spring), border-color 140ms ease, color 140ms ease, background 140ms ease;\n  }\n  .footer-cta button:hover, .footer-cta a:hover {\n    transform:translateY(-1px); border-color:rgba(34,211,238,0.5); color:var(--fg); background:rgba(34,211,238,0.08);\n  }\n  .footer-cta button.copied, .copy-btn.copied, .deck-copy-btn.copied, .deck-mini-copy.copied {\n    border-color:rgba(52,211,153,0.78) !important; color:#6ee7b7 !important;\n    background:rgba(52,211,153,0.2) !important; transform:scale(1.05);\n    box-shadow:0 0 18px rgba(52,211,153,0.35);\n  }\n\n  /* Full-screen drag-and-drop overlay */\n  .drop-overlay {\n    position:fixed; inset:14px; z-index:40; pointer-events:none; opacity:0;\n    border-radius:20px; border:2px dashed rgba(34,211,238,0.85);\n    background:rgba(7,10,18,0.84); backdrop-filter:blur(12px);\n    display:flex; flex-direction:column; align-items:center; justify-content:center; gap:10px;\n    transition:opacity 160ms ease;\n  }\n  body.is-dragging .drop-overlay { opacity:1; }\n  .drop-title { font-size:19px; font-weight:700; color:#ecfeff; letter-spacing:-0.02em; }\n  .drop-pill {\n    font-size:11.5px; font-weight:700; letter-spacing:0.06em; color:#6ee7b7;\n    background:rgba(52,211,153,0.14); border:1px solid rgba(52,211,153,0.45);\n    border-radius:999px; padding:4px 12px;\n  }\n\n  .dock {\n    width:100%; max-width:100%; flex-shrink:0; display:flex; flex-direction:column;\n    gap:8px; padding-top:4px; min-width:0;\n  }\n\n  /* 3 tiny magnetic 2-word zero-reading starter spark chips */\n  .sparks {\n    display:flex; align-items:center; justify-content:center; gap:8px; flex-wrap:wrap;\n    transition:opacity 200ms ease, transform 220ms ease;\n  }\n  .sparks.hidden { display:none; }\n  .spark-chip {\n    font:inherit; font-size:12.5px; font-weight:500; color:var(--subtle);\n    background:rgba(18,20,30,0.74); backdrop-filter:blur(10px);\n    border:1px solid rgba(255,255,255,0.11); border-radius:999px;\n    padding:5px 12px; cursor:pointer; display:inline-flex; align-items:center; gap:7px;\n    transition:transform 220ms var(--spring), border-color 160ms ease, color 160ms ease, box-shadow 180ms ease;\n  }\n  .spark-chip:hover {\n    transform:translateY(-2px) scale(1.03); color:var(--fg);\n    border-color:rgba(34,211,238,0.48);\n    box-shadow:0 6px 20px rgba(34,211,238,0.16);\n  }\n  .spark-chip:active { transform:scale(0.95); }\n  .spark-dot { width:6px; height:6px; border-radius:999px; flex-shrink:0; }\n\n  /* Compact punchy live status badge row directly above composer */\n  .composer-meta {\n    width:100%; display:flex; align-items:center; justify-content:space-between;\n    gap:6px; flex-wrap:wrap; padding:0 2px;\n  }\n  .zero-cap-badge, .live-worker-pill {\n    display:inline-flex; align-items:center; gap:6px;\n    font-size:11px; font-weight:700; letter-spacing:0.045em;\n    border-radius:999px; padding:3px 10px; white-space:nowrap;\n    font-variant-numeric:tabular-nums;\n  }\n  .zero-cap-badge {\n    color:#a7f3d0; background:rgba(16,185,129,0.12);\n    border:1px solid rgba(52,211,153,0.34);\n    box-shadow:0 0 14px rgba(52,211,153,0.10);\n  }\n  .cap-dot {\n    width:6px; height:6px; border-radius:999px; background:var(--emerald);\n    box-shadow:0 0 8px rgba(52,211,153,0.95); flex-shrink:0;\n  }\n  .live-worker-pill {\n    color:#cffafe; background:rgba(34,211,238,0.10);\n    border:1px solid rgba(34,211,238,0.28);\n    max-width:100%; overflow:hidden; text-overflow:ellipsis;\n  }\n  .worker-dot {\n    width:6px; height:6px; border-radius:999px; background:var(--cyan);\n    box-shadow:0 0 8px rgba(34,211,238,0.95); flex-shrink:0;\n    animation:orbPulse 2.4s ease-in-out infinite;\n  }\n  .worker-dot.is-warm {\n    background:var(--amber); box-shadow:0 0 8px rgba(245,158,11,0.9);\n  }\n\n  /* Iridescent breathing rotating conic-gradient composer halo */\n  .composer-aura {\n    position:relative; width:100%; border-radius:20px; padding:1.5px;\n    background:conic-gradient(from var(--halo-angle), rgba(34,211,238,0.45), rgba(167,139,250,0.45), rgba(245,158,11,0.38), rgba(52,211,153,0.45), rgba(34,211,238,0.45));\n    animation:haloSpin 9s linear infinite;\n    box-shadow:0 0 28px rgba(34,211,238,0.10), 0 0 46px rgba(167,139,250,0.08);\n    transition:box-shadow 260ms ease, transform 220ms var(--spring);\n  }\n  .composer-aura:focus-within {\n    background:conic-gradient(from var(--halo-angle), #22d3ee, #a78bfa, #f59e0b, #34d399, #22d3ee);\n    box-shadow:0 0 34px rgba(34,211,238,0.26), 0 0 64px rgba(167,139,250,0.20);\n  }\n  .composer-aura.is-active {\n    animation:haloSpin 1.7s linear infinite;\n    background:conic-gradient(from var(--halo-angle), #22d3ee, #34d399, #f59e0b, #a78bfa, #22d3ee);\n    box-shadow:0 0 42px rgba(34,211,238,0.34), 0 0 76px rgba(52,211,153,0.22);\n  }\n  .composer-box {\n    width:100%; background:var(--composer); backdrop-filter:blur(20px);\n    border-radius:18.5px; padding:11px 14px 9px;\n    display:flex; flex-direction:column; gap:8px;\n  }\n\n  /* Crisp attachment preview chips above textarea */\n  .attach-tray {\n    display:flex; flex-wrap:wrap; gap:7px; align-items:center;\n    max-height:112px; overflow-y:auto; padding-bottom:2px;\n  }\n  .attach-tray:empty { display:none; }\n  .att-chip {\n    display:inline-flex; align-items:center; gap:7px; max-width:240px;\n    background:rgba(24,28,42,0.92); border:1px solid rgba(34,211,238,0.32);\n    border-radius:11px; padding:4px 7px 4px 5px;\n    animation:chipPop 140ms var(--spring);\n  }\n  .att-thumb {\n    width:36px; height:36px; border-radius:7px; object-fit:cover; flex-shrink:0;\n    border:1px solid rgba(255,255,255,0.14); background:#07080d;\n  }\n  .att-badge {\n    font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:10px; font-weight:700;\n    color:#67e8f9; background:rgba(34,211,238,0.14); border:1px solid rgba(34,211,238,0.32);\n    border-radius:6px; padding:2px 6px; flex-shrink:0; letter-spacing:0.03em;\n  }\n  .att-info { display:flex; flex-direction:column; min-width:0; line-height:1.22; }\n  .att-name {\n    font-size:12px; font-weight:500; color:#f3f4f6;\n    white-space:nowrap; overflow:hidden; text-overflow:ellipsis; max-width:136px;\n  }\n  .att-size { font-size:10.5px; color:var(--muted); font-variant-numeric:tabular-nums; }\n  .att-rm {\n    width:20px; height:20px; border-radius:999px; border:1px solid rgba(255,255,255,0.14);\n    background:rgba(255,255,255,0.05); color:var(--subtle); font-size:13px; line-height:1;\n    cursor:pointer; display:inline-flex; align-items:center; justify-content:center; flex-shrink:0;\n    transition:transform 160ms var(--spring), background 140ms ease, color 140ms ease, border-color 140ms ease;\n  }\n  .att-rm:hover {\n    background:rgba(251,113,133,0.22); border-color:rgba(251,113,133,0.65); color:#fecdd3;\n    transform:scale(1.1);\n  }\n\n  textarea#prompt {\n    width:100%; border:none; outline:none; resize:none; background:transparent;\n    color:var(--fg); font:inherit; font-size:15.5px; line-height:1.5;\n    min-height:24px; max-height:160px; padding:0;\n  }\n  textarea#prompt::placeholder { color:var(--muted); }\n  .composer-foot { display:flex; align-items:center; justify-content:space-between; gap:8px; }\n  .foot-left { display:flex; align-items:center; gap:7px; position:relative; min-width:0; }\n\n  .attach-btn {\n    width:28px; height:28px; border-radius:999px; flex-shrink:0;\n    border:1px solid rgba(255,255,255,0.16); background:rgba(255,255,255,0.05);\n    color:var(--fg); font:inherit; font-size:18px; font-weight:500; line-height:1;\n    cursor:pointer; display:inline-flex; align-items:center; justify-content:center;\n    transition:transform 180ms var(--spring), border-color 140ms ease, background 140ms ease, box-shadow 160ms ease;\n  }\n  .attach-btn:hover {\n    border-color:rgba(34,211,238,0.7); background:rgba(34,211,238,0.14); color:#ecfeff;\n    box-shadow:0 0 14px rgba(34,211,238,0.28); transform:scale(1.08);\n  }\n  .attach-btn:active { transform:scale(0.92); }\n  .attach-btn.has-files {\n    border-color:rgba(52,211,153,0.75); background:rgba(52,211,153,0.16); color:#a7f3d0;\n    box-shadow:0 0 14px rgba(52,211,153,0.28);\n  }\n\n  .auto-pill {\n    height:26px; padding:0 10px; border-radius:999px; border:1px solid var(--line);\n    background:rgba(255,255,255,0.03); color:var(--muted); font:inherit; font-size:12px;\n    cursor:pointer; display:inline-flex; align-items:center; gap:5px; flex-shrink:0;\n    transition:color 140ms ease, border-color 140ms ease;\n  }\n  .auto-pill:hover { color:var(--fg); border-color:var(--line-hi); }\n  .model-pop {\n    position:absolute; bottom:34px; left:0; z-index:20;\n    background:rgba(16,18,28,0.96); backdrop-filter:blur(16px);\n    border:1px solid var(--line-hi); border-radius:12px;\n    padding:8px; box-shadow:0 16px 40px rgba(0,0,0,0.58); display:none;\n    max-width:calc(100vw - 44px);\n  }\n  .model-pop.open { display:block; }\n  .community-pick { display:flex; align-items:center; gap:6px; font-size:13px; margin-top:9px; }\n  .community-pick input { accent-color:#34d399; margin:0; }\n  .community-note { display:block; font-size:12px; line-height:1.35; color:var(--muted); margin-top:4px; white-space:normal; }\n  #communityBanner { color:#fcd34d; margin:2px 0 4px; font-size:12px; line-height:1.3; }\n  #modelToggle.community { color:#fcd34d; border-color:#fcd34d88; }\n  select#model {\n    font:inherit; font-size:12.5px; color:var(--fg); background:#090b12;\n    border:1px solid var(--line); border-radius:8px; padding:6px 8px;\n    max-width:min(340px, calc(100vw - 64px));\n  }\n  #status { font-size:12px; color:var(--muted); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }\n\n  button#send {\n    width:34px; height:34px; border-radius:999px; border:none; flex-shrink:0;\n    background:linear-gradient(135deg, #ffffff 0%, #e0f2fe 100%); color:#05060a;\n    font-size:16px; font-weight:700; cursor:pointer;\n    display:inline-flex; align-items:center; justify-content:center;\n    box-shadow:0 0 18px rgba(34,211,238,0.28);\n    transition:transform 200ms var(--spring), box-shadow 180ms ease, opacity 140ms ease;\n  }\n  button#send:hover:not(:disabled):not([aria-disabled="true"]) {\n    transform:scale(1.09) translateY(-1px);\n    box-shadow:0 0 26px rgba(34,211,238,0.58), 0 0 12px rgba(255,255,255,0.4);\n  }\n  button#send:active:not(:disabled):not([aria-disabled="true"]) { transform:scale(0.91); }\n  button#send:disabled { opacity:0.35; cursor:default; box-shadow:none; }\n\n  /* Instant 1-Click Desktop Proxy & API Copy Deck */\n  .desktop-deck {\n    width:100%; max-width:100%; border-radius:14px; padding:10px 12px;\n    background:rgba(11,13,22,0.95); backdrop-filter:blur(18px);\n    border:1px solid rgba(34,211,238,0.34);\n    box-shadow:0 12px 34px rgba(0,0,0,0.5), 0 0 26px rgba(34,211,238,0.12);\n    display:none; flex-direction:column; gap:8px; min-width:0;\n    animation:msgIn 180ms var(--spring) both;\n  }\n  .desktop-deck.open { display:flex; }\n  .deck-head {\n    display:flex; align-items:center; justify-content:space-between; gap:8px; min-width:0;\n  }\n  .deck-tabs {\n    display:flex; align-items:center; gap:5px; overflow-x:auto; scrollbar-width:none;\n    min-width:0; padding-bottom:1px;\n  }\n  .deck-tabs::-webkit-scrollbar { display:none; }\n  .deck-tab {\n    font:inherit; font-size:11.5px; font-weight:600; color:var(--muted);\n    background:rgba(255,255,255,0.03); border:1px solid var(--line);\n    border-radius:999px; padding:4px 10px; cursor:pointer; white-space:nowrap; flex-shrink:0;\n    transition:color 140ms ease, border-color 140ms ease, background 140ms ease, transform 160ms var(--spring);\n  }\n  .deck-tab:hover { color:var(--fg); border-color:rgba(34,211,238,0.42); }\n  .deck-tab.is-active {\n    color:#05060a; background:linear-gradient(135deg, #67e8f9 0%, #6ee7b7 100%);\n    border-color:transparent; box-shadow:0 0 14px rgba(34,211,238,0.32);\n  }\n  .deck-close {\n    width:24px; height:24px; border-radius:999px; border:1px solid var(--line);\n    background:rgba(255,255,255,0.04); color:var(--muted); font-size:14px; line-height:1;\n    cursor:pointer; flex-shrink:0; display:inline-flex; align-items:center; justify-content:center;\n    transition:color 140ms ease, border-color 140ms ease;\n  }\n  .deck-close:hover { color:var(--fg); border-color:var(--line-hi); }\n  .deck-specs {\n    display:flex; align-items:center; gap:5px; flex-wrap:wrap;\n  }\n  .deck-spec-pill {\n    font-size:10.5px; font-weight:600; color:#bae6fd;\n    background:rgba(34,211,238,0.09); border:1px solid rgba(34,211,238,0.22);\n    border-radius:999px; padding:2px 8px; white-space:nowrap;\n  }\n  .deck-cmd-row {\n    display:flex; align-items:center; gap:8px; width:100%; min-width:0;\n    background:rgba(5,6,11,0.92); border:1px solid rgba(255,255,255,0.12);\n    border-radius:10px; padding:6px 8px 6px 11px;\n  }\n  .deck-cmd-row code {\n    flex:1; min-width:0; overflow-x:auto; scrollbar-width:none; white-space:nowrap;\n    font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:12px;\n    color:#ecfeff; cursor:pointer; padding:2px 0;\n  }\n  .deck-cmd-row code::-webkit-scrollbar { display:none; }\n  .deck-copy-btn {\n    font:inherit; font-size:12px; font-weight:700; color:#05060a;\n    background:linear-gradient(135deg, #ffffff 0%, #a5f3fc 100%);\n    border:1px solid transparent; border-radius:8px; padding:5px 12px;\n    cursor:pointer; flex-shrink:0; white-space:nowrap;\n    transition:transform 180ms var(--spring), box-shadow 160ms ease, background 140ms ease, color 140ms ease;\n  }\n  .deck-copy-btn:hover { transform:translateY(-1px) scale(1.03); box-shadow:0 0 18px rgba(34,211,238,0.42); }\n  .deck-copy-btn:active { transform:scale(0.94); }\n  .deck-extras {\n    display:flex; align-items:center; gap:6px; flex-wrap:wrap; font-size:11px; color:var(--muted);\n  }\n  .deck-extras:empty { display:none; }\n  .deck-mini-copy {\n    font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:11px; color:#d1d5db;\n    background:rgba(255,255,255,0.04); border:1px solid var(--line);\n    border-radius:7px; padding:2px 8px; cursor:pointer; max-width:100%;\n    overflow:hidden; text-overflow:ellipsis; white-space:nowrap;\n    transition:border-color 140ms ease, color 140ms ease, transform 160ms var(--spring);\n  }\n  .deck-mini-copy:hover { color:#ffffff; border-color:rgba(34,211,238,0.5); transform:translateY(-1px); }\n\n  .local-strip {\n    width:100%; max-width:100%; display:flex; align-items:center; justify-content:center;\n    gap:7px; flex-wrap:wrap;\n    padding:6px 4px 1px; border-top:1px solid var(--line); font-size:12px; color:var(--muted);\n  }\n  .local-strip code {\n    font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:11.5px;\n    color:var(--subtle); background:rgba(16,18,28,0.78); border:1px solid var(--line);\n    padding:3px 8px; border-radius:8px; max-width:100%;\n    overflow-x:auto; white-space:nowrap; scrollbar-width:none;\n  }\n  .local-strip code::-webkit-scrollbar { display:none; }\n  .copy-btn {\n    font:inherit; font-size:11.5px; font-weight:600; color:var(--subtle); background:rgba(18,20,30,0.82);\n    border:1px solid var(--line); border-radius:8px; padding:3px 10px; cursor:pointer; flex-shrink:0;\n    transition:transform 200ms var(--spring), color 140ms ease, border-color 140ms ease, background 140ms ease;\n  }\n  .copy-btn:hover { color:var(--fg); border-color:rgba(34,211,238,0.45); transform:translateY(-1px); }\n  .copy-btn:active { transform:scale(0.94); }\n\n  .desktop-toggle {\n    font:inherit; font-size:11.5px; font-weight:700; color:#ecfeff; flex-shrink:0;\n    background:linear-gradient(135deg, rgba(34,211,238,0.20), rgba(52,211,153,0.18));\n    border:1px solid rgba(34,211,238,0.55); border-radius:999px; padding:4px 12px;\n    cursor:pointer; display:inline-flex; align-items:center; gap:6px;\n    box-shadow:0 0 18px rgba(34,211,238,0.18);\n    transition:transform 200ms var(--spring), border-color 140ms ease, box-shadow 160ms ease, background 140ms ease;\n  }\n  .desktop-toggle:hover {\n    transform:translateY(-1px) scale(1.03);\n    border-color:rgba(103,232,249,0.9);\n    box-shadow:0 0 24px rgba(34,211,238,0.36);\n  }\n  .desktop-toggle:active { transform:scale(0.95); }\n  .desktop-toggle[aria-expanded="true"] {\n    background:linear-gradient(135deg, rgba(34,211,238,0.32), rgba(52,211,153,0.28));\n    border-color:#67e8f9;\n  }\n  .dt-dot {\n    width:6px; height:6px; border-radius:999px; background:#34d399;\n    box-shadow:0 0 8px rgba(52,211,153,0.95); flex-shrink:0;\n  }\n  .dt-chev { display:inline-block; transition:transform 160ms ease; font-size:10px; }\n  .desktop-toggle[aria-expanded="true"] .dt-chev { transform:rotate(180deg); }\n\n  .proto-links {\n    width:100%; display:flex; align-items:center; justify-content:center;\n    gap:7px; flex-wrap:wrap; font-size:11px; color:rgba(139,147,167,0.72);\n    padding:1px 4px 0;\n  }\n  .proto-links a {\n    color:rgba(165,243,252,0.78); text-decoration:none;\n    transition:color 140ms ease, text-shadow 140ms ease;\n  }\n  .proto-links a:hover { color:#ffffff; text-shadow:0 0 12px rgba(34,211,238,0.5); }\n\n  .x-credit {\n    width:100%; text-align:center; font-size:10.5px; line-height:1.45;\n    color:rgba(139,147,167,0.72); padding:1px 8px 0; position:relative; z-index:2;\n  }\n  .x-credit a {\n    color:rgba(209,213,219,0.8); text-decoration:none;\n    border-bottom:1px solid rgba(255,255,255,0.12);\n    transition:color 140ms ease, border-color 140ms ease;\n  }\n  .x-credit a:hover { color:#ffffff; border-color:rgba(34,211,238,0.55); }\n  .x-heart { color:#fb7185; text-shadow:0 0 8px rgba(251,113,133,0.45); }\n\n  /* Compact 1-line ON-CHAIN x402 PULSE 3-way sync bar + real other-players play tape */\n  body:not(.live-mode) .sync-strip, body:not(.live-mode) #shareFlexBtn { display:none; }\n  .desktop-pitch { color:var(--subtle); font-size:12px; line-height:1.4; margin:0; }\n  .sync-strip {\n    position:relative; z-index:2; flex-shrink:0; width:100%; max-width:100%;\n    border-bottom:1px solid var(--line); background:rgba(8,10,17,0.78); backdrop-filter:blur(12px);\n    display:flex; flex-direction:column;\n  }\n  .sync-bar {\n    width:100%; max-width:100%; padding:5px 16px;\n    display:flex; align-items:center; justify-content:safe center; gap:7px;\n    overflow-x:auto; scrollbar-width:none; white-space:nowrap;\n    font-size:11px; font-weight:600; font-variant-numeric:tabular-nums;\n  }\n  .sync-bar::-webkit-scrollbar { display:none; }\n  .sync-tag {\n    display:inline-flex; align-items:center; gap:5px; flex-shrink:0;\n    padding:2px 8px; border-radius:999px; letter-spacing:0.04em;\n    color:#a7f3d0; background:rgba(16,185,129,0.12); border:1px solid rgba(52,211,153,0.32);\n  }\n  .sync-pill {\n    display:inline-flex; align-items:center; gap:5px; flex-shrink:0;\n    padding:2px 8px; border-radius:999px; text-decoration:none;\n    color:#e2e8f0; background:rgba(255,255,255,0.04); border:1px solid rgba(255,255,255,0.11);\n    transition:border-color 140ms ease, color 140ms ease, background 140ms ease, transform 160ms var(--spring);\n  }\n  a.sync-pill:hover {\n    color:#ffffff; border-color:rgba(34,211,238,0.55); background:rgba(34,211,238,0.10);\n    transform:translateY(-1px);\n  }\n  .sync-pill.is-parlay {\n    color:#fde68a; background:rgba(245,158,11,0.11); border-color:rgba(245,158,11,0.36);\n  }\n  .sync-pill.is-parlay:hover {\n    color:#fef3c7; border-color:rgba(245,158,11,0.75); background:rgba(245,158,11,0.18);\n  }\n  .sync-pill.is-hx {\n    color:#ddd6fe; background:rgba(167,139,250,0.11); border-color:rgba(167,139,250,0.34);\n  }\n  .sync-pill.is-pulse {\n    color:#a5f3fc; background:rgba(34,211,238,0.11); border-color:rgba(34,211,238,0.36);\n  }\n  .sync-pill.is-tick {\n    color:#ecfeff; border-color:rgba(34,211,238,0.88);\n    background:rgba(34,211,238,0.20); box-shadow:0 0 14px rgba(34,211,238,0.38);\n  }\n  .worker-dot.is-beat {\n    transform:scale(1.48); background:#34d399; box-shadow:0 0 12px rgba(52,211,153,1);\n  }\n  .composer-aura.is-burst {\n    transform:scale(1.008);\n    box-shadow:0 0 48px rgba(34,211,238,0.48), 0 0 88px rgba(52,211,153,0.28);\n  }\n  .play-tape {\n    width:100%; max-width:100%; padding:3px 16px 5px;\n    border-top:1px solid rgba(255,255,255,0.05);\n    display:flex; align-items:center; justify-content:flex-start; gap:6px;\n    overflow-x:auto; scrollbar-width:none; white-space:nowrap;\n    font-size:10.5px; font-variant-numeric:tabular-nums;\n  }\n  .play-tape:empty { display:none; }\n  .play-tape::-webkit-scrollbar { display:none; }\n  .play-chip {\n    display:inline-flex; align-items:center; gap:5px; flex-shrink:0;\n    padding:2px 8px; border-radius:999px; text-decoration:none;\n    color:#d1d5db; background:rgba(18,21,32,0.88); border:1px solid rgba(255,255,255,0.09);\n    transition:border-color 140ms ease, color 140ms ease, background 140ms ease;\n  }\n  .play-chip:hover { color:#ffffff; border-color:rgba(34,211,238,0.48); background:rgba(34,211,238,0.09); }\n  .play-chip.is-open {\n    color:#6ee7b7; background:rgba(52,211,153,0.11); border-color:rgba(52,211,153,0.36); font-weight:700;\n  }\n  .play-chip.is-outside {\n    color:#fde68a; background:rgba(245,158,11,0.11); border-color:rgba(245,158,11,0.34); font-weight:600;\n  }\n  .play-chip.is-fresh {\n    animation:chipSlideFlash 950ms var(--spring) both;\n  }\n\n  .share-flex-btn {\n    display:inline-flex; align-items:center; gap:5px; flex-shrink:0;\n    font:inherit; font-size:10.5px; font-weight:700; letter-spacing:0.04em;\n    color:#ddd6fe; background:rgba(167,139,250,0.13);\n    border:1px solid rgba(167,139,250,0.42); border-radius:999px;\n    padding:3px 9px; cursor:pointer; white-space:nowrap;\n    transition:transform 180ms var(--spring), border-color 140ms ease, color 140ms ease, background 140ms ease;\n  }\n  .share-flex-btn:hover {\n    color:#ffffff; border-color:rgba(196,181,253,0.85); background:rgba(167,139,250,0.24);\n    transform:translateY(-1px) scale(1.03);\n  }\n  .share-flex-btn:active { transform:scale(0.94); }\n  .share-flex-btn.copied {\n    border-color:rgba(52,211,153,0.78) !important; color:#6ee7b7 !important;\n    background:rgba(52,211,153,0.2) !important;\n  }\n  .composer-meta-right {\n    display:inline-flex; align-items:center; gap:6px; flex-wrap:wrap; justify-content:flex-end; max-width:100%;\n  }\n  .receipt-3way {\n    display:inline-flex; align-items:center; gap:5px; flex-wrap:wrap;\n    font-size:11px; font-weight:600; color:#a7f3d0; font-variant-numeric:tabular-nums;\n    background:rgba(16,185,129,0.11); border:1px solid rgba(52,211,153,0.34);\n    border-radius:999px; padding:2px 9px;\n  }\n  .receipt-3way a {\n    color:#ddd6fe !important; background:none !important; border:none !important;\n    padding:0 !important; font-weight:700; text-decoration:underline;\n  }\n\n  @media (max-width: 600px) {\n    .sync-bar { justify-content:flex-start; padding:4px 10px; font-size:10px; gap:5px; }\n    .play-tape { justify-content:flex-start; padding:3px 10px 4px; font-size:10px; }\n    header { padding:0 10px; gap:8px; height:48px; }\n    .brand { font-size:13.5px; gap:6px; }\n    nav { gap:9px; }\n    nav a { font-size:12px; }\n    main { padding:0 10px 10px; }\n    #chat { padding:14px 2px 10px; }\n    .empty-mark { font-size:30px; }\n    .hero-orb-ring { width:34px; height:34px; }\n    .msg { font-size:14.5px; }\n    .md-pre { font-size:12px; padding:10px 11px; }\n    .composer-meta { justify-content:center; }\n    .zero-cap-badge, .live-worker-pill { font-size:10px; padding:2.5px 8px; }\n    .local-strip { gap:5px; font-size:11px; }\n    .local-strip code { font-size:10.5px; padding:2.5px 7px; }\n    .x-credit { font-size:10px; }\n  }\n\n  @keyframes haloSpin { to { --halo-angle: 360deg; } }\n  @keyframes shimmerText { 0% { background-position: 0% 50%; } 100% { background-position: 240% 50%; } }\n  @keyframes orbPulse { 0%, 100% { transform:scale(1); opacity:0.92; } 50% { transform:scale(1.18); opacity:1; } }\n  @keyframes orbFast { 0%, 100% { transform:scale(0.92); opacity:0.8; } 50% { transform:scale(1.28); opacity:1; } }\n  @keyframes caretBlink { 0%, 49% { opacity:1; } 50%, 100% { opacity:0.15; } }\n  @keyframes msgIn { from { opacity:0; transform:translateY(8px) scale(0.985); } to { opacity:1; transform:translateY(0) scale(1); } }\n  @keyframes chipPop { from { transform:scale(0.94); } to { transform:scale(1); } }\n  @keyframes chipSlideFlash {\n    0% { opacity:0; transform:translateX(-14px) scale(0.92); border-color:rgba(34,211,238,0.95); background:rgba(34,211,238,0.28); box-shadow:0 0 18px rgba(34,211,238,0.55); color:#ffffff; }\n    30% { opacity:1; transform:translateX(0) scale(1.03); border-color:rgba(52,211,153,0.88); background:rgba(52,211,153,0.22); box-shadow:0 0 16px rgba(52,211,153,0.45); color:#ecfeff; }\n    100% { opacity:1; transform:translateX(0) scale(1); box-shadow:none; }\n  }\n  @keyframes doneFlash {\n    0% { background:rgba(52,211,153,0.14); }\n    100% { background:transparent; }\n  }\n  @media (prefers-reduced-motion: reduce) {\n    .composer-aura, .empty-mark, .orb, .hero-orb-core, .msg, .worker-dot, .play-chip.is-fresh { animation:none !important; }\n  }\n  .pay-settings {width:100%; padding:12px; background:#101721; border-radius:14px; border:1px solid var(--line-hi); font-size:13px; color:var(--subtle)}\n  .pay-settings a {color:var(--cyan)}\n  .pay-settings input {font:inherit; background:#05080f; color:white; border:1px solid var(--line-hi); border-radius:8px; padding:8px; flex:1; min-width:0; accent-color:var(--emerald)}\n  .pay-settings button {font-weight:700; color:var(--emerald); background:none; border:none; cursor:pointer}\n  .pay-settings .key-row {display:flex; align-items:center; gap:8px; padding:6px 0}\n  .pay-settings [hidden], [data-paid] #proKeyCta, [data-paid] .sparks {display:none!important}\n  [data-connecting] #proKeyCta, [data-connecting] .sparks, [data-connecting] #shareFlexBtn {display:none!important}\n  #useKey {background:var(--emerald); color:#04111a; border-radius:8px; padding:9px 12px; white-space:nowrap}\n  #useKey:disabled {cursor:wait; opacity:.7}\n  #hostedNotice:not([hidden]) {display:flex; align-items:center; justify-content:space-between; gap:8px; padding:8px 12px; border-radius:12px; background:#241f16; font-size:13px; color:#ffe1a4}\n  #retryHosted {font:inherit; font-weight:700; padding:9px 14px; border:0; border-radius:8px; background:var(--emerald); color:#04111a}\n  #retryHosted:disabled {cursor:wait; opacity:.7}\n  button#send[aria-disabled="true"] {opacity:.35; cursor:not-allowed; box-shadow:none; transform:none}\n  #zeroCapBadge {cursor:pointer; font-family:inherit; padding:6px 10px}\n  .composer-meta-right {justify-content:center}\n  .composer-meta .live-worker-pill {background:none; border:none; color:var(--subtle); text-transform:none; font-weight:500}\n  @media(max-width:620px) {\n    .composer-meta-right {display:contents}\n    .composer-meta .live-worker-pill {order:-1; width:100%; justify-content:center; font-size:11px}\n    header nav a:nth-child(n+3), .proto-links, .x-credit, .local-strip>span {display:none}\n    .composer-meta {justify-content:center}\n  }\n</style>\n<style>.pro-key-cta{display:inline-flex;align-items:center;gap:6px;padding:5px 12px;border-radius:999px;background:linear-gradient(90deg,#10f5a0,#38bdf8);color:#04111a!important;font-weight:800;font-size:12px;letter-spacing:.02em;text-decoration:none;white-space:nowrap;box-shadow:0 0 14px rgba(16,245,160,.28);transition:transform .12s ease,filter .12s ease}.pro-key-cta:hover{transform:translateY(-1px);filter:brightness(1.06)}@media(max-width:600px){.composer-meta{flex-wrap:wrap;gap:6px}.composer-meta-right{flex-wrap:wrap;gap:6px}}</style>\n<script type="application/ld+json">{"@context":"https://schema.org","@type":"WebAPI","name":"aichat.fyi AI Gateway","url":"https://aichat.fyi","description":"Multimodal OpenAI, Anthropic, and OpenRouter AI gateway on staccs/* Qwencoin models with zero upload caps, free X-Qwencoin-Work micro-PoW, $0.0001 x402 v2 (Solana/Base/X Layer), and prepaid Stripe/USDC API keys at https://aichat.fyi/pricing.","documentation":"https://aichat.fyi/llms.txt","termsOfService":"https://aichat.fyi/.well-known/x402.json","provider":{"@type":"Organization","name":"aichat.fyi","url":"https://aichat.fyi","identifier":"did:web:aichat.fyi"},"offers":[{"@type":"Offer","name":"Free WebCrypto micro-PoW tier (up to 512 tokens)","price":"0","priceCurrency":"USD"},{"@type":"Offer","name":"x402 v2 Pay-Per-Call (Solana USDC, Base USDC, X Layer USDt0)","price":"0.0001","priceCurrency":"USD"},{"@type":"Offer","name":"Prepaid Pro API Key (Card/Link via Stripe or USDC, up to 4096 tokens, 365d TTL)","price":"1.00","priceCurrency":"USD","url":"https://aichat.fyi/pricing"}]}<\/script>\n</head>\n<body>\n<div class="bg-aurora"></div>\n<canvas id="fx"></canvas>\n<div class="drop-overlay" id="dropOverlay" aria-hidden="true">\n  <div class="drop-title">Drop images, screenshots, or code</div>\n  <div class="drop-pill">Attach to your next message</div>\n</div>\n<header>\n  <a class="brand" href="/"><span class="orb" aria-hidden="true"></span><span>aichat.fyi</span></a>\n  <nav aria-label="Primary">\n    <a href="https://huggingface.co/staccs" target="_blank" rel="noopener">Models</a>\n    <a href="/buzz">Buzz</a>\n    <a href="/rails">Rails</a>\n    <a href="/lab">Lab</a>\n    <a href="https://holosol.xyz/pulse" target="_blank" rel="noopener noreferrer">Pulse</a>\n    <a href="https://noflowers.fyi" target="_blank" rel="noopener noreferrer">No Flowers</a>\n  </nav>\n</header>\n<div class="sync-strip" aria-label="Live on-chain, x402, and Pulse sync">\n  <div class="sync-bar" id="syncBar" data-sse-state="connecting" data-sse-ticks="0" data-sse-plays="0">\n    <span class="sync-tag"><span class="cap-dot" aria-hidden="true"></span>ON-CHAIN &#183; x402 &#183; PULSE</span>\n    <span class="sync-pill" id="syncSlot">SOLANA LIVE</span>\n    <span class="sync-pill" id="syncNav">toroSOL LIVE</span>\n    <a class="sync-pill" id="syncX402" href="https://aichat.fyi/.well-known/x402.json" target="_blank" rel="noopener">x402 $0.0001 &#183; SOL+BASE+XLAYER</a>\n    <a class="sync-pill is-parlay" id="syncParlay" href="https://starswar.holosol.xyz" target="_blank" rel="noopener noreferrer">PARLAY &#183; STARS WAR</a>\n    <a class="sync-pill is-hx" id="syncHx402" href="https://holosol.xyz/api/x402/t22/CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D" target="_blank" rel="noopener noreferrer">HX402 TERMS</a>\n    <a class="sync-pill is-pulse" id="syncPulse" href="https://holosol.xyz/pulse" target="_blank" rel="noopener noreferrer"><span class="worker-dot" id="syncPulseDot" aria-hidden="true"></span><span id="syncPulseText">LIVE SSE</span></a>\n  </div>\n  <div class="play-tape" id="playTape" aria-label="Live other players tape"></div>\n</div>\n<main>\n  <div id="chat" class="is-empty">\n    <div class="hero-mark" id="emptyMark">\n      <div class="hero-orb-ring"><div class="hero-orb-core"></div></div>\n      <h1 class="empty-mark">aichat.fyi</h1>\n    </div>\n    <div id="log" role="log" aria-live="polite"></div>\n  </div>\n  <div class="dock">\n    <div class="sparks" id="sparks">\n      <button type="button" class="spark-chip" data-prompt="Write a fast, clean Python async worker pool in 25 lines."><span class="spark-dot" style="background:#22d3ee;box-shadow:0 0 8px #22d3ee;"></span>Write code</button>\n      <button type="button" class="spark-chip" data-prompt="Audit a Bitcoin BIP-340 Schnorr signature verifier for subtle edge cases in 5 bullets."><span class="spark-dot" style="background:#a78bfa;box-shadow:0 0 8px #a78bfa;"></span>Audit logic</button>\n      <button type="button" class="spark-chip" data-prompt="Explain zero-knowledge SNARKs in 3 crisp sentences."><span class="spark-dot" style="background:#34d399;box-shadow:0 0 8px #34d399;"></span>Explain fast</button>\n    </div>\n    <div class="composer-meta">\n      <button type="button" class="zero-cap-badge" id="zeroCapBadge" title="Set your reply limit or connect a Holosol key" aria-expanded="false" aria-controls="paySettings">Free \xB7 512 tokens \u25BE</button>\n      <div class="composer-meta-right">\n        <span class="live-worker-pill" id="liveWorkerPill"><span class="worker-dot is-warm" id="workerDot" aria-hidden="true"></span><span id="liveWorkerText" aria-live="polite">Checking availability</span></span>\n        <a class="pro-key-cta" id="proKeyCta" href="/pricing">RPC + chat key \xB7 $1</a>\n        <button type="button" class="share-flex-btn" id="shareFlexBtn" title="Copy live flex card link">SHARE FLEX</button>\n      </div>\n    </div>\n    <section class="pay-settings" id="paySettings" aria-label="Reply limit and payment" hidden>\n      <div id="keyEntry">\n        <label for="chatKey">Paste your Holosol API key \xB7 2 credits per reply</label>\n        <div class="key-row">\n          <input id="chatKey" type="password" placeholder="hs_\u2026" aria-describedby="keyInfo" autocomplete="off" spellcheck="false" autocapitalize="off">\n          <button type="button" id="useKey">Check key</button>\n        </div>\n        <span id="keyInfo" role="status">This tab only. Checking is free. Trial keys keep the free limit.</span>\n      </div>\n      <div id="keyControls" hidden>\n        <div class="key-row">\n          <label for="budget">Limit</label><input type="range" id="budget" min="512" max="4096" step="512" value="2048">\n          <button type="button" id="clearKey">Use free</button>\n        </div>\n        <span id="balanceText" role="status"></span> \xB7 Longer text continues in 512-token steps\n      </div>\n    </section>\n    <div id="hostedNotice" hidden>\n      <span id="hostedStatus" role="status"></span>\n      <button type="button" id="retryHosted" aria-label="Retry hosted availability">Retry</button>\n    </div>\n    <div class="composer-aura" id="composerAura">\n      <div class="composer-box">\n        <div id="communityBanner" role="status" hidden>Community on \xB7 Other operators may see messages and files sent in this mode.</div>\n        <div class="attach-tray" id="attachTray" aria-live="polite"></div>\n        <textarea id="prompt" rows="1" placeholder="Message aichat.fyi or paste screenshot" autofocus></textarea>\n        <div class="composer-foot">\n          <div class="foot-left">\n            <input type="file" id="fileInput" multiple hidden />\n            <button type="button" class="attach-btn" id="attachBtn" title="Attach images, screenshots, or files" aria-label="Attach files">+</button>\n            <button type="button" class="auto-pill" id="modelToggle" aria-expanded="false">Auto &#9662;</button>\n            <div class="model-pop" id="modelPop">\n              <select id="model" aria-label="Model"><option value="auto">Auto</option></select>\n              <label class="community-pick"><input type="checkbox" id="community" autocomplete="off" aria-describedby="communityNote" /> Allow community GPUs</label>\n              <small class="community-note" id="communityNote">Independent operators can read messages and files. Separate history for this tab.</small>\n              <small class="community-note" id="communityState" role="status"></small>\n              <a class="community-note" href="/gpu" target="_blank" rel="noopener">Share your GPU \u2197</a>\n            </div>\n            <span id="status"></span>\n          </div>\n          <button type="button" id="send" aria-label="Send">&#8593;</button>\n        </div>\n      </div>\n    </div>\n    <section class="desktop-deck" id="desktopDeck" aria-label="Desktop Proxy and API">\n      <p class="desktop-pitch">Connect your desktop apps with one command. Auto prefers a local model, then a live hosted model. For other providers, bring your own key. Provider charges apply.</p>\n      <div class="deck-head">\n        <div class="deck-tabs" role="tablist" aria-label="Desktop API targets">\n          <button type="button" class="deck-tab is-active" role="tab" aria-selected="true" data-tab="proxy">Localhost Proxy</button>\n          <button type="button" class="deck-tab" role="tab" aria-selected="false" data-tab="claude">Claude Code</button>\n          <button type="button" class="deck-tab" role="tab" aria-selected="false" data-tab="cursor">Cursor / Cline / Open WebUI</button>\n          <button type="button" class="deck-tab" role="tab" aria-selected="false" data-tab="openrouter">OpenRouter</button>\n          <button type="button" class="deck-tab" role="tab" aria-selected="false" data-tab="ollama">Ollama</button>\n        </div>\n        <button type="button" class="deck-close" id="deckClose" aria-label="Close Desktop Proxy panel">&#215;</button>\n      </div>\n      <div class="deck-specs" id="deckSpecs"></div>\n      <div class="deck-cmd-row">\n        <code id="deckCmd" title="Click to copy">curl -fsSL https://aichat.fyi/proxy.mjs | node --input-type=module -</code>\n        <button type="button" class="deck-copy-btn" id="deckCopyBtn">Copy</button>\n      </div>\n      <div class="deck-extras" id="deckExtras"></div>\n    </section>\n    <div class="local-strip">\n      <span>Run locally ($0):</span>\n      <code id="runShCmd">curl -fsSL https://aichat.fyi/run.sh | sh</code>\n      <button type="button" class="copy-btn" id="copyRunSh">Copy</button>\n      <button type="button" class="desktop-toggle" id="desktopToggle" aria-expanded="false" aria-controls="desktopDeck"><span class="dt-dot" aria-hidden="true"></span>Desktop Proxy &amp; API <span class="dt-chev" aria-hidden="true">&#9662;</span></button>\n    </div>\n    <div class="proto-links" aria-label="Discovery and specs"><a href="https://aichat.fyi/gpu" target="_blank" rel="noopener">Share your GPU</a><span aria-hidden="true">&#183;</span><a href="https://aichat.fyi/openapi.json" target="_blank" rel="noopener">OpenAPI</a><span aria-hidden="true">&#183;</span><a href="https://aichat.fyi/.well-known/x402.json" target="_blank" rel="noopener">x402.json</a><span aria-hidden="true">&#183;</span><a href="https://aichat.fyi/.well-known/agent-card.json" target="_blank" rel="noopener">Agent Card</a><span aria-hidden="true">&#183;</span><a href="https://aichat.fyi/llms.txt" target="_blank" rel="noopener">llms.txt</a><span aria-hidden="true">&#183;</span><a href="https://holosol.xyz/pulse" target="_blank" rel="noopener noreferrer">Holosol Pulse</a></div>\n    <footer class="x-credit">Made with <span class="x-heart" title="love">&#9829;</span> by <a href="https://x.com/staccoverflow" target="_blank" rel="noopener noreferrer">x.com/staccoverflow</a>. Inspired by the <a href="https://stateofintent.github.io/epistemic-happ/" target="_blank" rel="noopener noreferrer">Epistemic Resonance hApp</a> (<a href="https://github.com/StateofIntent/epistemic-happ" target="_blank" rel="noopener noreferrer">code</a>, <a href="https://stateofintent.github.io/epistemic-happ/" target="_blank" rel="noopener noreferrer">app</a>, <a href="https://stateofintent.github.io/specification-map/" target="_blank" rel="noopener noreferrer">biology</a>) and by <a href="https://ipipublishing.org/index.php/ipil/article/view/177" target="_blank" rel="noopener noreferrer">Bryce Weiner&#39;s holography papers</a>. Powered by <a href="https://bitcoin.org/" target="_blank" rel="noopener noreferrer">Bitcoin</a>.</footer>\n  </div>\n</main>\n<script>\nconst liveMode = new URLSearchParams(location.search).get("live") === "1";\ndocument.body.classList.toggle("live-mode", liveMode);\nconst PUBLIC_BASE = "https://aichat.fyi";\nconst DESKTOP_TABS = {\n  proxy: {\n    specs: ["OpenAI", "Anthropic", "OpenRouter", "Ollama", "http://127.0.0.1:4141"],\n    cmd: "curl -fsSL https://aichat.fyi/proxy.mjs | node --input-type=module -",\n    extras: [],\n  },\n  claude: {\n    specs: ["Start the proxy first", "Anthropic /v1/messages", "aichat/auto"],\n    cmd: "ANTHROPIC_BASE_URL=http://127.0.0.1:4141 ANTHROPIC_API_KEY=aichat claude --model aichat/auto",\n    extras: [],\n  },\n  cursor: {\n    specs: ["Start the proxy first", "OpenAI /v1", "aichat/auto"],\n    cmd: "http://127.0.0.1:4141/v1",\n    extras: [\n      { label: "Hosted:", value: PUBLIC_BASE + "/v1" },\n    ],\n  },\n  openrouter: {\n    specs: ["Start the proxy first", "OpenRouter API", "BYOK optional"],\n    cmd: "http://127.0.0.1:4141/api/v1",\n    extras: [\n      { label: "Model:", value: "aichat/auto" },\n    ],\n  },\n  ollama: {\n    specs: ["Ollama /api/tags + /api/chat", "Port 4141 or 11434"],\n    cmd: "curl -fsSL https://aichat.fyi/proxy.mjs | node --input-type=module - --ollama-port 11434",\n    extras: [\n      { label: "Host:", value: "http://127.0.0.1:4141" },\n    ],\n  },\n};\n\nconst sel = document.getElementById("model");\nconst toggleBtn = document.getElementById("modelToggle");\nconst pop = document.getElementById("modelPop");\nconst chat = document.getElementById("chat");\nconst logEl = document.getElementById("log");\nconst emptyMark = document.getElementById("emptyMark");\nconst sparksEl = document.getElementById("sparks");\nconst auraEl = document.getElementById("composerAura");\nconst promptEl = document.getElementById("prompt");\nconst statusEl = document.getElementById("status");\nconst sendBtn = document.getElementById("send");\nconst copyRunBtn = document.getElementById("copyRunSh");\nconst attachBtn = document.getElementById("attachBtn");\nconst fileInput = document.getElementById("fileInput");\nconst attachTray = document.getElementById("attachTray");\nconst workerDot = document.getElementById("workerDot");\nconst liveWorkerText = document.getElementById("liveWorkerText");\nconst desktopToggle = document.getElementById("desktopToggle");\nconst desktopDeck = document.getElementById("desktopDeck");\nconst deckClose = document.getElementById("deckClose");\nconst deckSpecs = document.getElementById("deckSpecs");\nconst deckCmd = document.getElementById("deckCmd");\nconst deckCopyBtn = document.getElementById("deckCopyBtn");\nconst deckExtras = document.getElementById("deckExtras");\nconst syncBarEl = document.getElementById("syncBar");\nconst syncSlotEl = document.getElementById("syncSlot");\nconst syncNavEl = document.getElementById("syncNav");\nconst syncX402El = document.getElementById("syncX402");\nconst syncParlayEl = document.getElementById("syncParlay");\nconst syncHx402El = document.getElementById("syncHx402");\nconst syncPulseDotEl = document.getElementById("syncPulseDot");\nconst syncPulseTextEl = document.getElementById("syncPulseText");\nconst playTapeEl = document.getElementById("playTape");\nconst shareFlexBtn = document.getElementById("shareFlexBtn");\nconst communityEl = document.getElementById("community");\nconst communityState = document.getElementById("communityState");\nconst communityBanner = document.getElementById("communityBanner");\ncommunityEl.checked = false;\nconst privateHistory = [], communityHistory = [];\nconst pendingAttachments = [];\nlet nextAttId = 1;\n\n// 60fps Interactive Obsidian Constellation Canvas (respects prefers-reduced-motion)\nconst fx = (() => {\n  const canvas = document.getElementById("fx");\n  const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;\n  const ctx = canvas && canvas.getContext ? canvas.getContext("2d") : null;\n  if (!ctx) return { shock: () => {}, sparkle: () => {}, tokenPulse: () => {}, setMode: () => {} };\n\n  const COLORS = ["#22d3ee", "#a78bfa", "#f59e0b", "#34d399"];\n  let w = 0, h = 0, dpr = 1;\n  let mode = "idle";\n  let mx = 0.5, my = 0.5, tx = 0.5, ty = 0.5;\n  const nodes = [];\n  const sparks = [];\n  const rings = [];\n\n  function resize() {\n    dpr = Math.min(2, window.devicePixelRatio || 1);\n    w = window.innerWidth;\n    h = window.innerHeight;\n    canvas.width = Math.floor(w * dpr);\n    canvas.height = Math.floor(h * dpr);\n    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);\n  }\n  resize();\n  window.addEventListener("resize", resize);\n  window.addEventListener("pointermove", (e) => {\n    tx = e.clientX / Math.max(1, w);\n    ty = e.clientY / Math.max(1, h);\n  }, { passive: true });\n\n  const count = Math.min(76, Math.max(40, Math.floor((w * h) / 21000)));\n  for (let i = 0; i < count; i++) {\n    nodes.push({\n      x: Math.random() * w,\n      y: Math.random() * h,\n      vx: (Math.random() - 0.5) * 0.34,\n      vy: (Math.random() - 0.5) * 0.34,\n      r: 1.1 + Math.random() * 1.6,\n      c: COLORS[i % COLORS.length],\n      phase: Math.random() * Math.PI * 2,\n    });\n  }\n\n  function spawnBurst(x, y, n, colorHex, speedScale) {\n    if (reduced) return;\n    for (let i = 0; i < n; i++) {\n      const ang = (Math.PI * 2 * i) / n + (Math.random() - 0.5) * 0.45;\n      const spd = (1.6 + Math.random() * 3.8) * (speedScale || 1);\n      sparks.push({\n        x, y,\n        vx: Math.cos(ang) * spd,\n        vy: Math.sin(ang) * spd,\n        life: 1,\n        decay: 0.02 + Math.random() * 0.022,\n        r: 1.4 + Math.random() * 2.1,\n        c: colorHex || COLORS[i % COLORS.length],\n      });\n    }\n  }\n\n  function shock(x, y, colorHex) {\n    if (reduced) return;\n    rings.push({ x, y, r: 10, maxR: Math.max(w, h) * 0.38, life: 1, c: colorHex || "#22d3ee" });\n    spawnBurst(x, y, 26, colorHex, 1.15);\n  }\n\n  function sparkle(x, y, colorHex) {\n    if (reduced) return;\n    rings.push({ x, y, r: 4, maxR: 72, life: 0.9, c: colorHex || "#34d399" });\n    spawnBurst(x, y, 14, colorHex || "#34d399", 0.72);\n  }\n\n  function tokenPulse() {\n    if (reduced) return;\n    const cx = w * (0.42 + Math.random() * 0.16);\n    const cy = h * (0.34 + Math.random() * 0.22);\n    spawnBurst(cx, cy, 3, Math.random() > 0.5 ? "#22d3ee" : "#34d399", 0.52);\n  }\n\n  function drawFrame(t) {\n    ctx.clearRect(0, 0, w, h);\n    mx += (tx - mx) * 0.045;\n    my += (ty - my) * 0.045;\n    const px = (mx - 0.5) * 26;\n    const py = (my - 0.5) * 26;\n    const speedMult = mode === "pow" ? 2.9 : mode === "stream" ? 1.75 : 1.0;\n\n    for (let i = 0; i < nodes.length; i++) {\n      const p = nodes[i];\n      if (!reduced) {\n        p.x += p.vx * speedMult;\n        p.y += p.vy * speedMult;\n        if (p.x < -30) p.x = w + 30;\n        if (p.x > w + 30) p.x = -30;\n        if (p.y < -30) p.y = h + 30;\n        if (p.y > h + 30) p.y = -30;\n      }\n      const sx = p.x + px * (0.35 + (i % 5) * 0.14);\n      const sy = p.y + py * (0.35 + (i % 5) * 0.14);\n      p._sx = sx;\n      p._sy = sy;\n\n      const tw = 0.48 + 0.42 * Math.sin(t * (mode === "pow" ? 0.008 : 0.0018) + p.phase);\n      ctx.globalAlpha = tw * (mode === "pow" ? 0.92 : 0.65);\n      ctx.fillStyle = p.c;\n      ctx.beginPath();\n      ctx.arc(sx, sy, p.r, 0, Math.PI * 2);\n      ctx.fill();\n    }\n\n    const maxDist = 132;\n    ctx.lineWidth = 0.7;\n    for (let i = 0; i < nodes.length; i++) {\n      const a = nodes[i];\n      for (let j = i + 1; j < nodes.length; j++) {\n        const b = nodes[j];\n        const dx = a._sx - b._sx;\n        const dy = a._sy - b._sy;\n        const d2 = dx * dx + dy * dy;\n        if (d2 < maxDist * maxDist) {\n          const alpha = (1 - Math.sqrt(d2) / maxDist) * (mode === "pow" ? 0.22 : 0.11);\n          ctx.globalAlpha = alpha;\n          ctx.strokeStyle = a.c;\n          ctx.beginPath();\n          ctx.moveTo(a._sx, a._sy);\n          ctx.lineTo(b._sx, b._sy);\n          ctx.stroke();\n        }\n      }\n    }\n\n    for (let i = rings.length - 1; i >= 0; i--) {\n      const rg = rings[i];\n      rg.r += (rg.maxR - rg.r) * 0.095 + 2.2;\n      rg.life -= 0.026;\n      if (rg.life <= 0) { rings.splice(i, 1); continue; }\n      ctx.globalAlpha = rg.life * 0.42;\n      ctx.strokeStyle = rg.c;\n      ctx.lineWidth = 1.6;\n      ctx.beginPath();\n      ctx.arc(rg.x, rg.y, rg.r, 0, Math.PI * 2);\n      ctx.stroke();\n    }\n\n    for (let i = sparks.length - 1; i >= 0; i--) {\n      const sp = sparks[i];\n      sp.x += sp.vx;\n      sp.y += sp.vy;\n      sp.vx *= 0.96;\n      sp.vy *= 0.96;\n      sp.life -= sp.decay;\n      if (sp.life <= 0) { sparks.splice(i, 1); continue; }\n      ctx.globalAlpha = sp.life * 0.92;\n      ctx.fillStyle = sp.c;\n      ctx.beginPath();\n      ctx.arc(sp.x, sp.y, sp.r * sp.life, 0, Math.PI * 2);\n      ctx.fill();\n    }\n    ctx.globalAlpha = 1;\n    if (!reduced) requestAnimationFrame(drawFrame);\n  }\n  if (reduced) drawFrame(0);\n  else requestAnimationFrame(drawFrame);\n\n  return {\n    shock,\n    sparkle,\n    tokenPulse,\n    setMode: (m) => { mode = m; },\n  };\n})();\n\nlet liveModels = [];\nlet fastModel = "";\nlet fastHistory = true;\nlet catalogRequest = null;\nlet catalogVersion = 0;\nlet catalogKnown = false;\nlet lastCheck = 0;\nfunction activeModel() {\n  return sel.value === "auto"\n    ? liveModels.find(m => m.recommended) || liveModels[0]\n    : liveModels.find(m => m.id === sel.value);\n}\nfunction refreshModels() {\n  if (catalogRequest) return catalogRequest;\n  const controller = new AbortController();\n  const timer = setTimeout(() => controller.abort(), 6000);\n  const optedIn = communityEl.checked;\n  const version = ++catalogVersion;\n  // An empty live-only list cannot distinguish an offline pool from an unreadable snapshot.\n  catalogRequest = fetch(optedIn ? "/v1/catalog?community=1" : "/v1/catalog", { cache: "no-store", signal: controller.signal })\n    .then(async r => {\n      if (!r.ok) throw new Error("Model list unavailable");\n      const { data, community, free_auto } = await r.json();\n      if (version !== catalogVersion) return;\n      fastModel = !optedIn && free_auto?.provider === "Cloudflare Workers AI" ? free_auto.model : "";\n      if (optedIn && community !== true) throw new Error("Community unavailable");\n      if (!Array.isArray(data)) throw new Error("Invalid model list");\n      liveModels = data.filter(m => m && typeof m.id === "string" && m.id.trim() &&\n        !/^(?:(?:aichat|openrouter)\\/)?auto$/i.test(m.id) && m.available !== false &&\n        Number.isSafeInteger(Number(m.live_workers)) && Number(m.live_workers) > 0);\n      catalogKnown = data.length > 0 && !data.some(m => !m || m.availability === "unknown");\n    })\n    .catch(() => { if (version === catalogVersion) { liveModels = []; fastModel = ""; catalogKnown = false; } })\n    .finally(() => {\n      clearTimeout(timer);\n      if (version !== catalogVersion) return;\n      catalogRequest = null;\n      const extra = liveModels.filter(m => Number(m.community_workers) > 0).length;\n      communityState.textContent = !optedIn ? "" : !catalogKnown ? "Community unavailable. Switch off to continue."\n        : extra ? extra + (extra === 1 ? " model" : " models") + " with community capacity"\n        : "No community workers ready";\n      lastCheck = Date.now();\n      const prior = sel.value;\n      sel.replaceChildren(new Option("Auto", "auto"), ...liveModels.map(m => new Option(m.id + (m.community_workers > 0 && optedIn ? " \xB7 community" : ""), m.id)));\n      if (liveModels.some(m => m.id === prior)) sel.value = prior;\n      updateLiveWorkerPill();\n    });\n  return catalogRequest;\n}\n\nfunction shortName(id) {\n  const tail = String(id || "").split("/").pop() || "Auto";\n  return tail.replace(/-GGUF$/i, "").replace(/-Qwencoin$/i, "").slice(0, 20);\n}\n\nconst reducedMotion = Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);\nconst loopState = {\n  slot: 0,\n  toroSolNavSol: 0,\n  hx402Mint: "CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D",\n  priceUsd: "$0.0001",\n  railsLabel: "BASE+SOL",\n  live402PerHr: 0,\n  originsCount: 14,\n  settledExt: null,\n  pulseOnline: false,\n  sseConnected: false,\n  sseTicks: 0,\n  ssePlays: 0,\n};\nconst odo = {\n  dispSlot: 0, startSlot: 0, targetSlot: 0,\n  dispNav: 0, startNav: 0, targetNav: 0,\n  disp402: 0, start402: 0, target402: 0,\n  t0: 0, dur: 360, rafId: 0,\n};\nlet livePlayItems = [];\nlet pulseES = null;\nlet tickFlashTimer = 0;\n\nfunction formatInt(n) {\n  const v = Math.floor(Number(n || 0));\n  return v > 0 ? v.toLocaleString("en-US") : "";\n}\nfunction formatAgo(sec) {\n  const s = Math.max(0, Math.floor(Number(sec || 0)));\n  if (s < 60) return `${s}s ago`;\n  if (s < 3600) return `${Math.floor(s / 60)}m ago`;\n  return `${Math.floor(s / 3600)}h ago`;\n}\nfunction normalizePriceUsd(raw) {\n  if (typeof raw === "string" && raw.trim()) return raw.trim().startsWith("$") ? raw.trim() : `$${raw.trim()}`;\n  const num = Number(raw);\n  if (Number.isFinite(num) && num > 0) return `$${num < 0.01 ? num.toFixed(4) : num.toFixed(2)}`;\n  return "$0.0001";\n}\nfunction paintSyncDigits(slotVal, navVal, rateVal) {\n  if (slotVal > 0 && syncSlotEl) {\n    const nextTxt = `SLOT ${formatInt(Math.round(slotVal))}`;\n    if (syncSlotEl.textContent !== nextTxt) syncSlotEl.textContent = nextTxt;\n  }\n  if (navVal > 0 && syncNavEl) {\n    const nextNav = `toroSOL ${Number(navVal).toFixed(4)} SOL`;\n    if (syncNavEl.textContent !== nextNav) syncNavEl.textContent = nextNav;\n  }\n  if (syncX402El) {\n    const ratePart = rateVal > 0 ? ` \\u00b7 ${formatInt(Math.round(rateVal))}/hr` : "";\n    const nextX4 = `x402 ${loopState.priceUsd} \\u00b7 ${loopState.railsLabel}${ratePart}`;\n    if (syncX402El.textContent !== nextX4) syncX402El.textContent = nextX4;\n  }\n}\nfunction stepOdometer(now) {\n  const p = Math.min(1, (now - odo.t0) / odo.dur);\n  const ease = 1 - Math.pow(1 - p, 3);\n  odo.dispSlot = odo.startSlot + (odo.targetSlot - odo.startSlot) * ease;\n  odo.dispNav = odo.startNav + (odo.targetNav - odo.startNav) * ease;\n  odo.disp402 = odo.start402 + (odo.target402 - odo.start402) * ease;\n  paintSyncDigits(odo.dispSlot, odo.dispNav, odo.disp402);\n  if (p < 1) {\n    odo.rafId = requestAnimationFrame(stepOdometer);\n  } else {\n    odo.dispSlot = odo.targetSlot;\n    odo.dispNav = odo.targetNav;\n    odo.disp402 = odo.target402;\n    odo.rafId = 0;\n    paintSyncDigits(odo.dispSlot, odo.dispNav, odo.disp402);\n  }\n}\nfunction rollOdometer(newSlot, newNav, newRate) {\n  const s = Number(newSlot || 0) > 0 ? Number(newSlot) : odo.targetSlot;\n  const nv = Number(newNav || 0) > 0 ? Number(newNav) : odo.targetNav;\n  const rt = Number(newRate || 0) > 0 ? Number(newRate) : odo.target402;\n  const firstPaint = (s > 0 && odo.dispSlot === 0) || (nv > 0 && odo.dispNav === 0);\n  if (reducedMotion || firstPaint) {\n    if (odo.rafId) { cancelAnimationFrame(odo.rafId); odo.rafId = 0; }\n    odo.dispSlot = odo.startSlot = odo.targetSlot = s;\n    odo.dispNav = odo.startNav = odo.targetNav = nv;\n    odo.disp402 = odo.start402 = odo.target402 = rt;\n    paintSyncDigits(s, nv, rt);\n    return;\n  }\n  if (s === odo.targetSlot && nv === odo.targetNav && rt === odo.target402) return;\n  odo.startSlot = odo.dispSlot || s;\n  odo.startNav = odo.dispNav || nv;\n  odo.start402 = odo.disp402 || rt;\n  odo.targetSlot = s;\n  odo.targetNav = nv;\n  odo.target402 = rt;\n  odo.t0 = performance.now();\n  if (!odo.rafId) odo.rafId = requestAnimationFrame(stepOdometer);\n}\nfunction pulseTickFeedback() {\n  if (syncSlotEl) syncSlotEl.classList.add("is-tick");\n  if (syncPulseDotEl) syncPulseDotEl.classList.add("is-beat");\n  if (tickFlashTimer) clearTimeout(tickFlashTimer);\n  tickFlashTimer = setTimeout(() => {\n    if (syncSlotEl) syncSlotEl.classList.remove("is-tick");\n    if (syncPulseDotEl) syncPulseDotEl.classList.remove("is-beat");\n  }, 220);\n}\nfunction renderSyncBar() {\n  rollOdometer(loopState.slot, loopState.toroSolNavSol, loopState.live402PerHr);\n  if (syncHx402El && loopState.hx402Mint) {\n    syncHx402El.href = `https://holosol.xyz/api/x402/t22/${encodeURIComponent(loopState.hx402Mint)}`;\n  }\n  if (syncPulseTextEl) {\n    const cnt = Number(loopState.originsCount || 14);\n    if (loopState.sseConnected && loopState.sseTicks > 0) {\n      syncPulseTextEl.textContent = `LIVE SSE \\u00b7 ${cnt}/${cnt} \\u00b7 500ms`;\n    } else if (loopState.sseConnected) {\n      syncPulseTextEl.textContent = `LIVE SSE \\u00b7 ${cnt}/${cnt}`;\n    } else {\n      syncPulseTextEl.textContent = cnt > 0 ? `PULSE LIVE \\u00b7 ${cnt}/${cnt}` : "PULSE LIVE";\n    }\n  }\n  if (syncBarEl) {\n    syncBarEl.setAttribute("data-sse-state", loopState.sseConnected ? "live" : "http");\n    syncBarEl.setAttribute("data-sse-ticks", String(loopState.sseTicks));\n    syncBarEl.setAttribute("data-sse-plays", String(loopState.ssePlays));\n  }\n}\nfunction normalizePlayItem(raw) {\n  if (!raw || typeof raw !== "object") return null;\n  const badge = String(raw.badge || "").trim();\n  const player = String(raw.player || raw.label || raw.signerShort || raw.source || "PLAYER").trim();\n  const who = badge && badge.toLowerCase() !== player.toLowerCase() ? `${badge} ${player}` : player;\n  const origClean = String(raw.origin || "").replace(/^https?:\\/\\//, "").replace(/\\/.*$/, "").trim();\n  const game = String(raw.game || raw.programName || origClean || "FLEET").trim();\n  const rawAmt = raw.amount ? String(raw.amount).trim() : "";\n  const evNum = Number(raw.evBps || 0);\n  const cleanAmt = rawAmt && rawAmt !== "+0 bps" && rawAmt !== "0 bps"\n    ? rawAmt\n    : (evNum > 0 ? `+${Math.round(evNum)}bps` : String(raw.action || raw.kind || "LIVE").replace(/_/g, " ").trim());\n  let agoSec = raw.agoSec;\n  if ((agoSec === undefined || agoSec === null) && raw.ts) {\n    const tsMs = typeof raw.ts === "number" ? raw.ts : Date.parse(String(raw.ts));\n    if (Number.isFinite(tsMs)) agoSec = Math.max(0, Math.floor((Date.now() - tsMs) / 1000));\n  }\n  const ago = agoSec !== undefined && agoSec !== null ? formatAgo(agoSec) : "0s ago";\n  const parts = [who, game, cleanAmt, ago].filter(Boolean);\n  const sig = String(raw.txSig || raw.sig || "").trim();\n  const orig = String(raw.origin || raw.solscanUrl || "").trim();\n  const href = sig.length > 32\n    ? `https://solscan.io/tx/${encodeURIComponent(sig)}`\n    : (orig.startsWith("http") ? orig : (orig ? `https://${orig}` : "https://holosol.xyz/pulse"));\n  const isOut = String(raw.source || "").toLowerCase() === "outside" || /outside/i.test(player);\n  const key = sig.length > 16 ? sig : (raw.id ? `id:${raw.id}` : `${who}|${game}|${cleanAmt}|${raw.slot || ""}`);\n  return { key, cls: isOut ? "play-chip is-outside" : "play-chip", href, text: parts.join(" \\u00b7 ") };\n}\nfunction renderPlayTapeDOM(freshKey) {\n  if (!playTapeEl) return;\n  const rows = [];\n  if (loopState.settledExt === 0) {\n    rows.push({\n      key: "__open__",\n      cls: "play-chip is-open",\n      href: "https://holosol.xyz/x402/claim",\n      text: "OUTSIDE #1 OPEN \\u00b7 CLAIM",\n    });\n  }\n  for (const it of livePlayItems.slice(0, 9)) rows.push(it);\n  while (playTapeEl.firstChild) playTapeEl.removeChild(playTapeEl.firstChild);\n  for (const it of rows) {\n    const a = document.createElement("a");\n    a.className = it.cls + (freshKey && it.key === freshKey ? " is-fresh" : "");\n    a.href = isSafeHref(it.href) || "https://holosol.xyz/pulse";\n    a.target = "_blank";\n    a.rel = "noopener noreferrer";\n    a.textContent = it.text;\n    playTapeEl.appendChild(a);\n  }\n}\nfunction renderPlayTape(plays, events) {\n  const list = Array.isArray(plays) && plays.length ? plays : (Array.isArray(events) ? events : []);\n  const next = [];\n  const seen = new Set();\n  for (const raw of list) {\n    const item = normalizePlayItem(raw);\n    if (!item || seen.has(item.key)) continue;\n    seen.add(item.key);\n    next.push(item);\n    if (next.length >= 9) break;\n  }\n  if (next.length) {\n    livePlayItems = next;\n  }\n  renderPlayTapeDOM("");\n}\nfunction prependLivePlay(raw, animate) {\n  const item = normalizePlayItem(raw);\n  if (!item) return;\n  const existed = livePlayItems.some(x => x.key === item.key);\n  livePlayItems = [item, ...livePlayItems.filter(x => x.key !== item.key)].slice(0, 9);\n  if (!existed) {\n    loopState.ssePlays++;\n    if (syncBarEl) syncBarEl.setAttribute("data-sse-plays", String(loopState.ssePlays));\n  }\n  renderPlayTapeDOM(animate ? item.key : "");\n  if (animate && playTapeEl) {\n    const r = playTapeEl.getBoundingClientRect();\n    fx.sparkle(Math.max(40, r.left + 84), r.top + r.height / 2, "#22d3ee");\n  }\n}\nfunction applyParlayFromOrigins(origins) {\n  if (!syncParlayEl || !Array.isArray(origins) || !origins.length) return;\n  const siblings = origins.filter(o => o && o.url && !String(o.url).includes("aichat.fyi"));\n  if (!siblings.length) return;\n  siblings.sort((a, b) => Number(b.evBps || 0) - Number(a.evBps || 0));\n  const best = siblings[0];\n  const safeUrl = isSafeHref(best.url);\n  if (!safeUrl) return;\n  const label = String(best.id || best.name || safeUrl.replace(/^https?:\\/\\//, "")).replace(/[-_]/g, " ").toUpperCase().slice(0, 14);\n  const ev = Number(best.evBps || 0);\n  syncParlayEl.href = safeUrl;\n  syncParlayEl.textContent = ev > 0 ? `PARLAY \\u00b7 ${label} +${Math.round(ev)}bps` : `PARLAY \\u00b7 ${label}`;\n}\nfunction applyLoopPayload(data) {\n  if (!data || typeof data !== "object") return;\n  const fb = data.feedbackLoop || data.threeWaySync || data;\n  const onchain = fb.onchain || data;\n  const x4 = fb.x402 || data.x402 || data;\n  const ui = fb.ui || {};\n  const navHistLast = Array.isArray(data.toroSolNavHistory) && data.toroSolNavHistory.length\n    ? data.toroSolNavHistory[data.toroSolNavHistory.length - 1]\n    : null;\n  const candSlot = Number(onchain.slot || data.slot || (navHistLast && navHistLast.slot) || 0);\n  const candNav = Number(onchain.toroSolNavSol || data.toroSolNavSol || (navHistLast && navHistLast.navSol) || 0);\n  const cand402 = Number(\n    x4.live402PerHr || x4.challenges402PerHr || data.live402PerHr ||\n    (data.honestPmf && data.honestPmf.challenged402PerHr) || 0\n  );\n  if (candSlot > 0) loopState.slot = Math.max(loopState.slot, candSlot);\n  if (candNav > 0) loopState.toroSolNavSol = candNav;\n  if (onchain.hx402Mint || data.hx402Mint) loopState.hx402Mint = String(onchain.hx402Mint || data.hx402Mint);\n  loopState.priceUsd = "$0.0001";\n  if (Array.isArray(x4.rails) && x4.rails.length) {\n    const hasBase = x4.rails.some(r => /base|8453|evm/i.test(String(r)));\n    const hasSol = x4.rails.some(r => /sol/i.test(String(r)));\n    if (hasBase && hasSol) loopState.railsLabel = "BASE+SOL";\n  }\n  if (cand402 > 0) loopState.live402PerHr = cand402;\n  const candCount = Number(data.syncCount || data.originsCount || fb.originsCount || 0);\n  if (candCount > 0) loopState.originsCount = candCount;\n  const candExt = data.settledExt !== undefined && data.settledExt !== null\n    ? data.settledExt\n    : (data.honestPmf && data.honestPmf.externalPaidConversions !== undefined ? data.honestPmf.externalPaidConversions : null);\n  if (candExt !== null) loopState.settledExt = Number(candExt);\n  renderSyncBar();\n  if (Array.isArray(data.origins)) applyParlayFromOrigins(data.origins);\n  if (Array.isArray(data.recentPlays) || Array.isArray(data.recentEvents)) {\n    renderPlayTape(data.recentPlays, data.recentEvents);\n  }\n}\nfunction buildFlexText(extraNote) {\n  const active = activeModel();\n  const parts = ["aichat.fyi", "FREE", "512 OUTPUT TOKENS"];\n  if (active) parts.push(`${active.live_workers} LIVE (${shortName(active.id)})`);\n  if (loopState.slot > 0) parts.push(`SLOT #${formatInt(loopState.slot)}`);\n  parts.push(`x402 ${loopState.priceUsd} ${loopState.railsLabel}`);\n  if (extraNote) parts.push(extraNote);\n  return `${parts.join(" \\u00b7 ")} ${PUBLIC_BASE}`;\n}\nfunction firePulseIngest(kind) {\n  if (!loopState.pulseOnline && !loopState.sseConnected) return;\n  if (location.hostname === "127.0.0.1" || location.hostname === "localhost") return;\n  const src = navigator.webdriver ? "house" : "outside";\n  fetch("https://holosol.xyz/pulse/api/ingest", {\n    method: "POST",\n    mode: "cors",\n    keepalive: true,\n    headers: { "Content-Type": "application/json" },\n    body: JSON.stringify({\n      origin: "aichat.fyi",\n      kind: kind || "ui_cta",\n      slot: Number(loopState.slot || 0),\n      evBps: 0,\n      txSig: null,\n      source: src,\n    }),\n  }).catch(() => {});\n}\n\nfunction updateLiveWorkerPill() {\n  const active = activeModel();\n  const count = Number(active?.live_workers || 0);\n  const label = chatKey && count && active.idle_workers === 0 ? `${count} LIVE \xB7 0 IDLE`\n    : count === 1 ? "1 WORKER LIVE" : `${count} WORKERS LIVE`;\n  liveWorkerText.textContent = active ? `${label} \xB7 ${shortName(active.id)}`\n    : catalogKnown ? "0 WORKERS LIVE" : "Availability unknown";\n  if (fastModel && !chatKey && sel.value === "auto" && !communityEl.checked && fastHistory && privateHistory.length < 8) {\n    liveWorkerText.textContent = active ? "Auto \xB7 Cloudflare or " + shortName(active.id) : "Auto \xB7 Cloudflare text only";\n  }\n  workerDot.classList.toggle("is-warm", !active);\n  toggleBtn.textContent = (sel.value === "auto" ? "Auto" : shortName(sel.value)) + " \u25BE";\n  updateHostedState();\n}\nfunction updateHostedState() {\n  // sendBtn.disabled is the in-flight lock shared with key entry and chat navigation.\n  const blocked = !!chatKey && !activeModel();\n  const retry = byId("retryHosted");\n  byId("hostedNotice").hidden = !blocked;\n  retry.disabled = !!catalogRequest;\n  byId("hostedStatus").textContent = !blocked ? "" : catalogRequest ? "Checking hosted chat\u2026"\n    : catalogKnown ? "Hosted chat unavailable" : "Could not check hosted chat";\n  sendBtn.setAttribute("aria-disabled", String(blocked));\n  sendBtn.setAttribute("aria-label", blocked ? "Hosted chat unavailable" : chatKey ? "Send for 2 credits" : "Send free");\n  modeBtn.textContent = blocked ? "Key verified \xB7 " + remaining.toLocaleString("en-US") + " credits \u25BE"\n    : chatKey ? "Paid \xB7 " + budget.value + " tokens \xB7 2 credits/reply \u25BE" : "Free \xB7 512 tokens \u25BE";\n}\nrefreshModels();\nsetInterval(() => { if (!document.hidden) refreshModels(); }, 30000);\ndocument.addEventListener("visibilitychange", () => {\n  if (!document.hidden && Date.now() - lastCheck >= 15000) refreshModels();\n});\n\nfunction connectPulseSse(sseUrl) {\n  if (typeof EventSource === "undefined" || !sseUrl) return;\n  try {\n    if (pulseES) pulseES.close();\n    const es = new EventSource(sseUrl);\n    pulseES = es;\n    es.onopen = () => {\n      loopState.sseConnected = true;\n      loopState.pulseOnline = true;\n      renderSyncBar();\n    };\n    es.addEventListener("snapshot", (ev) => {\n      try {\n        const d = JSON.parse(ev.data || "{}");\n        loopState.sseConnected = true;\n        loopState.pulseOnline = true;\n        applyLoopPayload(d);\n      } catch (_e) {}\n    });\n    es.addEventListener("tick", (ev) => {\n      try {\n        const d = JSON.parse(ev.data || "{}");\n        loopState.sseConnected = true;\n        loopState.pulseOnline = true;\n        loopState.sseTicks++;\n        if (Number(d.slot || 0) > 0) loopState.slot = Math.max(loopState.slot, Number(d.slot));\n        else if (Number(d.slotDelta || 0) > 0 && loopState.slot > 0) loopState.slot += Number(d.slotDelta);\n        if (Number(d.toroSolNavSol || 0) > 0) loopState.toroSolNavSol = Number(d.toroSolNavSol);\n        if (Number(d.live402PerHr || 0) > 0) loopState.live402PerHr = Number(d.live402PerHr);\n        if (Number(d.syncCount || d.originsCount || 0) > 0) loopState.originsCount = Number(d.syncCount || d.originsCount);\n        renderSyncBar();\n        pulseTickFeedback();\n      } catch (_e) {}\n    });\n    const handlePlayEvent = (ev) => {\n      try {\n        const d = JSON.parse(ev.data || "{}");\n        loopState.sseConnected = true;\n        loopState.pulseOnline = true;\n        if (Number(d.slot || 0) > 0 || Number(d.syncCount || d.originsCount || 0) > 0) {\n          applyLoopPayload(d);\n        }\n        if (d.play && typeof d.play === "object") {\n          prependLivePlay(d.play, true);\n        } else if (d.event && typeof d.event === "object") {\n          prependLivePlay(d.event, true);\n        } else if (d.latestEvent && typeof d.latestEvent === "object") {\n          if (Array.isArray(d.newEvents) && d.newEvents.length > 1) {\n            for (const item of d.newEvents.slice(1, 5).reverse()) prependLivePlay(item, false);\n          }\n          prependLivePlay(d.latestEvent, true);\n        } else if (Array.isArray(d.recentPlays) && d.recentPlays.length) {\n          for (const item of d.recentPlays.slice(1, 6).reverse()) prependLivePlay(item, false);\n          prependLivePlay(d.recentPlays[0], true);\n        } else if (d.origin || d.player || d.game || d.txSig || d.kind) {\n          prependLivePlay(d, true);\n        }\n      } catch (_e) {}\n    };\n    es.addEventListener("play", handlePlayEvent);\n    es.addEventListener("loop", handlePlayEvent);\n    es.addEventListener("players", (ev) => {\n      try {\n        const d = JSON.parse(ev.data || "{}");\n        if (d.outsideOnchainCount !== undefined && d.outsideOnchainCount !== null) {\n          loopState.settledExt = Number(d.outsideOnchainCount);\n          renderPlayTapeDOM("");\n        }\n        if (d.latestActivity && typeof d.latestActivity === "object" && d.latestActivity.sig) {\n          prependLivePlay(d.latestActivity, Boolean(d.newActivityDetected));\n        }\n      } catch (_e) {}\n    });\n    es.onerror = () => {\n      loopState.sseConnected = false;\n      renderSyncBar();\n    };\n  } catch (_e) {}\n}\n\nfunction hydrateLiveLoop() {\n  fetch("/api/x402/feedback-loop").then(r => (r.ok ? r.json() : null)).then(d => {\n    if (d) applyLoopPayload(d);\n  }).catch(() => {});\n  const isLocalHost = location.hostname === "127.0.0.1" || location.hostname === "localhost";\n  const customSse = new URLSearchParams(location.search).get("sse") || "";\n  if (!isLocalHost) {\n    fetch("https://holosol.xyz/pulse/api/loop").then(r => (r.ok ? r.json() : null)).then(d => {\n      if (d) {\n        loopState.pulseOnline = true;\n        applyLoopPayload(d);\n      }\n    }).catch(() => {});\n    connectPulseSse("https://holosol.xyz/pulse/sse");\n  } else if (customSse && customSse.startsWith("/")) {\n    connectPulseSse(customSse);\n  }\n}\nif (liveMode) {\n  renderSyncBar();\n  hydrateLiveLoop();\n  setInterval(() => {\n    if (!document.hidden && !loopState.sseConnected) {\n      fetch("/api/x402/feedback-loop").then(r => (r.ok ? r.json() : null)).then(d => {\n        if (d) applyLoopPayload(d);\n      }).catch(() => {});\n    }\n  }, 30000);\n}\nfunction closePulseSse() {\n  if (pulseES) {\n    try { pulseES.close(); } catch (_e) {}\n    pulseES = null;\n  }\n}\nwindow.addEventListener("beforeunload", closePulseSse);\nwindow.addEventListener("pagehide", closePulseSse);\n\nif (liveMode && shareFlexBtn) {\n  shareFlexBtn.onclick = () => {\n    copyText(buildFlexText());\n    flashCopied(shareFlexBtn, "SHARE FLEX", "\\u2713 COPIED FLEX");\n    firePulseIngest("ui_cta");\n  };\n}\n\ntoggleBtn.onclick = (e) => {\n  e.stopPropagation();\n  const next = !pop.classList.contains("open");\n  pop.classList.toggle("open", next);\n  toggleBtn.setAttribute("aria-expanded", String(next));\n};\ncommunityEl.onchange = () => {\n  if (sendBtn.disabled) { communityEl.checked = !communityEl.checked; return; }\n  communityBanner.hidden = !communityEl.checked;\n  toggleBtn.classList.toggle("community", communityEl.checked);\n  communityState.textContent = "Checking workers\u2026";\n  catalogRequest = null;\n  liveModels = [];\n  catalogKnown = false;\n  fastModel = "";\n  lastCheck = 0;\n  sel.replaceChildren(new Option("Auto", "auto"));\n  refreshModels();\n  updateLiveWorkerPill();\n};\nsel.onchange = () => {\n  toggleBtn.textContent = `${shortName(sel.value)} \\u25be`;\n  pop.classList.remove("open");\n  toggleBtn.setAttribute("aria-expanded", "false");\n  updateLiveWorkerPill();\n};\ndocument.addEventListener("click", (e) => {\n  if (!pop.contains(e.target) && e.target !== toggleBtn) {\n    pop.classList.remove("open");\n    toggleBtn.setAttribute("aria-expanded", "false");\n  }\n});\n\nfunction copyText(str) {\n  const s = String(str || "");\n  if (navigator.clipboard && navigator.clipboard.writeText) {\n    navigator.clipboard.writeText(s).catch(() => {});\n  } else {\n    try {\n      const ta = document.createElement("textarea");\n      ta.value = s;\n      ta.style.position = "fixed";\n      ta.style.opacity = "0";\n      document.body.appendChild(ta);\n      ta.select();\n      document.execCommand("copy");\n      document.body.removeChild(ta);\n    } catch (_e) {}\n  }\n}\n\nfunction flashCopied(btn, origLabel, copiedLabel) {\n  const r = btn.getBoundingClientRect();\n  fx.sparkle(r.left + r.width / 2, r.top + r.height / 2, "#34d399");\n  btn.classList.add("copied");\n  btn.textContent = copiedLabel || "\\u2713 COPIED";\n  if (btn._copyTimer) clearTimeout(btn._copyTimer);\n  btn._copyTimer = setTimeout(() => {\n    btn.classList.remove("copied");\n    btn.textContent = origLabel;\n  }, 1500);\n}\n\ncopyRunBtn.onclick = () => {\n  const cmd = document.getElementById("runShCmd").textContent || "";\n  copyText(cmd);\n  flashCopied(copyRunBtn, "Copy");\n};\n\n// Desktop Proxy & API Copy Deck (preselected default: proxy)\nlet activeDeckTab = "proxy";\nfunction renderDeckTab(tabKey) {\n  const spec = DESKTOP_TABS[tabKey] || DESKTOP_TABS.proxy;\n  activeDeckTab = tabKey in DESKTOP_TABS ? tabKey : "proxy";\n  for (const btn of desktopDeck.querySelectorAll(".deck-tab")) {\n    const isSel = btn.getAttribute("data-tab") === activeDeckTab;\n    btn.classList.toggle("is-active", isSel);\n    btn.setAttribute("aria-selected", String(isSel));\n  }\n  while (deckSpecs.firstChild) deckSpecs.removeChild(deckSpecs.firstChild);\n  for (const s of spec.specs) {\n    const pill = document.createElement("span");\n    pill.className = "deck-spec-pill";\n    pill.textContent = s;\n    deckSpecs.appendChild(pill);\n  }\n  deckCmd.textContent = spec.cmd;\n  while (deckExtras.firstChild) deckExtras.removeChild(deckExtras.firstChild);\n  for (const ex of spec.extras) {\n    if (ex.label) {\n      const lbl = document.createElement("span");\n      lbl.textContent = ex.label;\n      deckExtras.appendChild(lbl);\n    }\n    const b = document.createElement("button");\n    b.type = "button";\n    b.className = "deck-mini-copy";\n    b.textContent = ex.value;\n    b.setAttribute("data-copy", ex.value);\n    b.onclick = () => {\n      copyText(ex.value);\n      flashCopied(b, ex.value);\n    };\n    deckExtras.appendChild(b);\n  }\n}\nrenderDeckTab("proxy");\n\nfunction setDeckOpen(open) {\n  desktopDeck.classList.toggle("open", open);\n  desktopToggle.setAttribute("aria-expanded", String(open));\n  if (open) {\n    const r = desktopToggle.getBoundingClientRect();\n    fx.sparkle(r.left + r.width / 2, r.top + r.height / 2, "#22d3ee");\n  }\n}\ndesktopToggle.onclick = () => setDeckOpen(!desktopDeck.classList.contains("open"));\ndeckClose.onclick = () => setDeckOpen(false);\nfor (const btn of desktopDeck.querySelectorAll(".deck-tab")) {\n  btn.addEventListener("click", () => renderDeckTab(btn.getAttribute("data-tab") || "proxy"));\n}\ndeckCopyBtn.onclick = () => {\n  copyText(deckCmd.textContent || "");\n  flashCopied(deckCopyBtn, "Copy");\n};\ndeckCmd.onclick = () => {\n  copyText(deckCmd.textContent || "");\n  flashCopied(deckCopyBtn, "Copy");\n};\ndocument.addEventListener("keydown", (e) => {\n  if (e.key === "Escape" && desktopDeck.classList.contains("open")) {\n    setDeckOpen(false);\n  }\n});\n\n// Unlimited Image / Screenshot / File Uploads (0 daily caps)\nconst IMAGE_EXTS = new Set(["png", "jpg", "jpeg", "gif", "webp", "bmp", "avif", "svg"]);\nfunction formatBytes(n) {\n  const v = Number(n || 0);\n  if (v < 1024) return `${v} B`;\n  if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} KB`;\n  return `${(v / (1024 * 1024)).toFixed(1)} MB`;\n}\nfunction readAsDataURL(file) {\n  return new Promise((resolve, reject) => {\n    const fr = new FileReader();\n    fr.onload = () => resolve(String(fr.result || ""));\n    fr.onerror = () => reject(fr.error || new Error("read failed"));\n    fr.readAsDataURL(file);\n  });\n}\nfunction readAsText(file) {\n  if (typeof file.text === "function") return file.text();\n  return new Promise((resolve, reject) => {\n    const fr = new FileReader();\n    fr.onload = () => resolve(String(fr.result || ""));\n    fr.onerror = () => reject(fr.error || new Error("read failed"));\n    fr.readAsText(file);\n  });\n}\nfunction compressLargeImage(dataUrl, mime) {\n  if (dataUrl.length <= 2200000 || mime === "image/svg+xml" || mime === "image/gif") {\n    return Promise.resolve({ dataUrl, mime });\n  }\n  return new Promise((resolve) => {\n    const img = new Image();\n    img.onload = () => {\n      try {\n        const maxDim = 1600;\n        let w = img.naturalWidth || img.width;\n        let h = img.naturalHeight || img.height;\n        if (w > maxDim || h > maxDim) {\n          const s = maxDim / Math.max(w, h);\n          w = Math.max(1, Math.round(w * s));\n          h = Math.max(1, Math.round(h * s));\n        }\n        const cv = document.createElement("canvas");\n        cv.width = w;\n        cv.height = h;\n        const c2 = cv.getContext("2d");\n        if (!c2) { resolve({ dataUrl, mime }); return; }\n        c2.drawImage(img, 0, 0, w, h);\n        const out = cv.toDataURL("image/jpeg", 0.85);\n        resolve(out && out.length < dataUrl.length ? { dataUrl: out, mime: "image/jpeg" } : { dataUrl, mime });\n      } catch (_e) {\n        resolve({ dataUrl, mime });\n      }\n    };\n    img.onerror = () => resolve({ dataUrl, mime });\n    img.src = dataUrl;\n  });\n}\n\nfunction renderAttachTray() {\n  while (attachTray.firstChild) attachTray.removeChild(attachTray.firstChild);\n  attachBtn.classList.toggle("has-files", pendingAttachments.length > 0);\n  for (const att of pendingAttachments) {\n    const chip = document.createElement("div");\n    chip.className = "att-chip";\n    chip.setAttribute("data-att-id", String(att.id));\n    chip.setAttribute("data-att-kind", att.kind);\n    if (att.kind === "image") {\n      const img = document.createElement("img");\n      img.className = "att-thumb";\n      img.src = att.dataUrl;\n      img.alt = att.name;\n      chip.appendChild(img);\n    } else {\n      const b = document.createElement("span");\n      b.className = "att-badge";\n      b.textContent = att.extLabel || "FILE";\n      chip.appendChild(b);\n    }\n    const info = document.createElement("div");\n    info.className = "att-info";\n    const nm = document.createElement("span");\n    nm.className = "att-name";\n    nm.textContent = att.name;\n    const sz = document.createElement("span");\n    sz.className = "att-size";\n    sz.textContent = formatBytes(att.size);\n    info.appendChild(nm);\n    info.appendChild(sz);\n    const rm = document.createElement("button");\n    rm.type = "button";\n    rm.className = "att-rm";\n    rm.setAttribute("aria-label", `Remove ${att.name}`);\n    rm.textContent = "\\u00d7";\n    rm.onclick = () => {\n      const idx = pendingAttachments.findIndex(x => x.id === att.id);\n      if (idx >= 0) pendingAttachments.splice(idx, 1);\n      renderAttachTray();\n    };\n    chip.appendChild(info);\n    chip.appendChild(rm);\n    attachTray.appendChild(chip);\n  }\n  if (!sendBtn.disabled) {\n    if (pendingAttachments.length > 0) {\n      statusEl.textContent = `${pendingAttachments.length} attached`;\n    } else if (statusEl.textContent.endsWith("attached")) {\n      statusEl.textContent = "";\n    }\n  }\n}\n\nasync function addFiles(fileList) {\n  const files = Array.from(fileList || []).filter(Boolean);\n  if (!files.length) return;\n  for (const file of files) {\n    const rawName = file.name || `screenshot-${nextAttId}.png`;\n    const ext = (rawName.includes(".") ? rawName.split(".").pop() : "").toLowerCase();\n    const isImg = (file.type && file.type.startsWith("image/")) || IMAGE_EXTS.has(ext);\n    try {\n      if (isImg) {\n        const rawUrl = await readAsDataURL(file);\n        const opt = await compressLargeImage(rawUrl, file.type || "image/png");\n        pendingAttachments.push({\n          id: nextAttId++,\n          kind: "image",\n          name: rawName,\n          mime: opt.mime || "image/png",\n          size: file.size || Math.round((opt.dataUrl.length * 3) / 4),\n          dataUrl: opt.dataUrl,\n        });\n      } else {\n        let txt = await readAsText(file);\n        if (txt.length > 120000) {\n          txt = txt.slice(0, 120000) + "\\n... [truncated at 120,000 chars]";\n        }\n        pendingAttachments.push({\n          id: nextAttId++,\n          kind: "text",\n          name: rawName,\n          mime: file.type || "text/plain",\n          size: file.size || txt.length,\n          extLabel: (ext || "TXT").toUpperCase().slice(0, 6),\n          text: txt,\n        });\n      }\n    } catch (_e) {}\n  }\n  renderAttachTray();\n  const r = attachBtn.getBoundingClientRect();\n  fx.sparkle(r.left + r.width / 2, r.top + r.height / 2, "#22d3ee");\n  promptEl.focus();\n}\n\nattachBtn.onclick = () => fileInput.click();\nfileInput.onchange = () => {\n  if (fileInput.files && fileInput.files.length) {\n    addFiles(fileInput.files);\n  }\n  fileInput.value = "";\n};\n\n// Drag-and-drop anywhere onto chat or window\nlet dragDepth = 0;\nfunction hasDragFiles(e) {\n  const dt = e.dataTransfer;\n  if (!dt) return false;\n  if (dt.types && Array.from(dt.types).includes("Files")) return true;\n  return Boolean(dt.files && dt.files.length);\n}\nwindow.addEventListener("dragenter", (e) => {\n  if (!hasDragFiles(e)) return;\n  e.preventDefault();\n  dragDepth++;\n  document.body.classList.add("is-dragging");\n});\nwindow.addEventListener("dragover", (e) => {\n  if (!hasDragFiles(e)) return;\n  e.preventDefault();\n  if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";\n});\nwindow.addEventListener("dragleave", (e) => {\n  if (!hasDragFiles(e)) return;\n  dragDepth = Math.max(0, dragDepth - 1);\n  if (dragDepth === 0) document.body.classList.remove("is-dragging");\n});\nwindow.addEventListener("drop", (e) => {\n  if (!hasDragFiles(e)) return;\n  e.preventDefault();\n  dragDepth = 0;\n  document.body.classList.remove("is-dragging");\n  if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {\n    addFiles(e.dataTransfer.files);\n  }\n});\n\n// Cmd/Ctrl+V clipboard screenshot and file paste\ndocument.addEventListener("paste", (e) => {\n  const cd = e.clipboardData;\n  if (!cd) return;\n  const pasted = [];\n  if (cd.items && cd.items.length) {\n    for (const item of cd.items) {\n      if (item.kind === "file") {\n        const f = item.getAsFile();\n        if (f) pasted.push(f);\n      }\n    }\n  } else if (cd.files && cd.files.length) {\n    for (const f of cd.files) pasted.push(f);\n  }\n  if (pasted.length) {\n    e.preventDefault();\n    addFiles(pasted);\n  }\n});\n\npromptEl.addEventListener("input", () => {\n  promptEl.style.height = "auto";\n  promptEl.style.height = Math.min(160, Math.max(24, promptEl.scrollHeight)) + "px";\n});\nconst byId = id => document.getElementById(id);\nconst settings = byId("paySettings"), modeBtn = byId("zeroCapBadge"), budget = byId("budget");\nconst keyInput = byId("chatKey"), keyInfo = byId("keyInfo"), useKey = byId("useKey");\nconst connectReturn = new URLSearchParams(location.search).get("connect") === "1";\nlet chatKey = "", remaining = 0, checking = false, checkVersion = 0;\nfunction setChecking(busy) {\n  checking = busy;\n  useKey.disabled = busy;\n  keyInput.disabled = busy;\n}\nfunction toggleSettings(open) {\n  settings.hidden = !open;\n  modeBtn.setAttribute("aria-expanded",String(open));\n  document.body.toggleAttribute("data-connecting",connectReturn && open && !chatKey);\n  if (!open) keyInput.value = "";\n}\nfunction updateBudget() {\n  updateLiveWorkerPill();\n  document.body.toggleAttribute("data-paid",!!chatKey);\n  byId("keyEntry").hidden = !!chatKey;\n  byId("keyControls").hidden = !chatKey;\n  byId("balanceText").textContent = remaining.toLocaleString("en-US") + " credits left";\n}\nbyId("retryHosted").onclick = async () => {\n  if (!chatKey || activeModel()) return;\n  const version = checkVersion;\n  const request = refreshModels();\n  updateHostedState();\n  await request;\n  if (version === checkVersion && chatKey && activeModel()) promptEl.focus();\n};\nbudget.oninput = updateBudget;\nif (connectReturn) {\n  keyInfo.textContent = "Copy the API key on Holosol. Checking is free. This tab only.";\n  toggleSettings(true); keyInput.focus();\n}\nmodeBtn.onclick = () => { if (!checking && !sendBtn.disabled) toggleSettings(settings.hidden); };\nbyId("clearKey").onclick = () => {\n  chatKey = ""; keyInput.value = ""; remaining = 0;\n  keyInfo.textContent = "Free chat active. Key removed.";\n  toggleSettings(false); updateBudget();\n};\nwindow.addEventListener("pagehide", () => {\n  // A balance response can arrive after this tab has returned from the back/forward cache.\n  ++checkVersion;\n  setChecking(false);\n  chatKey = ""; keyInput.value = ""; remaining = 0;\n  keyInfo.textContent = "Free chat active. Paste your key again to reconnect.";\n  toggleSettings(connectReturn); updateBudget();\n});\nuseKey.onclick = async () => {\n  const token = keyInput.value.trim();\n  if (checking || sendBtn.disabled) return;\n  if (!/^hs_[a-zA-Z0-9_-]{8,80}$/.test(token)) {\n    keyInfo.textContent = "Copy only the API key starting with hs_ from Holosol.";\n    keyInput.select();\n    return;\n  }\n  const version = ++checkVersion;\n  setChecking(true);\n  keyInfo.textContent = "Checking balance\u2026"; keyInput.value = "";\n  try {\n    const res = await fetch("/api/v1/key",{headers:{"X-Holosol-Session":token},cache:"no-store",redirect:"error",signal:AbortSignal.timeout(8000)});\n    if (!res.ok) throw new Error();\n    const {data} = await res.json();\n    if (version !== checkVersion) return;\n    if (data?.label === "invalid-holosol-key") {\n      keyInfo.textContent = "Key not recognized. Copy the API key again from Holosol.";\n      return;\n    }\n    if (data?.verified !== true || !Number.isSafeInteger(data.credits_remaining) || data.credits_remaining < 0) throw new Error();\n    if (data.is_free_tier === true) {\n      keyInfo.textContent = "Trial keys have the same 512-token limit as free chat.";\n      return;\n    }\n    if (data.credits_remaining < 2) {\n      keyInfo.textContent = "Under 2 credits left. Free chat is still on.";\n      return;\n    }\n    if (data.is_free_tier !== false || data.max_completion_tokens !== 4096) throw new Error();\n    remaining = data.credits_remaining; chatKey = token; budget.value = "2048";\n    document.body.removeAttribute("data-connecting");\n    if (Date.now() - lastCheck >= 15000) refreshModels();\n    updateBudget();\n    if (activeModel()) promptEl.focus();\n    else if (!catalogRequest) byId("retryHosted").focus();\n  } catch {\n    if (version === checkVersion) keyInfo.textContent = "Could not check balance. Free chat is still on.";\n  } finally {\n    if (version === checkVersion) {\n      setChecking(false);\n      if (!chatKey) keyInput.focus();\n    }\n  }\n};\nkeyInput.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); byId("useKey").click(); } });\npromptEl.addEventListener("keydown", (e) => {\n  if (e.key === "Enter" && !e.shiftKey) {\n    e.preventDefault();\n    if (e.isTrusted && !e.isComposing) sendBtn.click();\n  }\n});\n\nfor (const chip of document.querySelectorAll(".spark-chip")) {\n  chip.addEventListener("click", () => {\n    const p = chip.getAttribute("data-prompt") || "";\n    if (!p) return;\n    const r = chip.getBoundingClientRect();\n    fx.shock(r.left + r.width / 2, r.top + r.height / 2, "#a78bfa");\n    promptEl.value = p;\n    if (!chatKey) sendBtn.click();\n  });\n}\n\nasync function sha256Hex(str) {\n  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(str));\n  return Array.from(new Uint8Array(buf)).map(b => b.toString(16).padStart(2, "0")).join("");\n}\nfunction leadingZeroBitsHex(hex) {\n  let bits = 0;\n  for (const ch of hex) {\n    const v = parseInt(ch, 16);\n    if (v === 0) { bits += 4; } else { bits += 4 - v.toString(2).length; break; }\n  }\n  return bits;\n}\nasync function solvePow(ch, bits) {\n  for (let n = 0; n < 500000; n++) {\n    const h = await sha256Hex(`${ch}:${n}`);\n    if (leadingZeroBitsHex(h) >= bits) return { challenge: ch, nonce: String(n), digest: h };\n  }\n  throw new Error("PoW budget exceeded");\n}\n\nfunction isSafeHref(rawUrl) {\n  const u = String(rawUrl || "").trim();\n  if (!u || /[\\u0000-\\u001f\\s]/.test(u)) return "";\n  if (/^https?:\\/\\//i.test(u)) return u;\n  if (u.startsWith("/") && !u.startsWith("//")) return u;\n  return "";\n}\n\nfunction appendInlineMarkdown(parent, text) {\n  const s = String(text || "");\n  const tokenRe = /(`+)([^`\\n]+?)\\1|\\[([^\\]]+)\\]\\(([^)\\s]+)\\)|\\*\\*([^*\\n]+)\\*\\*|__([^_\\n]+)__|\\*([^*\\n]+)\\*|_([^_\\n]+)_/g;\n  let last = 0;\n  let m;\n  while ((m = tokenRe.exec(s)) !== null) {\n    const isUnderscore = m[6] !== undefined || m[8] !== undefined;\n    if (isUnderscore) {\n      const prevCh = m.index > 0 ? s[m.index - 1] : "";\n      const nextCh = tokenRe.lastIndex < s.length ? s[tokenRe.lastIndex] : "";\n      if (/[A-Za-z0-9_]/.test(prevCh) || /[A-Za-z0-9_]/.test(nextCh)) {\n        parent.appendChild(document.createTextNode(s.slice(last, m.index + 1)));\n        last = m.index + 1;\n        tokenRe.lastIndex = last;\n        continue;\n      }\n    }\n    if (m.index > last) parent.appendChild(document.createTextNode(s.slice(last, m.index)));\n    if (m[2] !== undefined) {\n      const code = document.createElement("code");\n      code.className = "md-code";\n      code.textContent = m[2];\n      parent.appendChild(code);\n    } else if (m[3] !== undefined && m[4] !== undefined) {\n      const safe = isSafeHref(m[4]);\n      if (safe) {\n        const a = document.createElement("a");\n        a.className = "md-link";\n        a.href = safe;\n        if (/^https?:\\/\\//i.test(safe)) {\n          a.target = "_blank";\n          a.rel = "noopener noreferrer";\n        }\n        a.textContent = m[3];\n        parent.appendChild(a);\n      } else {\n        parent.appendChild(document.createTextNode(m[3]));\n      }\n    } else if (m[5] !== undefined || m[6] !== undefined) {\n      const strong = document.createElement("strong");\n      appendInlineMarkdown(strong, m[5] !== undefined ? m[5] : m[6]);\n      parent.appendChild(strong);\n    } else if (m[7] !== undefined || m[8] !== undefined) {\n      const em = document.createElement("em");\n      appendInlineMarkdown(em, m[7] !== undefined ? m[7] : m[8]);\n      parent.appendChild(em);\n    }\n    last = tokenRe.lastIndex;\n  }\n  if (last < s.length) parent.appendChild(document.createTextNode(s.slice(last)));\n}\n\nfunction renderMarkdownInto(container, rawText) {\n  while (container.firstChild) container.removeChild(container.firstChild);\n  const src = String(rawText || "").replace(/\\r\\n?/g, "\\n");\n  if (!src) return;\n  const root = document.createElement("div");\n  root.className = "md-root";\n  const lines = src.split("\\n");\n  let i = 0;\n  const FENCE_RE = /^\\s*```([^`\\n]*)$/;\n  const HEADING_RE = /^\\s*(#{1,4})\\s+(\\S.*)$/;\n  const HR_RE = /^\\s*(?:-{3,}|\\*{3,}|_{3,})\\s*$/;\n  const QUOTE_RE = /^\\s*>\\s?/;\n  const UL_RE = /^\\s*[-*+]\\s+/;\n  const OL_RE = /^\\s*\\d+\\.\\s+/;\n  const isBlockStart = (ln) =>\n    FENCE_RE.test(ln) ||\n    HEADING_RE.test(ln) ||\n    UL_RE.test(ln) ||\n    OL_RE.test(ln) ||\n    QUOTE_RE.test(ln) ||\n    HR_RE.test(ln);\n\n  while (i < lines.length) {\n    const line = lines[i];\n    if (!line.trim()) { i++; continue; }\n\n    const fence = line.match(FENCE_RE);\n    if (fence) {\n      const lang = (fence[1] || "").trim().split(/\\s+/)[0].slice(0, 24);\n      const codeLines = [];\n      i++;\n      while (i < lines.length && !/^\\s*```\\s*$/.test(lines[i])) {\n        codeLines.push(lines[i]);\n        i++;\n      }\n      if (i < lines.length && /^\\s*```\\s*$/.test(lines[i])) i++;\n      const codeText = codeLines.join("\\n");\n      const wrap = document.createElement("div");\n      wrap.className = "md-pre-wrap";\n      const head = document.createElement("div");\n      head.className = "md-pre-head";\n      const langSpan = document.createElement("span");\n      langSpan.className = "md-pre-lang";\n      langSpan.textContent = lang || "code";\n      const cpBtn = document.createElement("button");\n      cpBtn.type = "button";\n      cpBtn.className = "md-pre-copy";\n      cpBtn.textContent = "Copy";\n      cpBtn.onclick = () => {\n        copyText(codeText);\n        flashCopied(cpBtn, "Copy");\n      };\n      head.appendChild(langSpan);\n      head.appendChild(cpBtn);\n      const pre = document.createElement("pre");\n      pre.className = "md-pre";\n      const codeEl = document.createElement("code");\n      codeEl.textContent = codeText;\n      pre.appendChild(codeEl);\n      wrap.appendChild(head);\n      wrap.appendChild(pre);\n      root.appendChild(wrap);\n      continue;\n    }\n\n    const hMatch = line.match(HEADING_RE);\n    if (hMatch) {\n      const lvl = Math.min(4, hMatch[1].length);\n      const h = document.createElement("h" + lvl);\n      h.className = "md-h" + lvl;\n      const hText = hMatch[2].replace(/\\s+#+\\s*$/, "").trim() || hMatch[2].trim();\n      appendInlineMarkdown(h, hText);\n      root.appendChild(h);\n      i++;\n      continue;\n    }\n\n    if (HR_RE.test(line)) {\n      const hr = document.createElement("hr");\n      hr.className = "md-hr";\n      root.appendChild(hr);\n      i++;\n      continue;\n    }\n\n    if (QUOTE_RE.test(line)) {\n      const q = document.createElement("blockquote");\n      q.className = "md-quote";\n      const qLines = [];\n      while (i < lines.length && QUOTE_RE.test(lines[i])) {\n        qLines.push(lines[i].replace(QUOTE_RE, ""));\n        i++;\n      }\n      qLines.forEach((ql, idx) => {\n        if (idx > 0) q.appendChild(document.createElement("br"));\n        appendInlineMarkdown(q, ql);\n      });\n      root.appendChild(q);\n      continue;\n    }\n\n    if (UL_RE.test(line)) {\n      const ul = document.createElement("ul");\n      ul.className = "md-ul";\n      while (i < lines.length && UL_RE.test(lines[i])) {\n        const li = document.createElement("li");\n        appendInlineMarkdown(li, lines[i].replace(UL_RE, ""));\n        ul.appendChild(li);\n        i++;\n      }\n      root.appendChild(ul);\n      continue;\n    }\n\n    if (OL_RE.test(line)) {\n      const ol = document.createElement("ol");\n      ol.className = "md-ol";\n      while (i < lines.length && OL_RE.test(lines[i])) {\n        const li = document.createElement("li");\n        appendInlineMarkdown(li, lines[i].replace(OL_RE, ""));\n        ol.appendChild(li);\n        i++;\n      }\n      root.appendChild(ol);\n      continue;\n    }\n\n    const pLines = [];\n    do {\n      pLines.push(lines[i]);\n      i++;\n    } while (i < lines.length && lines[i].trim() && !isBlockStart(lines[i]));\n    const p = document.createElement("p");\n    p.className = "md-p";\n    pLines.forEach((pl, idx) => {\n      if (idx > 0) p.appendChild(document.createElement("br"));\n      appendInlineMarkdown(p, pl);\n    });\n    root.appendChild(p);\n  }\n  container.appendChild(root);\n}\n\nfunction addMsg(role, text, attachments) {\n  if (chat.classList.contains("is-empty")) {\n    chat.classList.remove("is-empty");\n    if (emptyMark) emptyMark.style.display = "none";\n    if (sparksEl) sparksEl.classList.add("hidden");\n  }\n  const div = document.createElement("div");\n  div.className = "msg " + role;\n  if (role === "user" && attachments && attachments.length) {\n    const attRow = document.createElement("div");\n    attRow.className = "msg-atts";\n    for (const att of attachments) {\n      if (att.kind === "image") {\n        const im = document.createElement("img");\n        im.className = "msg-att-img";\n        im.src = att.dataUrl;\n        im.alt = att.name;\n        attRow.appendChild(im);\n      } else {\n        const pill = document.createElement("span");\n        pill.className = "msg-att-file";\n        const b = document.createElement("span");\n        b.className = "att-badge";\n        b.textContent = att.extLabel || "FILE";\n        const nm = document.createElement("span");\n        nm.textContent = att.name;\n        pill.appendChild(b);\n        pill.appendChild(nm);\n        attRow.appendChild(pill);\n      }\n    }\n    div.appendChild(attRow);\n  }\n  const body = document.createElement("div");\n  body.className = "msg-body";\n  if (role === "assistant") renderMarkdownInto(body, text);\n  else body.textContent = text;\n  if (role === "assistant" || text) div.appendChild(body);\n  logEl.appendChild(div);\n  chat.scrollTop = chat.scrollHeight;\n  return { div, body };\n}\n\nfunction setActiveVisual(state) {\n  document.body.classList.toggle("is-pow", state === "pow");\n  document.body.classList.toggle("is-streaming", state === "stream");\n  auraEl.classList.toggle("is-active", state === "pow" || state === "stream");\n  fx.setMode(state);\n}\n\nsendBtn.onclick = async () => {\n  const text = promptEl.value.trim();\n  if (sendBtn.disabled || (!text && pendingAttachments.length === 0)) return;\n  if (checking) return;\n  const token = chatKey;\n  if (token && !activeModel()) { updateHostedState(); return; }\n  const maxTokens = Number(budget.value);\n  if (token && remaining < 2) { statusEl.textContent = "Key empty"; toggleSettings(true); return; }\n  const requested = sel.value;\n  const community = communityEl.checked;\n  const historyMsgs = community ? communityHistory : privateHistory;\n  if (!activeModel() || Date.now() - lastCheck >= 15000) {\n    sendBtn.disabled = true;\n    statusEl.textContent = "Checking\u2026";\n    await refreshModels();\n    sendBtn.disabled = false;\n  }\n  const model = activeModel()?.id;\n  let servedBy = shortName(model);\n  let fast = !!fastModel && !token && !community && requested === "auto" && !pendingAttachments.length &&\n    fastHistory && historyMsgs.length < 8 &&\n    new TextEncoder().encode(text + JSON.stringify(historyMsgs)).length <= 3800;\n  if (!fast && (!model || (requested !== "auto" && requested !== model))) {\n    statusEl.textContent = model ? "Model offline. Retry with Auto." : token ? "" : "Unavailable. Try again.";\n    return;\n  }\n  if (token !== chatKey || community !== communityEl.checked) return;\n  toggleSettings(false);\n  const br = sendBtn.getBoundingClientRect();\n  fx.shock(br.left + br.width / 2, br.top + br.height / 2, "#22d3ee");\n\n  const atts = pendingAttachments.splice(0);\n  renderAttachTray();\n  promptEl.value = "";\n  promptEl.style.height = "24px";\n\n  const textAtts = atts.filter(a => a.kind === "text");\n  const imgAtts = atts.filter(a => a.kind === "image");\n  const textParts = [];\n  if (text) textParts.push(text);\n  for (const ta of textAtts) {\n    const lang = (ta.extLabel || "").toLowerCase();\n    textParts.push(`[File: ${ta.name} (${formatBytes(ta.size)})]\\n\\`\\`\\`${lang}\\n${ta.text}\\n\\`\\`\\``);\n  }\n  const combinedText = textParts.join("\\n\\n") || "Analyze the attached image(s).";\n  let outboundContent;\n  if (imgAtts.length > 0) {\n    outboundContent = [{ type: "text", text: combinedText }];\n    for (const ia of imgAtts) {\n      outboundContent.push({\n        type: "image_url",\n        image_url: { url: ia.dataUrl },\n      });\n    }\n  } else {\n    outboundContent = combinedText;\n  }\n\n  addMsg("user", text || (imgAtts.length ? "" : `${textAtts.length} file(s) attached`), atts);\n  historyMsgs.push({ role: "user", content: outboundContent });\n  if (!fast && !community) fastHistory = false;\n  const workers = Number(activeModel()?.live_workers) || 0;\n  const context = "aichat.fyi \xB7 " + model + " \xB7 " + workers + " live worker(s) \xB7 " +\n    (token ? maxTokens : 512) + " tokens. Answer directly. No verified GPU, peer or payout data. See /health.";\n  const messages = [{role:"system",content:context}, ...historyMsgs];\n  sendBtn.disabled = true;\n  auraEl.classList.add("is-burst");\n  setTimeout(() => auraEl.classList.remove("is-burst"), 420);\n  setActiveVisual("pow");\n  statusEl.textContent = token ? "Connecting\u2026" : "Free check\u2026";\n  const aMsg = addMsg("assistant", "");\n  aMsg.div.classList.add("is-streaming");\n  const started = performance.now();\n  const waiting = document.createElement("span");\n  waiting.className = "reply-progress";\n  aMsg.div.insertBefore(waiting, aMsg.body);\n  let progress = token ? "Connecting" : "Preparing free request";\n  const showWait = () => {\n    if (!aMsg.div.classList.contains("is-streaming") || aMsg.body.textContent) {\n      waiting.remove();\n      clearInterval(ticker);\n      return;\n    }\n    waiting.textContent = progress + " \xB7 " + Math.floor((performance.now()-started)/1000) + "s";\n  };\n  const ticker = setInterval(showWait, 1000);\n  showWait();\n  const changes = new MutationObserver(() => {\n    if (aMsg.body.textContent || !aMsg.div.classList.contains("is-streaming")) {\n      waiting.remove(); clearInterval(ticker); changes.disconnect();\n    }\n  });\n  changes.observe(aMsg.body, {childList:true,subtree:true});\n  changes.observe(aMsg.div, {attributes:true,attributeFilter:["class"]});\n  try {\n\n    if (token || community || fast) { await fallbackHttpSse(); return; }\n    const chResp = await (await fetch("/v1/pow-challenge", {signal:AbortSignal.timeout(10000)})).json();\n    const pow = await solvePow(chResp.challenge, chResp.bits);\n    setActiveVisual("stream");\n    statusEl.textContent = "Connecting\u2026";\n    progress = "Connecting to " + shortName(model);\n    const proto = location.protocol === "https:" ? "wss:" : "ws:";\n    const ws = new WebSocket(`${proto}//${location.host}/v1/stream`);\n    let acc = "";\n    function finalizeAssistant(accText, metaInfo) {\n      if (!accText.trim()) {\n        aMsg.div.classList.remove("is-streaming");\n        aMsg.body.textContent = "No text returned. Try a shorter question.";\n        setActiveVisual("idle"); statusEl.textContent = "No reply"; sendBtn.disabled = false;\n        return;\n      }\n      renderMarkdownInto(aMsg.body, accText);\n      aMsg.div.classList.remove("is-streaming");\n      aMsg.div.classList.add("just-done");\n      setActiveVisual("idle");\n      fx.sparkle(window.innerWidth * 0.5, window.innerHeight * 0.45, "#34d399");\n      historyMsgs.push({ role: "assistant", content: accText });\n      const f = document.createElement("div");\n      f.className = "footer-cta";\n      f.textContent = servedBy + (community ? " \xB7 Community allowed" : "") + (token ? " \xB7 2 credits \xB7 " + remaining + " left" : "");\n      if (liveMode) {\n        const shareBtn = document.createElement("button");\n        shareBtn.type = "button";\n        shareBtn.textContent = "Share";\n        shareBtn.onclick = () => {\n          copyText(buildFlexText());\n          flashCopied(shareBtn, "Share");\n        };\n        f.appendChild(shareBtn);\n      }\n      aMsg.div.appendChild(f);\n      statusEl.textContent = "Ready";\n      sendBtn.disabled = false;\n      firePulseIngest("ui_cta");\n    }\n\n    async function fallbackHttpSse() {\n      try {\n        setActiveVisual("pow");\n        statusEl.textContent = "Routing...";\n        const headers = {"Content-Type":"application/json","Accept":"text/event-stream"};\n        if (token) {\n          headers["X-Holosol-Session"] = token;\n          // The chat renderer shows delta.content only. A thinking frame isn\'t a reply.\n          headers["X-Aichat-Require-Text"] = "1";\n        }\n        else {\n          const ch2 = await (await fetch("/v1/pow-challenge", {signal:AbortSignal.timeout(10000)})).json();\n          const pow2 = await solvePow(ch2.challenge, ch2.bits);\n          headers["X-Qwencoin-Work"] = pow2.challenge + ":" + pow2.nonce;\n        }\n        setActiveVisual("stream");\n        progress = fast ? "Connecting to Cloudflare Qwen" : "Waiting for " + shortName(model);\n        showWait();\n        statusEl.textContent = token ? "2 credits" : "Free";\n        const abort = new AbortController();\n        const timeout = setTimeout(() => abort.abort(), 90000);\n        const resp = await fetch("/v1/chat/completions", {\n          method:"POST", headers, signal:abort.signal, redirect:"error", cache:"no-store",\n          body:JSON.stringify(fast ? {model:"aichat/auto", fast:true, messages:historyMsgs, stream:true, max_tokens:512} :\n            {model, messages, stream:true, ...(community ? {community:true} : {}), max_tokens:token ? maxTokens : 512}),\n        });\n        clearTimeout(timeout);\n        if (fast && !resp.ok && [403,413,429,500,502,503,504].includes(resp.status) && model) {\n          fast = false;\n          fastHistory = false;\n          updateLiveWorkerPill();\n          await resp.body?.cancel().catch(()=>{});\n          progress = "Connecting to " + shortName(model);\n          showWait();\n          return fallbackHttpSse();\n        }\n        if (fast && resp.ok) {\n          const actual = resp.headers.get("X-Aichat-Resolved-Model");\n          servedBy = "Cloudflare \xB7 " + (actual || fastModel).split("/").pop();\n        }\n        if (token && resp.ok) {\n          remaining = Number(resp.headers.get("X-Holosol-Credits-Remaining") ?? Math.max(0,remaining-2));\n          updateBudget();\n        }\n        if (!resp.ok || !resp.body) {\n          const errTxt = await resp.text().catch(() => `HTTP ${resp.status}`);\n          aMsg.div.classList.remove("is-streaming");\n          setActiveVisual("idle");\n          let code;\n          try { code = JSON.parse(errTxt)?.error?.code; } catch {}\n          const offline = token && resp.status === 503 && code === "model_unavailable";\n          if (offline && token === chatKey && community === communityEl.checked) {\n            // The edge rejected the model before billing. Discard any older catalog result.\n            ++catalogVersion; catalogRequest = null;\n            liveModels = liveModels.filter(m => m.id !== model);\n            updateLiveWorkerPill();\n          }\n          aMsg.body.textContent = !token ? "Error: " + errTxt.slice(0, 240)\n            : offline ? "Model unavailable. No credits used."\n            : resp.status === 502 && code === "model_failed" ? "No reply. No credits used."\n            : resp.status === 402 ? "Check key balance or switch to free."\n            : "Chat failed. Check balance before retrying.";\n          historyMsgs.pop();\n          if (!promptEl.value && communityEl.checked === community) { promptEl.value = text; pendingAttachments.push(...atts); renderAttachTray(); }\n          statusEl.textContent = "Error";\n          sendBtn.disabled = false;\n          return;\n        }\n        const reader = resp.body.getReader();\n        const dec = new TextDecoder();\n        let buf = "";\n        let httpAcc = "", finished = false, truncated = false, interrupted = false;\n        while (true) {\n          const idle = setTimeout(() => abort.abort(), 90000);\n          const { value, done } = await reader.read().finally(() => clearTimeout(idle));\n          if (done) break;\n          buf += dec.decode(value, { stream: true });\n          const lines = buf.split("\\n");\n          buf = lines.pop() || "";\n          for (const rawLine of lines) {\n            const ln = rawLine.trim();\n            if (!ln.startsWith("data:")) continue;\n            const payload = ln.slice(5).trim();\n            if (payload === "[DONE]") { finished = true; continue; }\n            if (!payload) continue;\n            try {\n              const obj = JSON.parse(payload);\n              if (obj.error) interrupted = true;\n              if (obj.choices?.[0]?.finish_reason === "length") truncated = true;\n              const delta = obj && obj.choices && obj.choices[0] && obj.choices[0].delta && obj.choices[0].delta.content;\n              if (typeof delta === "string" && delta) {\n                httpAcc += delta;\n                renderMarkdownInto(aMsg.body, httpAcc);\n                fx.tokenPulse();\n                chat.scrollTop = chat.scrollHeight;\n              }\n            } catch (_e) {}\n          }\n        }\n        if (interrupted || !httpAcc.trim() || !finished) throw new Error("No complete chat output");\n        finalizeAssistant(httpAcc, {\n          cost_sats: Number(resp.headers.get("X-Aichat-Cost-Sats") || 0),\n          local_cmd: resp.headers.get("X-Qwencoin-Run-Local") || "",\n          huggingface_url: "https://huggingface.co/" + (resp.headers.get("X-Qwencoin-HF-Repo") || "staccs"),\n        });\n        if (truncated) statusEl.textContent = "Limit reached";\n        updateLiveWorkerPill();\n      } catch (_e) {\n        aMsg.div.classList.remove("is-streaming");\n        setActiveVisual("idle");\n        if (!aMsg.body.textContent) aMsg.body.textContent = token ? "Reply interrupted. Check balance before retrying." : "Request failed.";\n        statusEl.textContent = token ? "Interrupted \xB7 Check balance" : "Error";\n        sendBtn.disabled = false;\n      }\n    }\n\n    let triedHttpFallback = false, accepted = false;\n    let idle;\n    function resetIdle() {\n      clearTimeout(idle);\n      idle = setTimeout(() => {\n        if (ws.readyState < 2) ws.close();\n        disconnected();\n      },90000);\n    }\n    function disconnected() {\n      clearTimeout(idle);\n      if (triedHttpFallback || !aMsg.div.classList.contains("is-streaming")) return;\n      if (!accepted && !acc) {\n        triedHttpFallback = true;\n        fallbackHttpSse();\n        return;\n      }\n      aMsg.div.classList.remove("is-streaming");\n      if (!acc) aMsg.body.textContent = "Connection closed before the reply arrived.";\n      setActiveVisual("idle"); statusEl.textContent = "Interrupted"; sendBtn.disabled = false;\n    }\n    resetIdle();\n    ws.onclose = disconnected;\n    ws.onopen = () => ws.send(JSON.stringify({ type: "chat", model, messages, stream: true, pow }));\n    ws.onmessage = (ev) => {\n      if (triedHttpFallback || !aMsg.div.classList.contains("is-streaming")) return;\n      resetIdle();\n      const d = JSON.parse(ev.data);\n      if (d.type === "meta") {\n        accepted = true;\n        progress = "Waiting for " + shortName(model);\n        statusEl.textContent = "Connected"; showWait();\n      } else if (d.type === "delta") {\n        statusEl.textContent = "Streaming\u2026";\n        acc += d.content || "";\n        renderMarkdownInto(aMsg.body, acc);\n        fx.tokenPulse();\n        chat.scrollTop = chat.scrollHeight;\n      } else if (d.type === "done") {\n        finalizeAssistant(acc, {\n          cost_sats: (d.receipt && d.receipt.cost_sats) || 0,\n          local_cmd: d.local_cmd || "",\n          huggingface_url: d.huggingface_url || "https://huggingface.co/staccs",\n        });\n        ws.close();\n      } else if (d.type === "payment_required") {\n        aMsg.div.classList.remove("is-streaming");\n        setActiveVisual("idle");\n        aMsg.body.textContent = "This request requires payment. ";\n        const pricing = document.createElement("a");\n        pricing.href = "/pricing";\n        pricing.textContent = "See pricing";\n        aMsg.body.appendChild(pricing);\n        statusEl.textContent = "Payment required";\n        sendBtn.disabled = false;\n        ws.close();\n      } else if (d.type === "error") {\n        if (imgAtts.length > 0 && !triedHttpFallback && !acc) {\n          triedHttpFallback = true;\n          ws.close();\n          fallbackHttpSse();\n          return;\n        }\n        aMsg.div.classList.remove("is-streaming");\n        setActiveVisual("idle");\n        aMsg.body.textContent = "Error: " + (d.error || d.message || "stream error");\n        statusEl.textContent = "Error";\n        sendBtn.disabled = false;\n        ws.close();\n      }\n    };\n    ws.onerror = disconnected;\n  } catch (err) {\n    aMsg.div.classList.remove("is-streaming");\n    aMsg.body.textContent = "Error: " + (err && err.message ? err.message : "request failed");\n    setActiveVisual("idle");\n    statusEl.textContent = "Error";\n    sendBtn.disabled = false;\n  }\n};\n<\/script>\n<script type="module">\n(() => {\n  const mc = (typeof document !== "undefined" && document.modelContext) || (typeof navigator !== "undefined" && navigator.modelContext);\n  if (!mc || typeof mc.registerTool !== "function") return;\n  const safeReg = (def) => { try { mc.registerTool(def); } catch (_) {} };\n  safeReg({\n    name: "aichat_list_models",\n    description: "List live staccs/* open models and worker counts on aichat.fyi",\n    inputSchema: { type: "object", properties: {} },\n    execute: async () => (await fetch("/v1/models")).json()\n  });\n  safeReg({\n    name: "aichat_get_pow_challenge",\n    description: "Fetch a fresh free X-Qwencoin-Work micro-PoW challenge for zero-cost inference",\n    inputSchema: { type: "object", properties: {} },\n    execute: async () => (await fetch("/v1/pow-challenge")).json()\n  });\n  safeReg({\n    name: "aichat_get_pricing",\n    description: "Fetch prepaid Stripe Card/USDC API key packs and $0.0001 x402 v2 pricing on aichat.fyi",\n    inputSchema: { type: "object", properties: {} },\n    execute: async () => (await fetch("/pricing", { headers: { Accept: "application/json" } })).json()\n  });\n  safeReg({\n    name: "aichat_chat",\n    description: "Submit a prompt to the aichat.fyi chat UI or return OpenAI/x402 endpoint details",\n    inputSchema: { type: "object", properties: { prompt: { type: "string" }, model: { type: "string" } }, required: ["prompt"] },\n    execute: async (args) => {\n      const el = document.getElementById("prompt");\n      if (el && args && typeof args.prompt === "string") {\n        el.value = args.prompt;\n        el.dispatchEvent(new Event("input", { bubbles: true }));\n        if (document.body.hasAttribute("data-paid")) return {ok:true,submitted:false,requiresUserSend:true};\n        document.getElementById("send")?.click();\n        return { ok: true, submitted: true, endpoint: "https://aichat.fyi/v1/chat/completions" };\n      }\n      return { ok: true, endpoint: "https://aichat.fyi/v1/chat/completions" };\n    }\n  });\n})();\n<\/script>\n<a data-humanchat-card="1" href="https://humanchat.fyi" target="_blank" rel="noopener" style="position:relative;z-index:2;display:block;width:min(300px,calc(100vw - 32px));box-sizing:border-box;margin:8px auto 10px;padding:11px 14px;border-radius:14px;background:#0b1118;border:1px solid rgba(125,255,180,.45);color:#ffffff;text-decoration:none;font-family:system-ui,-apple-system,Segoe UI,sans-serif;line-height:1.35;box-shadow:0 8px 28px rgba(0,0,0,.42);text-align:left;align-self:center;flex-shrink:0;"><span style="display:block;font-size:14px;font-weight:800;letter-spacing:.02em;color:#52ffa8;">humanchat</span><span style="display:block;font-size:12px;font-weight:500;color:#dbe7f3;margin-top:3px;">Humans chat with humans. Every human here was vouched for.</span></a><script src="https://fullstacc.fun/embed.js" defer></script></body>\n</html>\n';
var PRICING_HTML = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>aichat.fyi Pricing | Instant Prepaid API Keys (Card + USDC)</title>
<meta name="description" content="Instant prepaid hs_ API keys for aichat.fyi (hosted Qwen) + holosol.xyz 14-chain RPC. $0.0001/call, 365d TTL, 0 signup." />
<link rel="icon" href="/icon.svg" type="image/svg+xml" />
<meta property="og:title" content="aichat.fyi Pricing | Instant API Keys ($1+)" />
<meta property="og:description" content="One key for hosted Qwen and 14-chain RPC. Card/Link via Stripe or USDC. $0.0001/call." />
<meta property="og:image" content="https://aichat.fyi/og.svg" />
<script type="application/ld+json">{"@context":"https://schema.org","@type":"OfferCatalog","name":"aichat.fyi Prepaid API Key Packs","url":"https://aichat.fyi/pricing","itemListElement":[{"@type":"Offer","name":"$1 Try","price":"1","priceCurrency":"USD","description":"20,000 universal credits (10,000 AI calls at $0.0001/call, 365d sliding TTL).","url":"https://aichat.fyi/pricing"},{"@type":"Offer","name":"$9 Starter","price":"9","priceCurrency":"USD","description":"180,000 universal credits (90,000 AI calls at $0.0001/call, 365d sliding TTL).","url":"https://aichat.fyi/pricing"},{"@type":"Offer","name":"$29 Pro","price":"29","priceCurrency":"USD","description":"580,000 universal credits (290,000 AI calls at $0.0001/call, 365d sliding TTL).","url":"https://aichat.fyi/pricing"},{"@type":"Offer","name":"$99 Scale","price":"99","priceCurrency":"USD","description":"1,980,000 universal credits (990,000 AI calls at $0.0001/call, 365d sliding TTL).","url":"https://aichat.fyi/pricing"}]}<\/script>
<style>
:root{--bg:#05080f;--card:#0b1322;--card2:#0f1b2e;--line:#1e304c;--txt:#f8fafc;--muted:#94a3b8;--mint:#10f5a0;--cyan:#38bdf8;--amber:#fbbf24}
*{box-sizing:border-box}
html,body{margin:0;padding:0;background:var(--bg);color:var(--txt);font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;overflow-x:hidden}
a{color:var(--cyan);text-decoration:none}
a:hover{text-decoration:underline}
.wrap{width:100%;max-width:960px;margin:0 auto;padding:20px 16px 56px}
.top{display:flex;align-items:center;justify-content:space-between;gap:12px;padding-bottom:18px;border-bottom:1px solid var(--line)}
.brand{display:flex;align-items:center;gap:10px;font-weight:800;font-size:18px;color:var(--txt)}
.orb{width:12px;height:12px;border-radius:50%;background:radial-gradient(circle at 30% 30%,var(--mint),var(--cyan));box-shadow:0 0 12px var(--mint)}
.nav{display:flex;align-items:center;gap:12px;font-size:13px;flex-wrap:wrap}
.hero{padding:28px 0 18px}
.badge{display:inline-flex;align-items:center;gap:8px;padding:5px 12px;border-radius:999px;background:#072822;border:1px solid rgba(16,245,160,.45);color:var(--mint);font:700 12px ui-monospace,SFMono-Regular,Menlo,monospace;max-width:100%;flex-wrap:wrap}
h1{margin:14px 0 8px;font-size:clamp(28px,5vw,44px);line-height:1.08;letter-spacing:-.02em}
.sub{margin:0;color:var(--muted);font-size:15px;max-width:660px;line-height:1.45}
.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin:20px 0}
.stat{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:12px 14px;min-width:0}
.stat .k{font:700 11px ui-monospace,monospace;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.stat .v{font:800 22px ui-monospace,monospace;color:var(--mint);margin-top:4px}
.panel{background:var(--card);border:1px solid var(--line);border-radius:20px;padding:20px;min-width:0;max-width:100%}
.packs{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:18px}
.pack{position:relative;text-align:left;background:var(--card2);border:1.5px solid var(--line);border-radius:14px;padding:14px;color:var(--txt);cursor:pointer;transition:border-color .12s,transform .12s,box-shadow .12s;min-width:0}
.pack:hover{border-color:var(--cyan);transform:translateY(-1px)}
.pack.is-active{border-color:var(--mint);box-shadow:0 0 0 1px var(--mint),0 0 20px rgba(16,245,160,.16)}
.pack .pop{position:absolute;top:-9px;right:10px;background:var(--mint);color:#04111a;font:800 10px ui-monospace,monospace;padding:2px 7px;border-radius:999px}
.pack .price{font:800 26px ui-monospace,monospace}
.pack .name{font:700 13px system-ui,sans-serif;color:var(--cyan);margin-top:2px}
.pack .meta{font:600 12px ui-monospace,monospace;color:var(--muted);margin-top:8px;line-height:1.4}
.cta-row{display:flex;align-items:center;gap:14px;flex-wrap:wrap}
.cta-btn{flex:0 0 auto;border:0;border-radius:14px;padding:15px 24px;background:linear-gradient(90deg,var(--mint),var(--cyan));color:#04111a;font:800 16px system-ui,sans-serif;cursor:pointer;box-shadow:0 0 24px rgba(16,245,160,.25);transition:transform .12s,filter .12s;max-width:100%}
.cta-btn:hover{transform:translateY(-1px);filter:brightness(1.06)}
.cta-btn:disabled{opacity:.65;cursor:wait}
.disc{flex:1 1 280px;font-size:12.5px;color:var(--muted);line-height:1.45;min-width:0}
.disc strong{color:var(--txt)}
.alt-line{margin-top:12px;font-size:13px;color:var(--muted);display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.status-msg{margin-top:12px;font:600 13px ui-monospace,monospace;color:var(--amber);min-height:18px}
.snippets{margin-top:20px;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;width:100%}
.snip{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:14px;min-width:0;max-width:100%;overflow:hidden}
.snip-head{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px;min-width:0}
.snip-title{font:700 12px ui-monospace,monospace;color:var(--cyan);text-transform:uppercase;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.copy-btn{flex:0 0 auto;background:var(--card2);border:1px solid var(--line);color:var(--txt);border-radius:8px;padding:4px 10px;font:700 11px ui-monospace,monospace;cursor:pointer}
.copy-btn:hover{border-color:var(--mint);color:var(--mint)}
pre{margin:0;padding:10px;border-radius:10px;background:#050b14;border:1px solid #15243b;color:#cbd5e1;font:500 12px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace;overflow-x:auto;max-width:100%;width:100%;display:block;white-space:pre;-webkit-overflow-scrolling:touch}
@media(max-width:760px){.stats,.packs{grid-template-columns:repeat(2,minmax(0,1fr))}.snippets{grid-template-columns:minmax(0,1fr)}}
@media(max-width:500px){.stats,.packs{grid-template-columns:repeat(2,minmax(0,1fr))}.snippets{grid-template-columns:minmax(0,1fr)}.cta-btn{width:100%}}
.status-msg:empty{display:none}.budget{margin:22px 0 0}.budget label{font-weight:700}.budget input{width:100%;margin:12px 0 0;accent-color:var(--mint)}.budget output{color:var(--mint)}.budget p{margin:4px 0}
@media(max-width:550px){.wrap{padding:14px 12px 30px}.panel{padding:12px}.pack{padding:10px}.pack .price{font-size:22px}.pack .name{display:none}.pack .meta{margin-top:2px;font:600 12px/1.3 system-ui}.sub{font-size:14px}.hero{padding:18px 0 14px}.nav{gap:8px;font-size:12px}.packs{margin-bottom:12px;gap:8px}.cta-row{gap:10px}.alt-line{gap:4px 12px}.top{padding-bottom:12px}}
</style>
</head>
<body>
<div class="wrap">
  <header class="top">
    <a class="brand" href="/"><span class="orb" aria-hidden="true"></span><span>aichat.fyi</span></a>
    <nav class="nav">
      <a href="/">Chat</a>
      <a href="https://holosol.xyz/">Try 50 free calls</a>
    </nav>
  </header>

  <section class="hero">
    <span class="badge">ONE KEY \xB7 QWEN + 14 CHAINS</span>
    <h1>10,000 calls for $1</h1>
    <p class="sub">Share one balance across hosted Qwen and Holosol RPC. Free replies stop at 512 tokens. Paid text can continue up to 4,096 for the same 2 credits.</p>
  </section>

  <section class="panel" aria-label="Prepaid API key packs">
    <div class="packs" id="packGrid" role="group" aria-label="Choose prepaid pack">
      <button type="button" class="pack is-active" data-pack="try"><div class="price">$1</div><div class="name">Try Pack</div><div class="meta">20,000 cr<br />10,000 AI calls</div></button>
      <button type="button" class="pack" data-pack="starter"><div class="price">$9</div><div class="name">Starter</div><div class="meta">180,000 cr<br />90,000 AI calls</div></button>
      <button type="button" class="pack" data-pack="pro"><div class="price">$29</div><div class="name">Pro Pack</div><div class="meta">580,000 cr<br />290,000 AI calls</div></button>
      <button type="button" class="pack" data-pack="scale"><div class="price">$99</div><div class="name">Scale</div><div class="meta">1,980,000 cr<br />990,000 AI calls</div></button>
    </div>

    <div class="cta-row">
      <button type="button" class="cta-btn" id="checkoutBtn">Pay $1 by card</button>
      <div class="disc" id="ctaDisclosure">20,000 credits \xB7 10,000 standard calls \xB7 New key \xB7 Stripe \xB7 Pay once \xB7 365 days from last use</div>
    </div>
    <div class="alt-line">
      <a href="https://holosol.xyz/pricing?method=usdc&amp;pack=try" id="usdc">USDC on Solana or Base \u2197</a>
      <span>Or $0.0001 per call via x402</span>
    </div>
    <div class="status-msg" id="checkoutStatus" aria-live="polite"></div>
  </section>

  <div class="budget">
    <label for="replySize">Paid text limit <output id="replyCount">2,048</output> tokens</label>
    <input type="range" aria-label="Paid text token budget" id="replySize" min="512" max="4096" step="512" value="2048">
    <p class="disc">Sets max_tokens in the example below. Longer text uses 512-token continuations. Tool calls end the reply.</p>
  </div>
  <section class="snippets" aria-label="Drop-in API key examples">
    <div class="snip">
      <div class="snip-head"><span class="snip-title">OpenAI / Cursor / curl</span><button type="button" class="copy-btn" data-copy="snipOpenai">Copy</button></div>
      <pre id="snipOpenai">curl https://aichat.fyi/v1/chat/completions \\
  -H "Authorization: Bearer hs_YOUR_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"model":"auto","max_tokens":<span id="exampleLimit">2048</span>,"messages":[{"role":"user","content":"Hi"}]}'</pre>
    </div>
    <div class="snip">
      <div class="snip-head"><span class="snip-title">Claude Code / Anthropic SDK</span><button type="button" class="copy-btn" data-copy="snipClaude">Copy</button></div>
      <pre id="snipClaude">export ANTHROPIC_BASE_URL=https://aichat.fyi
export ANTHROPIC_API_KEY=hs_YOUR_KEY
claude</pre>
    </div>
  </section>
</div>
<script>
const range = document.getElementById("replySize");
range.addEventListener("input", () => {
  document.getElementById("exampleLimit").textContent = range.value;
  document.getElementById("replyCount").textContent = Number(range.value).toLocaleString("en-US");
});
const PACKS = [{"id":"try","label":"$1 Try","usd":1,"credits":20000,"calls":10000,"ttlDays":365,"popular":false},{"id":"starter","label":"$9 Starter","usd":9,"credits":180000,"calls":90000,"ttlDays":365,"popular":false},{"id":"pro","label":"$29 Pro","usd":29,"credits":580000,"calls":290000,"ttlDays":365,"popular":false},{"id":"scale","label":"$99 Scale","usd":99,"credits":1980000,"calls":990000,"ttlDays":365,"popular":false}];
let selectedPack = PACKS.find(p => p.id === new URLSearchParams(location.search).get("pack")) || PACKS[0];
const grid = document.getElementById("packGrid");
const btn = document.getElementById("checkoutBtn");
const disc = document.getElementById("ctaDisclosure");
const stEl = document.getElementById("checkoutStatus");

function renderSelected() {
  for (const el of grid.querySelectorAll(".pack")) {
    el.classList.toggle("is-active", el.dataset.pack === selectedPack.id);
    el.setAttribute("aria-pressed", String(el.dataset.pack === selectedPack.id));
  }
  document.querySelector(".hero h1").textContent = selectedPack.calls.toLocaleString("en-US") + " calls for $" + selectedPack.usd;
  btn.textContent = "Pay $" + selectedPack.usd + " by card";
  disc.textContent = selectedPack.credits.toLocaleString("en-US") + " credits \xB7 " + selectedPack.calls.toLocaleString("en-US") + " standard calls \xB7 New key \xB7 Stripe \xB7 Pay once \xB7 365 days from last use";
  document.getElementById("usdc").href = "https://holosol.xyz/pricing?method=usdc&pack=" + selectedPack.id;
  stEl.textContent = "";
}

renderSelected();
grid.addEventListener("click", (ev) => {
  const b = ev.target.closest(".pack");
  if (!b) return;
  const found = PACKS.find((p) => p.id === b.dataset.pack);
  if (found) { selectedPack = found; renderSelected(); }
});

btn.addEventListener("click", async () => {
  if (btn.disabled) return;
  btn.disabled = true;
  for (const el of grid.querySelectorAll(".pack")) el.disabled = true;
  stEl.textContent = "Opening Stripe Checkout for " + selectedPack.label + "...";
  try {
    if (navigator.sendBeacon) {
      navigator.sendBeacon("/api/funnel/checkout-click", new Blob([JSON.stringify({ packId: selectedPack.id })], { type: "application/json" }));
    } else {
      fetch("/api/funnel/checkout-click", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ packId: selectedPack.id }), keepalive: true }).catch(() => {});
    }
  } catch (_) {}
  try {
    const r = await fetch("https://holosol.xyz/api/stripe/checkout", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ packId: selectedPack.id }), signal: AbortSignal.timeout(15000)
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || !j.url || new URL(j.url).origin !== "https://checkout.stripe.com") throw new Error();
    window.location.assign(j.url);
  } catch (_) {
    stEl.textContent = "Checkout unavailable. Retry or ";
    const retry = document.createElement("a");
    retry.href = "https://holosol.xyz/pricing?pack=" + selectedPack.id;
    retry.textContent = "open Holosol checkout";
    stEl.append(retry);
    btn.disabled = false;
    for (const el of grid.querySelectorAll(".pack")) el.disabled = false;
  }
});

for (const cb of document.querySelectorAll(".copy-btn")) {
  cb.addEventListener("click", async () => {
    const pre = document.getElementById(cb.dataset.copy);
    if (!pre) return;
    try {
      await navigator.clipboard.writeText(pre.textContent);
      cb.textContent = "Copied";
      setTimeout(() => { cb.textContent = "Copy"; }, 1400);
    } catch (_) { cb.textContent = "Select text"; window.getSelection()?.selectAllChildren(pre); }
  });
}
<\/script>
<script src="https://fullstacc.fun/embed.js" defer></script></body>
</html>
`;
var PRIVACY_HTML = '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8" />\n<meta name="viewport" content="width=device-width,initial-scale=1" />\n<title>aichat.fyi Privacy Policy | Non-Custodial Zero-Retention AI Gateway</title>\n<meta name="description" content="Concise non-custodial data handling and zero-prompt-retention privacy policy for aichat.fyi API, web chat, and MCP connector." />\n<link rel="icon" href="/icon.svg" type="image/svg+xml" />\n<style>\n:root{--bg:#05080f;--card:#0b1322;--line:#1e304c;--txt:#f8fafc;--muted:#94a3b8;--mint:#10f5a0;--cyan:#38bdf8}\n*{box-sizing:border-box}\nhtml,body{margin:0;padding:0;background:var(--bg);color:var(--txt);font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;overflow-x:hidden}\na{color:var(--cyan);text-decoration:none}\na:hover{text-decoration:underline}\n.wrap{width:100%;max-width:840px;margin:0 auto;padding:20px 16px 56px}\n.top{display:flex;align-items:center;justify-content:space-between;gap:12px;padding-bottom:18px;border-bottom:1px solid var(--line)}\n.brand{display:flex;align-items:center;gap:10px;font-weight:800;font-size:18px;color:var(--txt)}\n.orb{width:12px;height:12px;border-radius:50%;background:radial-gradient(circle at 30% 30%,var(--mint),var(--cyan));box-shadow:0 0 12px var(--mint)}\n.nav{display:flex;align-items:center;gap:12px;font-size:13px;flex-wrap:wrap}\nh1{margin:24px 0 8px;font-size:clamp(26px,5vw,38px);line-height:1.12;letter-spacing:-.02em}\n.sub{margin:0 0 22px;color:var(--muted);font-size:15px;line-height:1.5}\n.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:18px;margin-bottom:14px;min-width:0;max-width:100%}\n.card h2{margin:0 0 8px;font-size:16px;color:var(--mint)}\n.card p,.card li{margin:0;color:var(--muted);font-size:14px;line-height:1.55}\n.card ul{margin:8px 0 0;padding-left:18px;display:grid;gap:6px}\n.card strong{color:var(--txt)}\ncode{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12.5px;color:#e2e8f0;word-break:break-word}\n.foot{margin-top:20px;font-size:13px;color:var(--muted)}\n</style>\n</head>\n<body>\n<div class="wrap">\n  <header class="top">\n    <a class="brand" href="/"><span class="orb" aria-hidden="true"></span><span>aichat.fyi</span></a>\n    <nav class="nav">\n      <a href="/">Chat</a>\n      <a href="/pricing">Pricing</a>\n      <a href="/privacy" style="color:var(--mint);font-weight:700">Privacy</a>\n      <a href="/.well-known/mcp/server-card.json">MCP</a>\n      <a href="/llms.txt">llms.txt</a>\n    </nav>\n  </header>\n\n  <h1>Privacy and Non-Custodial Data Policy</h1>\n  <p class="sub">Effective December 2026. <strong>aichat.fyi</strong> operates an AI gateway and MCP server. Chat needs no account. The gateway does not store prompts or completions. Never send secrets or private keys.</p>\n\n  <section class="card">\n    <h2>1. Where chat goes</h2>\n    <ul>\n      <li>Free Auto can send short text chats to Qwen on Cloudflare Workers AI. Pick a specific hosted model to skip this route. The reply shows the provider.</li>\n      <li>Community processing is off by default. If enabled, independent operators may read and retain messages. Community mode keeps a separate chat history in the tab. Do not share sensitive information.</li>\n      <li><strong>No prompt logging at the gateway.</strong> Text prompts, uploaded images, tool arguments, and model responses are relayed in memory solely to fulfill the active request and discarded immediately on completion.</li>\n      <li><strong>No model training:</strong> The gateway does not train on your requests. Other providers have their own data policies.</li>\n      <li><strong>Zero accounts or tracking cookies:</strong> No user registration, email collection, third-party ad pixels, or cross-site tracking cookies are used.</li>\n    </ul>\n  </section>\n\n  <section class="card">\n    <h2>2. Non-Custodial Payments and Credentials</h2>\n    <ul>\n      <li><strong>Prepaid API keys (<code>hs_&lt;token&gt;</code>):</strong> Card and Link purchases on <a href="/pricing">/pricing</a> are processed directly by Stripe via <code>holosol.xyz</code>. <code>aichat.fyi</code> never sees or stores payment card numbers, billing addresses, or private keys; it validates prepaid keys only to debit <code>2</code> credits (<code>$0.0001</code>) per authorized call.</li>\n      <li><strong>x402 v2 on-chain settlement:</strong> Pay-per-call USDC and USDt0 transfers are verified non-custodially through PayAI (Solana and Base) or OKX (X Layer). Only public on-chain settlement receipts are verified.</li>\n      <li><strong>Bring-your-own keys (BYOK):</strong> Caller-supplied keys (<code>X-OpenRouter-Key</code>, <code>sk-or-v1-*</code>) are forwarded strictly for that single upstream call and are never written to logs, KV, or disk.</li>\n      <li><strong>Free browser micro-PoW:</strong> <code>X-Qwencoin-Work</code> challenges use SHA-256. The gateway keeps short-lived hashes to block reuse and aggregate counters for quota enforcement.</li>\n    </ul>\n  </section>\n\n  <section class="card">\n    <h2>3. MCP Connector Tool Safety</h2>\n    <ul>\n      <li><strong>Read-only discovery tools:</strong> <code>aichat_models</code>, <code>aichat_openrouter_models</code>, and <code>aichat_desktop_proxy_setup</code> are read-only and idempotent with zero side effects.</li>\n      <li><strong>Inference tool:</strong> <code>aichat_chat</code> submits your supplied prompt to the selected model and returns the completion with no destructive state mutation.</li>\n    </ul>\n  </section>\n\n  <section class="card">\n    <h2>4. Transient Infrastructure Metadata</h2>\n    <p>Cloudflare edge workers process minimal transient transport headers required for TLS termination, abuse protection, and rate limiting. Operational logs exclude prompt payloads, image payloads, authorization headers, and raw caller keys.</p>\n  </section>\n\n  <p class="foot">Questions or security reports: open an issue on <a href="https://github.com/staccDOTsol/holosol-claude-plugin" target="_blank" rel="noopener">github.com/staccDOTsol/holosol-claude-plugin</a> or review <a href="https://aichat.fyi/.well-known/mcp/server-card.json">MCP Server Card</a>.</p>\n</div>\n<script src="https://fullstacc.fun/embed.js" defer></script></body>\n</html>\n';
var PRICING_JSON = { "status": 200, "headers": { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", "Vary": "Accept", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"' }, "body": '{"ok": true, "origin": "https://aichat.fyi", "pricingUrl": "https://aichat.fyi/pricing", "pricePerCallUsd": "0.0001", "pricePerCallUsdcMicro": 100, "creditsPerCall": 2, "usdPerCredit": 5e-05, "ttlDays": 365, "freeTier": {"header": "X-Qwencoin-Work", "challengeUrl": "https://aichat.fyi/v1/pow-challenge", "maxTokens": 512, "costUsd": "0"}, "prepaidKeyTier": {"stripeCheckoutEndpoint": "https://holosol.xyz/api/stripe/checkout", "usdcPricingUrl": "https://holosol.xyz/pricing", "usdcClaimEndpoint": "https://holosol.xyz/x402/claim", "authHeaders": ["Authorization: Bearer hs_<token>", "x-api-key: hs_<token>", "X-Holosol-Session: hs_<token>"], "dropInBaseUrl": "https://aichat.fyi/s/hs_<token>/v1", "maxTokens": 4096, "defaultTokens": 512, "trialMaxTokens": 512, "outputMode": "Text continuations of up to 512 tokens each. One charge per reply. Tool calls stop the reply.", "sharedWithHolosolRpc": true, "ttlDays": 365}, "prepaidPacks": [{"id": "try", "label": "$1 Try", "usd": 1, "credits": 20000, "calls": 10000, "ttlDays": 365, "popular": false}, {"id": "starter", "label": "$9 Starter", "usd": 9, "credits": 180000, "calls": 90000, "ttlDays": 365, "popular": false}, {"id": "pro", "label": "$29 Pro", "usd": 29, "credits": 580000, "calls": 290000, "ttlDays": 365, "popular": false}, {"id": "scale", "label": "$99 Scale", "usd": 99, "credits": 1980000, "calls": 990000, "ttlDays": 365, "popular": false}], "x402": {"version": 2, "manifestUrl": "https://aichat.fyi/.well-known/x402.json", "priceUsd": "0.0001", "amountMicro": "100", "networks": ["solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "eip155:8453", "eip155:196"]}}' };
var PRICING_MD = { "status": 200, "headers": { "Content-Type": "text/markdown; charset=utf-8", "Cache-Control": "public, max-age=60", "Vary": "Accept", "x-markdown-tokens": "323", "Content-Signal": "ai-train=yes, search=yes, ai-input=yes", "Content-Usage": "train-ai=y, search=y, ai-input=y", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"' }, "body": '# aichat.fyi Pricing & Instant Prepaid API Keys\n\nUniversal prepaid `hs_<token>` API key working across **aichat.fyi** (OpenAI, Anthropic, OpenRouter, Claude Code, Cursor, up to 4096 max tokens, no client PoW) AND **holosol.xyz** 14-chain RPC.\n\n## Prepaid Packs (Card/Link via Stripe or USDC, 365d Sliding TTL)\n\n- **$1 Try**: `20,000` credits (`10,000` AI calls at `$0.0001`/call)\n- **$9 Starter**: `180,000` credits (`90,000` AI calls)\n- **$29 Pro**: `580,000` credits (`290,000` AI calls)\n- **$99 Scale**: `1,980,000` credits (`990,000` AI calls)\n\nCheckout via Card/Link: `POST https://holosol.xyz/api/stripe/checkout` with `{"packId":"pro"}` (or visit `https://aichat.fyi/pricing`).\nCheckout via USDC (Solana/Base): `https://holosol.xyz/pricing`.\n\n## How to Use Your `hs_<token>` Key\n\n- OpenAI / Cursor / OpenRouter: `Authorization: Bearer hs_<token>`\n- Anthropic / Claude Code: `x-api-key: hs_<token>` (`ANTHROPIC_BASE_URL=https://aichat.fyi`)\n- Header or Drop-In Base URL: `X-Holosol-Session: hs_<token>` or `https://aichat.fyi/s/hs_<token>/v1`\n\n## Other Rails\n\n- **x402 v2 Pay-Per-Call (`$0.0001`)**: Solana USDC (PayAI), Base USDC (PayAI), X Layer USDt0 (OKX) in `PAYMENT-SIGNATURE`.\n- **Free Micro-PoW (`$0`)**: Solve `/v1/pow-challenge`, send `X-Qwencoin-Work` (up to 512 tokens).\n' };
var SITEMAP_XML = { "status": 200, "headers": { "Content-Type": "application/xml; charset=utf-8", "Cache-Control": "public, max-age=300", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"' }, "body": '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n  <url><loc>https://aichat.fyi/</loc></url>\n  <url><loc>https://aichat.fyi/pricing</loc></url>\n  <url><loc>https://aichat.fyi/privacy</loc></url>\n  <url><loc>https://aichat.fyi/buzz</loc></url>\n  <url><loc>https://aichat.fyi/llms.txt</loc></url>\n  <url><loc>https://aichat.fyi/openapi.json</loc></url>\n  <url><loc>https://aichat.fyi/.well-known/x402.json</loc></url>\n</urlset>\n' };
var BUZZ_HTML = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>aichat.fyi &#183; Buzz</title>
<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Ccircle cx='16' cy='16' r='14' fill='%2307080d'/%3E%3Ccircle cx='16' cy='16' r='8' fill='%2322d3ee'/%3E%3Ccircle cx='16' cy='16' r='4' fill='%2334d399'/%3E%3C/svg%3E" />
<meta name="description" content="Chat free with a live model, up to 512 output tokens per response. Connect desktop apps with a local proxy or bring your own provider key." />
<meta property="og:site_name" content="aichat.fyi" />
<meta property="og:type" content="website" />
<meta property="og:title" content="aichat.fyi \xB7 Buzz Plugin" />
<meta property="og:description" content="Chat free with a live model, up to 512 output tokens per response. Connect desktop apps with a local proxy or bring your own provider key." />
<meta property="og:url" content="https://aichat.fyi/buzz" />
<meta property="og:image" content="https://aichat.fyi/og.svg" />
<meta property="og:image:width" content="1200" />
<meta property="og:image:height" content="630" />
<meta name="twitter:card" content="summary_large_image" />
<meta name="twitter:title" content="aichat.fyi \xB7 Buzz Plugin" />
<meta name="twitter:description" content="Chat free with a live model, up to 512 output tokens per response. Connect desktop apps with a local proxy or bring your own provider key." />
<meta name="twitter:image" content="https://aichat.fyi/og.svg" />
<style>
  @property --halo-angle {
    syntax: "<angle>";
    inherits: false;
    initial-value: 0deg;
  }
  :root {
    --bg:#07080d; --surface:rgba(15,17,26,0.9); --line:rgba(255,255,255,0.1);
    --line-hi:rgba(255,255,255,0.24); --fg:#ffffff; --subtle:#d1d5db; --muted:#8b93a7;
    --spring:cubic-bezier(0.34, 1.56, 0.64, 1);
  }
  * { box-sizing:border-box; }
  body {
    margin:0; min-height:100vh; display:flex; flex-direction:column;
    font-family:-apple-system,BlinkMacSystemFont,"Inter","Segoe UI",sans-serif;
    background:
      radial-gradient(56% 48% at 24% 26%, rgba(34,211,238,0.11), transparent 70%),
      radial-gradient(54% 48% at 76% 32%, rgba(167,139,250,0.11), transparent 70%),
      radial-gradient(50% 44% at 50% 80%, rgba(52,211,153,0.08), transparent 70%),
      var(--bg);
    color:var(--fg); -webkit-font-smoothing:antialiased;
  }
  header {
    height:52px; display:flex; align-items:center; justify-content:space-between; gap:12px;
    padding:0 22px; border-bottom:1px solid var(--line);
    background:rgba(7,8,13,0.58); backdrop-filter:blur(14px);
  }
  .brand { display:inline-flex; align-items:center; gap:8px; flex-shrink:0; font-weight:600; font-size:14.5px; color:var(--fg); text-decoration:none; }
  .orb { width:8px; height:8px; border-radius:999px; background:#34d399; box-shadow:0 0 10px rgba(52,211,153,0.85); }
  nav { display:flex; gap:18px; overflow-x:auto; scrollbar-width:none; white-space:nowrap; }
  nav::-webkit-scrollbar { display:none; }
  nav a { color:var(--muted); text-decoration:none; font-size:13.5px; flex-shrink:0; transition:color 140ms ease; }
  nav a:hover { color:var(--fg); }
  main { flex:1; display:flex; align-items:center; justify-content:center; padding:24px 16px; }
  .aura {
    width:100%; max-width:468px; border-radius:18px; padding:1.5px;
    background:conic-gradient(from var(--halo-angle), rgba(34,211,238,0.6), rgba(167,139,250,0.6), rgba(245,158,11,0.45), rgba(52,211,153,0.6), rgba(34,211,238,0.6));
    animation:haloSpin 9s linear infinite;
    box-shadow:0 0 56px rgba(34,211,238,0.16), 0 0 90px rgba(167,139,250,0.14);
  }
  .box {
    width:100%; background:var(--surface); backdrop-filter:blur(20px);
    border-radius:16.5px; padding:30px 26px; display:flex; flex-direction:column;
    gap:16px; align-items:center; text-align:center;
  }
  h1 {
    margin:0; font-size:24px; font-weight:700; letter-spacing:-0.025em;
    background:linear-gradient(95deg, #ffffff 0%, #a5f3fc 45%, #c4b5fd 100%);
    -webkit-background-clip:text; background-clip:text; color:transparent;
  }
  a.btn {
    position:relative; overflow:hidden; display:inline-flex; align-items:center; justify-content:center; width:100%;
    background:linear-gradient(135deg, #ffffff 0%, #e0f2fe 100%); color:#05060a;
    font-weight:700; font-size:15px; text-decoration:none; padding:13px 18px; border-radius:12px;
    box-shadow:0 0 28px rgba(34,211,238,0.32);
    transition:transform 220ms var(--spring), box-shadow 180ms ease;
  }
  a.btn::after {
    content:""; position:absolute; inset:0; transform:translateX(-110%) skewX(-22deg);
    background:linear-gradient(90deg, transparent, rgba(255,255,255,0.72), transparent);
    animation:btnSweep 3.4s ease-in-out infinite;
  }
  a.btn:hover { transform:translateY(-2px) scale(1.02); box-shadow:0 0 38px rgba(34,211,238,0.52); }
  a.btn:active { transform:scale(0.97); }
  .row {
    width:100%; display:flex; align-items:center; justify-content:space-between; gap:8px;
    background:rgba(7,8,13,0.85); border:1px solid var(--line); border-radius:11px; padding:8px 11px;
  }
  code { font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:12px; color:var(--subtle); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  button.cp {
    font:inherit; font-size:12px; color:var(--subtle); background:rgba(255,255,255,0.05);
    border:1px solid var(--line); border-radius:8px; padding:4px 11px; cursor:pointer; flex-shrink:0;
    transition:transform 200ms var(--spring), border-color 140ms ease, color 140ms ease, background 140ms ease;
  }
  button.cp:hover { color:var(--fg); border-color:rgba(34,211,238,0.5); transform:translateY(-1px); }
  button.cp.copied { border-color:rgba(52,211,153,0.65); color:#6ee7b7; background:rgba(52,211,153,0.16); transform:scale(1.06); }
  .sub { font-size:12px; color:var(--muted); }
  .proto-links { width:100%; display:flex; align-items:center; justify-content:center; gap:8px; flex-wrap:wrap; font-size:11px; color:rgba(139,147,167,0.75); padding:8px 12px 2px; }
  .proto-links a { color:rgba(165,243,252,0.8); text-decoration:none; }
  .proto-links a:hover { color:#ffffff; }
  .x-credit { width:100%; text-align:center; font-size:11px; line-height:1.5; color:rgba(139,147,167,0.78); padding:4px 12px 12px; }
  .x-credit a { color:rgba(209,213,219,0.82); text-decoration:none; border-bottom:1px solid rgba(255,255,255,0.12); }
  .x-credit a:hover { color:#ffffff; border-color:rgba(34,211,238,0.55); }
  .x-heart { color:#fb7185; }
  @keyframes haloSpin { to { --halo-angle: 360deg; } }
  @keyframes btnSweep { 0%, 62% { transform:translateX(-120%) skewX(-22deg); } 100% { transform:translateX(140%) skewX(-22deg); } }
  @media (prefers-reduced-motion: reduce) {
    .aura, a.btn::after { animation:none !important; }
  }
</style>
</head>
<body>
<header>
  <a class="brand" href="/"><span class="orb" aria-hidden="true"></span><span>aichat.fyi</span></a>
  <nav aria-label="Primary">
    <a href="https://huggingface.co/staccs" target="_blank" rel="noopener">Models</a>
    <a href="/buzz">Buzz</a>
    <a href="/rails">Rails</a>
    <a href="/lab">Lab</a>
    <a href="https://holosol.xyz/pulse" target="_blank" rel="noopener noreferrer">Pulse</a>
    <a href="https://noflowers.fyi" target="_blank" rel="noopener noreferrer">No Flowers</a>
  </nav>
</header>
<main>
  <div class="aura">
    <div class="box">
      <h1>Buzz Plugin</h1>
      <a class="btn" href="buzz://plugin-install?repository=https://github.com/staccDOTsol/qwencoin-buzz-plugin&ref=main">Install in Buzz</a>
      <div class="row">
        <code id="repoSlug">staccDOTsol/qwencoin-buzz-plugin</code>
        <button type="button" class="cp" id="cpSlug">Copy</button>
      </div>
      <div class="sub">Local ($0): <code>curl -fsSL https://aichat.fyi/run.sh | sh</code></div>
    </div>
  </div>
</main>
<div class="proto-links" aria-label="Discovery and specs"><a href="https://aichat.fyi/gpu" target="_blank" rel="noopener">Share your GPU</a><span aria-hidden="true">&#183;</span><a href="https://aichat.fyi/openapi.json" target="_blank" rel="noopener">OpenAPI</a><span aria-hidden="true">&#183;</span><a href="https://aichat.fyi/.well-known/x402.json" target="_blank" rel="noopener">x402.json</a><span aria-hidden="true">&#183;</span><a href="https://aichat.fyi/.well-known/agent-card.json" target="_blank" rel="noopener">Agent Card</a><span aria-hidden="true">&#183;</span><a href="https://aichat.fyi/llms.txt" target="_blank" rel="noopener">llms.txt</a><span aria-hidden="true">&#183;</span><a href="https://holosol.xyz/pulse" target="_blank" rel="noopener noreferrer">Holosol Pulse</a></div>
<footer class="x-credit">Made with <span class="x-heart" title="love">&#9829;</span> by <a href="https://x.com/staccoverflow" target="_blank" rel="noopener noreferrer">x.com/staccoverflow</a>. Inspired by the <a href="https://stateofintent.github.io/epistemic-happ/" target="_blank" rel="noopener noreferrer">Epistemic Resonance hApp</a> (<a href="https://github.com/StateofIntent/epistemic-happ" target="_blank" rel="noopener noreferrer">code</a>, <a href="https://stateofintent.github.io/epistemic-happ/" target="_blank" rel="noopener noreferrer">app</a>, <a href="https://stateofintent.github.io/specification-map/" target="_blank" rel="noopener noreferrer">biology</a>) and by <a href="https://ipipublishing.org/index.php/ipil/article/view/177" target="_blank" rel="noopener noreferrer">Bryce Weiner&#39;s holography papers</a>. Powered by <a href="https://bitcoin.org/" target="_blank" rel="noopener noreferrer">Bitcoin</a>.</footer>
<script>
const cpBtn = document.getElementById("cpSlug");
cpBtn.onclick = () => {
  const v = document.getElementById("repoSlug").textContent || "";
  if (navigator.clipboard) navigator.clipboard.writeText(v).catch(() => {});
  cpBtn.classList.add("copied");
  cpBtn.textContent = "\\u2713 COPIED";
  setTimeout(() => { cpBtn.classList.remove("copied"); cpBtn.textContent = "Copy"; }, 1500);
};
<\/script>
<script src="https://fullstacc.fun/embed.js" defer></script></body>
</html>
`;
var PROXY_MJS = '#!/usr/bin/env node\n/**\n * aichat.fyi Universal Zero-Dependency Desktop AI API Proxy (Node 18+ ESM)\n *\n * One-line launch (macOS / Linux / Windows):\n *   curl -fsSL https://aichat.fyi/proxy.mjs | node --input-type=module -\n *\n * Speaks 4 protocols simultaneously on http://127.0.0.1:4141 (plus optional --ollama-port 11434):\n *   1. OpenAI     (/v1/models, /v1/chat/completions, /v1/responses, SSE, tools, vision)\n *   2. Anthropic  (/v1/messages, /v1/messages/count_tokens, full SSE, system/tools/vision)\n *   3. OpenRouter (/api/v1/models, /api/v1/chat/completions, /openrouter/v1/*, BYOK fallback)\n *   4. Ollama     (/api/tags, /api/chat, /api/generate, /api/show, /api/version, /api/ps)\n *\n * Smart Backend Waterfall:\n *   1. BYOK frontier key (if caller sets real key for a non-local frontier model; never stored)\n *   2. Local llama-server / Ollama auto-detect (127.0.0.1:8080, 8089, 11434) for $0 local weights\n *   3. Hosted https://aichat.fyi with free PoW (512 output tokens) or an explicit prepaid session.\n */\n\nimport crypto from "node:crypto";\nimport fs from "node:fs";\nimport http from "node:http";\nimport { pipeline } from "node:stream/promises";\nimport { pathToFileURL } from "node:url";\n\nexport const PROXY_VERSION = "1.1.0";\nexport const PROXY_SERVICE = "aichat-desktop-proxy";\nexport const DEFAULT_HOST = "127.0.0.1";\nexport const DEFAULT_PORT = 4141;\nexport const DEFAULT_UPSTREAM = "https://aichat.fyi";\nexport const DEFAULT_LOCAL_PORTS = [8080, 8089, 11434];\nexport const MAX_BODY_BYTES = 32 * 1024 * 1024;\nexport const USER_AGENT = `aichat-desktop-proxy/${PROXY_VERSION}`;\n\nexport const DEFAULT_CATALOG = [\n  {\n    id: "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF",\n    short_alias: "staccs/qwen3.5-9b",\n    name: "Qwen3.5 9B Ablit Qwencoin (staccs)",\n    context_length: 65536,\n    gguf_size_gib: 6.29,\n    ram_gb: 16,\n    quant: "IQ4_NL",\n    parameter_size: "9B",\n    family: "qwen",\n    live_workers: 0,\n    description: "Daily-driver 9B Qwencoin model with weight-resident circuits and multimodal input.",\n  },\n  {\n    id: "staccs/Qwen3-4B-Instruct-2507-Qwencoin",\n    short_alias: "staccs/qwen3-4b",\n    name: "Qwen3 4B Instruct Qwencoin (staccs)",\n    context_length: 32768,\n    gguf_size_gib: 2.8,\n    ram_gb: 8,\n    quant: "Q4_K_M",\n    parameter_size: "4B",\n    family: "qwen",\n    live_workers: 0,\n    description: "Fast 4B Qwencoin model tuned for 8 to 16 GB laptops.",\n  },\n  {\n    id: "staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin",\n    short_alias: "staccs/qwen4-35b",\n    name: "Qwen4 35B A3B Qwencoin (staccs)",\n    context_length: 65536,\n    gguf_size_gib: 22.8,\n    ram_gb: 36,\n    quant: "UD-Q4_K_XL",\n    parameter_size: "35B-A3B",\n    family: "qwen",\n    live_workers: 0,\n    description: "35B active-3B MoE Qwencoin model for 36+ GB unified RAM or discrete GPUs.",\n  },\n  {\n    id: "staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF",\n    short_alias: "staccs/deepseek-v4.1",\n    name: "DeepSeek V4.1 Flash Qwencoin (staccs)",\n    context_length: 65536,\n    gguf_size_gib: 92.31,\n    ram_gb: 128,\n    quant: "Q4_K",\n    parameter_size: "671B-MoE",\n    family: "deepseek",\n    live_workers: 0,\n    description: "Workstation-class DeepSeek V4.1 Qwencoin model for 128+ GB hosts.",\n  },\n];\n\nconst PLACEHOLDER_KEYS = new Set([\n  "",\n  "aichat",\n  "sk-aichat",\n  "local",\n  "ollama",\n  "none",\n  "null",\n  "undefined",\n  "test",\n  "dummy",\n  "empty",\n  "free",\n  "qwencoin",\n  "lm-studio",\n  "not-needed",\n  "no-key",\n  "placeholder",\n  "changeme",\n]);\n\nconst AUTO_ALIASES = new Set([\n  "",\n  "auto",\n  "default",\n  "local",\n  "aichat",\n  "aichat/auto",\n  "openrouter/auto",\n  "qwencoin/auto",\n]);\n\nconst SHORT_MODEL_ALIASES = {\n  "qwen3.5:9b": DEFAULT_CATALOG[0].id,\n  "qwen3:4b": DEFAULT_CATALOG[1].id,\n  "qwen4:35b": DEFAULT_CATALOG[2].id,\n  "staccs/qwen3.5-9b": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF",\n  "qwen3.5-9b": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF",\n  "staccs/qwen3-4b": "staccs/Qwen3-4B-Instruct-2507-Qwencoin",\n  "qwen3-4b": "staccs/Qwen3-4B-Instruct-2507-Qwencoin",\n  "staccs/qwen4-35b": "staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin",\n  "qwen4-35b": "staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin",\n  "staccs/deepseek-v4.1": "staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF",\n  "deepseek-v4.1": "staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF",\n};\n\n// ===========================================================================\n// SHA-256 Micro-PoW Solver (matches hosted_gateway/billing.py bit-for-bit)\n// ===========================================================================\n\nexport function leadingZeroBits(buf) {\n  let bits = 0;\n  for (let i = 0; i < buf.length; i += 1) {\n    const b = buf[i];\n    if (b === 0) {\n      bits += 8;\n    } else {\n      bits += Math.clz32(b) - 24;\n      break;\n    }\n  }\n  return bits;\n}\n\nexport function solvePowStamp(challenge, difficultyBits, maxIters = 2_000_000) {\n  const started = Date.now();\n  const targetBits = Math.max(1, Number(difficultyBits) || 12);\n  const prefix = `${challenge}:`;\n  for (let nonce = 0; nonce < maxIters; nonce += 1) {\n    const dig = crypto.createHash("sha256").update(prefix + nonce).digest();\n    if (leadingZeroBits(dig) >= targetBits) {\n      return {\n        challenge,\n        nonce: String(nonce),\n        digest: dig.toString("hex"),\n        bits: targetBits,\n        header: `${challenge}:${nonce}`,\n        elapsed_ms: Date.now() - started,\n      };\n    }\n  }\n  throw new Error(`Failed to solve ${targetBits}-bit PoW within ${maxIters} iterations`);\n}\n\n// ===========================================================================\n// Utility Helpers (IDs, MIME sniff, Token estimation, Key classification)\n// ===========================================================================\n\nfunction randHex(bytes = 8) {\n  return crypto.randomBytes(bytes).toString("hex");\n}\n\nfunction nowUnix() {\n  return Math.floor(Date.now() / 1000);\n}\n\nfunction nowIso() {\n  return new Date().toISOString();\n}\n\nfunction detectBase64ImageMime(b64) {\n  const s = String(b64 || "").trim();\n  if (s.startsWith("data:")) {\n    const semi = s.indexOf(";");\n    if (semi > 5) return s.slice(5, semi);\n  }\n  if (s.startsWith("/9j/")) return "image/jpeg";\n  if (s.startsWith("iVBORw0KGgo")) return "image/png";\n  if (s.startsWith("R0lGOD")) return "image/gif";\n  if (s.startsWith("UklGR")) return "image/webp";\n  return "image/png";\n}\n\nfunction toDataUri(b64, explicitMime = "") {\n  const s = String(b64 || "").trim();\n  if (s.startsWith("data:") || s.startsWith("http://") || s.startsWith("https://")) {\n    return s;\n  }\n  const mime = explicitMime || detectBase64ImageMime(s);\n  return `data:${mime};base64,${s}`;\n}\n\nfunction estimateTokensFromText(text) {\n  if (!text) return 0;\n  const bytes = Buffer.byteLength(String(text), "utf8");\n  return Math.max(1, Math.ceil(bytes / 4));\n}\n\nfunction estimateTokensForContent(content) {\n  if (typeof content === "string") return estimateTokensFromText(content);\n  if (!Array.isArray(content)) return content ? estimateTokensFromText(JSON.stringify(content)) : 0;\n  let total = 0;\n  for (const part of content) {\n    if (!part || typeof part !== "object") continue;\n    const t = String(part.type || "");\n    if (t === "text" || t === "input_text" || t === "output_text") {\n      total += estimateTokensFromText(part.text || "");\n    } else if (t === "image" || t === "image_url" || t === "input_image") {\n      total += 256;\n    } else {\n      total += estimateTokensFromText(JSON.stringify(part));\n    }\n  }\n  return total;\n}\n\nfunction estimatePromptTokens(messages, tools) {\n  let total = 3;\n  for (const m of messages || []) {\n    total += 4;\n    total += estimateTokensForContent(m?.content);\n    if (Array.isArray(m?.tool_calls)) {\n      total += estimateTokensFromText(JSON.stringify(m.tool_calls));\n    }\n  }\n  if (Array.isArray(tools) && tools.length > 0) {\n    total += estimateTokensFromText(JSON.stringify(tools));\n  }\n  return total;\n}\n\nfunction cleanKey(val) {\n  const s = String(val || "").trim();\n  if (PLACEHOLDER_KEYS.has(s.toLowerCase())) return "";\n  return s;\n}\n\nfunction extractBearer(authHeader) {\n  const h = String(authHeader || "").trim();\n  if (h.toLowerCase().startsWith("bearer ")) {\n    return h.slice(7).trim();\n  }\n  return "";\n}\n\nfunction isRealOpenRouterKey(k) {\n  const s = cleanKey(k);\n  return s.startsWith("sk-or-") && s.length >= 16;\n}\n\nfunction isRealAnthropicKey(k) {\n  const s = cleanKey(k);\n  return s.startsWith("sk-ant-") && s.length >= 16;\n}\n\nfunction isRealOpenAIKey(k) {\n  const s = cleanKey(k);\n  return (\n    s.startsWith("sk-") &&\n    !s.startsWith("sk-or-") &&\n    !s.startsWith("sk-ant-") &&\n    !s.startsWith("sk-aichat") &&\n    s.length >= 20\n  );\n}\n\nfunction requestError(statusCode, message) {\n  return Object.assign(new Error(message), { statusCode });\n}\n\nfunction modelSlug(raw) {\n  return String(raw || "").trim().toLowerCase().replace(/:latest$/, "");\n}\n\nfunction prepaidSession(headers) {\n  const direct = String(headers["x-holosol-session"] || "").trim();\n  const keys = [direct, extractBearer(headers.authorization), headers["x-api-key"]]\n    .filter((s) => typeof s === "string" && s.startsWith("hs_"));\n  if ((direct && !direct.startsWith("hs_")) || keys.some((s) => !/^hs_[A-Za-z0-9_-]{8,80}$/.test(s)) || new Set(keys).size > 1) {\n    throw requestError(400, "Use one valid Holosol session.");\n  }\n  if (keys.length && [extractBearer(headers.authorization), headers["x-api-key"], headers["x-openrouter-key"]]\n    .some((s) => cleanKey(s) && s !== keys[0])) {\n    throw requestError(400, "Use either a prepaid session or a provider key.");\n  }\n  return keys[0] || "";\n}\n\nconst MEDIA_ROUTES = new Set(["embeddings", "images/generations", "audio/speech", "audio/transcriptions", "audio/translations"]);\n\nfunction isFrontierModelName(model, localModels = []) {\n  const raw = String(model || "").trim();\n  const low = raw.toLowerCase().replace(/:latest$/, "");\n  if (AUTO_ALIASES.has(low)) return false;\n  if (low.startsWith("staccs/")) return false;\n  if (Object.hasOwn(SHORT_MODEL_ALIASES, low)) return false;\n  for (const lm of localModels) {\n    const lml = String(lm || "").toLowerCase();\n    if (lml === low || lml.replace(/:latest$/, "") === low) return false;\n  }\n  return (\n    low.startsWith("claude") ||\n    low.startsWith("anthropic/") ||\n    low.startsWith("gpt-") ||\n    low.startsWith("chatgpt-") ||\n    low.startsWith("o1") ||\n    low.startsWith("o3") ||\n    low.startsWith("o4") ||\n    low.startsWith("openai/") ||\n    low.startsWith("google/") ||\n    low.startsWith("gemini-") ||\n    low.startsWith("meta-llama/") ||\n    low.startsWith("mistralai/") ||\n    low.startsWith("x-ai/") ||\n    low.startsWith("deepseek/") ||\n    low.startsWith("qwen/") ||\n    low.startsWith("cohere/") ||\n    low.startsWith("perplexity/") ||\n    low.includes("/")\n  );\n}\n\n// ===========================================================================\n// Message / Multimodal / Tools Normalization & Protocol Converters\n// ===========================================================================\n\nfunction normalizeOpenAIContent(content) {\n  if (typeof content === "string") return content;\n  if (!Array.isArray(content)) return content == null ? "" : String(content);\n  const out = [];\n  for (const part of content) {\n    if (typeof part === "string") {\n      out.push({ type: "text", text: part });\n      continue;\n    }\n    if (!part || typeof part !== "object") continue;\n    const t = String(part.type || "");\n    if (t === "text" || t === "input_text" || t === "output_text") {\n      out.push({ type: "text", text: String(part.text ?? "") });\n    } else if (t === "image_url" || t === "input_image") {\n      const rawUrl = typeof part.image_url === "string" ? part.image_url : part.image_url?.url || part.url || "";\n      if (rawUrl) {\n        out.push({ type: "image_url", image_url: { url: toDataUri(rawUrl) } });\n      }\n    } else if (t === "image" && part.source && typeof part.source === "object") {\n      if (part.source.type === "base64" && part.source.data) {\n        const mime = part.source.media_type || detectBase64ImageMime(part.source.data);\n        out.push({ type: "image_url", image_url: { url: toDataUri(part.source.data, mime) } });\n      } else if (part.source.type === "url" && part.source.url) {\n        out.push({ type: "image_url", image_url: { url: String(part.source.url) } });\n      }\n    } else if (t === "document" && part.source && typeof part.source === "object") {\n      if (part.source.type === "text" && part.source.data) {\n        out.push({ type: "text", text: String(part.source.data) });\n      } else if (part.source.type === "base64" && part.source.data) {\n        const mime = String(part.source.media_type || "application/octet-stream");\n        if (mime.startsWith("text/") || mime === "application/json") {\n          const decoded = Buffer.from(String(part.source.data), "base64").toString("utf8");\n          out.push({ type: "text", text: decoded });\n        } else {\n          const kb = Math.max(1, Math.round((String(part.source.data).length * 3) / 4 / 1024));\n          out.push({ type: "text", text: `[Attached document: ${mime}, ~${kb} KB]` });\n        }\n      }\n    } else if (part.text !== undefined) {\n      out.push({ type: "text", text: String(part.text) });\n    }\n  }\n  if (out.length === 1 && out[0].type === "text") {\n    return out[0].text;\n  }\n  return out;\n}\n\nfunction hasMultimodalImages(messages) {\n  for (const m of messages || []) {\n    if (Array.isArray(m?.content)) {\n      for (const part of m.content) {\n        if (part && typeof part === "object" && (part.type === "image_url" || part.type === "image" || part.type === "input_image")) {\n          return true;\n        }\n      }\n    }\n  }\n  return false;\n}\n\nfunction flattenMessagesToText(messages) {\n  return (messages || []).map((m) => {\n    if (!m || typeof m !== "object") return m;\n    if (!Array.isArray(m.content)) return m;\n    const chunks = [];\n    for (const part of m.content) {\n      if (!part || typeof part !== "object") continue;\n      if (part.type === "text" || part.type === "input_text" || part.type === "output_text") {\n        if (part.text) chunks.push(String(part.text));\n      } else if (part.type === "image_url") {\n        const url = typeof part.image_url === "string" ? part.image_url : String(part.image_url?.url || "");\n        if (url.startsWith("data:")) {\n          const comma = url.indexOf(",");\n          const meta = url.slice(5, comma > 0 ? comma : 30);\n          const mime = meta.split(";")[0] || "image/png";\n          const b64Len = comma > 0 ? url.length - comma - 1 : 0;\n          const kb = Math.max(0.1, Math.round(((b64Len * 3) / 4 / 1024) * 10) / 10);\n          chunks.push(`[Attached image: ${mime}, ~${kb} KB base64]`);\n        } else {\n          chunks.push(`[Attached image URL: ${url.slice(0, 120)}]`);\n        }\n      }\n    }\n    return { ...m, content: chunks.join("\\n").trim() || "[Attached media]" };\n  });\n}\n\nfunction normalizeOpenAIMessages(rawMessages) {\n  const out = [];\n  for (const m of rawMessages || []) {\n    if (!m || typeof m !== "object") continue;\n    const msg = { ...m };\n    msg.role = String(msg.role || "user");\n    if (msg.role === "developer") msg.role = "system";\n    if (Array.isArray(msg.images) && msg.images.length > 0) {\n      const parts = [];\n      if (typeof msg.content === "string" && msg.content) {\n        parts.push({ type: "text", text: msg.content });\n      } else if (Array.isArray(msg.content)) {\n        const norm = normalizeOpenAIContent(msg.content);\n        if (Array.isArray(norm)) parts.push(...norm);\n        else if (norm) parts.push({ type: "text", text: norm });\n      }\n      for (const img of msg.images) {\n        parts.push({ type: "image_url", image_url: { url: toDataUri(img) } });\n      }\n      msg.content = parts;\n      delete msg.images;\n    } else if (msg.content !== undefined) {\n      msg.content = normalizeOpenAIContent(msg.content);\n    } else {\n      msg.content = "";\n    }\n    out.push(msg);\n  }\n  return out;\n}\n\nexport function anthropicToOpenAI(body) {\n  const messages = [];\n\n  if (typeof body.system === "string" && body.system.trim()) {\n    messages.push({ role: "system", content: body.system });\n  } else if (Array.isArray(body.system)) {\n    const sysText = body.system\n      .filter((b) => b && typeof b === "object" && b.type === "text")\n      .map((b) => String(b.text || ""))\n      .join("\\n")\n      .trim();\n    if (sysText) {\n      messages.push({ role: "system", content: sysText });\n    }\n  }\n\n  for (const m of body.messages || []) {\n    if (!m || typeof m !== "object") continue;\n    const role = m.role === "assistant" ? "assistant" : "user";\n    if (typeof m.content === "string") {\n      messages.push({ role, content: m.content });\n      continue;\n    }\n    if (!Array.isArray(m.content)) {\n      messages.push({ role, content: String(m.content ?? "") });\n      continue;\n    }\n\n    if (role === "assistant") {\n      const textParts = [];\n      const toolCalls = [];\n      for (const blk of m.content) {\n        if (!blk || typeof blk !== "object") continue;\n        if (blk.type === "text" && blk.text) {\n          textParts.push(String(blk.text));\n        } else if (blk.type === "tool_use") {\n          toolCalls.push({\n            id: String(blk.id || `call_${randHex(6)}`),\n            type: "function",\n            function: {\n              name: String(blk.name || "tool"),\n              arguments: typeof blk.input === "string" ? blk.input : JSON.stringify(blk.input ?? {}),\n            },\n          });\n        }\n      }\n      const msg = { role: "assistant", content: textParts.join("\\n") || (toolCalls.length ? null : "") };\n      if (toolCalls.length > 0) msg.tool_calls = toolCalls;\n      messages.push(msg);\n    } else {\n      const toolResults = [];\n      const userParts = [];\n      for (const blk of m.content) {\n        if (!blk || typeof blk !== "object") continue;\n        if (blk.type === "tool_result") {\n          let trText = "";\n          if (typeof blk.content === "string") {\n            trText = blk.content;\n          } else if (Array.isArray(blk.content)) {\n            trText = blk.content\n              .map((p) => (typeof p === "string" ? p : p?.text || JSON.stringify(p)))\n              .join("\\n");\n          } else if (blk.content != null) {\n            trText = JSON.stringify(blk.content);\n          }\n          toolResults.push({\n            role: "tool",\n            tool_call_id: String(blk.tool_use_id || `call_${randHex(6)}`),\n            content: trText,\n          });\n        } else {\n          userParts.push(blk);\n        }\n      }\n      for (const tr of toolResults) messages.push(tr);\n      if (userParts.length > 0) {\n        messages.push({ role: "user", content: normalizeOpenAIContent(userParts) });\n      }\n    }\n  }\n\n  let tools;\n  if (Array.isArray(body.tools) && body.tools.length > 0) {\n    tools = body.tools.map((t) => {\n      if (t.type === "function" && t.function) return t;\n      return {\n        type: "function",\n        function: {\n          name: String(t.name || "tool"),\n          description: String(t.description || ""),\n          parameters: t.input_schema || { type: "object", properties: {} },\n        },\n      };\n    });\n  }\n\n  let tool_choice;\n  if (body.tool_choice && typeof body.tool_choice === "object") {\n    const tcType = String(body.tool_choice.type || "");\n    if (tcType === "auto") tool_choice = "auto";\n    else if (tcType === "any") tool_choice = "required";\n    else if (tcType === "none") tool_choice = "none";\n    else if (tcType === "tool" && body.tool_choice.name) {\n      tool_choice = { type: "function", function: { name: String(body.tool_choice.name) } };\n    }\n  } else if (typeof body.tool_choice === "string") {\n    tool_choice = body.tool_choice;\n  }\n\n  const out = {\n    model: body.model || "aichat/auto",\n    messages,\n    stream: Boolean(body.stream),\n  };\n  if (Number.isFinite(body.max_tokens)) out.max_tokens = Number(body.max_tokens);\n  if (Number.isFinite(body.temperature)) out.temperature = Number(body.temperature);\n  if (Number.isFinite(body.top_p)) out.top_p = Number(body.top_p);\n  if (Array.isArray(body.stop_sequences) && body.stop_sequences.length > 0) out.stop = body.stop_sequences;\n  if (tools) out.tools = tools;\n  if (tool_choice !== undefined) out.tool_choice = tool_choice;\n  return out;\n}\n\nexport function responsesApiToOpenAI(body) {\n  const messages = [];\n  if (typeof body.instructions === "string" && body.instructions.trim()) {\n    messages.push({ role: "system", content: body.instructions });\n  }\n  const inp = body.input;\n  if (typeof inp === "string") {\n    messages.push({ role: "user", content: inp });\n  } else if (Array.isArray(inp)) {\n    for (const item of inp) {\n      if (typeof item === "string") {\n        messages.push({ role: "user", content: item });\n      } else if (item && typeof item === "object") {\n        if (item.type === "function_call_output") {\n          messages.push({\n            role: "tool",\n            tool_call_id: String(item.call_id || `call_${randHex(6)}`),\n            content: typeof item.output === "string" ? item.output : JSON.stringify(item.output ?? ""),\n          });\n        } else if (item.type === "function_call") {\n          messages.push({\n            role: "assistant",\n            content: null,\n            tool_calls: [\n              {\n                id: String(item.call_id || `call_${randHex(6)}`),\n                type: "function",\n                function: {\n                  name: String(item.name || "tool"),\n                  arguments: typeof item.arguments === "string" ? item.arguments : JSON.stringify(item.arguments ?? {}),\n                },\n              },\n            ],\n          });\n        } else {\n          const role = item.role === "developer" ? "system" : String(item.role || "user");\n          messages.push({ role, content: normalizeOpenAIContent(item.content ?? item.text ?? "") });\n        }\n      }\n    }\n  } else if (Array.isArray(body.messages)) {\n    messages.push(...normalizeOpenAIMessages(body.messages));\n  }\n\n  let tools;\n  if (Array.isArray(body.tools) && body.tools.length > 0) {\n    tools = body.tools.map((t) => {\n      if (t.type === "function" && t.function) return t;\n      return {\n        type: "function",\n        function: {\n          name: String(t.name || "tool"),\n          description: String(t.description || ""),\n          parameters: t.parameters || { type: "object", properties: {} },\n        },\n      };\n    });\n  }\n\n  const out = {\n    model: body.model || "aichat/auto",\n    messages,\n    stream: Boolean(body.stream),\n  };\n  if (Number.isFinite(body.max_output_tokens)) out.max_tokens = Number(body.max_output_tokens);\n  else if (Number.isFinite(body.max_tokens)) out.max_tokens = Number(body.max_tokens);\n  if (Number.isFinite(body.temperature)) out.temperature = Number(body.temperature);\n  if (Number.isFinite(body.top_p)) out.top_p = Number(body.top_p);\n  if (tools) out.tools = tools;\n  if (body.tool_choice !== undefined) out.tool_choice = body.tool_choice;\n  return out;\n}\n\nfunction mapFinishReasonToAnthropic(reason) {\n  const r = String(reason || "stop").toLowerCase();\n  if (r === "length" || r === "max_tokens") return "max_tokens";\n  if (r === "tool_calls" || r === "tool_use" || r === "function_call") return "tool_use";\n  if (r === "stop_sequence") return "stop_sequence";\n  return "end_turn";\n}\n\nfunction safeJsonParse(str, fallback = {}) {\n  try {\n    return JSON.parse(str);\n  } catch {\n    return fallback;\n  }\n}\n\n// ===========================================================================\n// SSE Line Parser for Upstream OpenAI Streams\n// ===========================================================================\n\nasync function* iterateOpenAIUpstreamEvents(resp) {\n  const ct = String(resp.headers.get("content-type") || "").toLowerCase();\n  if (!ct.includes("text/event-stream")) {\n    const raw = await resp.text();\n    const parsed = safeJsonParse(raw, null);\n    if (!parsed || typeof parsed !== "object") {\n      yield { type: "error", error: `upstream_non_json: ${raw.slice(0, 200)}` };\n      return;\n    }\n    if (parsed.error) {\n      const msg = typeof parsed.error === "string" ? parsed.error : parsed.error.message || JSON.stringify(parsed.error);\n      yield { type: "error", error: msg };\n      return;\n    }\n    const ch0 = Array.isArray(parsed.choices) ? parsed.choices[0] : null;\n    const msg = ch0?.message || {};\n    if (msg.reasoning_content) {\n      yield { type: "thinking", content: String(msg.reasoning_content) };\n    }\n    if (typeof msg.content === "string" && msg.content.length > 0) {\n      yield { type: "delta", content: msg.content };\n    }\n    if (Array.isArray(msg.tool_calls)) {\n      for (let i = 0; i < msg.tool_calls.length; i += 1) {\n        const tc = msg.tool_calls[i];\n        yield {\n          type: "tool_call",\n          index: i,\n          id: String(tc.id || `call_${randHex(6)}`),\n          name: String(tc.function?.name || ""),\n          arguments_delta: String(tc.function?.arguments || ""),\n        };\n      }\n    }\n    yield {\n      type: "done",\n      finish_reason: String(ch0?.finish_reason || (msg.tool_calls?.length ? "tool_calls" : "stop")),\n      usage: parsed.usage || null,\n      model: parsed.model || null,\n    };\n    return;\n  }\n\n  const decoder = new TextDecoder();\n  let buf = "";\n  let finishReason = "stop";\n  let usage = null;\n  let model = null;\n  let sawToolCalls = false;\n\n  for await (const rawChunk of resp.body) {\n    buf += decoder.decode(rawChunk, { stream: true });\n    let nl;\n    while ((nl = buf.indexOf("\\n")) !== -1) {\n      const line = buf.slice(0, nl).replace(/\\r$/, "").trim();\n      buf = buf.slice(nl + 1);\n      if (!line || !line.startsWith("data:")) continue;\n      const payload = line.slice(5).trim();\n      if (payload === "[DONE]") {\n        yield { type: "done", finish_reason: finishReason, usage, model };\n        return;\n      }\n      const chunk = safeJsonParse(payload, null);\n      if (!chunk || typeof chunk !== "object") continue;\n      if (chunk.error) {\n        const em = typeof chunk.error === "string" ? chunk.error : chunk.error.message || JSON.stringify(chunk.error);\n        yield { type: "error", error: em };\n        return;\n      }\n      if (chunk.model) model = String(chunk.model);\n      if (chunk.usage && typeof chunk.usage === "object") usage = chunk.usage;\n      const ch0 = Array.isArray(chunk.choices) ? chunk.choices[0] : null;\n      if (!ch0) continue;\n      const delta = ch0.delta || {};\n      if (delta.reasoning_content) {\n        yield { type: "thinking", content: String(delta.reasoning_content) };\n      }\n      if (typeof delta.content === "string" && delta.content.length > 0) {\n        yield { type: "delta", content: delta.content };\n      }\n      if (Array.isArray(delta.tool_calls)) {\n        sawToolCalls = true;\n        for (const tc of delta.tool_calls) {\n          yield {\n            type: "tool_call",\n            index: Number.isFinite(tc.index) ? tc.index : 0,\n            id: tc.id ? String(tc.id) : "",\n            name: tc.function?.name ? String(tc.function.name) : "",\n            arguments_delta: tc.function?.arguments ? String(tc.function.arguments) : "",\n          };\n        }\n      }\n      if (ch0.finish_reason) {\n        finishReason = String(ch0.finish_reason);\n      }\n    }\n  }\n  if (sawToolCalls && finishReason === "stop") finishReason = "tool_calls";\n  yield { type: "done", finish_reason: finishReason, usage, model };\n}\n\n// ===========================================================================\n// Universal Desktop Proxy Engine\n// ===========================================================================\n\nexport class UniversalDesktopProxy {\n  constructor(options = {}) {\n    this.host = options.host || DEFAULT_HOST;\n    this.port = options.port !== undefined ? Number(options.port) : DEFAULT_PORT;\n    this.ollamaPort = options.ollamaPort ? Number(options.ollamaPort) : null;\n    this.upstreamUrl = String(options.upstreamUrl || process.env.AICHAT_UPSTREAM_URL || process.env.AICHAT_BASE_URL || DEFAULT_UPSTREAM).replace(/\\/+$/, "");\n    this.localUrlOverride = options.localUrl ? String(options.localUrl).replace(/\\/+$/, "") : "";\n    this.localEnabled = options.localEnabled !== false;\n    this.localPorts = Array.isArray(options.localPorts) ? options.localPorts.map(Number) : [...DEFAULT_LOCAL_PORTS];\n    this.fallbackMode = String(options.fallbackMode || "auto").toLowerCase();\n    this.defaultModelOverride = String(options.defaultModel || "").trim();\n    this.quiet = Boolean(options.quiet);\n\n    this.boundPort = this.port;\n    this.boundOllamaPort = this.ollamaPort;\n    this.mainServer = null;\n    this.ollamaServer = null;\n\n    this._localState = { checkedAt: 0, found: false, url: null, kind: null, models: [], probedPorts: [] };\n    this._upstreamState = { checkedAt: 0, reachable: false, service: null, liveWorkers: 0, models: [], defaultModel: null, freeMax: 512, prepaidMax: 512 };\n  }\n\n  _selfPorts() {\n    const s = new Set();\n    if (this.boundPort > 0) s.add(this.boundPort);\n    if (this.boundOllamaPort > 0) s.add(this.boundOllamaPort);\n    return s;\n  }\n\n  async _fetchJsonWithTimeout(url, timeoutMs = 1500, headers = {}) {\n    const ctrl = new AbortController();\n    const timer = setTimeout(() => ctrl.abort(), timeoutMs);\n    try {\n      const resp = await fetch(url, {\n        method: "GET",\n        headers: { "User-Agent": USER_AGENT, Accept: "application/json", ...headers },\n        signal: ctrl.signal,\n      });\n      if (!resp.ok) return { ok: false, status: resp.status, json: null };\n      const text = await resp.text();\n      const json = safeJsonParse(text, null);\n      return { ok: true, status: resp.status, json };\n    } catch {\n      return { ok: false, status: 0, json: null };\n    } finally {\n      clearTimeout(timer);\n    }\n  }\n\n  async detectLocalBackend(force = false) {\n    const now = Date.now();\n    if (!this.localEnabled) {\n      this._localState = { checkedAt: now, found: false, url: null, kind: null, models: [], probedPorts: [] };\n      return this._localState;\n    }\n    if (!force && now - this._localState.checkedAt < 15_000) {\n      return this._localState;\n    }\n\n    const selfPorts = this._selfPorts();\n    const candidates = [];\n    const probedPorts = [];\n    if (this.localUrlOverride) {\n      candidates.push({ url: this.localUrlOverride, port: null });\n    } else {\n      for (const p of this.localPorts) {\n        if (!Number.isFinite(p) || p <= 0 || selfPorts.has(p)) continue;\n        probedPorts.push(p);\n        candidates.push({ url: `http://127.0.0.1:${p}`, port: p });\n      }\n    }\n\n    const results = await Promise.all(\n      candidates.map(async (cand) => {\n        // Loop guard: reject any aichat-desktop-proxy instance\n        const h = await this._fetchJsonWithTimeout(`${cand.url}/health`, 400);\n        if (h.ok && h.json && h.json.service === PROXY_SERVICE) {\n          return null;\n        }\n        // Check OpenAI /v1/models first (llama-server, qwencoin run, modern Ollama)\n        const m = await this._fetchJsonWithTimeout(`${cand.url}/v1/models`, 500);\n        if (m.ok && m.json && Array.isArray(m.json.data)) {\n          const ids = m.json.data.map((x) => String(x?.id || "")).filter(Boolean);\n          if (!ids.length) return null;\n          // Distinguish Ollama from llama-server on :11434\n          const isOllama = cand.port === 11434;\n          return {\n            url: cand.url,\n            kind: isOllama ? "local_ollama" : "local_llama",\n            models: ids,\n          };\n        }\n        // Fallback: native Ollama /api/tags\n        const tags = await this._fetchJsonWithTimeout(`${cand.url}/api/tags`, 500);\n        if (tags.ok && tags.json && Array.isArray(tags.json.models)) {\n          const ids = tags.json.models.map((x) => String(x?.model || x?.name || "")).filter(Boolean);\n          return ids.length ? { url: cand.url, kind: "local_ollama", models: ids } : null;\n        }\n        return null;\n      })\n    );\n\n    const winner = results.find(Boolean) || null;\n    this._localState = {\n      checkedAt: now,\n      found: Boolean(winner),\n      url: winner ? winner.url : null,\n      kind: winner ? winner.kind : null,\n      models: winner ? winner.models : [],\n      probedPorts,\n    };\n    return this._localState;\n  }\n\n  async refreshUpstreamState(force = false) {\n    const now = Date.now();\n    if (!force && now - this._upstreamState.checkedAt < 15_000 && this._upstreamState.checkedAt > 0) {\n      return this._upstreamState;\n    }\n\n    const [h, m] = await Promise.all([\n      this._fetchJsonWithTimeout(`${this.upstreamUrl}/health`, 2500),\n      this._fetchJsonWithTimeout(`${this.upstreamUrl}/v1/models`, 2500),\n    ]);\n\n    const models = m.ok && m.json && Array.isArray(m.json.data) ? m.json.data : [];\n    const liveModels = models.filter((x) => Number(x?.live_workers || 0) > 0);\n    const defaultModel = liveModels.find((m) => m.id === this.defaultModelOverride)?.id || liveModels[0]?.id || null;\n    const liveWorkers =\n      Number(h.json?.pool?.ws_workers || 0) +\n      Number(h.json?.pool?.http_upstreams || 0) ||\n      liveModels.reduce((acc, x) => acc + Number(x?.live_workers || 0), 0);\n\n    this._upstreamState = {\n      checkedAt: now,\n      reachable: Boolean(h.ok || m.ok),\n      verified: m.ok && Array.isArray(m.json?.data),\n      service: h.json?.service || null,\n      liveWorkers,\n      models,\n      defaultModel,\n      freeMax: Number(h.json?.free_max_tokens) || 512,\n      prepaidMax: Number(h.json?.prepaid_max_tokens) || 512,\n    };\n    return this._upstreamState;\n  }\n\n  _buildCatalog() {\n    const catalog = new Map();\n    const now = nowUnix();\n    const up = this._upstreamState;\n    const local = this._localState;\n    for (const id of local.models) {\n      catalog.set(modelSlug(id), {\n        id, name: id + " (local)", created: now, owned_by: "local",\n        backend: local.kind, live_workers: 1, available: true, availability: "live",\n        context_length: null, max_completion_tokens: null,\n        pricing: { request: "0", prompt: "0", completion: "0" },\n        description: "Locally served. Limits depend on your local backend.",\n      });\n    }\n\n    // Bundled metadata describes runnable weights. Only the current upstream\n    // inventory can mark a hosted row available.\n    const sources = new Map(DEFAULT_CATALOG.map((m) => [modelSlug(m.id), m]));\n    for (const m of up.models) {\n      if (!m?.id) continue;\n      const key = modelSlug(m.id);\n      sources.set(key, { ...sources.get(key), ...m });\n    }\n    for (const [key, m] of sources) {\n      if (catalog.has(key)) continue;\n      const workers = Math.max(0, Number(m.live_workers) || 0);\n      const free = Number(m.free_max_tokens) || up.freeMax;\n      catalog.set(key, {\n        id: m.id, name: m.name || m.id, created: Number(m.created || now),\n        owned_by: m.owned_by || "staccs", backend: "aichat_pow",\n        live_workers: workers, available: workers > 0,\n        availability: workers > 0 ? "live" : up.verified ? "offline" : "unknown",\n        context_length: m.context_length || null, gguf_size_gib: m.gguf_size_gib,\n        quant: m.quant, parameter_size: m.parameter_size, family: m.family,\n        huggingface_url: m.huggingface_url || "https://huggingface.co/" + m.id,\n        free_max_tokens: free, prepaid_max_tokens: Number(m.prepaid_max_tokens) || up.prepaidMax,\n        max_completion_tokens: free,\n        pricing: { request: "0.0001", prompt: "0", completion: "0" },\n        free_tier: { method: "micro_pow", price_usd: "0", max_tokens: free }, prepaid_credits_per_call: 2,\n        description: (workers ? "Hosted" : "No live hosted worker") + ". Free PoW up to " + free + " output tokens. Prepaid calls cost 2 shared Holosol credits.",\n      });\n    }\n    const auto = this._resolveTargetModel("auto", local.found ? local.kind : "aichat_pow");\n    const destination = auto && catalog.get(modelSlug(auto));\n    for (const id of ["aichat/auto", "openrouter/auto"]) {\n      catalog.set(id, {\n        ...(destination || { live_workers: 0, available: false, backend: null }),\n        id, name: "Local first, then aichat.fyi", created: now, owned_by: "aichat",\n        is_alias: true, alias_for: destination?.id || null, resolved_model: destination?.id || null,\n        availability: destination ? "live" : up.verified ? "offline" : "unknown",\n        description: "Local first, then a live hosted open model. No third-party auto routing.",\n      });\n    }\n    return Array.from(catalog.values()).sort((a, b) => Number(b.available) - Number(a.available));\n  }\n\n  _findModel(requested) {\n    const slug = modelSlug(requested);\n    const rows = this._buildCatalog();\n    const canonical = Object.hasOwn(SHORT_MODEL_ALIASES, slug) ? SHORT_MODEL_ALIASES[slug] : requested;\n    return rows.find((m) => modelSlug(m.id) === slug) || rows.find((m) => modelSlug(m.id) === modelSlug(canonical));\n  }\n\n  _toOpenRouterModel(m) {\n    return {\n      ...m,\n      canonical_slug: m.canonical_slug || m.id.toLowerCase(),\n      architecture: {\n        modality: "text+image->text",\n        input_modalities: ["text", "image"],\n        output_modalities: ["text"],\n        tokenizer: m.family === "deepseek" ? "DeepSeek" : "Qwen",\n        instruct_type: "chatml",\n      },\n      top_provider: {\n        context_length: m.context_length || null,\n        max_completion_tokens: m.max_completion_tokens || null,\n        is_moderated: false,\n      },\n      supported_parameters: [\n        "max_tokens",\n        "temperature",\n        "top_p",\n        "stop",\n        "tools",\n        "tool_choice",\n        "response_format",\n        "stream",\n      ],\n    };\n  }\n\n  _toOllamaTag(m) {\n    const name = m.id.includes(":") ? m.id : `${m.id}:latest`;\n    const sizeBytes = m.gguf_size_gib ? Math.round(Number(m.gguf_size_gib) * 1024 ** 3) : null;\n    const digest = crypto.createHash("sha256").update(m.id).digest("hex");\n    return {\n      name,\n      model: m.id,\n      modified_at: nowIso(),\n      size: sizeBytes,\n      available: m.available,\n      live_workers: m.live_workers,\n      backend: m.backend,\n      free_max_tokens: m.free_max_tokens,\n      prepaid_max_tokens: m.prepaid_max_tokens,\n      pricing: m.pricing,\n      digest: `sha256:${digest}`,\n      details: {\n        parent_model: "",\n        format: "gguf",\n        family: m.family || null,\n        families: m.family ? [m.family] : [],\n        parameter_size: m.parameter_size || null,\n        quantization_level: m.quant || null,\n      },\n    };\n  }\n\n  _resolveByokRoute(requestedModel, reqHeaders) {\n    if (this.fallbackMode === "none" || prepaidSession(reqHeaders)) return null;\n    if (!isFrontierModelName(requestedModel, this._localState.models)) return null;\n    const bearer = extractBearer(reqHeaders.authorization);\n    const apiKey = [reqHeaders["x-openrouter-key"], bearer, reqHeaders["x-api-key"]].find(isRealOpenRouterKey);\n    if (apiKey) {\n      return { kind: "byok_openrouter", url: "https://openrouter.ai/api/v1/chat/completions", apiKey, model: requestedModel };\n    }\n    if (this.fallbackMode === "openrouter") return null;\n    const antKey = [reqHeaders["x-api-key"], bearer].find(isRealAnthropicKey);\n    if (antKey && /^(claude|anthropic\\/)/i.test(requestedModel)) {\n      return { kind: "byok_anthropic", url: "https://api.anthropic.com/v1/messages", apiKey: antKey, model: requestedModel.replace(/^anthropic\\//i, "") };\n    }\n    if (isRealOpenAIKey(bearer) && /^(gpt-|chatgpt-|o[134]|openai\\/)/i.test(requestedModel)) {\n      return { kind: "byok_openai", url: "https://api.openai.com/v1/chat/completions", apiKey: bearer, model: requestedModel.replace(/^openai\\//i, "") };\n    }\n    return null;\n  }\n\n  _resolveTargetModel(requestedModel, backendKind) {\n    const local = backendKind === "local_llama" || backendKind === "local_ollama";\n    const candidates = local ? this._localState.models\n      : this._upstreamState.models.filter((m) => m?.id && Number(m.live_workers) > 0).map((m) => m.id);\n    let slug = modelSlug(requestedModel);\n    if (AUTO_ALIASES.has(slug)) {\n      if (!this.defaultModelOverride || AUTO_ALIASES.has(modelSlug(this.defaultModelOverride))) {\n        return local ? candidates[0] : this._upstreamState.defaultModel;\n      }\n      slug = modelSlug(this.defaultModelOverride);\n    }\n    const canonical = Object.hasOwn(SHORT_MODEL_ALIASES, slug) ? modelSlug(SHORT_MODEL_ALIASES[slug]) : slug;\n    return candidates.find((id) => modelSlug(id) === slug) || candidates.find((id) => modelSlug(id) === canonical);\n  }\n\n  async _fetchPowChallenge() {\n    const res = await this._fetchJsonWithTimeout(`${this.upstreamUrl}/v1/pow-challenge`, 5000);\n    if (!res.ok || !res.json || !res.json.challenge) {\n      throw new Error(`Failed to fetch PoW challenge from ${this.upstreamUrl}/v1/pow-challenge (status ${res.status})`);\n    }\n    return res.json;\n  }\n\n  async _dispatchOpenAIChat(openAIReq, reqHeaders) {\n    await this.detectLocalBackend(false);\n    const session = prepaidSession(reqHeaders);\n    const auto = AUTO_ALIASES.has(modelSlug(openAIReq.model));\n\n    // 1. BYOK frontier fallback (never stores keys)\n    const byok = this._resolveByokRoute(openAIReq.model, reqHeaders);\n    if (byok?.kind === "byok_anthropic") throw requestError(400, "Use /v1/messages for Anthropic BYOK.");\n    if (byok) {\n      const fwdHeaders = {\n        "Content-Type": "application/json",\n        Accept: openAIReq.stream ? "text/event-stream" : "application/json",\n        Authorization: `Bearer ${byok.apiKey}`,\n        "User-Agent": USER_AGENT,\n      };\n      if (byok.kind === "byok_openrouter") {\n        fwdHeaders["HTTP-Referer"] = String(reqHeaders["http-referer"] || "https://aichat.fyi");\n        fwdHeaders["X-Title"] = String(reqHeaders["x-title"] || "aichat.fyi Desktop Proxy");\n      }\n      const payload = { ...openAIReq, model: byok.model };\n      const resp = await fetch(byok.url, {\n        method: "POST", redirect: "error",\n        headers: fwdHeaders,\n        body: JSON.stringify(payload),\n      });\n      if (!resp.ok) {\n        await resp.body?.cancel();\n        throw requestError(resp.status, "Provider request failed (" + resp.status + ").");\n      }\n      return {\n        resp,\n        backend: byok.kind,\n        resolvedModel: byok.model,\n        visionFallback: false,\n      };\n    }\n\n    // 2. Local llama-server / Ollama ($0 local weights)\n    const localModel = this._resolveTargetModel(openAIReq.model, this._localState.kind);\n    if (this._localState.found && this._localState.url && localModel) {\n      const localPayload = { ...openAIReq, model: localModel };\n      try {\n        const attempt = await this._postChatWithVisionFallback(\n          `${this._localState.url}/v1/chat/completions`,\n          localPayload,\n          { "Content-Type": "application/json", Accept: openAIReq.stream ? "text/event-stream" : "application/json", "User-Agent": USER_AGENT }\n        );\n        if (attempt.ok) {\n          return {\n            resp: attempt.resp,\n            backend: this._localState.kind || "local_llama",\n            resolvedModel: localModel,\n            visionFallback: attempt.visionFallback,\n          };\n        }\n        if (!auto || session) throw requestError(attempt.status, "Local model request failed.");\n      } catch (error) {\n        this._localState.checkedAt = 0;\n        if (!auto || session) throw error;\n      }\n    }\n\n    // Host only a matching live model. Named models never silently become Qwen.\n    await this.refreshUpstreamState(false);\n    const targetModel = this._resolveTargetModel(openAIReq.model, "aichat_pow");\n    if (!targetModel || modelSlug(openAIReq.model) === "local") {\n      if (auto || this._findModel(openAIReq.model)) {\n        throw requestError(503, "No live worker for that model. Inspect /v1/models?include_offline=1.");\n      }\n      throw requestError(404, "Unknown model. Choose a live ID from /v1/models or supply an explicit provider key.");\n    }\n    const hostedPayload = { ...openAIReq, model: targetModel };\n    const baseHeaders = {\n      "Content-Type": "application/json",\n      Accept: openAIReq.stream ? "text/event-stream" : "application/json",\n      "User-Agent": USER_AGENT,\n    };\n\n    // Preserve explicit L402 / payment / PoW headers if caller supplied them\n    const callerAuth = String(reqHeaders["authorization"] || "").trim();\n    const callerPow = String(reqHeaders["x-qwencoin-work"] || "").trim();\n    const callerPre = String(reqHeaders["x-aichat-preimage"] || "").trim();\n    const callerPtok = String(reqHeaders["x-payment-token"] || reqHeaders["x-aichat-payment-token"] || "").trim();\n\n    if (session) {\n      if (this.upstreamUrl !== DEFAULT_UPSTREAM) throw requestError(400, "Holosol sessions can only be sent to https://aichat.fyi.");\n      if (callerPow || callerPre || callerPtok || /^(l402|lsat) /i.test(callerAuth) || reqHeaders["payment-signature"]) {\n        throw requestError(400, "Use one payment method per request.");\n      }\n      // No redirects, vision replay, challenge retry, or fallback after a possible debit.\n      const resp = await fetch(DEFAULT_UPSTREAM + "/v1/chat/completions", {\n        method: "POST", redirect: "error",\n        headers: { ...baseHeaders, "X-Holosol-Session": session },\n        body: JSON.stringify(hostedPayload),\n      });\n      if (!resp.ok) {\n        await resp.body?.cancel();\n        throw requestError(resp.status, resp.status === 402 ? "Check the prepaid balance at https://holosol.xyz/pricing." : "Hosted prepaid request failed. No automatic retry.");\n      }\n      return { resp, backend: "holosol_prepaid", resolvedModel: targetModel, visionFallback: false };\n    }\n    if (callerAuth.toLowerCase().startsWith("l402 ") || callerAuth.toLowerCase().startsWith("lsat ")) {\n      baseHeaders["Authorization"] = callerAuth;\n    }\n    if (callerPre) baseHeaders["X-Aichat-Preimage"] = callerPre;\n    if (callerPtok) baseHeaders["X-Payment-Token"] = callerPtok;\n\n    const hasCallerAuth = Boolean(baseHeaders["Authorization"] || callerPow || callerPre || callerPtok);\n    if (callerPow) {\n      baseHeaders["X-Qwencoin-Work"] = callerPow;\n    } else if (!hasCallerAuth) {\n      const ch = await this._fetchPowChallenge();\n      const solved = solvePowStamp(ch.challenge, ch.bits);\n      baseHeaders["X-Qwencoin-Work"] = solved.header;\n    }\n\n    let attempt = await this._postChatWithVisionFallback(`${this.upstreamUrl}/v1/chat/completions`, hostedPayload, baseHeaders);\n\n    // Automatic 402 PoW retry if challenge expired or wasn\'t pre-fetched\n    if (!attempt.ok && attempt.status === 402 && !callerPtok && !callerPre && !baseHeaders.Authorization) {\n      const p402 = safeJsonParse(attempt.errText, null);\n      const ch402 = p402?.pow_challenge;\n      if (ch402 && ch402.challenge) {\n        const solved = solvePowStamp(ch402.challenge, ch402.bits || 12);\n        const retryHeaders = { ...baseHeaders, "X-Qwencoin-Work": solved.header };\n        attempt = await this._postChatWithVisionFallback(`${this.upstreamUrl}/v1/chat/completions`, hostedPayload, retryHeaders);\n      }\n    }\n\n    if (!attempt.ok) {\n      throw new Error(`upstream_http_${attempt.status}: ${attempt.errText.slice(0, 400)}`);\n    }\n\n    return {\n      resp: attempt.resp,\n      backend: "aichat_pow",\n      resolvedModel: targetModel,\n      visionFallback: attempt.visionFallback,\n    };\n  }\n\n  async _postChatWithVisionFallback(url, payload, headers) {\n    const resp = await fetch(url, {\n      method: "POST",\n      headers,\n      body: JSON.stringify(payload),\n    });\n    if (resp.ok) {\n      return { ok: true, status: resp.status, resp, errText: "", visionFallback: false };\n    }\n    const errText = await resp.text();\n    // If payload had multimodal image blocks and a text-only worker rejected it, retry once with clean text summary\n    if (!headers.Authorization && !headers["X-Payment-Token"] && !headers["X-Aichat-Preimage"] && hasMultimodalImages(payload.messages) && [400, 422, 500, 502].includes(resp.status)) {\n      const flatPayload = { ...payload, messages: flattenMessagesToText(payload.messages) };\n      const retryHeaders = { ...headers };\n      // If PoW was consumed on the rejected attempt, get a fresh challenge before retrying\n      if (retryHeaders["X-Qwencoin-Work"] && url.startsWith(this.upstreamUrl)) {\n        try {\n          const ch = await this._fetchPowChallenge();\n          retryHeaders["X-Qwencoin-Work"] = solvePowStamp(ch.challenge, ch.bits).header;\n        } catch {\n          // Keep existing header if challenge fetch fails\n        }\n      }\n      const resp2 = await fetch(url, {\n        method: "POST",\n        headers: retryHeaders,\n        body: JSON.stringify(flatPayload),\n      });\n      if (resp2.ok) {\n        return { ok: true, status: resp2.status, resp: resp2, errText: "", visionFallback: true };\n      }\n      const errText2 = await resp2.text();\n      return { ok: false, status: resp2.status, resp: resp2, errText: errText2, visionFallback: true };\n    }\n    return { ok: false, status: resp.status, resp, errText, visionFallback: false };\n  }\n\n  // =========================================================================\n  // HTTP Response Helpers\n  // =========================================================================\n\n  _corsHeaders(extra = {}) {\n    return {\n      "Access-Control-Allow-Origin": "*",\n      "Access-Control-Allow-Methods": "GET, POST, OPTIONS",\n      "Access-Control-Allow-Headers":\n        "Content-Type, Accept, Authorization, x-api-key, anthropic-version, anthropic-beta, HTTP-Referer, X-Title, X-OpenRouter-Key, X-Qwencoin-Work, X-Aichat-Preimage, X-Payment-Token, X-Aichat-Payment-Token, X-Holosol-Session",\n      "Access-Control-Expose-Headers":\n        "X-Aichat-Proxy, X-Aichat-Backend, X-Aichat-Model, X-Aichat-Vision, anthropic-version, request-id",\n      "X-Aichat-Proxy": PROXY_VERSION,\n      ...extra,\n    };\n  }\n\n  _sendJson(res, status, obj, extraHeaders = {}) {\n    const body = Buffer.from(JSON.stringify(obj), "utf8");\n    res.writeHead(status, {\n      ...this._corsHeaders(extraHeaders),\n      "Content-Type": "application/json; charset=utf-8",\n      "Content-Length": String(body.length),\n      Connection: "close",\n    });\n    res.end(body);\n  }\n\n  _sendText(res, status, text, contentType = "text/plain; charset=utf-8", extraHeaders = {}) {\n    const body = Buffer.from(text, "utf8");\n    res.writeHead(status, {\n      ...this._corsHeaders(extraHeaders),\n      "Content-Type": contentType,\n      "Content-Length": String(body.length),\n      Connection: "close",\n    });\n    res.end(body);\n  }\n\n  async _readBody(req) {\n    const chunks = [];\n    let total = 0;\n    for await (const chunk of req) {\n      total += chunk.length;\n      if (total > MAX_BODY_BYTES) {\n        const err = new Error("payload_too_large");\n        err.statusCode = 413;\n        throw err;\n      }\n      chunks.push(chunk);\n    }\n    return Buffer.concat(chunks);\n  }\n\n  async _readJsonBody(req) {\n    const raw = (await this._readBody(req)).toString("utf8").trim();\n    if (!raw) return {};\n    try {\n      const parsed = JSON.parse(raw);\n      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {\n        const err = new Error("json_object_required");\n        err.statusCode = 400;\n        throw err;\n      }\n      return parsed;\n    } catch (e) {\n      if (e.statusCode) throw e;\n      const err = new Error("invalid_json");\n      err.statusCode = 400;\n      throw err;\n    }\n  }\n\n  // =========================================================================\n  // Main HTTP Request Router (All 4 Protocols Simultaneously)\n  // =========================================================================\n\n  async _handleMedia(req, res, route) {\n    const unavailable = () => requestError(501, "No compatible " + route + " backend. Configure a local OpenAI-compatible server or supply an explicit provider key.");\n    if (prepaidSession(req.headers)) {\n      throw requestError(400, "Holosol credits cover hosted chat and RPC only. No credits spent.");\n    }\n    const key = extractBearer(req.headers.authorization) || req.headers["x-api-key"];\n    const router = [req.headers["x-openrouter-key"], key].find(isRealOpenRouterKey);\n    const openai = isRealOpenAIKey(key) ? key : "";\n    if (openai && router) throw requestError(400, "Use one provider key.");\n    const headers = { "Content-Type": req.headers["content-type"] || "application/json", "User-Agent": USER_AGENT };\n    const body = await this._readBody(req);\n    const upload = ["audio/transcriptions", "audio/translations"].includes(route);\n    const multipart = /^multipart\\/form-data\\b/i.test(headers["Content-Type"]);\n    if (upload !== multipart || (!upload && !/^application\\/json\\b/i.test(headers["Content-Type"]))) {\n      throw requestError(415, upload ? "Use multipart/form-data for audio uploads." : "Use application/json for this route.");\n    }\n    let backend, base;\n    if (router || openai) {\n      if (this.fallbackMode === "none" || (router && route !== "embeddings") || (openai && this.fallbackMode === "openrouter")) {\n        throw requestError(501, "The selected provider or fallback mode does not support this route.");\n      }\n      let model;\n      try {\n        model = multipart\n          ? (await new Response(body, { headers }).formData()).get("model")\n          : JSON.parse(body.toString("utf8")).model;\n      } catch {\n        throw requestError(400, "Invalid media request body.");\n      }\n      const slug = modelSlug(model);\n      if (!slug || AUTO_ALIASES.has(slug) || slug.startsWith("staccs/") || Object.hasOwn(SHORT_MODEL_ALIASES, slug)) {\n        throw requestError(400, "Choose a provider model explicitly.");\n      }\n      backend = router ? "byok_openrouter" : "byok_openai";\n      base = router ? "https://openrouter.ai/api/v1" : "https://api.openai.com/v1";\n      headers.Authorization = "Bearer " + (router || openai);\n    } else {\n      // A specialized local speech or image service may have no chat models.\n      if (!this.localEnabled) throw unavailable();\n      const local = await this.detectLocalBackend(false);\n      const target = local.url || this.localUrlOverride;\n      if (!target) throw unavailable();\n      const { hostname, port } = new URL(target);\n      if (!["localhost", "127.0.0.1", "[::1]"].includes(hostname) || this._selfPorts().has(Number(port))) throw unavailable();\n      base = target.endsWith("/v1") ? target : target + "/v1";\n      backend = local.kind || "local";\n    }\n    let response;\n    try {\n      response = await fetch(base + "/" + route, { method: "POST", headers, body, redirect: "error" });\n    } catch {\n      if (!headers.Authorization) throw unavailable();\n      throw requestError(502, "Provider connection failed. No automatic retry.");\n    }\n    if (!response.ok) {\n      await response.body?.cancel();\n      if (!headers.Authorization && [404, 405, 501].includes(response.status)) throw unavailable();\n      throw requestError(response.status, "Backend rejected " + route + " (" + response.status + ").");\n    }\n    res.writeHead(response.status, {\n      ...this._corsHeaders({ "X-Aichat-Backend": backend }),\n      "Content-Type": response.headers.get("content-type") || "application/octet-stream",\n      "Cache-Control": "no-store",\n    });\n    if (response.body) await pipeline(response.body, res);\n    else res.end();\n  }\n\n  async handleRequest(req, res, { isOllamaListener = false } = {}) {\n    if (req.method === "OPTIONS") {\n      res.writeHead(204, { ...this._corsHeaders(), "Content-Length": "0" });\n      res.end();\n      return;\n    }\n\n    const urlObj = new URL(req.url || "/", `http://${this.host}:${this.boundPort}`);\n    const path = urlObj.pathname.replace(/\\/+$/, "").replace(/^\\/api\\/v1\\//, "/openrouter/v1/") || "/";\n    const includeOffline = urlObj.searchParams.get("include_offline") === "1";\n    const catalog = () => this._buildCatalog().filter((m) => includeOffline || m.available);\n    const method = req.method === "HEAD" ? "GET" : String(req.method || "GET").toUpperCase();\n\n    try {\n      // GET /\n      if (method === "GET" && path === "/") {\n        const ua = String(req.headers["user-agent"] || "").toLowerCase();\n        const accept = String(req.headers["accept"] || "").toLowerCase();\n        if (isOllamaListener || ua.includes("ollama") || (accept.includes("text/plain") && !accept.includes("application/json"))) {\n          this._sendText(res, 200, "Ollama is running");\n          return;\n        }\n        const health = await this.buildHealthPayload(false);\n        this._sendJson(res, 200, {\n          ok: true,\n          service: PROXY_SERVICE,\n          version: PROXY_VERSION,\n          message: "Ollama is running",\n          active_backend: health.active_backend,\n          protocols: health.protocols,\n        });\n        return;\n      }\n\n      // GET /health\n      if (method === "GET" && path === "/health") {\n        const forceRefresh = urlObj.searchParams.get("refresh") === "1";\n        const health = await this.buildHealthPayload(forceRefresh);\n        this._sendJson(res, 200, health);\n        return;\n      }\n\n      // Protocol 1: OpenAI Models\n      if (method === "GET" && (path === "/v1/models" || path === "/models")) {\n        await this._ensureDiscoveryFresh();\n        const data = catalog().map((m) => ({ ...m, object: "model" }));\n        this._sendJson(res, 200, { object: "list", data, catalog_url: "/v1/models?include_offline=1" });\n        return;\n      }\n\n      if (method === "GET" && path.startsWith("/v1/models/")) {\n        await this._ensureDiscoveryFresh();\n        const target = decodeURIComponent(path.slice("/v1/models/".length));\n        const found = this._findModel(target);\n        if (!found) {\n          this._sendJson(res, 404, { error: { message: `Model not found: ${target}`, type: "invalid_request_error" } });\n          return;\n        }\n        this._sendJson(res, 200, { ...found, object: "model" });\n        return;\n      }\n\n      // Both OpenRouter prefixes share one catalog and one set of route handlers.\n      if (method === "GET" && path === "/openrouter/v1/models") {\n        await this._ensureDiscoveryFresh();\n        this._sendJson(res, 200, { data: catalog().map((m) => this._toOpenRouterModel(m)), catalog_url: "/v1/models?include_offline=1" });\n        return;\n      }\n\n      if (method === "GET" && path === "/openrouter/v1/provider-models") {\n        await this._ensureDiscoveryFresh();\n        const data = catalog().filter((m) => !m.is_alias).map((m) => ({\n          ...m, is_ready: m.available,\n          pricing: [{ type: "request", unit: "request", cost_usd: m.pricing.request }],\n        }));\n        this._sendJson(res, 200, { data });\n        return;\n      }\n\n      if (method === "GET" && path === "/openrouter/v1/key") {\n        const prepaid = Boolean(prepaidSession(req.headers));\n        const keys = [req.headers["x-openrouter-key"], req.headers["x-api-key"], extractBearer(req.headers.authorization)];\n        const byok = keys.some((s) => isRealOpenRouterKey(s) || isRealAnthropicKey(s) || isRealOpenAIKey(s));\n        this._sendJson(res, 200, { data: {\n          label: prepaid ? "holosol-prepaid" : byok ? "provider-key" : "local-or-free-pow",\n          usage: null, limit: null, rate_limit: null, is_free_tier: !byok && !prepaid,\n          byok_detected: byok, prepaid_detected: prepaid, verified: false,\n          pricing_url: "https://holosol.xyz/pricing",\n        } }, { "Cache-Control": "no-store" });\n        return;\n      }\n\n      const scoped = path.match(/^\\/openrouter\\/v1\\/models\\/(.+)\\/endpoints$/);\n      if (method === "GET" && (path === "/openrouter/v1/endpoints" || scoped)) {\n        const health = await this.buildHealthPayload(false);\n        const rows = scoped ? [this._findModel(decodeURIComponent(scoped[1]))].filter(Boolean) : catalog().filter((m) => !m.is_alias);\n        if (scoped && !rows.length) throw requestError(404, "Unknown model.");\n        this._sendJson(res, 200, {\n          data: {\n            active_backend: health.active_backend,\n            upstream: health.upstream.url,\n            models: rows.map((m) => m.id),\n            endpoints: rows.map((m) => ({\n              ...m, model_id: m.alias_for || m.id, provider_name: m.owned_by,\n              status: m.available ? 0 : -1, quantization: m.quant || null,\n            })),\n          },\n        });\n        return;\n      }\n\n      // Protocol 4: Ollama GET endpoints\n      if (method === "GET" && path === "/api/version") {\n        this._sendJson(res, 200, { version: "0.6.8-aichat-proxy" });\n        return;\n      }\n\n      if (method === "GET" && path === "/api/tags") {\n        await this._ensureDiscoveryFresh();\n        const models = catalog().filter((m) => !m.is_alias).map((m) => this._toOllamaTag(m));\n        this._sendJson(res, 200, { models });\n        return;\n      }\n\n      if (method === "GET" && path === "/api/ps") {\n        await this._ensureDiscoveryFresh();\n        const models = this._buildCatalog().filter((m) => !m.is_alias && m.available).map((m) => this._toOllamaTag(m));\n        this._sendJson(res, 200, { models });\n        return;\n      }\n\n      if (method === "POST") {\n        const route = path.match(/^\\/(?:openrouter\\/)?v1\\/(.+)$/)?.[1];\n        if (MEDIA_ROUTES.has(route)) {\n          await this._handleMedia(req, res, route);\n          return;\n        }\n        const body = await this._readJsonBody(req);\n\n        // OpenAI & OpenRouter Chat Completions\n        if (\n          path === "/v1/chat/completions" ||\n          path === "/chat/completions" ||\n          path === "/openrouter/v1/chat/completions"\n        ) {\n          await this._handleOpenAIChatCompletions(body, req.headers, res);\n          return;\n        }\n\n        // OpenAI Responses API\n        if (path === "/v1/responses") {\n          await this._handleOpenAIResponses(body, req.headers, res);\n          return;\n        }\n\n        // Anthropic Messages API + Count Tokens\n        if (path === "/v1/messages" || path === "/messages") {\n          await this._handleAnthropicMessages(body, req.headers, res);\n          return;\n        }\n\n        if (path === "/v1/messages/count_tokens" || path === "/messages/count_tokens") {\n          await this._handleAnthropicCountTokens(body, req.headers, res);\n          return;\n        }\n\n        // Ollama POST endpoints\n        if (path === "/api/show") {\n          await this._handleOllamaShow(body, res);\n          return;\n        }\n\n        if (path === "/api/chat") {\n          await this._handleOllamaChat(body, req.headers, res);\n          return;\n        }\n\n        if (path === "/api/generate") {\n          await this._handleOllamaGenerate(body, req.headers, res);\n          return;\n        }\n      }\n\n      this._sendJson(res, 404, { error: { message: `Unknown route: ${method} ${path}`, type: "not_found" } });\n    } catch (err) {\n      const code = Number(err?.statusCode) || 502;\n      const errMsg = String(err?.message || err || "proxy_error");\n      if (!res.headersSent) {\n        if (path === "/v1/messages" || path === "/messages") {\n          this._sendJson(\n            res,\n            code,\n            { type: "error", error: { type: code >= 500 ? "api_error" : "invalid_request_error", message: errMsg } },\n            { "anthropic-version": String(req.headers["anthropic-version"] || "2023-06-01") }\n          );\n        } else if (path === "/api/chat" || path === "/api/generate" || path === "/api/show") {\n          this._sendJson(res, code, { error: errMsg });\n        } else {\n          this._sendJson(res, code, {\n            error: {\n              message: errMsg,\n              type: code >= 500 ? "upstream_error" : "invalid_request_error",\n            },\n          });\n        }\n      } else {\n        try {\n          res.end();\n        } catch {\n          // ignore\n        }\n      }\n    }\n  }\n\n  async _ensureDiscoveryFresh() {\n    await Promise.all([this.detectLocalBackend(false), this.refreshUpstreamState(false)]);\n  }\n\n  async buildHealthPayload(forceRefresh = false) {\n    const [local, up] = await Promise.all([\n      this.detectLocalBackend(forceRefresh),\n      this.refreshUpstreamState(forceRefresh),\n    ]);\n    const baseUrl = `http://${this.host}:${this.boundPort}`;\n    const localTarget = local.found && this._resolveTargetModel("auto", local.kind);\n    const activeModel = localTarget || this._resolveTargetModel("auto", "aichat_pow") || null;\n    const activeMode = localTarget ? local.kind : activeModel ? "aichat_pow" : "unavailable";\n    const activeUrl = localTarget ? local.url : activeModel ? this.upstreamUrl : null;\n\n    return {\n      ok: true,\n      service: PROXY_SERVICE,\n      version: PROXY_VERSION,\n      listen: {\n        host: this.host,\n        port: this.boundPort,\n        ollama_port: this.boundOllamaPort,\n        base_url: baseUrl,\n      },\n      active_backend: {\n        mode: activeMode,\n        url: activeUrl,\n        cost: localTarget ? "$0 local" : activeModel ? "$0 PoW or 2 prepaid credits per hosted request" : null,\n        model: activeModel,\n      },\n      local_detection: {\n        enabled: this.localEnabled,\n        found: local.found,\n        url: local.url,\n        kind: local.kind,\n        models: local.models,\n        probed_ports: local.probedPorts,\n      },\n      upstream: {\n        url: this.upstreamUrl,\n        reachable: up.reachable,\n        service: up.service,\n        live_workers: up.liveWorkers,\n        models_count: up.models.filter((m) => Number(m.live_workers) > 0).length,\n        catalog_url: "/v1/models?include_offline=1",\n        free_max_tokens: up.freeMax,\n        prepaid_max_tokens: up.prepaidMax,\n        default_model: up.defaultModel,\n      },\n      byok_fallback: {\n        mode: this.fallbackMode,\n        requires_explicit_provider_key: true,\n      },\n      additional_routes: {\n        paths: Array.from(MEDIA_ROUTES, (route) => "/v1/" + route),\n        availability: "Requires a compatible local backend or explicit supported provider key. No Holosol debit.",\n      },\n      protocols: {\n        openai: `${baseUrl}/v1`,\n        anthropic: baseUrl,\n        openrouter: `${baseUrl}/openrouter/v1`,\n        openrouter_api: `${baseUrl}/api/v1`,\n        ollama: this.boundOllamaPort ? `http://${this.host}:${this.boundOllamaPort}` : baseUrl,\n      },\n    };\n  }\n\n  // =========================================================================\n  // Protocol 1 & 3 Handler: OpenAI / OpenRouter /chat/completions\n  // =========================================================================\n\n  async _handleOpenAIChatCompletions(body, reqHeaders, res) {\n    if (!Array.isArray(body.messages) || body.messages.length === 0) {\n      this._sendJson(res, 400, { error: { message: "messages array is required", type: "invalid_request_error" } });\n      return;\n    }\n\n    const stream = Boolean(body.stream);\n    const messages = normalizeOpenAIMessages(body.messages);\n    const openAIReq = {\n      model: String(body.model || "aichat/auto"),\n      messages,\n      stream,\n    };\n    if (Number.isFinite(body.max_tokens)) openAIReq.max_tokens = Number(body.max_tokens);\n    else if (Number.isFinite(body.max_completion_tokens)) openAIReq.max_tokens = Number(body.max_completion_tokens);\n    if (Number.isFinite(body.temperature)) openAIReq.temperature = Number(body.temperature);\n    if (Number.isFinite(body.top_p)) openAIReq.top_p = Number(body.top_p);\n    if (body.stop !== undefined) openAIReq.stop = body.stop;\n    if (Array.isArray(body.tools) && body.tools.length > 0) openAIReq.tools = body.tools;\n    if (body.tool_choice !== undefined) openAIReq.tool_choice = body.tool_choice;\n    if (body.response_format !== undefined) openAIReq.response_format = body.response_format;\n    if (stream && body.stream_options) openAIReq.stream_options = body.stream_options;\n\n    const dispatched = await this._dispatchOpenAIChat(openAIReq, reqHeaders);\n    const cid = `chatcmpl-aichat-${randHex(8)}`;\n    const created = nowUnix();\n    const extraHeaders = {\n      "X-Aichat-Backend": dispatched.backend,\n      "X-Aichat-Model": dispatched.resolvedModel,\n      "X-Aichat-Vision": dispatched.visionFallback ? "text-summary" : "passthrough",\n    };\n\n    const promptEst = estimatePromptTokens(messages, openAIReq.tools);\n\n    if (stream) {\n      res.writeHead(200, {\n        ...this._corsHeaders(extraHeaders),\n        "Content-Type": "text/event-stream; charset=utf-8",\n        "Cache-Control": "no-cache",\n        Connection: "close",\n      });\n      const includeUsage = Boolean(body.stream_options?.include_usage);\n      let completionChars = 0;\n      let sentRole = false;\n      let finalUsage = null;\n      let finalFinish = "stop";\n\n      for await (const ev of iterateOpenAIUpstreamEvents(dispatched.resp)) {\n        if (ev.type === "error") {\n          res.write(`data: ${JSON.stringify({ error: { message: ev.error, type: "upstream_error" } })}\\n\\n`);\n          res.write("data: [DONE]\\n\\n");\n          res.end();\n          return;\n        }\n        if (ev.type === "thinking") {\n          const delta = sentRole ? { reasoning_content: ev.content } : { role: "assistant", reasoning_content: ev.content };\n          sentRole = true;\n          res.write(\n            `data: ${JSON.stringify({\n              id: cid,\n              object: "chat.completion.chunk",\n              created,\n              model: dispatched.resolvedModel,\n              choices: [{ index: 0, delta, finish_reason: null }],\n            })}\\n\\n`\n          );\n        } else if (ev.type === "delta") {\n          completionChars += ev.content.length;\n          const delta = sentRole ? { content: ev.content } : { role: "assistant", content: ev.content };\n          sentRole = true;\n          res.write(\n            `data: ${JSON.stringify({\n              id: cid,\n              object: "chat.completion.chunk",\n              created,\n              model: dispatched.resolvedModel,\n              choices: [{ index: 0, delta, finish_reason: null }],\n            })}\\n\\n`\n          );\n        } else if (ev.type === "tool_call") {\n          const tcDelta = {\n            index: ev.index,\n            ...(ev.id ? { id: ev.id, type: "function" } : {}),\n            function: {\n              ...(ev.name ? { name: ev.name } : {}),\n              ...(ev.arguments_delta ? { arguments: ev.arguments_delta } : {}),\n            },\n          };\n          const delta = sentRole ? { tool_calls: [tcDelta] } : { role: "assistant", tool_calls: [tcDelta] };\n          sentRole = true;\n          res.write(\n            `data: ${JSON.stringify({\n              id: cid,\n              object: "chat.completion.chunk",\n              created,\n              model: dispatched.resolvedModel,\n              choices: [{ index: 0, delta, finish_reason: null }],\n            })}\\n\\n`\n          );\n        } else if (ev.type === "done") {\n          finalFinish = ev.finish_reason || "stop";\n          finalUsage = ev.usage;\n        }\n      }\n\n      const compEst = Math.max(1, Math.ceil(completionChars / 4));\n      const hasRealUsage = finalUsage && (Number(finalUsage.prompt_tokens || 0) > 0 || Number(finalUsage.completion_tokens || 0) > 0);\n      const usage = hasRealUsage\n        ? finalUsage\n        : { prompt_tokens: promptEst, completion_tokens: compEst, total_tokens: promptEst + compEst };\n\n      res.write(\n        `data: ${JSON.stringify({\n          id: cid,\n          object: "chat.completion.chunk",\n          created,\n          model: dispatched.resolvedModel,\n          choices: [{ index: 0, delta: {}, finish_reason: finalFinish }],\n        })}\\n\\n`\n      );\n      if (includeUsage) {\n        res.write(\n          `data: ${JSON.stringify({\n            id: cid,\n            object: "chat.completion.chunk",\n            created,\n            model: dispatched.resolvedModel,\n            choices: [],\n            usage,\n          })}\\n\\n`\n        );\n      }\n      res.write("data: [DONE]\\n\\n");\n      res.end();\n      return;\n    }\n\n    // Non-streaming aggregation\n    const agg = await this._collectStream(dispatched.resp, promptEst);\n    if (agg.error) {\n      this._sendJson(res, 502, { error: { message: agg.error, type: "upstream_error" } }, extraHeaders);\n      return;\n    }\n    const message = { role: "assistant", content: agg.text };\n    if (agg.thinking) message.reasoning_content = agg.thinking;\n    if (agg.toolCalls.length > 0) {\n      message.tool_calls = agg.toolCalls;\n      if (!message.content) message.content = null;\n    }\n    this._sendJson(\n      res,\n      200,\n      {\n        id: cid,\n        object: "chat.completion",\n        created,\n        model: dispatched.resolvedModel,\n        choices: [{ index: 0, message, finish_reason: agg.finishReason }],\n        usage: agg.usage,\n      },\n      extraHeaders\n    );\n  }\n\n  // =========================================================================\n  // Protocol 1B Handler: OpenAI /v1/responses\n  // =========================================================================\n\n  async _handleOpenAIResponses(body, reqHeaders, res) {\n    const openAIReq = responsesApiToOpenAI(body);\n    if (!openAIReq.messages.length) {\n      this._sendJson(res, 400, { error: { message: "input is required", type: "invalid_request_error" } });\n      return;\n    }\n\n    const stream = Boolean(openAIReq.stream);\n    const dispatched = await this._dispatchOpenAIChat(openAIReq, reqHeaders);\n    const respId = `resp_${randHex(8)}`;\n    const msgId = `msg_${randHex(8)}`;\n    const createdAt = nowUnix();\n    const promptEst = estimatePromptTokens(openAIReq.messages, openAIReq.tools);\n    const extraHeaders = {\n      "X-Aichat-Backend": dispatched.backend,\n      "X-Aichat-Model": dispatched.resolvedModel,\n    };\n\n    if (stream) {\n      res.writeHead(200, {\n        ...this._corsHeaders(extraHeaders),\n        "Content-Type": "text/event-stream; charset=utf-8",\n        "Cache-Control": "no-cache",\n        Connection: "close",\n      });\n      const writeEv = (name, data) => {\n        res.write(`event: ${name}\\ndata: ${JSON.stringify(data)}\\n\\n`);\n      };\n\n      const baseResp = {\n        id: respId,\n        object: "response",\n        created_at: createdAt,\n        status: "in_progress",\n        model: dispatched.resolvedModel,\n        output: [],\n      };\n      writeEv("response.created", { type: "response.created", response: baseResp });\n      writeEv("response.in_progress", { type: "response.in_progress", response: baseResp });\n      writeEv("response.output_item.added", {\n        type: "response.output_item.added",\n        output_index: 0,\n        item: { id: msgId, type: "message", status: "in_progress", role: "assistant", content: [] },\n      });\n      writeEv("response.content_part.added", {\n        type: "response.content_part.added",\n        item_id: msgId,\n        output_index: 0,\n        content_index: 0,\n        part: { type: "output_text", text: "", annotations: [] },\n      });\n\n      let fullText = "";\n      let finalUsage = null;\n      for await (const ev of iterateOpenAIUpstreamEvents(dispatched.resp)) {\n        if (ev.type === "delta") {\n          fullText += ev.content;\n          writeEv("response.output_text.delta", {\n            type: "response.output_text.delta",\n            item_id: msgId,\n            output_index: 0,\n            content_index: 0,\n            delta: ev.content,\n          });\n        } else if (ev.type === "done") {\n          finalUsage = ev.usage;\n        } else if (ev.type === "error") {\n          writeEv("error", { type: "error", message: ev.error });\n          res.end();\n          return;\n        }\n      }\n\n      const outEst = estimateTokensFromText(fullText);\n      const usage = {\n        input_tokens: Number(finalUsage?.prompt_tokens || promptEst),\n        output_tokens: Number(finalUsage?.completion_tokens || outEst),\n        total_tokens: Number(finalUsage?.total_tokens || promptEst + outEst),\n      };\n      const doneItem = {\n        id: msgId,\n        type: "message",\n        status: "completed",\n        role: "assistant",\n        content: [{ type: "output_text", text: fullText, annotations: [] }],\n      };\n      writeEv("response.output_text.done", {\n        type: "response.output_text.done",\n        item_id: msgId,\n        output_index: 0,\n        content_index: 0,\n        text: fullText,\n      });\n      writeEv("response.content_part.done", {\n        type: "response.content_part.done",\n        item_id: msgId,\n        output_index: 0,\n        content_index: 0,\n        part: { type: "output_text", text: fullText, annotations: [] },\n      });\n      writeEv("response.output_item.done", {\n        type: "response.output_item.done",\n        output_index: 0,\n        item: doneItem,\n      });\n      writeEv("response.completed", {\n        type: "response.completed",\n        response: {\n          id: respId,\n          object: "response",\n          created_at: createdAt,\n          status: "completed",\n          model: dispatched.resolvedModel,\n          output: [doneItem],\n          output_text: fullText,\n          usage,\n        },\n      });\n      res.end();\n      return;\n    }\n\n    const agg = await this._collectStream(dispatched.resp, promptEst);\n    if (agg.error) {\n      this._sendJson(res, 502, { error: { message: agg.error, type: "upstream_error" } }, extraHeaders);\n      return;\n    }\n\n    const output = [];\n    if (agg.text || agg.toolCalls.length === 0) {\n      output.push({\n        id: msgId,\n        type: "message",\n        status: "completed",\n        role: "assistant",\n        content: [{ type: "output_text", text: agg.text, annotations: [] }],\n      });\n    }\n    for (const tc of agg.toolCalls) {\n      output.push({\n        id: `fc_${randHex(6)}`,\n        type: "function_call",\n        status: "completed",\n        call_id: tc.id,\n        name: tc.function.name,\n        arguments: tc.function.arguments,\n      });\n    }\n\n    this._sendJson(\n      res,\n      200,\n      {\n        id: respId,\n        object: "response",\n        created_at: createdAt,\n        status: "completed",\n        model: dispatched.resolvedModel,\n        output,\n        output_text: agg.text,\n        usage: {\n          input_tokens: agg.usage.prompt_tokens,\n          output_tokens: agg.usage.completion_tokens,\n          total_tokens: agg.usage.total_tokens,\n        },\n      },\n      extraHeaders\n    );\n  }\n\n  // =========================================================================\n  // Protocol 2 Handler: Anthropic /v1/messages & /v1/messages/count_tokens\n  // =========================================================================\n\n  async _handleAnthropicCountTokens(body, reqHeaders, res) {\n    const version = String(reqHeaders["anthropic-version"] || "2023-06-01");\n    const openAIReq = anthropicToOpenAI(body);\n    const inputTokens = estimatePromptTokens(openAIReq.messages, openAIReq.tools);\n    this._sendJson(\n      res,\n      200,\n      { input_tokens: inputTokens },\n      { "anthropic-version": version, "request-id": `req_${randHex(8)}` }\n    );\n  }\n\n  async _handleAnthropicMessages(body, reqHeaders, res) {\n    const version = String(reqHeaders["anthropic-version"] || "2023-06-01");\n    const reqId = `req_${randHex(8)}`;\n    const antHeaders = { "anthropic-version": version, "request-id": reqId };\n\n    if (!Array.isArray(body.messages) || body.messages.length === 0) {\n      this._sendJson(\n        res,\n        400,\n        { type: "error", error: { type: "invalid_request_error", message: "messages is required" } },\n        antHeaders\n      );\n      return;\n    }\n\n    // Native Anthropic BYOK passthrough if caller supplied a real sk-ant-* key + frontier claude model\n    await this.detectLocalBackend(false);\n    const byok = this._resolveByokRoute(body.model, reqHeaders);\n    if (byok && byok.kind === "byok_anthropic") {\n      const upstreamResp = await fetch(byok.url, {\n        method: "POST", redirect: "error",\n        headers: {\n          "Content-Type": "application/json",\n          "x-api-key": byok.apiKey,\n          "anthropic-version": version,\n          ...(reqHeaders["anthropic-beta"] ? { "anthropic-beta": String(reqHeaders["anthropic-beta"]) } : {}),\n        },\n        body: JSON.stringify({ ...body, model: byok.model }),\n      });\n      const ct = upstreamResp.headers.get("content-type") || "application/json; charset=utf-8";\n      res.writeHead(upstreamResp.status, {\n        ...this._corsHeaders({ ...antHeaders, "X-Aichat-Backend": "byok_anthropic", "X-Aichat-Model": byok.model }),\n        "Content-Type": ct,\n        Connection: "close",\n      });\n      for await (const chunk of upstreamResp.body) {\n        res.write(chunk);\n      }\n      res.end();\n      return;\n    }\n\n    const openAIReq = anthropicToOpenAI(body);\n    const stream = Boolean(body.stream);\n    const promptEst = estimatePromptTokens(openAIReq.messages, openAIReq.tools);\n\n    const dispatched = await this._dispatchOpenAIChat(openAIReq, reqHeaders);\n    const msgId = `msg_${randHex(10)}`;\n    const outHeaders = {\n      ...antHeaders,\n      "X-Aichat-Backend": dispatched.backend,\n      "X-Aichat-Model": dispatched.resolvedModel,\n      "X-Aichat-Vision": dispatched.visionFallback ? "text-summary" : "passthrough",\n    };\n\n    if (stream) {\n      res.writeHead(200, {\n        ...this._corsHeaders(outHeaders),\n        "Content-Type": "text/event-stream; charset=utf-8",\n        "Cache-Control": "no-cache",\n        Connection: "close",\n      });\n      const emit = (eventType, data) => {\n        res.write(`event: ${eventType}\\ndata: ${JSON.stringify(data)}\\n\\n`);\n      };\n\n      emit("message_start", {\n        type: "message_start",\n        message: {\n          id: msgId,\n          type: "message",\n          role: "assistant",\n          model: dispatched.resolvedModel,\n          content: [],\n          stop_reason: null,\n          stop_sequence: null,\n          usage: {\n            input_tokens: promptEst,\n            output_tokens: 0,\n            cache_creation_input_tokens: 0,\n            cache_read_input_tokens: 0,\n          },\n        },\n      });\n      emit("ping", { type: "ping" });\n\n      let nextBlockIndex = 0;\n      let openTextIndex = -1;\n      let openThinkingIndex = -1;\n      const toolBlocks = new Map();\n      let outputChars = 0;\n      let finalFinish = "stop";\n      let finalUsage = null;\n\n      const closeTextIfOpen = () => {\n        if (openTextIndex !== -1) {\n          emit("content_block_stop", { type: "content_block_stop", index: openTextIndex });\n          openTextIndex = -1;\n        }\n      };\n\n      const closeThinkingIfOpen = () => {\n        if (openThinkingIndex !== -1) {\n          emit("content_block_stop", { type: "content_block_stop", index: openThinkingIndex });\n          openThinkingIndex = -1;\n        }\n      };\n\n      for await (const ev of iterateOpenAIUpstreamEvents(dispatched.resp)) {\n        if (ev.type === "error") {\n          emit("error", { type: "error", error: { type: "api_error", message: ev.error } });\n          res.end();\n          return;\n        }\n        if (ev.type === "thinking") {\n          if (openThinkingIndex === -1) {\n            closeTextIfOpen();\n            openThinkingIndex = nextBlockIndex;\n            nextBlockIndex += 1;\n            emit("content_block_start", {\n              type: "content_block_start",\n              index: openThinkingIndex,\n              content_block: { type: "thinking", thinking: "" },\n            });\n          }\n          outputChars += ev.content.length;\n          emit("content_block_delta", {\n            type: "content_block_delta",\n            index: openThinkingIndex,\n            delta: { type: "thinking_delta", thinking: ev.content },\n          });\n        } else if (ev.type === "delta") {\n          closeThinkingIfOpen();\n          if (openTextIndex === -1) {\n            openTextIndex = nextBlockIndex;\n            nextBlockIndex += 1;\n            emit("content_block_start", {\n              type: "content_block_start",\n              index: openTextIndex,\n              content_block: { type: "text", text: "" },\n            });\n          }\n          outputChars += ev.content.length;\n          emit("content_block_delta", {\n            type: "content_block_delta",\n            index: openTextIndex,\n            delta: { type: "text_delta", text: ev.content },\n          });\n        } else if (ev.type === "tool_call") {\n          closeThinkingIfOpen();\n          closeTextIfOpen();\n          let tb = toolBlocks.get(ev.index);\n          if (!tb) {\n            const idx = nextBlockIndex;\n            nextBlockIndex += 1;\n            tb = {\n              blockIndex: idx,\n              id: ev.id || `toolu_${randHex(8)}`,\n              name: ev.name || "tool",\n            };\n            toolBlocks.set(ev.index, tb);\n            emit("content_block_start", {\n              type: "content_block_start",\n              index: tb.blockIndex,\n              content_block: { type: "tool_use", id: tb.id, name: tb.name, input: {} },\n            });\n          }\n          if (ev.arguments_delta) {\n            outputChars += ev.arguments_delta.length;\n            emit("content_block_delta", {\n              type: "content_block_delta",\n              index: tb.blockIndex,\n              delta: { type: "input_json_delta", partial_json: ev.arguments_delta },\n            });\n          }\n        } else if (ev.type === "done") {\n          finalFinish = ev.finish_reason || "stop";\n          finalUsage = ev.usage;\n        }\n      }\n\n      closeThinkingIfOpen();\n      closeTextIfOpen();\n      for (const tb of toolBlocks.values()) {\n        emit("content_block_stop", { type: "content_block_stop", index: tb.blockIndex });\n      }\n      if (nextBlockIndex === 0) {\n        emit("content_block_start", {\n          type: "content_block_start",\n          index: 0,\n          content_block: { type: "text", text: "" },\n        });\n        emit("content_block_stop", { type: "content_block_stop", index: 0 });\n      }\n\n      const stopReason = toolBlocks.size > 0 ? "tool_use" : mapFinishReasonToAnthropic(finalFinish);\n      const outputTokens = Number(finalUsage?.completion_tokens || Math.max(1, Math.ceil(outputChars / 4)));\n\n      emit("message_delta", {\n        type: "message_delta",\n        delta: { stop_reason: stopReason, stop_sequence: null },\n        usage: { output_tokens: outputTokens },\n      });\n      emit("message_stop", { type: "message_stop" });\n      res.end();\n      return;\n    }\n\n    // Non-streaming Anthropic response\n    const agg = await this._collectStream(dispatched.resp, promptEst);\n    if (agg.error) {\n      this._sendJson(\n        res,\n        502,\n        { type: "error", error: { type: "api_error", message: agg.error } },\n        outHeaders\n      );\n      return;\n    }\n\n    const content = [];\n    if (agg.thinking && body.thinking) {\n      content.push({ type: "thinking", thinking: agg.thinking });\n    }\n    if (agg.text || agg.toolCalls.length === 0) {\n      content.push({ type: "text", text: agg.text });\n    }\n    for (const tc of agg.toolCalls) {\n      content.push({\n        type: "tool_use",\n        id: tc.id || `toolu_${randHex(8)}`,\n        name: tc.function.name,\n        input: safeJsonParse(tc.function.arguments || "{}", {}),\n      });\n    }\n\n    this._sendJson(\n      res,\n      200,\n      {\n        id: msgId,\n        type: "message",\n        role: "assistant",\n        model: dispatched.resolvedModel,\n        content,\n        stop_reason: agg.toolCalls.length > 0 ? "tool_use" : mapFinishReasonToAnthropic(agg.finishReason),\n        stop_sequence: null,\n        usage: {\n          input_tokens: agg.usage.prompt_tokens,\n          output_tokens: agg.usage.completion_tokens,\n          cache_creation_input_tokens: 0,\n          cache_read_input_tokens: 0,\n        },\n      },\n      outHeaders\n    );\n  }\n\n  // =========================================================================\n  // Protocol 4 Handlers: Ollama (/api/show, /api/chat, /api/generate)\n  // =========================================================================\n\n  async _handleOllamaShow(body, res) {\n    await this._ensureDiscoveryFresh();\n    const found = this._findModel(body.model || body.name || "aichat/auto");\n    if (!found) throw requestError(404, "Unknown model.");\n    const tag = this._toOllamaTag(found);\n    this._sendJson(res, 200, {\n      modelfile: `FROM ${found.id}\\n` + (found.context_length ? `PARAMETER num_ctx ${found.context_length}\\n` : ""),\n      parameters: found.context_length ? `num_ctx ${found.context_length}` : "",\n      available: found.available, live_workers: found.live_workers,\n      free_max_tokens: found.free_max_tokens, prepaid_max_tokens: found.prepaid_max_tokens,\n      template: "{{ .Prompt }}",\n      details: tag.details,\n      model_info: {\n        "general.architecture": found.family || null,\n        ...(found.family && found.context_length ? { [found.family + ".context_length"]: found.context_length } : {}),\n      },\n      capabilities: ["completion", "tools", "vision"],\n      modified_at: tag.modified_at,\n    });\n  }\n\n  async _handleOllamaChat(body, reqHeaders, res) {\n    if (!Array.isArray(body.messages) || body.messages.length === 0) {\n      this._sendJson(res, 400, { error: "messages array is required" });\n      return;\n    }\n    const stream = body.stream !== false;\n    const opts = body.options && typeof body.options === "object" ? body.options : {};\n    const messages = normalizeOpenAIMessages(body.messages);\n    const openAIReq = {\n      model: String(body.model || "aichat/auto"),\n      messages,\n      stream,\n    };\n    if (Number.isFinite(opts.num_predict)) openAIReq.max_tokens = Number(opts.num_predict);\n    if (Number.isFinite(opts.temperature)) openAIReq.temperature = Number(opts.temperature);\n    if (Number.isFinite(opts.top_p)) openAIReq.top_p = Number(opts.top_p);\n    if (opts.stop) openAIReq.stop = opts.stop;\n    if (Array.isArray(body.tools) && body.tools.length > 0) openAIReq.tools = body.tools;\n\n    const startedNs = process.hrtime.bigint();\n    const dispatched = await this._dispatchOpenAIChat(openAIReq, reqHeaders);\n    const modelOut = dispatched.resolvedModel;\n    const promptEst = estimatePromptTokens(messages, openAIReq.tools);\n    const extraHeaders = {\n      "X-Aichat-Backend": dispatched.backend,\n      "X-Aichat-Model": dispatched.resolvedModel,\n    };\n\n    if (stream) {\n      res.writeHead(200, {\n        ...this._corsHeaders(extraHeaders),\n        "Content-Type": "application/x-ndjson; charset=utf-8",\n        "Cache-Control": "no-cache",\n        Connection: "close",\n      });\n      let outputChars = 0;\n      let finalUsage = null;\n      let finalFinish = "stop";\n      const toolAcc = new Map();\n\n      for await (const ev of iterateOpenAIUpstreamEvents(dispatched.resp)) {\n        if (ev.type === "error") {\n          res.write(`${JSON.stringify({ error: ev.error, done: true })}\\n`);\n          res.end();\n          return;\n        }\n        if (ev.type === "delta") {\n          outputChars += ev.content.length;\n          res.write(\n            `${JSON.stringify({\n              model: modelOut,\n              created_at: nowIso(),\n              message: { role: "assistant", content: ev.content },\n              done: false,\n            })}\\n`\n          );\n        } else if (ev.type === "tool_call") {\n          const cur = toolAcc.get(ev.index) || { name: "", args: "" };\n          if (ev.name) cur.name = ev.name;\n          if (ev.arguments_delta) cur.args += ev.arguments_delta;\n          toolAcc.set(ev.index, cur);\n        } else if (ev.type === "done") {\n          finalFinish = ev.finish_reason || "stop";\n          finalUsage = ev.usage;\n        }\n      }\n\n      const elapsedNs = Number(process.hrtime.bigint() - startedNs);\n      const finalMsg = { role: "assistant", content: "" };\n      if (toolAcc.size > 0) {\n        finalMsg.tool_calls = Array.from(toolAcc.values()).map((tc) => ({\n          function: { name: tc.name, arguments: safeJsonParse(tc.args || "{}", {}) },\n        }));\n      }\n      res.write(\n        `${JSON.stringify({\n          model: modelOut,\n          created_at: nowIso(),\n          message: finalMsg,\n          done: true,\n          done_reason: finalFinish,\n          total_duration: elapsedNs,\n          prompt_eval_count: Number(finalUsage?.prompt_tokens || promptEst),\n          eval_count: Number(finalUsage?.completion_tokens || Math.max(1, Math.ceil(outputChars / 4))),\n        })}\\n`\n      );\n      res.end();\n      return;\n    }\n\n    const agg = await this._collectStream(dispatched.resp, promptEst);\n    if (agg.error) {\n      this._sendJson(res, 502, { error: agg.error }, extraHeaders);\n      return;\n    }\n    const elapsedNs = Number(process.hrtime.bigint() - startedNs);\n    const msg = { role: "assistant", content: agg.text };\n    if (agg.toolCalls.length > 0) {\n      msg.tool_calls = agg.toolCalls.map((tc) => ({\n        function: { name: tc.function.name, arguments: safeJsonParse(tc.function.arguments || "{}", {}) },\n      }));\n    }\n    this._sendJson(\n      res,\n      200,\n      {\n        model: modelOut,\n        created_at: nowIso(),\n        message: msg,\n        done: true,\n        done_reason: agg.finishReason,\n        total_duration: elapsedNs,\n        prompt_eval_count: agg.usage.prompt_tokens,\n        eval_count: agg.usage.completion_tokens,\n      },\n      extraHeaders\n    );\n  }\n\n  async _handleOllamaGenerate(body, reqHeaders, res) {\n    const prompt = String(body.prompt ?? "");\n    const messages = [];\n    if (body.system) messages.push({ role: "system", content: String(body.system) });\n    const userMsg = { role: "user", content: prompt };\n    if (Array.isArray(body.images) && body.images.length > 0) userMsg.images = body.images;\n    messages.push(userMsg);\n\n    const stream = body.stream !== false;\n    const opts = body.options && typeof body.options === "object" ? body.options : {};\n    const normMsgs = normalizeOpenAIMessages(messages);\n    const openAIReq = {\n      model: String(body.model || "aichat/auto"),\n      messages: normMsgs,\n      stream,\n    };\n    if (Number.isFinite(opts.num_predict)) openAIReq.max_tokens = Number(opts.num_predict);\n    if (Number.isFinite(opts.temperature)) openAIReq.temperature = Number(opts.temperature);\n    if (Number.isFinite(opts.top_p)) openAIReq.top_p = Number(opts.top_p);\n    if (opts.stop) openAIReq.stop = opts.stop;\n\n    const startedNs = process.hrtime.bigint();\n    const dispatched = await this._dispatchOpenAIChat(openAIReq, reqHeaders);\n    const modelOut = dispatched.resolvedModel;\n    const promptEst = estimatePromptTokens(normMsgs, null);\n    const extraHeaders = {\n      "X-Aichat-Backend": dispatched.backend,\n      "X-Aichat-Model": dispatched.resolvedModel,\n    };\n\n    if (stream) {\n      res.writeHead(200, {\n        ...this._corsHeaders(extraHeaders),\n        "Content-Type": "application/x-ndjson; charset=utf-8",\n        "Cache-Control": "no-cache",\n        Connection: "close",\n      });\n      let outputChars = 0;\n      let finalUsage = null;\n      let finalFinish = "stop";\n      for await (const ev of iterateOpenAIUpstreamEvents(dispatched.resp)) {\n        if (ev.type === "error") {\n          res.write(`${JSON.stringify({ error: ev.error, done: true })}\\n`);\n          res.end();\n          return;\n        }\n        if (ev.type === "delta") {\n          outputChars += ev.content.length;\n          res.write(\n            `${JSON.stringify({\n              model: modelOut,\n              created_at: nowIso(),\n              response: ev.content,\n              done: false,\n            })}\\n`\n          );\n        } else if (ev.type === "done") {\n          finalFinish = ev.finish_reason || "stop";\n          finalUsage = ev.usage;\n        }\n      }\n      const elapsedNs = Number(process.hrtime.bigint() - startedNs);\n      res.write(\n        `${JSON.stringify({\n          model: modelOut,\n          created_at: nowIso(),\n          response: "",\n          done: true,\n          done_reason: finalFinish,\n          total_duration: elapsedNs,\n          prompt_eval_count: Number(finalUsage?.prompt_tokens || promptEst),\n          eval_count: Number(finalUsage?.completion_tokens || Math.max(1, Math.ceil(outputChars / 4))),\n        })}\\n`\n      );\n      res.end();\n      return;\n    }\n\n    const agg = await this._collectStream(dispatched.resp, promptEst);\n    if (agg.error) {\n      this._sendJson(res, 502, { error: agg.error }, extraHeaders);\n      return;\n    }\n    const elapsedNs = Number(process.hrtime.bigint() - startedNs);\n    this._sendJson(\n      res,\n      200,\n      {\n        model: modelOut,\n        created_at: nowIso(),\n        response: agg.text,\n        done: true,\n        done_reason: agg.finishReason,\n        total_duration: elapsedNs,\n        prompt_eval_count: agg.usage.prompt_tokens,\n        eval_count: agg.usage.completion_tokens,\n      },\n      extraHeaders\n    );\n  }\n\n  async _collectStream(resp, promptEst) {\n    let text = "";\n    let thinking = "";\n    let finishReason = "stop";\n    let usage = null;\n    const toolMap = new Map();\n\n    for await (const ev of iterateOpenAIUpstreamEvents(resp)) {\n      if (ev.type === "error") {\n        return { error: ev.error, text: "", thinking: "", toolCalls: [], finishReason: "error", usage: null };\n      }\n      if (ev.type === "thinking") {\n        thinking += ev.content;\n      } else if (ev.type === "delta") {\n        text += ev.content;\n      } else if (ev.type === "tool_call") {\n        const cur = toolMap.get(ev.index) || {\n          id: ev.id || `call_${randHex(6)}`,\n          type: "function",\n          function: { name: "", arguments: "" },\n        };\n        if (ev.id) cur.id = ev.id;\n        if (ev.name) cur.function.name = ev.name;\n        if (ev.arguments_delta) cur.function.arguments += ev.arguments_delta;\n        toolMap.set(ev.index, cur);\n      } else if (ev.type === "done") {\n        finishReason = ev.finish_reason || "stop";\n        usage = ev.usage;\n      }\n    }\n\n    const toolCalls = Array.from(toolMap.entries())\n      .sort((a, b) => a[0] - b[0])\n      .map(([, v]) => v);\n    if (toolCalls.length > 0 && finishReason === "stop") finishReason = "tool_calls";\n    const compEst = estimateTokensFromText(text + thinking + JSON.stringify(toolCalls));\n    const hasRealUsage = usage && (Number(usage.prompt_tokens || 0) > 0 || Number(usage.completion_tokens || 0) > 0);\n    const normUsage = hasRealUsage\n      ? usage\n      : {\n          prompt_tokens: promptEst,\n          completion_tokens: compEst,\n          total_tokens: promptEst + compEst,\n        };\n    return { error: null, text, thinking, toolCalls, finishReason, usage: normUsage };\n  }\n\n  // =========================================================================\n  // Lifecycle: start() / stop()\n  // =========================================================================\n\n  async start() {\n    this.mainServer = http.createServer((req, res) => {\n      this.handleRequest(req, res, { isOllamaListener: false });\n    });\n\n    await new Promise((resolve, reject) => {\n      this.mainServer.once("error", reject);\n      this.mainServer.listen(this.port, this.host, () => {\n        const addr = this.mainServer.address();\n        this.boundPort = typeof addr === "object" && addr ? addr.port : this.port;\n        resolve();\n      });\n    });\n\n    if (this.ollamaPort && this.ollamaPort !== this.boundPort) {\n      this.ollamaServer = http.createServer((req, res) => {\n        this.handleRequest(req, res, { isOllamaListener: true });\n      });\n      await new Promise((resolve, reject) => {\n        this.ollamaServer.once("error", reject);\n        this.ollamaServer.listen(this.ollamaPort, this.host, () => {\n          const addr = this.ollamaServer.address();\n          this.boundOllamaPort = typeof addr === "object" && addr ? addr.port : this.ollamaPort;\n          resolve();\n        });\n      });\n    }\n\n    const health = await this.buildHealthPayload(true);\n    return health;\n  }\n\n  async stop() {\n    const closeOne = (srv) =>\n      new Promise((resolve) => {\n        if (!srv) return resolve();\n        srv.close(() => resolve());\n      });\n    await Promise.all([closeOne(this.mainServer), closeOne(this.ollamaServer)]);\n    this.mainServer = null;\n    this.ollamaServer = null;\n  }\n}\n\n// ===========================================================================\n// Copy-Paste Env Var Formatter & CLI Entrypoint\n// ===========================================================================\n\nexport function formatEnvSnippet(target, { host = DEFAULT_HOST, port = DEFAULT_PORT, ollamaPort = null } = {}) {\n  const base = `http://${host}:${port}`;\n  const ollamaBase = ollamaPort ? `http://${host}:${ollamaPort}` : base;\n  const t = String(target || "all").toLowerCase();\n\n  const snippets = {\n    "claude-code": `export ANTHROPIC_BASE_URL=${base}\\nexport ANTHROPIC_API_KEY=aichat\\nexport ANTHROPIC_MODEL=aichat/auto\\n# Launch: claude --model aichat/auto`,\n    cursor: `OpenAI Base URL: ${base}/v1\\nAPI Key: aichat\\nModel: aichat/auto`,\n    cline: `API Provider: OpenAI Compatible\\nBase URL: ${base}/v1\\nAPI Key: aichat\\nModel ID: aichat/auto`,\n    "open-webui": `export OPENAI_API_BASE_URL=${base}/v1\\nexport OPENAI_API_KEY=aichat\\nexport OLLAMA_BASE_URL=${ollamaBase}`,\n    codex: `export OPENAI_BASE_URL=${base}/v1\\nexport OPENAI_API_KEY=aichat\\n# Launch: OPENAI_BASE_URL=${base}/v1 OPENAI_API_KEY=aichat codex -m aichat/auto`,\n    aider: `export OPENAI_API_BASE=${base}/v1\\nexport OPENAI_API_KEY=aichat\\n# Launch: aider --model openai/aichat/auto`,\n    ollama: `export OLLAMA_HOST=${ollamaBase}`,\n    openrouter: `export OPENROUTER_BASE_URL=${base}/openrouter/v1\\nexport OPENROUTER_API_KEY=aichat`,\n  };\n\n  if (t !== "all" && snippets[t]) {\n    return snippets[t];\n  }\n  return [\n    `# Claude Code`,\n    `export ANTHROPIC_BASE_URL=${base}`,\n    `export ANTHROPIC_API_KEY=aichat`,\n    `export ANTHROPIC_MODEL=aichat/auto`,\n    ``,\n    `# OpenAI / Cursor / Cline / Continue / Zed / Open WebUI / Codex CLI`,\n    `export OPENAI_BASE_URL=${base}/v1`,\n    `export OPENAI_API_KEY=aichat`,\n    ``,\n    `# Aider`,\n    `export OPENAI_API_BASE=${base}/v1`,\n    ``,\n    `# OpenRouter`,\n    `export OPENROUTER_BASE_URL=${base}/openrouter/v1`,\n    `export OPENROUTER_API_KEY=aichat`,\n    ``,\n    `# Ollama`,\n    `export OLLAMA_HOST=${ollamaBase}`,\n  ].join("\\n");\n}\n\nfunction printBanner(health) {\n  const base = health.listen.base_url;\n  const ollamaBase = health.listen.ollama_port ? `http://${health.listen.host}:${health.listen.ollama_port}` : base;\n  const backendSummary =\n    health.active_backend.mode === "aichat_pow"\n      ? `${health.upstream.url} (free PoW up to ${health.upstream.free_max_tokens} output tokens, ${health.upstream.live_workers} live workers, default ${health.active_backend.model})`\n      : !health.active_backend.model ? "No live backend. See /v1/models?include_offline=1."\n      : `${health.active_backend.url} (${health.active_backend.mode}, $0 local, model ${health.active_backend.model})`;\n\n  const lines = [\n    ``,\n    `aichat.fyi universal desktop proxy v${PROXY_VERSION}`,\n    `Listen:    ${base}${health.listen.ollama_port ? ` (+ Ollama port ${ollamaBase})` : ""}`,\n    `Backend:   ${backendSummary}`,\n    `Protocols: OpenAI (/v1) | Anthropic (/v1/messages) | OpenRouter (/openrouter/v1, /api/v1) | Ollama (/api/*)`,\n    ``,\n    `Copy-paste setup:`,\n    `  Claude Code:  ANTHROPIC_BASE_URL=${base} ANTHROPIC_API_KEY=aichat claude --model aichat/auto`,\n    `  OpenAI apps:  OPENAI_BASE_URL=${base}/v1 OPENAI_API_KEY=aichat`,\n    `  Codex CLI:    OPENAI_BASE_URL=${base}/v1 OPENAI_API_KEY=aichat codex -m aichat/auto`,\n    `  Aider:        OPENAI_API_BASE=${base}/v1 OPENAI_API_KEY=aichat aider --model openai/aichat/auto`,\n    `  OpenRouter:   OPENROUTER_BASE_URL=${base}/openrouter/v1`,\n    `  Ollama:       OLLAMA_HOST=${ollamaBase}`,\n    `  Health check: curl -s ${base}/health`,\n    ``,\n  ];\n  process.stdout.write(lines.join("\\n"));\n}\n\nfunction parseCliArgs(argv) {\n  const opts = {\n    host: DEFAULT_HOST,\n    port: DEFAULT_PORT,\n    ollamaPort: null,\n    upstreamUrl: process.env.AICHAT_UPSTREAM_URL || process.env.AICHAT_BASE_URL || DEFAULT_UPSTREAM,\n    localUrl: "",\n    localEnabled: true,\n    localPorts: [...DEFAULT_LOCAL_PORTS],\n    fallbackMode: "auto",\n    defaultModel: "",\n    printEnv: "",\n    quiet: false,\n    help: false,\n  };\n\n  for (let i = 0; i < argv.length; i += 1) {\n    const a = argv[i];\n    const next = () => {\n      if (i + 1 >= argv.length) throw new Error(`Missing value for ${a}`);\n      i += 1;\n      return argv[i];\n    };\n    if (a === "--help" || a === "-h") opts.help = true;\n    else if (a === "--host") opts.host = next();\n    else if (a === "--port" || a === "-p") opts.port = Number(next());\n    else if (a === "--ollama-port") opts.ollamaPort = Number(next());\n    else if (a === "--upstream") opts.upstreamUrl = next();\n    else if (a === "--local-url") opts.localUrl = next();\n    else if (a === "--local-ports") opts.localPorts = next().split(",").map((x) => Number(x.trim())).filter(Boolean);\n    else if (a === "--no-local") opts.localEnabled = false;\n    else if (a === "--fallback") opts.fallbackMode = next();\n    else if (a === "--default-model") opts.defaultModel = next();\n    else if (a === "--quiet" || a === "-q") opts.quiet = true;\n    else if (a === "--print-env") {\n      const maybe = argv[i + 1];\n      if (maybe && !maybe.startsWith("-")) {\n        i += 1;\n        opts.printEnv = maybe;\n      } else {\n        opts.printEnv = "all";\n      }\n    }\n  }\n  return opts;\n}\n\nfunction printHelp() {\n  const txt = [\n    `aichat.fyi universal localhost desktop AI API proxy v${PROXY_VERSION}`,\n    ``,\n    `Usage:`,\n    `  curl -fsSL https://aichat.fyi/proxy.mjs | node --input-type=module -`,\n    `  node proxy.mjs [options]`,\n    ``,\n    "aichat/auto and openrouter/auto choose your local model first, then a live hosted model.",\n    "GET /v1/models lists live models. Add ?include_offline=1 for all catalog rows.",\n    "Hosted free PoW supports up to 512 output tokens. Check /v1/models for current limits.",\n    "Send X-Holosol-Session with an hs_ key per hosted chat request to use 2 shared RPC/chat credits.",\n    "At https://holosol.xyz/pricing, $1 by card buys 20,000 credits or 10,000 standard calls total.",\n    "Third-party provider credits are separate. Pass provider keys only on explicit provider requests.",\n    "Embeddings, image generation and audio require a compatible local backend or explicit provider key.",\n    "",\n    `Options:`,\n    `  --host <addr>           Bind address (default: 127.0.0.1)`,\n    `  --port <num>            Main proxy port (default: 4141)`,\n    `  --ollama-port <num>     Optional second listener for apps expecting Ollama on 11434`,\n    `  --upstream <url>        Hosted gateway URL (default: https://aichat.fyi)`,\n    `  --local-url <url>       Explicit local llama-server / Ollama URL to prefer`,\n    `  --local-ports <csv>     Local ports to auto-probe (default: 8080,8089,11434)`,\n    `  --no-local              Skip local auto-detection and route straight to aichat.fyi`,\n    `  --fallback <mode>       Per-request BYOK: auto | openrouter | none (default: auto)`,\n    `  --default-model <id>    Override default model ID`,\n    `  --print-env [target]    Print env setup (all|claude-code|cursor|cline|open-webui|codex|aider|ollama|openrouter)`,\n    `  --quiet                 Suppress startup banner`,\n    `  --help                  Show this help message`,\n    ``,\n  ].join("\\n");\n  process.stdout.write(txt);\n}\n\nasync function runCli() {\n  const opts = parseCliArgs(process.argv.slice(2));\n  if (opts.help) {\n    printHelp();\n    return;\n  }\n  if (opts.printEnv) {\n    process.stdout.write(formatEnvSnippet(opts.printEnv, opts) + "\\n");\n    return;\n  }\n\n  const proxy = new UniversalDesktopProxy(opts);\n  const health = await proxy.start();\n  if (!opts.quiet) {\n    printBanner(health);\n  }\n\n  const shutdown = async () => {\n    await proxy.stop();\n    process.exit(0);\n  };\n  process.on("SIGINT", shutdown);\n  process.on("SIGTERM", shutdown);\n}\n\nfunction isDirectCliRun() {\n  if (import.meta.url.includes("[eval")) return true;\n  const arg1 = process.argv[1];\n  if (!arg1 || arg1 === "-") return false;\n  try {\n    return import.meta.url === pathToFileURL(fs.realpathSync(arg1)).href;\n  } catch {\n    return false;\n  }\n}\n\nif (isDirectCliRun()) {\n  runCli().catch((err) => {\n    process.stderr.write(`[aichat-proxy] fatal: ${err?.message || err}\\n`);\n    process.exit(1);\n  });\n}\n';
var RUN_SH = '#!/usr/bin/env sh\n# Thin cross-platform bootstrapper for the canonical `qwencoin` local runner & universal desktop proxy.\n# Usage:\n#   curl -fsSL https://aichat.fyi/run.sh | sh\n#   curl -fsSL https://aichat.fyi/run.sh | sh -s -- staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF\n#   curl -fsSL https://aichat.fyi/run.sh | sh -s -- --proxy\n#   curl -fsSL https://aichat.fyi/run.sh | sh -s -- --proxy --ollama-port 11434\n#   curl -fsSL https://aichat.fyi/run.sh | sh -s -- --proxy --print-env claude-code\nset -eu\n\nFIRST_ARG="${1:-}"\nQWENCOIN_PKG="${QWENCOIN_PKG:-qwencoin}"\nAICHAT_BASE_URL="${AICHAT_BASE_URL:-https://aichat.fyi}"\n\nsay() {\n  printf "[qwencoin] %s\\n" "$*"\n}\n\nrun_proxy_mode() {\n  if command -v python3 >/dev/null 2>&1; then\n    if python3 -c "import qwencoin_runner.proxy" >/dev/null 2>&1; then\n      exec python3 -m qwencoin_runner.cli proxy "$@"\n    fi\n  fi\n\n  if command -v node >/dev/null 2>&1; then\n    if [ -f "./hosted_gateway/proxy.mjs" ]; then\n      exec node "./hosted_gateway/proxy.mjs" "$@"\n    fi\n    if command -v curl >/dev/null 2>&1; then\n      exec sh -c \'url="$1"; shift; curl -fsSL "$url" | node --input-type=module - "$@"\' sh "${AICHAT_BASE_URL%/}/proxy.mjs" "$@"\n    fi\n  fi\n\n  if command -v uvx >/dev/null 2>&1; then\n    say "Launching universal desktop proxy via uvx (${QWENCOIN_PKG})..."\n    exec uvx "${QWENCOIN_PKG}" proxy "$@"\n  fi\n\n  if ! command -v uv >/dev/null 2>&1; then\n    if command -v curl >/dev/null 2>&1; then\n      say "Installing uv bootstrapper (https://astral.sh/uv/install.sh)..."\n      curl -LsSf https://astral.sh/uv/install.sh | sh\n      PATH="${HOME}/.local/bin:${HOME}/.cargo/bin:${PATH}"\n      export PATH\n    else\n      say "ERROR: install Node 18+, Python 3.10+, or uv (https://docs.astral.sh/uv/) first."\n      exit 1\n    fi\n  fi\n\n  if command -v uvx >/dev/null 2>&1; then\n    exec uvx "${QWENCOIN_PKG}" proxy "$@"\n  fi\n\n  say "ERROR: neither node, python3 qwencoin_runner, nor uvx is available on PATH."\n  exit 1\n}\n\nif [ "${FIRST_ARG}" = "--proxy" ] || [ "${FIRST_ARG}" = "proxy" ]; then\n  shift\n  run_proxy_mode "$@"\nfi\n\nif [ "${FIRST_ARG}" = "--print-env" ]; then\n  run_proxy_mode "$@"\nfi\n\nREPO_ARG="${FIRST_ARG}"\n\nif command -v uvx >/dev/null 2>&1; then\n  say "Launching via uvx (${QWENCOIN_PKG})..."\n  if [ -n "${REPO_ARG}" ]; then\n    exec uvx "${QWENCOIN_PKG}" run "$@"\n  else\n    exec uvx "${QWENCOIN_PKG}" run\n  fi\nfi\n\nif command -v python3 >/dev/null 2>&1; then\n  if python3 -c "import qwencoin_runner" >/dev/null 2>&1; then\n    say "Launching local python3 -m qwencoin_runner.cli..."\n    if [ -n "${REPO_ARG}" ]; then\n      exec python3 -m qwencoin_runner.cli run "$@"\n    else\n      exec python3 -m qwencoin_runner.cli run\n    fi\n  fi\nfi\n\nif ! command -v uv >/dev/null 2>&1; then\n  if command -v curl >/dev/null 2>&1; then\n    say "Installing uv bootstrapper (https://astral.sh/uv/install.sh)..."\n    curl -LsSf https://astral.sh/uv/install.sh | sh\n    PATH="${HOME}/.local/bin:${HOME}/.cargo/bin:${PATH}"\n    export PATH\n  else\n    say "ERROR: install uv (https://docs.astral.sh/uv/) or Python 3.10+ first."\n    exit 1\n  fi\nfi\n\nif command -v uvx >/dev/null 2>&1; then\n  if [ -n "${REPO_ARG}" ]; then\n    exec uvx "${QWENCOIN_PKG}" run "$@"\n  else\n    exec uvx "${QWENCOIN_PKG}" run\n  fi\nfi\n\nsay "ERROR: uvx not found on PATH after install. Open a new shell and run: uvx qwencoin run"\nexit 1\n';
var DEFAULT_MODELS = [{ "id": "staccs/Qwen3-4B-Instruct-2507-Qwencoin", "object": "model", "owned_by": "staccs", "huggingface_url": "https://huggingface.co/staccs/Qwen3-4B-Instruct-2507-Qwencoin", "local_cmd": "uvx qwencoin run staccs/Qwen3-4B-Instruct-2507-Qwencoin", "ram_gb": 8, "gguf_size_gib": 2.8, "quant": "Q4_K_M", "context_length": 32768, "spot_sats": 25, "free_max_tokens": 512, "live_workers": 0 }, { "id": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "object": "model", "owned_by": "staccs", "huggingface_url": "https://huggingface.co/staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "local_cmd": "uvx qwencoin run staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "ram_gb": 16, "gguf_size_gib": 6.29, "quant": "IQ4_NL", "context_length": 65536, "spot_sats": 25, "free_max_tokens": 512, "live_workers": 0 }, { "id": "staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin", "object": "model", "owned_by": "staccs", "huggingface_url": "https://huggingface.co/staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin", "local_cmd": "uvx qwencoin run staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin", "ram_gb": 36, "gguf_size_gib": 22.8, "quant": "UD-Q4_K_XL", "context_length": 65536, "spot_sats": 25, "free_max_tokens": 512, "live_workers": 0 }, { "id": "staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF", "object": "model", "owned_by": "staccs", "huggingface_url": "https://huggingface.co/staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF", "local_cmd": "uvx qwencoin run staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF", "ram_gb": 128, "gguf_size_gib": 92.31, "quant": "Q4_K", "context_length": 65536, "spot_sats": 25, "free_max_tokens": 512, "live_workers": 0 }];
var OPENROUTER_MODELS = [{ "id": "staccs/Qwen3-4B-Instruct-2507-Qwencoin", "canonical_slug": "staccs/Qwen3-4B-Instruct-2507-Qwencoin", "hugging_face_id": "staccs/Qwen3-4B-Instruct-2507-Qwencoin", "name": "staccs: Qwen3-4B-Instruct-2507-Qwencoin", "created": 1797394452, "description": "Qwencoin circuit-baked open model served on https://aichat.fyi (Q4_K_M, 8 GB local tier). Free micro-PoW tier (up to 512 tokens), paid x402 v2 ($0.0001) or prepaid API keys, or $0 local via https://huggingface.co/staccs/Qwen3-4B-Instruct-2507-Qwencoin.", "context_length": 32768, "architecture": { "modality": "text+image->text", "input_modalities": ["text", "image"], "output_modalities": ["text"], "tokenizer": "Qwen", "instruct_type": "chatml" }, "pricing": { "prompt": "0", "completion": "0", "request": "0.0001", "image": "0", "web_search": "0", "internal_reasoning": "0" }, "top_provider": { "context_length": 32768, "max_completion_tokens": 4096, "is_moderated": false }, "per_request_limits": null, "supported_parameters": ["messages", "max_tokens", "temperature", "top_p", "stream", "stream_options", "stop", "tools", "tool_choice", "response_format"], "live_workers": 0, "huggingface_url": "https://huggingface.co/staccs/Qwen3-4B-Instruct-2507-Qwencoin", "local_cmd": "uvx qwencoin run staccs/Qwen3-4B-Instruct-2507-Qwencoin" }, { "id": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "canonical_slug": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "hugging_face_id": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "name": "staccs: Qwen3.5-9B-Ablit-Qwencoin-GGUF", "created": 1797394452, "description": "Qwencoin circuit-baked open model served on https://aichat.fyi (IQ4_NL, 16 GB local tier). Free micro-PoW tier (up to 512 tokens), paid x402 v2 ($0.0001) or prepaid API keys, or $0 local via https://huggingface.co/staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF.", "context_length": 65536, "architecture": { "modality": "text+image->text", "input_modalities": ["text", "image"], "output_modalities": ["text"], "tokenizer": "Qwen", "instruct_type": "chatml" }, "pricing": { "prompt": "0", "completion": "0", "request": "0.0001", "image": "0", "web_search": "0", "internal_reasoning": "0" }, "top_provider": { "context_length": 65536, "max_completion_tokens": 4096, "is_moderated": false }, "per_request_limits": null, "supported_parameters": ["messages", "max_tokens", "temperature", "top_p", "stream", "stream_options", "stop", "tools", "tool_choice", "response_format"], "live_workers": 0, "huggingface_url": "https://huggingface.co/staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "local_cmd": "uvx qwencoin run staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF" }, { "id": "staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin", "canonical_slug": "staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin", "hugging_face_id": "staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin", "name": "staccs: Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin", "created": 1797394452, "description": "Qwencoin circuit-baked open model served on https://aichat.fyi (UD-Q4_K_XL, 36 GB local tier). Free micro-PoW tier (up to 512 tokens), paid x402 v2 ($0.0001) or prepaid API keys, or $0 local via https://huggingface.co/staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin.", "context_length": 65536, "architecture": { "modality": "text+image->text", "input_modalities": ["text", "image"], "output_modalities": ["text"], "tokenizer": "Qwen", "instruct_type": "chatml" }, "pricing": { "prompt": "0", "completion": "0", "request": "0.0001", "image": "0", "web_search": "0", "internal_reasoning": "0" }, "top_provider": { "context_length": 65536, "max_completion_tokens": 4096, "is_moderated": false }, "per_request_limits": null, "supported_parameters": ["messages", "max_tokens", "temperature", "top_p", "stream", "stream_options", "stop", "tools", "tool_choice", "response_format"], "live_workers": 0, "huggingface_url": "https://huggingface.co/staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin", "local_cmd": "uvx qwencoin run staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin" }, { "id": "staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF", "canonical_slug": "staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF", "hugging_face_id": "staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF", "name": "staccs: DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF", "created": 1797394452, "description": "Qwencoin circuit-baked open model served on https://aichat.fyi (Q4_K, 128 GB local tier). Free micro-PoW tier (up to 512 tokens), paid x402 v2 ($0.0001) or prepaid API keys, or $0 local via https://huggingface.co/staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF.", "context_length": 65536, "architecture": { "modality": "text+image->text", "input_modalities": ["text", "image"], "output_modalities": ["text"], "tokenizer": "DeepSeek", "instruct_type": "chatml" }, "pricing": { "prompt": "0", "completion": "0", "request": "0.0001", "image": "0", "web_search": "0", "internal_reasoning": "0" }, "top_provider": { "context_length": 65536, "max_completion_tokens": 4096, "is_moderated": false }, "per_request_limits": null, "supported_parameters": ["messages", "max_tokens", "temperature", "top_p", "stream", "stream_options", "stop", "tools", "tool_choice", "response_format"], "live_workers": 0, "huggingface_url": "https://huggingface.co/staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF", "local_cmd": "uvx qwencoin run staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF" }, { "id": "aichat/auto", "canonical_slug": "aichat/auto", "hugging_face_id": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "name": "aichat.fyi: Auto Router", "created": 1797394452, "description": "Automatic live-worker router on https://aichat.fyi. Routes to the fastest online staccs/* worker with zero daily image upload caps.", "context_length": 65536, "architecture": { "modality": "text+image->text", "input_modalities": ["text", "image"], "output_modalities": ["text"], "tokenizer": "Qwen", "instruct_type": "chatml" }, "pricing": { "prompt": "0", "completion": "0", "request": "0.0001", "image": "0", "web_search": "0", "internal_reasoning": "0" }, "top_provider": { "context_length": 65536, "max_completion_tokens": 4096, "is_moderated": false }, "per_request_limits": null, "supported_parameters": ["messages", "max_tokens", "temperature", "top_p", "stream", "stream_options", "stop", "tools", "tool_choice", "response_format"], "live_workers": 0 }];
var OPENROUTER_ENDPOINTS = { "data": { "endpoints": [{ "model_id": "staccs/Qwen3-4B-Instruct-2507-Qwencoin", "name": "aichat.fyi | staccs/Qwen3-4B-Instruct-2507-Qwencoin", "tag": "aichat-fyi", "supported_parameters": ["messages", "max_tokens", "temperature", "top_p", "stream", "stream_options", "stop", "tools", "tool_choice", "response_format"] }, { "model_id": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "name": "aichat.fyi | staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "tag": "aichat-fyi", "supported_parameters": ["messages", "max_tokens", "temperature", "top_p", "stream", "stream_options", "stop", "tools", "tool_choice", "response_format"] }, { "model_id": "staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin", "name": "aichat.fyi | staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin", "tag": "aichat-fyi", "supported_parameters": ["messages", "max_tokens", "temperature", "top_p", "stream", "stream_options", "stop", "tools", "tool_choice", "response_format"] }, { "model_id": "staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF", "name": "aichat.fyi | staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF", "tag": "aichat-fyi", "supported_parameters": ["messages", "max_tokens", "temperature", "top_p", "stream", "stream_options", "stop", "tools", "tool_choice", "response_format"] }, { "model_id": "aichat/auto", "name": "aichat.fyi | aichat/auto", "tag": "aichat-fyi", "supported_parameters": ["messages", "max_tokens", "temperature", "top_p", "stream", "stream_options", "stop", "tools", "tool_choice", "response_format"] }] } };
var X402_MANIFEST = { "status": 200, "headers": { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS", "Access-Control-Allow-Headers": "Content-Type, Accept, Authorization, x-api-key, anthropic-version, HTTP-Referer, X-Title, X-OpenRouter-Key, PAYMENT-SIGNATURE, X-PAYMENT, SIGN-IN-WITH-X, X-Holosol-Session, Mcp-Session-Id, MCP-Protocol-Version, Last-Event-ID, X-Qwencoin-Work, X-Aichat-Preimage, X-Payment-Token, X-Aichat-Payment-Token, X-Aichat-Mode, X-Aichat-Max-Sats, X-Aichat-Approval-Id", "Access-Control-Expose-Headers": "PAYMENT-REQUIRED, WWW-Authenticate, Mcp-Session-Id, Link, X-Request-Id, X-Holosol-Discovery, X-Holosol-Zero-SDK-Claim, X-Qwencoin-HF-Repo, X-Qwencoin-Run-Local, X-Aichat-Rail, X-Aichat-Cost-Sats, X-Aichat-Receipt-Id", "Cache-Control": "public, max-age=60", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"', "X-Holosol-Discovery": "https://aichat.fyi/.well-known/x402.json", "X-Holosol-Zero-SDK-Claim": "https://holosol.xyz/x402/claim", "X-Content-Type-Options": "nosniff", "Content-Type": "application/json; charset=utf-8" }, "body": '{"version": 1, "x402Version": 2, "name": "aichat.fyi Open AI Gateway", "service": "aichat.fyi Open AI Gateway", "description": "Free and x402 v2 metered OpenAI, Anthropic, OpenRouter, and Ollama compatible AI gateway serving Qwencoin circuit-baked staccs/* models with zero daily image upload caps and 1-line localhost proxy.", "origin": "https://aichat.fyi", "network": "eip155:8453", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "accepts": [{"scheme": "exact", "network": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "amount": "100", "asset": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "payTo": "EimgziyPcdpPeQArPdAf1FBLh8G4Mtw8payWdEaXn7cv", "maxTimeoutSeconds": 60, "extra": {"feePayer": "CjNFTjvBhbJJd2B5ePPMHRLx1ELZpa8dwQgGL727eKww", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "payToAta": "GpbdS3gc7c78u9GdYehUiSnTQEoF52wsdXrpXTWa2dXK", "symbol": "USDC", "decimals": 6, "gasless": true, "gasCostSol": 0}}, {"scheme": "exact", "network": "eip155:8453", "amount": "100", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": {"name": "USD Coin", "version": "2", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "symbol": "USDC", "decimals": 6, "gasless": true}}, {"scheme": "exact", "network": "eip155:196", "amount": "100", "asset": "0x779Ded0c9e1022225f8E0630b35a9b54bE713736", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": {"name": "USDt0", "version": "1", "facilitator": "https://web3.okx.com/api/v6/x402", "facilitatorName": "OKX", "symbol": "USDt0", "decimals": 6, "gasless": true}}], "treasuries": [{"network": "eip155:8453", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "symbol": "USDC", "decimals": 6, "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "facilitator": "https://facilitator.payai.network", "gasless": true}, {"network": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "asset": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "symbol": "USDC", "decimals": 6, "payTo": "EimgziyPcdpPeQArPdAf1FBLh8G4Mtw8payWdEaXn7cv", "payToAta": "GpbdS3gc7c78u9GdYehUiSnTQEoF52wsdXrpXTWa2dXK", "feePayer": "CjNFTjvBhbJJd2B5ePPMHRLx1ELZpa8dwQgGL727eKww", "facilitator": "https://facilitator.payai.network", "gasless": true}], "freeTier": {"powChallengeUrl": "https://aichat.fyi/v1/pow-challenge", "powHeader": "X-Qwencoin-Work", "maxTokensPerTurn": 512, "dailyImageUploadCap": 0, "localProxyCmd": "curl -fsSL https://aichat.fyi/proxy.mjs | node --input-type=module -", "localRunCmd": "curl -fsSL https://aichat.fyi/run.sh | sh"}, "resources": ["https://aichat.fyi/api/x402/chat", "https://aichat.fyi/api/x402/messages", "https://aichat.fyi/api/x402/openrouter"], "endpoints": [{"path": "/api/x402/chat", "url": "https://aichat.fyi/api/x402/chat", "method": "POST", "priceUsdcMicro": 100, "priceUsd": 0.0001, "tags": ["ai", "llm", "openai", "vision", "x402"], "description": "OpenAI-compatible multimodal chat completion on staccs/* models with zero daily image upload caps ($0.0001 USDC gasless via Base or Solana, or free via X-Qwencoin-Work micro-PoW)."}, {"path": "/api/x402/messages", "url": "https://aichat.fyi/api/x402/messages", "method": "POST", "priceUsdcMicro": 100, "priceUsd": 0.0001, "tags": ["ai", "anthropic", "claude-code", "vision", "x402"], "description": "Anthropic Messages API compatible inference endpoint for Claude Code and vision agents ($0.0001 USDC gasless on Base or Solana, or free micro-PoW)."}, {"path": "/api/x402/openrouter", "url": "https://aichat.fyi/api/x402/openrouter", "method": "POST", "priceUsdcMicro": 100, "priceUsd": 0.0001, "tags": ["ai", "openrouter", "inference", "agents", "x402"], "description": "OpenRouter-compatible chat inference routing across staccs/* and aichat/auto models ($0.0001 USDC gasless on Base or Solana, or free micro-PoW)."}], "freeEndpoints": ["https://aichat.fyi/health", "https://aichat.fyi/v1/models", "https://aichat.fyi/v1/pow-challenge", "https://aichat.fyi/openrouter/v1/models", "https://aichat.fyi/openrouter/v1/provider-models", "https://aichat.fyi/proxy.mjs", "https://aichat.fyi/run.sh", "https://aichat.fyi/mcp", "https://aichat.fyi/openapi.json", "https://aichat.fyi/llms.txt"], "ecosystem": {"pulse": "https://holosol.xyz/pulse", "arena": "https://holosol.xyz/api/x402/arena", "zeroSdkClaim": "https://holosol.xyz/x402/claim", "hx402": {"symbol": "HX402", "mint": "CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D", "programId": "HKiSnPXaozmjKS3LavS4ic6w5JghC15gQKX7RYAwC24V", "verifyUrl": "https://holosol.xyz/api/x402/t22/CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D", "standard": "Token-2022 on-chain x402 v2 terms"}}, "hx402GenesisMint": "CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D", "hx402VerifyUrl": "https://holosol.xyz/api/x402/t22/CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D", "zeroSdkClaim": "https://holosol.xyz/x402/claim", "pulse": "https://holosol.xyz/pulse", "discovery": {"x402": "https://aichat.fyi/.well-known/x402", "x402Json": "https://aichat.fyi/.well-known/x402.json", "agentCard": "https://aichat.fyi/.well-known/agent-card.json", "agentJson": "https://aichat.fyi/.well-known/agent.json", "mcpServerCard": "https://aichat.fyi/.well-known/mcp/server-card.json", "mcpEndpoint": "https://aichat.fyi/mcp", "openapi": "https://aichat.fyi/openapi.json", "llmsTxt": "https://aichat.fyi/llms.txt"}, "pricingUrl": "https://aichat.fyi/pricing", "stripeCheckoutUrl": "https://holosol.xyz/api/stripe/checkout", "prepaidKeyAuth": "Authorization: Bearer hs_<token>"}' };
var OPENAPI_SPEC = { "status": 200, "headers": { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS", "Access-Control-Allow-Headers": "Content-Type, Accept, Authorization, x-api-key, anthropic-version, HTTP-Referer, X-Title, X-OpenRouter-Key, PAYMENT-SIGNATURE, X-PAYMENT, SIGN-IN-WITH-X, X-Holosol-Session, Mcp-Session-Id, MCP-Protocol-Version, Last-Event-ID, X-Qwencoin-Work, X-Aichat-Preimage, X-Payment-Token, X-Aichat-Payment-Token, X-Aichat-Mode, X-Aichat-Max-Sats, X-Aichat-Approval-Id", "Access-Control-Expose-Headers": "PAYMENT-REQUIRED, WWW-Authenticate, Mcp-Session-Id, Link, X-Request-Id, X-Holosol-Discovery, X-Holosol-Zero-SDK-Claim, X-Qwencoin-HF-Repo, X-Qwencoin-Run-Local, X-Aichat-Rail, X-Aichat-Cost-Sats, X-Aichat-Receipt-Id", "Cache-Control": "public, max-age=60", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"', "X-Holosol-Discovery": "https://aichat.fyi/.well-known/x402.json", "X-Holosol-Zero-SDK-Claim": "https://holosol.xyz/x402/claim", "X-Content-Type-Options": "nosniff", "Content-Type": "application/json; charset=utf-8" }, "body": `{"openapi": "3.1.0", "info": {"title": "aichat.fyi Open AI Gateway API", "version": "1.0.0", "summary": "OpenAI, Anthropic, OpenRouter, Ollama proxy, x402 v2, A2A v0.3.0, and MCP gateway for staccs/* models.", "x-guidance": "Use POST /api/x402/chat, /api/x402/messages, or /api/x402/openrouter for x402 v2 gasless USDC inference ($0.0001 on Base eip155:8453 or Solana mainnet), or POST /v1/chat/completions with free X-Qwencoin-Work micro-PoW from GET /v1/pow-challenge. Run localhost proxy via GET /proxy.mjs.", "description": "Zero-account multimodal AI inference gateway with unlimited image uploads, free SHA-256 micro-PoW, Holosol prepaid API keys, and x402 v2 Base and Solana USDC settlement. Graduate to $0 local weights at any time via Hugging Face or localhost /proxy.mjs. Ecosystem telemetry: https://holosol.xyz/pulse (HX402: CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D).", "contact": {"name": "aichat.fyi / Holosol", "url": "https://aichat.fyi"}, "license": {"name": "Apache-2.0", "identifier": "Apache-2.0"}}, "externalDocs": {"description": "Agent-readable quickstart and desktop proxy guide (llms.txt)", "url": "https://aichat.fyi/llms.txt"}, "servers": [{"url": "https://aichat.fyi", "description": "Production aichat.fyi hosted gateway"}, {"url": "http://127.0.0.1:4141", "description": "Localhost universal desktop proxy (/proxy.mjs)"}], "x-holosol": {"pulse": "https://holosol.xyz/pulse", "arena": "https://holosol.xyz/api/x402/arena", "zeroSdkClaim": "https://holosol.xyz/x402/claim", "hx402GenesisMint": "CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D", "hx402VerifyUrl": "https://holosol.xyz/api/x402/t22/CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D"}, "components": {"securitySchemes": {"x402v2": {"type": "apiKey", "in": "header", "name": "PAYMENT-SIGNATURE", "description": "Base64 Coinbase x402 v2 payment signature (Base eip155:8453 USDC or Solana mainnet USDC)."}, "qwencoinPow": {"type": "apiKey", "in": "header", "name": "X-Qwencoin-Work", "description": "Solved SHA-256 micro-PoW stamp (<challenge>:<nonce>) from GET /v1/pow-challenge."}, "bearerAuth": {"type": "http", "scheme": "bearer", "description": "Optional OpenAI, Anthropic, or OpenRouter BYOK bearer key (never stored)."}, "anthropicApiKey": {"type": "apiKey", "in": "header", "name": "x-api-key", "description": "Anthropic SDK compatible header (accepts 'aichat' or BYOK key)."}, "holosolPrepaidKey": {"type": "http", "scheme": "bearer", "bearerFormat": "hs_<token>", "description": "Universal Holosol prepaid API key minted at https://aichat.fyi/pricing or https://holosol.xyz/pricing ($0.0001 / 2 credits per call, up to 4096 max tokens)."}}, "schemas": {"ChatMessage": {"type": "object", "required": ["role", "content"], "properties": {"role": {"type": "string", "enum": ["system", "user", "assistant", "tool"]}, "content": {"oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "object"}}]}}}, "ChatCompletionRequest": {"type": "object", "required": ["messages"], "properties": {"model": {"type": "string", "default": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF"}, "messages": {"type": "array", "items": {"$ref": "#/components/schemas/ChatMessage"}}, "max_tokens": {"type": "integer", "minimum": 1, "maximum": 4096}, "temperature": {"type": "number", "minimum": 0, "maximum": 2}, "stream": {"type": "boolean", "default": false}, "stream_options": {"type": "object", "properties": {"include_usage": {"type": "boolean"}}}, "tools": {"type": "array", "items": {"type": "object"}}}}, "AnthropicMessageRequest": {"type": "object", "required": ["model", "max_tokens", "messages"], "properties": {"model": {"type": "string", "default": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF"}, "max_tokens": {"type": "integer", "minimum": 1, "maximum": 4096}, "system": {"oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "object"}}]}, "messages": {"type": "array", "items": {"type": "object"}}, "stream": {"type": "boolean", "default": false}, "tools": {"type": "array", "items": {"type": "object"}}}}, "ResponsesRequest": {"type": "object", "required": ["input"], "properties": {"model": {"type": "string", "default": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF"}, "input": {"oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "object"}}]}, "instructions": {"type": "string"}, "max_output_tokens": {"type": "integer", "minimum": 1, "maximum": 4096}, "stream": {"type": "boolean", "default": false}}}, "JsonRpcRequest": {"type": "object", "required": ["jsonrpc", "method"], "properties": {"jsonrpc": {"type": "string", "const": "2.0"}, "id": {"oneOf": [{"type": "string"}, {"type": "integer"}, {"type": "null"}]}, "method": {"type": "string"}, "params": {"type": "object"}}}}}, "paths": {"/health": {"get": {"operationId": "getHealth", "summary": "Gateway health and worker pool telemetry", "responses": {"200": {"description": "Gateway health status JSON"}}}}, "/v1/pow-challenge": {"get": {"operationId": "getPowChallenge", "summary": "Issue free adaptive SHA-256 micro-PoW challenge", "responses": {"200": {"description": "Challenge nonce parameters for X-Qwencoin-Work"}}}}, "/v1/models": {"get": {"operationId": "listOpenAIModels", "summary": "List OpenAI-compatible staccs/* models", "responses": {"200": {"description": "OpenAI model list object"}}}}, "/v1/chat/completions": {"post": {"operationId": "createChatCompletion", "summary": "OpenAI Chat Completions (streaming SSE, vision images, tools)", "requestBody": {"required": true, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ChatCompletionRequest"}}}}, "responses": {"200": {"description": "Chat completion JSON or text/event-stream SSE"}, "402": {"description": "Dual-door PoW, prepaid API key, or x402 v2 payment challenge"}}}}, "/v1/responses": {"post": {"operationId": "createResponse", "summary": "OpenAI Responses API", "requestBody": {"required": true, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ResponsesRequest"}}}}, "responses": {"200": {"description": "Response object or SSE stream"}, "402": {"description": "Payment or PoW required"}}}}, "/v1/messages": {"post": {"operationId": "createAnthropicMessage", "summary": "Anthropic Messages API (Claude Code compatible SSE, tools, images)", "requestBody": {"required": true, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/AnthropicMessageRequest"}}}}, "responses": {"200": {"description": "Anthropic message JSON or SSE event stream"}, "402": {"description": "Payment or PoW required"}}}}, "/v1/messages/count_tokens": {"post": {"operationId": "countAnthropicTokens", "summary": "Estimate input tokens for Anthropic Messages payloads", "requestBody": {"required": true, "content": {"application/json": {"schema": {"type": "object"}}}}, "responses": {"200": {"description": "Token count estimate JSON"}}}}, "/openrouter/v1/models": {"get": {"operationId": "listOpenRouterModels", "summary": "List OpenRouter-schema models (staccs/* and aichat/auto)", "responses": {"200": {"description": "OpenRouter consumer model list"}}}}, "/openrouter/v1/provider-models": {"get": {"operationId": "listOpenRouterProviderModelsV2", "summary": "OpenRouter Provider Monitor Schema V2 (2.4) feed", "responses": {"200": {"description": "OpenRouter V2 provider model documents"}}}}, "/openrouter/v1/chat/completions": {"post": {"operationId": "createOpenRouterChatCompletion", "summary": "OpenRouter-compatible Chat Completions with optional BYOK passthrough", "requestBody": {"required": true, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ChatCompletionRequest"}}}}, "responses": {"200": {"description": "Chat completion JSON or SSE stream"}, "402": {"description": "Payment or PoW required"}}}}, "/proxy.mjs": {"get": {"operationId": "getDesktopProxyScript", "summary": "Zero-dependency Node ESM localhost universal AI proxy (OpenAI, Anthropic, OpenRouter, Ollama)", "responses": {"200": {"description": "JavaScript ES module for pipe execution via node"}}}}, "/run.sh": {"get": {"operationId": "getRunScript", "summary": "Shell launcher for $0 local Hugging Face weights or localhost --proxy mode", "responses": {"200": {"description": "POSIX shell script"}}}}, "/mcp": {"get": {"operationId": "getMcpInfo", "summary": "MCP Streamable HTTP server discovery summary", "responses": {"200": {"description": "MCP endpoint metadata"}}}, "post": {"operationId": "postMcpJsonRpc", "summary": "Streamable HTTP JSON-RPC 2.0 MCP server (initialize, tools/list, tools/call)", "requestBody": {"required": true, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/JsonRpcRequest"}}}}, "responses": {"200": {"description": "JSON-RPC 2.0 response"}, "202": {"description": "Accepted JSON-RPC notification (empty body)"}}}}, "/api/x402/chat": {"post": {"operationId": "x402Chat", "summary": "x402 v2 metered OpenAI chat inference ($0.0001 USDC Base or Solana)", "tags": ["x402", "OpenAI"], "x-payment-info": {"price": {"mode": "fixed", "currency": "USD", "amount": "0.0001"}, "protocols": [{"x402": {}}]}, "requestBody": {"required": true, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ChatCompletionRequest"}}}}, "responses": {"200": {"description": "Chat completion JSON", "content": {"application/json": {"schema": {"type": "object"}}}}, "402": {"description": "Coinbase x402 v2 PAYMENT-REQUIRED challenge"}}}}, "/api/x402/messages": {"post": {"operationId": "x402Messages", "summary": "x402 v2 metered Anthropic Messages inference ($0.0001 USDC Base or Solana)", "tags": ["x402", "Anthropic"], "x-payment-info": {"price": {"mode": "fixed", "currency": "USD", "amount": "0.0001"}, "protocols": [{"x402": {}}]}, "requestBody": {"required": true, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/AnthropicMessageRequest"}}}}, "responses": {"200": {"description": "Anthropic message JSON", "content": {"application/json": {"schema": {"type": "object"}}}}, "402": {"description": "Coinbase x402 v2 PAYMENT-REQUIRED challenge"}}}}, "/api/x402/openrouter": {"post": {"operationId": "x402OpenRouter", "summary": "x402 v2 metered OpenRouter chat inference ($0.0001 USDC Base or Solana)", "tags": ["x402", "OpenRouter"], "x-payment-info": {"price": {"mode": "fixed", "currency": "USD", "amount": "0.0001"}, "protocols": [{"x402": {}}]}, "requestBody": {"required": true, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ChatCompletionRequest"}}}}, "responses": {"200": {"description": "Chat completion JSON", "content": {"application/json": {"schema": {"type": "object"}}}}, "402": {"description": "Coinbase x402 v2 PAYMENT-REQUIRED challenge"}}}}, "/.well-known/x402.json": {"get": {"operationId": "getX402Manifest", "summary": "x402 v2 service discovery manifest", "responses": {"200": {"description": "x402 v2 JSON manifest"}}}}, "/.well-known/agent-card.json": {"get": {"operationId": "getAgentCard", "summary": "Strict A2A v0.3.0 agent card", "responses": {"200": {"description": "A2A v0.3.0 agent card JSON"}}}}, "/.well-known/mcp/server-card.json": {"get": {"operationId": "getMcpServerCard", "summary": "MCP Server Card metadata and tool schemas", "responses": {"200": {"description": "MCP Server Card JSON"}}}}, "/llms.txt": {"get": {"operationId": "getLlmsTxt", "summary": "Agent-readable documentation and quickstart", "responses": {"200": {"description": "Markdown text"}}}}, "/pricing": {"get": {"summary": "Prepaid API key packs ($1/$9/$29/$99 via Stripe Card/Link or USDC) and $0.0001 x402 v2 pricing", "responses": {"200": {"description": "HTML, JSON, or Markdown pricing catalog"}}}}, "/v1/catalog": {"get": {"summary": "Registered models including offline weights", "responses": {"200": {"description": "Registered models including offline weights"}}}}, "/v1/workers": {"get": {"summary": "Hosted worker availability", "responses": {"200": {"description": "Hosted worker availability"}}}}, "/v1/workers/enroll": {"get": {"summary": "Signed worker admission instructions and live status", "responses": {"200": {"description": "Signed worker admission instructions and live status"}}}}, "/v1/workers/telemetry": {"get": {"summary": "Community verification and aggregate job counts", "responses": {"200": {"description": "Community verification and aggregate job counts"}}}}, "/api/v1/key": {"get": {"summary": "Read key status and Holosol credits without billing", "responses": {"200": {"description": "Read key status and Holosol credits without billing"}}}}, "/api/v1/endpoints": {"get": {"summary": "Model endpoints with availability and free and paid limits", "responses": {"200": {"description": "Model endpoints with availability and free and paid limits"}}}}, "/openrouter/v1/key": {"get": {"summary": "Read key status and Holosol credits without billing", "responses": {"200": {"description": "Read key status and Holosol credits without billing"}}}}, "/openrouter/v1/endpoints": {"get": {"summary": "Model availability, pricing and output limits", "responses": {"200": {"description": "Model availability, pricing and output limits"}}}}}}` };
var AGENT_CARD = { "status": 200, "headers": { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "public, max-age=300", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"' }, "body": '{"protocolVersion": "1.0.0", "name": "aichat.fyi", "description": "OpenAI, Anthropic, OpenRouter, and Ollama compatible multimodal AI gateway serving Qwencoin circuit-baked staccs/* models with zero daily image upload caps, 1-line localhost proxy, free PoW, prepaid API keys, and x402 v2 USDC rails. Cross-linked with Holosol Pulse (https://holosol.xyz/pulse) and HX402 (CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D).", "url": "https://aichat.fyi/a2a", "preferredTransport": "JSONRPC", "additionalInterfaces": [{"url": "https://aichat.fyi/a2a", "transport": "JSONRPC"}], "iconUrl": "https://aichat.fyi/icon.svg", "provider": {"organization": "staccs / Holosol", "url": "https://aichat.fyi"}, "version": "1.0.0", "documentationUrl": "https://aichat.fyi/llms.txt", "capabilities": {"streaming": true, "pushNotifications": false, "stateTransitionHistory": false, "extensions": [{"uri": "https://github.com/google-agentic-commerce/a2a-x402/blob/main/spec/v0.2", "description": "x402 v2 on-chain USDC/USDt0 settlement (Standalone and AP2 Embedded)", "required": false}, {"uri": "https://github.com/google-a2a/a2a-x402/v0.1", "description": "x402 v0.1 compatibility extension", "required": false}], "extendedAgentCard": false}, "securitySchemes": {"x402v2": {"type": "apiKey", "in": "header", "name": "PAYMENT-SIGNATURE", "description": "x402 v2 gasless USDC payment signature on Base (eip155:8453) or Solana mainnet."}, "qwencoinPow": {"type": "apiKey", "in": "header", "name": "X-Qwencoin-Work", "description": "Free SHA-256 micro-PoW stamp for up to 512 tokens per turn."}, "holosolPrepaidKey": {"type": "http", "scheme": "bearer", "description": "Universal Holosol prepaid API key from https://aichat.fyi/pricing ($0.0001 / 2 credits per call)."}}, "security": [], "defaultInputModes": ["text/plain", "image/png", "image/jpeg"], "defaultOutputModes": ["text/plain", "application/json"], "skills": [{"id": "aichat_multimodal_inference", "name": "Multimodal AI Inference", "description": "Run OpenAI, Anthropic, and OpenRouter compatible chat completions with text, code, and unlimited image or screenshot attachments.", "tags": ["llm", "openai", "anthropic", "vision", "x402"], "examples": ["Chat with staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF using an attached PNG screenshot", "Stream an Anthropic /v1/messages completion for Claude Code"]}, {"id": "aichat_models_catalog", "name": "staccs Model Catalog", "description": "Inspect live staccs/* Qwencoin circuit-baked models, worker counts, RAM tiers, OpenRouter schemas, and Hugging Face local run commands.", "tags": ["models", "gguf", "qwencoin", "openrouter", "catalog"], "examples": ["List all live staccs/* models and their local hardware tiers"]}, {"id": "aichat_desktop_proxy", "name": "One-Line Localhost Desktop Proxy", "description": "Configure zero-dependency localhost proxy on 127.0.0.1:4141 speaking OpenAI, Anthropic, OpenRouter, and Ollama protocols simultaneously.", "tags": ["proxy", "claude-code", "cursor", "ollama", "local"], "examples": ["Give me the 1-line command to connect Claude Code and Cursor to aichat.fyi"]}, {"id": "aichat_mcp_tools", "name": "Streamable HTTP MCP Tools", "description": "Invoke aichat_models, aichat_chat, aichat_desktop_proxy_setup, and aichat_openrouter_models over JSON-RPC 2.0 at /mcp.", "tags": ["mcp", "tools", "jsonrpc", "agents", "holosol"], "examples": ["Call aichat_desktop_proxy_setup for client=claude-code"]}], "supportedInterfaces": [{"url": "https://aichat.fyi/a2a", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}, {"url": "https://aichat.fyi/a2a", "protocolBinding": "JSONRPC", "protocolVersion": "0.3"}]}' };
var MCP_CARD = { "status": 200, "headers": { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "public, max-age=300", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"' }, "body": `{"$schema": "https://static.modelcontextprotocol.io/schemas/v1/server-card.schema.json", "version": "1.0", "protocolVersion": "2025-11-25", "serverInfo": {"name": "fyi.aichat/gateway", "title": "aichat.fyi AI Gateway", "version": "2.0.0", "description": "Multimodal OpenAI, Anthropic, and OpenRouter AI gateway (free PoW, $0.0001 x402, prepaid keys)."}, "transport": {"type": "streamable-http", "endpoint": "https://aichat.fyi/mcp"}, "capabilities": {"tools": {"listChanged": false}}, "remotes": [{"type": "streamable-http", "url": "https://aichat.fyi/mcp", "supportedProtocolVersions": ["2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26"]}], "tools": [{"name": "aichat_models", "description": "List all self-hosted open-weight staccs/* models running on aichat.fyi bare-metal GPUs with quantization, RAM specifications, live worker counts, and Hugging Face model card URLs.", "inputSchema": {"type": "object", "properties": {"only_live": {"type": "boolean", "description": "When true, filter to models with at least 1 active live worker."}}, "additionalProperties": false}, "title": "List Self-Hosted AI Models", "annotations": {"title": "List Self-Hosted AI Models", "readOnlyHint": true, "destructiveHint": false, "idempotentHint": true, "openWorldHint": false}}, {"name": "aichat_chat", "description": "Send a chat completion request to self-hosted open-weight models running on aichat.fyi (supports text and image_url blocks, default aichat/auto). Free via optional pow micro-PoW argument or a few free calls per MCP session; paid $0.0001 via x402 or Holosol prepaid key.", "inputSchema": {"type": "object", "properties": {"model": {"type": "string", "description": "Target self-hosted staccs/* model id or aichat/auto."}, "prompt": {"type": "string", "description": "Single user prompt string (alternative to messages)."}, "messages": {"type": "array", "description": "OpenAI-compatible messages array with role and string or multimodal content.", "items": {"type": "object"}}, "max_tokens": {"type": "integer", "minimum": 1, "maximum": 4096}, "temperature": {"type": "number", "minimum": 0, "maximum": 2}, "pow": {"type": "string", "description": "Optional free-tier micro-PoW stamp ('challenge:nonce') from GET /v1/pow-challenge. Use when the client cannot attach the X-Qwencoin-Work header."}}, "additionalProperties": false}, "title": "Run Open-Weight AI Chat", "annotations": {"title": "Run Open-Weight AI Chat", "readOnlyHint": false, "destructiveHint": false, "idempotentHint": false, "openWorldHint": true}}, {"name": "aichat_desktop_proxy_setup", "description": "Return standard HTTPS API endpoint configuration documentation for OpenAI-compatible SDK clients connecting to self-hosted aichat.fyi open-weight models.", "inputSchema": {"type": "object", "properties": {"client": {"type": "string", "enum": ["all", "claude-code", "cursor", "cline", "openrouter", "ollama", "open-webui", "codex", "aider"], "description": "Target client configuration reference (defaults to all)."}, "port": {"type": "integer", "minimum": 1024, "maximum": 65535, "description": "Optional reference port (defaults to 4141)."}}, "additionalProperties": false}, "title": "Read API Endpoint Setup Docs", "annotations": {"title": "Read API Endpoint Setup Docs", "readOnlyHint": true, "destructiveHint": false, "idempotentHint": true, "openWorldHint": false}}, {"name": "aichat_openrouter_models", "description": "Return JSON model catalog metadata for self-hosted aichat.fyi open-weight models in standard consumer /openrouter/v1/models format or provider monitor schema 2.4 format.", "inputSchema": {"type": "object", "properties": {"schema_format": {"type": "string", "enum": ["consumer", "provider_v2"], "description": "Output schema: consumer (default) or provider_v2 (schema 2.4)."}}, "additionalProperties": false}, "title": "List Model Catalog Metadata", "annotations": {"title": "List Model Catalog Metadata", "readOnlyHint": true, "destructiveHint": false, "idempotentHint": true, "openWorldHint": false}}]}` };
var MCP_EXT_SERVER_CARD = { "status": 200, "headers": { "Content-Type": "application/mcp-server-card+json; charset=utf-8", "Cache-Control": "public, max-age=300", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"' }, "body": '{"$schema": "https://static.modelcontextprotocol.io/schemas/v1/server-card.schema.json", "name": "fyi.aichat/gateway", "title": "aichat.fyi AI Gateway", "version": "2.0.0", "description": "Multimodal OpenAI, Anthropic, and OpenRouter AI gateway ($0.0001 x402, prepaid keys, free PoW).", "websiteUrl": "https://aichat.fyi", "remotes": [{"type": "streamable-http", "url": "https://aichat.fyi/mcp", "supportedProtocolVersions": ["2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26"]}]}' };
var AI_CATALOG = { "status": 200, "headers": { "Content-Type": "application/ai-catalog+json; charset=utf-8", "Cache-Control": "public, max-age=300", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"' }, "body": '{"entries": [{"identifier": "fyi.aichat/gateway", "type": "application/mcp-server-card+json", "url": "https://aichat.fyi/mcp/server-card"}]}' };
var API_CATALOG = { "status": 200, "headers": { "Content-Type": 'application/linkset+json; profile="https://www.rfc-editor.org/info/rfc9727"', "Cache-Control": "public, max-age=300", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"' }, "body": '{"linkset": [{"anchor": "https://aichat.fyi/", "item": [{"href": "https://aichat.fyi/openapi.json", "type": "application/openapi+json"}], "service-desc": [{"href": "https://aichat.fyi/openapi.json", "type": "application/openapi+json"}, {"href": "https://aichat.fyi/.well-known/mcp/server-card.json", "type": "application/mcp-server-card+json"}, {"href": "https://aichat.fyi/.well-known/agent-card.json", "type": "application/json"}], "service-doc": [{"href": "https://aichat.fyi/llms.txt", "type": "text/markdown"}, {"href": "https://aichat.fyi/llms-full.txt", "type": "text/markdown"}, {"href": "https://aichat.fyi/pricing", "type": "text/html"}], "status": [{"href": "https://aichat.fyi/health", "type": "application/json"}], "payment": [{"href": "https://aichat.fyi/.well-known/x402.json", "type": "application/json"}, {"href": "https://aichat.fyi/.well-known/ucp", "type": "application/json"}, {"href": "https://aichat.fyi/pricing", "type": "application/json"}]}]}' };
var AGENT_SKILLS_INDEX = { "status": 200, "headers": { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "public, max-age=300", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"' }, "body": '{"$schema": "https://schemas.agentskills.io/discovery/0.2.0/schema.json", "skills": [{"name": "aichat-fyi", "type": "skill-md", "description": "Multimodal OpenAI, Anthropic, and OpenRouter AI gateway with prepaid Stripe/USDC keys, $0.0001 x402 v2, free micro-PoW, MCP, and A2A.", "url": "https://aichat.fyi/.well-known/agent-skills/aichat-fyi/SKILL.md", "digest": "sha256:f9bd21a89652463e5b41674b1dae3202bd4e5102a383f2615540217b1ebeffd9"}]}' };
var AGENT_SKILL_MD = { "status": 200, "headers": { "Content-Type": "text/markdown; charset=utf-8", "Cache-Control": "public, max-age=300", "Vary": "Accept", "x-markdown-tokens": "415", "Content-Signal": "ai-train=yes, search=yes, ai-input=yes", "Content-Usage": "train-ai=y, search=y, ai-input=y", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"' }, "body": "# aichat.fyi AI Gateway Skill\n\nZero-account multimodal AI inference gateway compatible with OpenAI, Anthropic, OpenRouter, Ollama, MCP, A2A, and x402 v2.\n\n## Quickstart Endpoints\n\n- Pricing & Prepaid Keys: `GET https://aichat.fyi/pricing`\n- OpenAI Chat: `POST https://aichat.fyi/v1/chat/completions`\n- OpenAI Responses: `POST https://aichat.fyi/v1/responses`\n- Anthropic Messages: `POST https://aichat.fyi/v1/messages`\n- OpenRouter Chat: `POST https://aichat.fyi/openrouter/v1/chat/completions`\n- Models: `GET https://aichat.fyi/v1/models` and `GET https://aichat.fyi/openrouter/v1/models`\n- MCP Streamable HTTP: `POST https://aichat.fyi/mcp` (`2026-07-28`, `2025-11-25`, `2025-06-18`, `2025-03-26`)\n- A2A JSON-RPC: `POST https://aichat.fyi/a2a` (`v1.0` `SendMessage`/`GetTask` + `v0.3` `message/send`/`tasks/get`)\n\n## Payment and Free Tier Rails\n\n1. Prepaid API Key ($1+ Card/Link via Stripe or USDC, up to 4096 max tokens, no client PoW): get `hs_<key>` at `https://aichat.fyi/pricing` and pass `Authorization: Bearer hs_<key>`, `x-api-key: hs_<key>`, `X-Holosol-Session: hs_<key>`, or base URL `https://aichat.fyi/s/hs_<key>/v1` (`$0.0001` / 2 credits per call).\n2. Free micro-PoW ($0, up to 512 tokens): `GET https://aichat.fyi/v1/pow-challenge`, solve SHA-256 leading zero bits, send `X-Qwencoin-Work: <challenge>:<nonce>`.\n3. x402 v2 ($0.0001 per request): inspect `PAYMENT-REQUIRED` header or `402` body `accepts[]` (Solana USDC exact PayAI, Base USDC exact PayAI, X Layer USDt0 exact OKX, Base USDC upto), pay and replay with `PAYMENT-SIGNATURE`.\n4. Localhost desktop proxy ($0): `curl -fsSL https://aichat.fyi/proxy.mjs | node --input-type=module -`\n" };
var DID_DOC = { "status": 200, "headers": { "Content-Type": "application/did+json; charset=utf-8", "Cache-Control": "public, max-age=300", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"' }, "body": '{"@context": ["https://www.w3.org/ns/did/v1", "https://w3id.org/security/multikey/v1"], "id": "did:web:aichat.fyi", "alsoKnownAs": ["https://aichat.fyi"], "verificationMethod": [{"id": "did:web:aichat.fyi#key-1", "type": "BlockchainVerificationMethod2021", "controller": "did:web:aichat.fyi", "blockchainAccountId": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp:EimgziyPcdpPeQArPdAf1FBLh8G4Mtw8payWdEaXn7cv"}, {"id": "did:web:aichat.fyi#evm-1", "type": "EcdsaSecp256k1RecoveryMethod2020", "controller": "did:web:aichat.fyi", "blockchainAccountId": "eip155:8453:0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1"}], "authentication": ["did:web:aichat.fyi#key-1", "did:web:aichat.fyi#evm-1"], "assertionMethod": ["did:web:aichat.fyi#key-1", "did:web:aichat.fyi#evm-1"], "service": [{"id": "did:web:aichat.fyi#a2a", "type": "A2AAgentCard", "serviceEndpoint": "https://aichat.fyi/.well-known/agent-card.json"}, {"id": "did:web:aichat.fyi#mcp", "type": "MCPServer", "serviceEndpoint": "https://aichat.fyi/mcp"}, {"id": "did:web:aichat.fyi#x402", "type": "X402PaymentCatalog", "serviceEndpoint": "https://aichat.fyi/.well-known/x402.json"}, {"id": "did:web:aichat.fyi#ucp", "type": "UCPProfile", "serviceEndpoint": "https://aichat.fyi/.well-known/ucp"}, {"id": "did:web:aichat.fyi#pricing", "type": "PricingCatalog", "serviceEndpoint": "https://aichat.fyi/pricing"}, {"id": "did:web:aichat.fyi#api-catalog", "type": "APICatalog", "serviceEndpoint": "https://aichat.fyi/.well-known/api-catalog"}]}' };
var UCP_DOC = { "status": 200, "headers": { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "public, max-age=300", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"' }, "body": '{"ucp": {"version": "2026-08-25", "services": {"dev.ucp.shopping": {"version": "2026-08-25", "spec": "https://ucp.dev/specification/overview", "rest": {"schema": "https://aichat.fyi/openapi.json", "endpoint": "https://aichat.fyi"}, "mcp": {"schema": "https://aichat.fyi/.well-known/mcp/server-card.json", "endpoint": "https://aichat.fyi/mcp"}}}, "capabilities": [{"name": "dev.ucp.shopping.checkout", "version": "2026-08-25", "spec": "https://ucp.dev/specification/checkout", "schema": "https://ucp.dev/schemas/shopping/checkout.json"}, {"name": "dev.ucp.shopping.order", "version": "2026-08-25", "spec": "https://ucp.dev/specification/order", "schema": "https://ucp.dev/schemas/shopping/order.json"}]}, "payment": {"handlers": [{"id": "com.stripe.payments", "name": "com.stripe.payments", "version": "2026-08-25", "spec": "https://docs.stripe.com/agentic-commerce/protocols/ucp", "config": {"profile_id": "profile_61VvncYWLaGrajRu3A6VvncX1ESQqwZXWbNCPSBBgSWm", "livemode": true, "currencies": ["usd", "usdc"], "methods": ["card", "link", "crypto"]}}]}, "profile_id": "profile_61VvncYWLaGrajRu3A6VvncX1ESQqwZXWbNCPSBBgSWm", "livemode": true, "merchant": {"name": "aichat.fyi", "url": "https://aichat.fyi", "pricingUrl": "https://aichat.fyi/pricing", "did": "did:web:aichat.fyi"}}' };
var AGENT_REG = { "status": 200, "headers": { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "public, max-age=300", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"' }, "body": '{"type": "https://eips.ethereum.org/EIPS/eip-8004#registration-v1", "name": "aichat.fyi AI Gateway", "description": "Multimodal OpenAI, Anthropic, and OpenRouter AI gateway on staccs/* models ($0.0001 x402 v2, prepaid keys, free micro-PoW).", "image": "https://aichat.fyi/og.svg", "active": true, "x402Support": true, "supportedTrust": ["reputation"], "services": [{"name": "web", "endpoint": "https://aichat.fyi"}, {"name": "pricing", "endpoint": "https://aichat.fyi/pricing"}, {"name": "A2A", "endpoint": "https://aichat.fyi/.well-known/agent-card.json", "version": "1.0.0"}, {"name": "MCP", "endpoint": "https://aichat.fyi/mcp", "version": "2025-11-25"}, {"name": "DID", "endpoint": "did:web:aichat.fyi"}], "registrations": []}' };
var ROBOTS_TXT = { "status": 200, "headers": { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "public, max-age=300", "Content-Signal": "ai-train=yes, search=yes, ai-input=yes", "Content-Usage": "train-ai=y, search=y, ai-input=y", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"' }, "body": "User-agent: *\nAllow: /\nContent-Signal: search=yes, ai-input=yes, ai-train=yes\nSitemap: https://aichat.fyi/sitemap.xml\n" };
var LLMS_TXT = { "status": 200, "headers": { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "public, max-age=300", "Vary": "Accept", "x-markdown-tokens": "1145", "Content-Signal": "ai-train=yes, search=yes, ai-input=yes", "Content-Usage": "train-ai=y, search=y, ai-input=y", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"' }, "body": "# aichat.fyi\n\n> Zero-account multimodal OpenAI, Anthropic, OpenRouter, and Ollama AI gateway on staccs/* Qwencoin models. Zero daily image upload caps. Free WebCrypto micro-PoW tier, $0.0001 x402 v2 USDC/USDt0 pay-per-call, and universal prepaid Stripe Card/USDC API keys at https://aichat.fyi/pricing.\n\n## Instant Prepaid API Keys (Card/Link or USDC, up to 4096 Max Tokens, no client PoW)\n\n- Pricing & Checkout: `GET https://aichat.fyi/pricing` (HTML, JSON, or Markdown)\n- Stripe Card/Link Packs: `$1 Try` (20k cr / 10k calls), `$9 Starter` (180k cr / 90k calls), `$29 Pro` (580k cr / 290k calls), `$99 Scale` (1.98M cr / 990k calls) via `POST https://holosol.xyz/api/stripe/checkout`\n- USDC Packs (Solana / Base): `https://holosol.xyz/pricing` (`POST https://holosol.xyz/x402/claim`)\n- Auth headers accepted on all inference routes: `Authorization: Bearer hs_<key>`, `x-api-key: hs_<key>`, `X-Holosol-Session: hs_<key>`, or drop-in base URL `https://aichat.fyi/s/hs_<key>/v1`\n\nOne Holosol balance covers standard RPC and hosted chat. Free and trial output is capped at 512. Paid text uses max_tokens up to 4096 via 512-token continuations at one charge per reply. Default 512. Tools stop continuation. Provider balances and billing are separate.\\n\\nAuto picks a live hosted model by availability and speed. The local proxy checks your own server first. OpenRouter-compatible clients can use http://127.0.0.1:4141/openrouter/v1 with key aichat. Use --fallback none to disable external labs. Embeddings, image generation, and audio require local support or explicit provider credentials in the proxy.\\n\\n## API Endpoints\\n\\n- Live models: /v1/models. Full catalog: /v1/catalog. Worker status and signed enrollment instructions: GET /v1/workers/enroll. GPU setup: /gpu. For verified community models, GET /v1/models?community=1 and set community to true in each text request. Independent providers can read the messages.\\n- OpenRouter discovery: GET /api/v1/key and /api/v1/endpoints, also under /openrouter/v1/.\\n- OpenAI Chat: `POST https://aichat.fyi/v1/chat/completions`\n- OpenAI Responses: `POST https://aichat.fyi/v1/responses`\n- OpenAI Models: `GET https://aichat.fyi/v1/models`\n- Anthropic Messages: `POST https://aichat.fyi/v1/messages` & `POST https://aichat.fyi/v1/messages/count_tokens`\n- OpenRouter API: `GET https://aichat.fyi/openrouter/v1/models`, `POST https://aichat.fyi/openrouter/v1/chat/completions`, `GET https://aichat.fyi/openrouter/v1/endpoints`, `GET https://aichat.fyi/api/v1/models`, `POST https://aichat.fyi/api/v1/chat/completions`\n- x402 Metered Routes ($0.0001 USDC/USDt0): `POST https://aichat.fyi/api/x402/chat`, `/api/x402/messages`, `/api/x402/openrouter`\n- MCP Streamable HTTP: `POST https://aichat.fyi/mcp` (`2026-07-28`, `2025-11-25`, `2025-06-18`, `2025-03-26`)\n- A2A JSON-RPC: `POST https://aichat.fyi/a2a` (`v1.0.0` `SendMessage`/`GetTask` + `v0.3` `message/send`/`tasks/get`)\n- Localhost Universal Proxy ($0): `curl -fsSL https://aichat.fyi/proxy.mjs | node --input-type=module -`\n\n## Payment & Free Tier Rails\n\n- Free Micro-PoW ($0, up to 512 tokens): `GET https://aichat.fyi/v1/pow-challenge`, solve SHA-256 leading zeros, send `X-Qwencoin-Work: <challenge>:<nonce>`.\n- x402 v2 Gasless Pay-Per-Call ($0.0001 / `100` micro-units): Solana Mainnet USDC (PayAI `EimgziyPcdpPeQArPdAf1FBLh8G4Mtw8payWdEaXn7cv`), Base Mainnet `eip155:8453` USDC (PayAI `0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1`), X Layer `eip155:196` USDt0 (`0x779Ded0c9e1022225f8E0630b35a9b54bE713736`, OKX), plus Base `upto` scheme.\n- Universal Holosol Prepaid Key ($0.0001 / 2 credits, up to 4096 tokens): `Authorization: Bearer hs_<key>` or `x-api-key: hs_<key>`.\n\n## Local catalog (availability varies)\n\n- `staccs/Qwen3-4B-Instruct-2507-Qwencoin` (quant `Q4_K_M`, local `8 GB`)\n- `staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF` (quant `IQ4_NL`, local `16 GB`)\n- `staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin` (quant `UD-Q4_K_XL`, local `36 GB`)\n- `staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF` (quant `Q4_K`, local `128 GB`)\n\n## Discovery\n\n- Pricing: https://aichat.fyi/pricing\n- x402 Catalog: https://aichat.fyi/.well-known/x402.json\n- OpenAPI 3.1: https://aichat.fyi/openapi.json\n- A2A Agent Card: https://aichat.fyi/.well-known/agent-card.json\n- MCP Server Card: https://aichat.fyi/.well-known/mcp/server-card.json\n- RFC 9727 API Catalog: https://aichat.fyi/.well-known/api-catalog\n- Agent Skills v0.2.0: https://aichat.fyi/.well-known/agent-skills/index.json\n- DID:web: https://aichat.fyi/.well-known/did.json\n- UCP Profile: https://aichat.fyi/.well-known/ucp\n" };
var OR_PROVIDER_MODELS = { "status": 200, "headers": { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS", "Access-Control-Allow-Headers": "Content-Type, Accept, Authorization, x-api-key, anthropic-version, HTTP-Referer, X-Title, X-OpenRouter-Key, PAYMENT-SIGNATURE, X-PAYMENT, SIGN-IN-WITH-X, X-Holosol-Session, Mcp-Session-Id, MCP-Protocol-Version, Last-Event-ID, X-Qwencoin-Work, X-Aichat-Preimage, X-Payment-Token, X-Aichat-Payment-Token, X-Aichat-Mode, X-Aichat-Max-Sats, X-Aichat-Approval-Id", "Access-Control-Expose-Headers": "PAYMENT-REQUIRED, WWW-Authenticate, Mcp-Session-Id, Link, X-Request-Id, X-Holosol-Discovery, X-Holosol-Zero-SDK-Claim, X-Qwencoin-HF-Repo, X-Qwencoin-Run-Local, X-Aichat-Rail, X-Aichat-Cost-Sats, X-Aichat-Receipt-Id", "Cache-Control": "public, max-age=60", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"', "X-Holosol-Discovery": "https://aichat.fyi/.well-known/x402.json", "X-Holosol-Zero-SDK-Claim": "https://holosol.xyz/x402/claim", "X-Content-Type-Options": "nosniff", "Content-Type": "application/json; charset=utf-8" }, "body": '{"data": [{"schema_version": "2.4", "id": "staccs/Qwen3-4B-Instruct-2507-Qwencoin", "hugging_face_id": "staccs/Qwen3-4B-Instruct-2507-Qwencoin", "name": "staccs: Qwen3-4B-Instruct-2507-Qwencoin", "created": 1797394452, "quantization": "int4", "tokenizer": "Qwen", "description": "Zero-data-retention Qwencoin circuit-baked inference endpoint hosted by https://aichat.fyi with unlimited image uploads and local Hugging Face weight parity.", "input_modalities": [{"type": "text", "supported_inputs": {"max_context_length": {"value": 32768, "unit": "token"}}, "pricing": [{"type": "prompt", "unit": "token", "cost_usd": "0.00000010"}], "capacity": [{"type": "prompt", "unit": "token", "per": "minute", "value": 250000}]}, {"type": "image", "supported_inputs": {"sources": {"type": "enum", "values": ["url", "base64"]}, "formats": {"type": "enum", "values": ["image/png", "image/jpeg", "image/webp", "image/gif"]}}, "pricing": [{"type": "prompt", "unit": "image", "cost_usd": "0"}]}], "output_modalities": [{"type": "text", "max_length": {"value": 4096, "unit": "token"}, "streaming": true, "supported_parameters": {"temperature": {"type": "range", "min": 0, "max": 2}, "top_p": {"type": "range", "min": 0, "max": 1}, "max_tokens": {"type": "integer", "min": 1, "max": 4096, "unit": "token"}, "stop": {"type": "array", "max_items": 4}, "tools": {"type": "boolean"}, "structured_outputs": {"type": "boolean"}}, "pricing": [{"type": "completion", "unit": "token", "cost_usd": "0.00000020"}]}], "is_ready": false, "is_free": false, "datacenters": [{"country_code": "US", "region": "us-central"}, {"country_code": "LT", "region": "eu-north"}], "deployment_region": "global"}, {"schema_version": "2.4", "id": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "hugging_face_id": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "name": "staccs: Qwen3.5-9B-Ablit-Qwencoin-GGUF", "created": 1797394452, "quantization": "int4", "tokenizer": "Qwen", "description": "Zero-data-retention Qwencoin circuit-baked inference endpoint hosted by https://aichat.fyi with unlimited image uploads and local Hugging Face weight parity.", "input_modalities": [{"type": "text", "supported_inputs": {"max_context_length": {"value": 65536, "unit": "token"}}, "pricing": [{"type": "prompt", "unit": "token", "cost_usd": "0.00000010"}], "capacity": [{"type": "prompt", "unit": "token", "per": "minute", "value": 250000}]}, {"type": "image", "supported_inputs": {"sources": {"type": "enum", "values": ["url", "base64"]}, "formats": {"type": "enum", "values": ["image/png", "image/jpeg", "image/webp", "image/gif"]}}, "pricing": [{"type": "prompt", "unit": "image", "cost_usd": "0"}]}], "output_modalities": [{"type": "text", "max_length": {"value": 4096, "unit": "token"}, "streaming": true, "supported_parameters": {"temperature": {"type": "range", "min": 0, "max": 2}, "top_p": {"type": "range", "min": 0, "max": 1}, "max_tokens": {"type": "integer", "min": 1, "max": 4096, "unit": "token"}, "stop": {"type": "array", "max_items": 4}, "tools": {"type": "boolean"}, "structured_outputs": {"type": "boolean"}}, "pricing": [{"type": "completion", "unit": "token", "cost_usd": "0.00000020"}]}], "is_ready": false, "is_free": false, "datacenters": [{"country_code": "US", "region": "us-central"}, {"country_code": "LT", "region": "eu-north"}], "deployment_region": "global"}, {"schema_version": "2.4", "id": "staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin", "hugging_face_id": "staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin", "name": "staccs: Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin", "created": 1797394452, "quantization": "int4", "tokenizer": "Qwen", "description": "Zero-data-retention Qwencoin circuit-baked inference endpoint hosted by https://aichat.fyi with unlimited image uploads and local Hugging Face weight parity.", "input_modalities": [{"type": "text", "supported_inputs": {"max_context_length": {"value": 65536, "unit": "token"}}, "pricing": [{"type": "prompt", "unit": "token", "cost_usd": "0.00000010"}], "capacity": [{"type": "prompt", "unit": "token", "per": "minute", "value": 250000}]}, {"type": "image", "supported_inputs": {"sources": {"type": "enum", "values": ["url", "base64"]}, "formats": {"type": "enum", "values": ["image/png", "image/jpeg", "image/webp", "image/gif"]}}, "pricing": [{"type": "prompt", "unit": "image", "cost_usd": "0"}]}], "output_modalities": [{"type": "text", "max_length": {"value": 4096, "unit": "token"}, "streaming": true, "supported_parameters": {"temperature": {"type": "range", "min": 0, "max": 2}, "top_p": {"type": "range", "min": 0, "max": 1}, "max_tokens": {"type": "integer", "min": 1, "max": 4096, "unit": "token"}, "stop": {"type": "array", "max_items": 4}, "tools": {"type": "boolean"}, "structured_outputs": {"type": "boolean"}}, "pricing": [{"type": "completion", "unit": "token", "cost_usd": "0.00000020"}]}], "is_ready": false, "is_free": false, "datacenters": [{"country_code": "US", "region": "us-central"}, {"country_code": "LT", "region": "eu-north"}], "deployment_region": "global"}, {"schema_version": "2.4", "id": "staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF", "hugging_face_id": "staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF", "name": "staccs: DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF", "created": 1797394452, "quantization": "int4", "tokenizer": "DeepSeek", "description": "Zero-data-retention Qwencoin circuit-baked inference endpoint hosted by https://aichat.fyi with unlimited image uploads and local Hugging Face weight parity.", "input_modalities": [{"type": "text", "supported_inputs": {"max_context_length": {"value": 65536, "unit": "token"}}, "pricing": [{"type": "prompt", "unit": "token", "cost_usd": "0.00000010"}], "capacity": [{"type": "prompt", "unit": "token", "per": "minute", "value": 250000}]}, {"type": "image", "supported_inputs": {"sources": {"type": "enum", "values": ["url", "base64"]}, "formats": {"type": "enum", "values": ["image/png", "image/jpeg", "image/webp", "image/gif"]}}, "pricing": [{"type": "prompt", "unit": "image", "cost_usd": "0"}]}], "output_modalities": [{"type": "text", "max_length": {"value": 4096, "unit": "token"}, "streaming": true, "supported_parameters": {"temperature": {"type": "range", "min": 0, "max": 2}, "top_p": {"type": "range", "min": 0, "max": 1}, "max_tokens": {"type": "integer", "min": 1, "max": 4096, "unit": "token"}, "stop": {"type": "array", "max_items": 4}, "tools": {"type": "boolean"}, "structured_outputs": {"type": "boolean"}}, "pricing": [{"type": "completion", "unit": "token", "cost_usd": "0.00000020"}]}], "is_ready": false, "is_free": false, "datacenters": [{"country_code": "US", "region": "us-central"}, {"country_code": "LT", "region": "eu-north"}], "deployment_region": "global"}]}' };
var ICON_SVG = { "status": 200, "headers": { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS", "Access-Control-Allow-Headers": "Content-Type, Accept, Authorization, x-api-key, anthropic-version, HTTP-Referer, X-Title, X-OpenRouter-Key, PAYMENT-SIGNATURE, X-PAYMENT, SIGN-IN-WITH-X, X-Holosol-Session, Mcp-Session-Id, MCP-Protocol-Version, Last-Event-ID, X-Qwencoin-Work, X-Aichat-Preimage, X-Payment-Token, X-Aichat-Payment-Token, X-Aichat-Mode, X-Aichat-Max-Sats, X-Aichat-Approval-Id", "Access-Control-Expose-Headers": "PAYMENT-REQUIRED, WWW-Authenticate, Mcp-Session-Id, Link, X-Request-Id, X-Holosol-Discovery, X-Holosol-Zero-SDK-Claim, X-Qwencoin-HF-Repo, X-Qwencoin-Run-Local, X-Aichat-Rail, X-Aichat-Cost-Sats, X-Aichat-Receipt-Id", "Cache-Control": "public, max-age=3600", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"', "X-Holosol-Discovery": "https://aichat.fyi/.well-known/x402.json", "X-Holosol-Zero-SDK-Claim": "https://holosol.xyz/x402/claim", "X-Content-Type-Options": "nosniff", "Content-Type": "image/svg+xml" }, "body": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="128" height="128"><rect width="128" height="128" rx="24" fill="#07111c"/><circle cx="64" cy="64" r="42" fill="none" stroke="#10f5a0" stroke-width="8"/><path d="M44 82 L64 38 L84 82 M51 68 H77" fill="none" stroke="#22d3ee" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/></svg>' };
var MCP_GET = { "status": 200, "headers": { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET, POST, OPTIONS", "Access-Control-Allow-Headers": "Content-Type, Accept, Authorization, x-api-key, anthropic-version, HTTP-Referer, X-Title, X-OpenRouter-Key, PAYMENT-SIGNATURE, X-PAYMENT, SIGN-IN-WITH-X, X-Holosol-Session, Mcp-Session-Id, MCP-Protocol-Version, Last-Event-ID, X-Qwencoin-Work, X-Aichat-Preimage, X-Payment-Token, X-Aichat-Payment-Token, X-Aichat-Mode, X-Aichat-Max-Sats, X-Aichat-Approval-Id", "Access-Control-Expose-Headers": "PAYMENT-REQUIRED, WWW-Authenticate, Mcp-Session-Id, Link, X-Request-Id, X-Holosol-Discovery, X-Holosol-Zero-SDK-Claim, X-Qwencoin-HF-Repo, X-Qwencoin-Run-Local, X-Aichat-Rail, X-Aichat-Cost-Sats, X-Aichat-Receipt-Id", "Cache-Control": "public, max-age=60", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"', "X-Holosol-Discovery": "https://aichat.fyi/.well-known/x402.json", "X-Holosol-Zero-SDK-Claim": "https://holosol.xyz/x402/claim", "X-Content-Type-Options": "nosniff", "Content-Type": "application/json; charset=utf-8" }, "body": '{"ok":true,"name":"aichat-fyi-mcp","protocolVersion":"2025-03-26","transport":"streamable-http","endpoint":"https://aichat.fyi/mcp","serverCard":"https://aichat.fyi/.well-known/mcp/server-card.json","tools":["aichat_models","aichat_chat","aichat_desktop_proxy_setup","aichat_openrouter_models"],"ecosystem":{"pulse":"https://holosol.xyz/pulse","hx402GenesisMint":"CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D","hx402VerifyUrl":"https://holosol.xyz/api/x402/t22/CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D"}}' };
var X402_RESOURCES = { "/api/x402/chat": { "status": 402, "headers": { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "POST, OPTIONS", "Access-Control-Allow-Headers": "Content-Type, Accept, Authorization, x-api-key, anthropic-version, HTTP-Referer, X-Title, X-OpenRouter-Key, PAYMENT-SIGNATURE, X-PAYMENT, SIGN-IN-WITH-X, X-Holosol-Session, Mcp-Session-Id, MCP-Protocol-Version, Last-Event-ID, X-Qwencoin-Work, X-Aichat-Preimage, X-Payment-Token, X-Aichat-Payment-Token, X-Aichat-Mode, X-Aichat-Max-Sats, X-Aichat-Approval-Id", "Access-Control-Expose-Headers": "PAYMENT-REQUIRED, WWW-Authenticate, Mcp-Session-Id, Link, X-Request-Id, X-Holosol-Discovery, X-Holosol-Zero-SDK-Claim, X-Qwencoin-HF-Repo, X-Qwencoin-Run-Local, X-Aichat-Rail, X-Aichat-Cost-Sats, X-Aichat-Receipt-Id", "Cache-Control": "no-store", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"', "X-Holosol-Discovery": "https://aichat.fyi/.well-known/x402.json", "X-Holosol-Zero-SDK-Claim": "https://holosol.xyz/x402/claim", "X-Content-Type-Options": "nosniff", "Content-Type": "application/json; charset=utf-8", "PAYMENT-REQUIRED": "eyJ4NDAyVmVyc2lvbiI6MiwiZXJyb3IiOiJQYXltZW50IFJlcXVpcmVkOiAkMC4wMDAxIFVTREMvVVNEdDAgdmlhIHg0MDIgdjIgKFNvbGFuYS9CYXNlL1ggTGF5ZXIpIGluIFBBWU1FTlQtU0lHTkFUVVJFIGhlYWRlciwgSG9sb3NvbCBwcmVwYWlkIGtleSAoQXV0aG9yaXphdGlvbjogQmVhcmVyIGhzXzxrZXk+LCBodHRwczovL2FpY2hhdC5meWkvcHJpY2luZyksIG9yIGZyZWUgdGllciB2aWEgWC1Rd2VuY29pbi1Xb3JrIG1pY3JvLVBvVyIsInJlc291cmNlIjp7InVybCI6Imh0dHBzOi8vYWljaGF0LmZ5aS9hcGkveDQwMi9jaGF0Iiwic2VydmljZU5hbWUiOiJhaWNoYXQuZnlpIEFJIEdhdGV3YXkiLCJkZXNjcmlwdGlvbiI6Ik9wZW5BSS1jb21wYXRpYmxlIG11bHRpbW9kYWwgY2hhdCBjb21wbGV0aW9uIG9uIHN0YWNjcy8qIG1vZGVscyB3aXRoIHplcm8gZGFpbHkgaW1hZ2UgdXBsb2FkIGNhcHMgKCQwLjAwMDEgVVNEQyBnYXNsZXNzIHZpYSBCYXNlIG9yIFNvbGFuYSwgb3IgZnJlZSB2aWEgWC1Rd2VuY29pbi1Xb3JrIG1pY3JvLVBvVykuIiwibWltZVR5cGUiOiJhcHBsaWNhdGlvbi9qc29uIiwidGFncyI6WyJhaSIsImxsbSIsIm9wZW5haSIsInZpc2lvbiIsIng0MDIiXX0sImFjY2VwdHMiOlt7InNjaGVtZSI6ImV4YWN0IiwibmV0d29yayI6InNvbGFuYTo1ZXlrdDRVc0Z2OFA4TkpkVFJFcFkxdnpxS3FaS3ZkcCIsImFtb3VudCI6IjEwMCIsImFzc2V0IjoiRVBqRldkZDVBdWZxU1NxZU0ycU4xeHp5YmFwQzhHNHdFR0drWnd5VER0MXYiLCJwYXlUbyI6IkVpbWd6aXlQY2RwUGVRQXJQZEFmMUZCTGg4RzRNdHc4cGF5V2RFYVhuN2N2IiwibWF4VGltZW91dFNlY29uZHMiOjYwLCJleHRyYSI6eyJmZWVQYXllciI6IkNqTkZUanZCaGJKSmQyQjVlUFBNSFJMeDFFTFpwYThkd1FnR0w3MjdlS3d3IiwiZmFjaWxpdGF0b3IiOiJodHRwczovL2ZhY2lsaXRhdG9yLnBheWFpLm5ldHdvcmsiLCJmYWNpbGl0YXRvck5hbWUiOiJQYXlBSSIsInBheVRvQXRhIjoiR3BiZFMzZ2M3Yzc4dTlHZFllaFVpU25UUUVvRjUyd3NkWHJwWFRXYTJkWEsiLCJzeW1ib2wiOiJVU0RDIiwiZGVjaW1hbHMiOjYsImdhc2xlc3MiOnRydWUsImdhc0Nvc3RTb2wiOjB9fSx7InNjaGVtZSI6ImV4YWN0IiwibmV0d29yayI6ImVpcDE1NTo4NDUzIiwiYW1vdW50IjoiMTAwIiwiYXNzZXQiOiIweDgzMzU4OWZDRDZlRGI2RTA4ZjRjN0MzMkQ0ZjcxYjU0YmRBMDI5MTMiLCJwYXlUbyI6IjB4OEExOTM4MzNCNWE3OGRCNTNFNzBlM2E0YTRmOWJiYjU5NzVGM0ZDMSIsIm1heFRpbWVvdXRTZWNvbmRzIjo2MCwiZXh0cmEiOnsibmFtZSI6IlVTRCBDb2luIiwidmVyc2lvbiI6IjIiLCJmYWNpbGl0YXRvciI6Imh0dHBzOi8vZmFjaWxpdGF0b3IucGF5YWkubmV0d29yayIsImZhY2lsaXRhdG9yTmFtZSI6IlBheUFJIiwic3ltYm9sIjoiVVNEQyIsImRlY2ltYWxzIjo2LCJnYXNsZXNzIjp0cnVlfX0seyJzY2hlbWUiOiJleGFjdCIsIm5ldHdvcmsiOiJlaXAxNTU6MTk2IiwiYW1vdW50IjoiMTAwIiwiYXNzZXQiOiIweDc3OURlZDBjOWUxMDIyMjI1ZjhFMDYzMGIzNWE5YjU0YkU3MTM3MzYiLCJwYXlUbyI6IjB4OEExOTM4MzNCNWE3OGRCNTNFNzBlM2E0YTRmOWJiYjU5NzVGM0ZDMSIsIm1heFRpbWVvdXRTZWNvbmRzIjo2MCwiZXh0cmEiOnsibmFtZSI6IlVTRHQwIiwidmVyc2lvbiI6IjEiLCJmYWNpbGl0YXRvciI6Imh0dHBzOi8vd2ViMy5va3guY29tL2FwaS92Ni94NDAyIiwiZmFjaWxpdGF0b3JOYW1lIjoiT0tYIiwic3ltYm9sIjoiVVNEdDAiLCJkZWNpbWFscyI6NiwiZ2FzbGVzcyI6dHJ1ZX19XSwiZXh0ZW5zaW9ucyI6eyJiYXphYXIiOnsiaW5mbyI6eyJpbnB1dCI6eyJ0eXBlIjoiaHR0cCIsIm1ldGhvZCI6IlBPU1QiLCJib2R5VHlwZSI6Impzb24iLCJib2R5Ijp7Im1vZGVsIjoic3RhY2NzL1F3ZW4zLjUtOUItQWJsaXQtUXdlbmNvaW4tR0dVRiIsIm1lc3NhZ2VzIjpbeyJyb2xlIjoidXNlciIsImNvbnRlbnQiOiJTdW1tYXJpemUgdGhpcyBzY3JlZW5zaG90In1dLCJtYXhfdG9rZW5zIjo1MTIsInN0cmVhbSI6ZmFsc2V9fSwib3V0cHV0Ijp7InR5cGUiOiJqc29uIiwiZXhhbXBsZSI6eyJpZCI6ImNoYXRjbXBsLWFpY2hhdC0xIiwib2JqZWN0IjoiY2hhdC5jb21wbGV0aW9uIiwibW9kZWwiOiJzdGFjY3MvUXdlbjMuNS05Qi1BYmxpdC1Rd2VuY29pbi1HR1VGIiwiY2hvaWNlcyI6W3siaW5kZXgiOjAsIm1lc3NhZ2UiOnsicm9sZSI6ImFzc2lzdGFudCIsImNvbnRlbnQiOiJSZWFkeS4ifSwiZmluaXNoX3JlYXNvbiI6InN0b3AifV19fX0sInNjaGVtYSI6eyIkc2NoZW1hIjoiaHR0cHM6Ly9qc29uLXNjaGVtYS5vcmcvZHJhZnQvMjAyMC0xMi9zY2hlbWEiLCJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJpbnB1dCI6eyJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJ0eXBlIjp7InR5cGUiOiJzdHJpbmciLCJjb25zdCI6Imh0dHAifSwibWV0aG9kIjp7InR5cGUiOiJzdHJpbmciLCJlbnVtIjpbIlBPU1QiXX0sImJvZHlUeXBlIjp7InR5cGUiOiJzdHJpbmciLCJlbnVtIjpbImpzb24iXX0sImJvZHkiOnsidHlwZSI6Im9iamVjdCIsInByb3BlcnRpZXMiOnsibW9kZWwiOnsidHlwZSI6InN0cmluZyJ9LCJtZXNzYWdlcyI6eyJ0eXBlIjoiYXJyYXkifSwibWF4X3Rva2VucyI6eyJ0eXBlIjoiaW50ZWdlciIsIm1pbmltdW0iOjEsIm1heGltdW0iOjQwOTZ9LCJzdHJlYW0iOnsidHlwZSI6ImJvb2xlYW4ifX0sImFkZGl0aW9uYWxQcm9wZXJ0aWVzIjp0cnVlfX0sInJlcXVpcmVkIjpbInR5cGUiLCJtZXRob2QiLCJib2R5VHlwZSIsImJvZHkiXSwiYWRkaXRpb25hbFByb3BlcnRpZXMiOmZhbHNlfSwib3V0cHV0Ijp7InR5cGUiOiJvYmplY3QiLCJwcm9wZXJ0aWVzIjp7InR5cGUiOnsidHlwZSI6InN0cmluZyIsImNvbnN0IjoianNvbiJ9LCJleGFtcGxlIjp7InR5cGUiOiJvYmplY3QifX0sInJlcXVpcmVkIjpbInR5cGUiXX19LCJyZXF1aXJlZCI6WyJpbnB1dCJdfX0sInNpZ24taW4td2l0aC14Ijp7ImluZm8iOnsiZG9tYWluIjoiYWljaGF0LmZ5aSIsInVyaSI6Imh0dHBzOi8vYWljaGF0LmZ5aS9hcGkveDQwMi9jaGF0IiwidmVyc2lvbiI6IjEiLCJzdGF0ZW1lbnQiOiJTaWduIGluIHRvIHJldXNlIGFpY2hhdC5meWkgaW5mZXJlbmNlIHNlc3Npb24ifSwic3VwcG9ydGVkQ2hhaW5zIjpbeyJjaGFpbklkIjoic29sYW5hOjVleWt0NFVzRnY4UDhOSmRUUkVwWTF2enFLcVpLdmRwIiwidHlwZSI6ImVkMjU1MTkifSx7ImNoYWluSWQiOiJlaXAxNTU6ODQ1MyIsInR5cGUiOiJlaXAxOTEifSx7ImNoYWluSWQiOiJlaXAxNTU6MTk2IiwidHlwZSI6ImVpcDE5MSJ9XX0sInBheW1lbnQtaWRlbnRpZmllciI6eyJpbmZvIjp7InJlcXVpcmVkIjpmYWxzZX0sInNjaGVtYSI6eyIkc2NoZW1hIjoiaHR0cHM6Ly9qc29uLXNjaGVtYS5vcmcvZHJhZnQvMjAyMC0xMi9zY2hlbWEiLCJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJyZXF1aXJlZCI6eyJ0eXBlIjoiYm9vbGVhbiJ9LCJpZCI6eyJ0eXBlIjoic3RyaW5nIiwibWluTGVuZ3RoIjoxNiwibWF4TGVuZ3RoIjoxMjgsInBhdHRlcm4iOiJeW2EtekEtWjAtOV8tXSskIn19LCJyZXF1aXJlZCI6WyJyZXF1aXJlZCJdfX0sIm9mZmVyLXJlY2VpcHQiOnsiaW5mbyI6eyJvZmZlcnMiOltdLCJpc3N1ZXIiOiJkaWQ6d2ViOmFpY2hhdC5meWkja2V5LTEiLCJzdXBwb3J0ZWRGb3JtYXRzIjpbImp3cyJdfSwic2NoZW1hIjp7IiRzY2hlbWEiOiJodHRwczovL2pzb24tc2NoZW1hLm9yZy9kcmFmdC8yMDIwLTEyL3NjaGVtYSIsInR5cGUiOiJvYmplY3QiLCJwcm9wZXJ0aWVzIjp7Im9mZmVycyI6eyJ0eXBlIjoiYXJyYXkiLCJpdGVtcyI6eyJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJmb3JtYXQiOnsidHlwZSI6InN0cmluZyJ9LCJhY2NlcHRJbmRleCI6eyJ0eXBlIjoiaW50ZWdlciJ9LCJzaWduYXR1cmUiOnsidHlwZSI6InN0cmluZyJ9fSwicmVxdWlyZWQiOlsiZm9ybWF0Iiwic2lnbmF0dXJlIl19fX0sInJlcXVpcmVkIjpbIm9mZmVycyJdfX19LCJmcmVlVGllciI6eyJwb3dDaGFsbGVuZ2VVcmwiOiJodHRwczovL2FpY2hhdC5meWkvdjEvcG93LWNoYWxsZW5nZSIsInBvd0hlYWRlciI6IlgtUXdlbmNvaW4tV29yayIsIm1heFRva2VucyI6NTEyLCJsb2NhbFByb3h5Q21kIjoiY3VybCAtZnNTTCBodHRwczovL2FpY2hhdC5meWkvcHJveHkubWpzIHwgbm9kZSAtLWlucHV0LXR5cGU9bW9kdWxlIC0iLCJsb2NhbFJ1bkNtZCI6ImN1cmwgLWZzU0wgaHR0cHM6Ly9haWNoYXQuZnlpL3J1bi5zaCB8IHNoIn0sInplcm9TZGsiOnsiY2xhaW1VcmwiOiJodHRwczovL2hvbG9zb2wueHl6L3g0MDIvY2xhaW0iLCJpbnN0cnVjdGlvbnMiOiJGdW5kIHRyZWFzdXJ5IG9uIEJhc2Ugb3IgU29sYW5hIFVTREMsIFBPU1QgdHhIYXNoIHRvIGh0dHBzOi8vaG9sb3NvbC54eXoveDQwMi9jbGFpbSwgdGhlbiBzZW5kIFgtSG9sb3NvbC1TZXNzaW9uIGhlYWRlci4iLCJzZXNzaW9uSGVhZGVyIjoiWC1Ib2xvc29sLVNlc3Npb24ifSwiZWNvc3lzdGVtIjp7InB1bHNlIjoiaHR0cHM6Ly9ob2xvc29sLnh5ei9wdWxzZSIsImh4NDAyR2VuZXNpc01pbnQiOiJDYlZ3Tk01V3VCaHJHYlpUYzFZZnh5OEVjMnI4NXRyWXpudVplNHVKYjI0RCIsImh4NDAyVmVyaWZ5VXJsIjoiaHR0cHM6Ly9ob2xvc29sLnh5ei9hcGkveDQwMi90MjIvQ2JWd05NNVd1QmhyR2JaVGMxWWZ4eThFYzJyODV0cll6bnVaZTR1SmIyNEQifX0=" }, "body": '{"x402Version": 2, "error": "Payment Required: $0.0001 USDC/USDt0 via x402 v2 (Solana/Base/X Layer) in PAYMENT-SIGNATURE header, Holosol prepaid key (Authorization: Bearer hs_<key>, https://aichat.fyi/pricing), or free tier via X-Qwencoin-Work micro-PoW", "resource": {"url": "https://aichat.fyi/api/x402/chat", "serviceName": "aichat.fyi AI Gateway", "description": "OpenAI-compatible multimodal chat completion on staccs/* models with zero daily image upload caps ($0.0001 USDC gasless via Base or Solana, or free via X-Qwencoin-Work micro-PoW).", "mimeType": "application/json", "tags": ["ai", "llm", "openai", "vision", "x402"]}, "accepts": [{"scheme": "exact", "network": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "amount": "100", "asset": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "payTo": "EimgziyPcdpPeQArPdAf1FBLh8G4Mtw8payWdEaXn7cv", "maxTimeoutSeconds": 60, "extra": {"feePayer": "CjNFTjvBhbJJd2B5ePPMHRLx1ELZpa8dwQgGL727eKww", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "payToAta": "GpbdS3gc7c78u9GdYehUiSnTQEoF52wsdXrpXTWa2dXK", "symbol": "USDC", "decimals": 6, "gasless": true, "gasCostSol": 0}}, {"scheme": "exact", "network": "eip155:8453", "amount": "100", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": {"name": "USD Coin", "version": "2", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "symbol": "USDC", "decimals": 6, "gasless": true}}, {"scheme": "exact", "network": "eip155:196", "amount": "100", "asset": "0x779Ded0c9e1022225f8E0630b35a9b54bE713736", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": {"name": "USDt0", "version": "1", "facilitator": "https://web3.okx.com/api/v6/x402", "facilitatorName": "OKX", "symbol": "USDt0", "decimals": 6, "gasless": true}}], "extensions": {"bazaar": {"info": {"input": {"type": "http", "method": "POST", "bodyType": "json", "body": {"model": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "messages": [{"role": "user", "content": "Summarize this screenshot"}], "max_tokens": 512, "stream": false}}, "output": {"type": "json", "example": {"id": "chatcmpl-aichat-1", "object": "chat.completion", "model": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "choices": [{"index": 0, "message": {"role": "assistant", "content": "Ready."}, "finish_reason": "stop"}]}}}, "schema": {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": {"input": {"type": "object", "properties": {"type": {"type": "string", "const": "http"}, "method": {"type": "string", "enum": ["POST"]}, "bodyType": {"type": "string", "enum": ["json"]}, "body": {"type": "object", "properties": {"model": {"type": "string"}, "messages": {"type": "array"}, "max_tokens": {"type": "integer", "minimum": 1, "maximum": 4096}, "stream": {"type": "boolean"}}, "additionalProperties": true}}, "required": ["type", "method", "bodyType", "body"], "additionalProperties": false}, "output": {"type": "object", "properties": {"type": {"type": "string", "const": "json"}, "example": {"type": "object"}}, "required": ["type"]}}, "required": ["input"]}}, "sign-in-with-x": {"info": {"domain": "aichat.fyi", "uri": "https://aichat.fyi/api/x402/chat", "version": "1", "statement": "Sign in to reuse aichat.fyi inference session"}, "supportedChains": [{"chainId": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "type": "ed25519"}, {"chainId": "eip155:8453", "type": "eip191"}, {"chainId": "eip155:196", "type": "eip191"}]}, "payment-identifier": {"info": {"required": false}, "schema": {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": {"required": {"type": "boolean"}, "id": {"type": "string", "minLength": 16, "maxLength": 128, "pattern": "^[a-zA-Z0-9_-]+$"}}, "required": ["required"]}}, "offer-receipt": {"info": {"offers": [], "issuer": "did:web:aichat.fyi#key-1", "supportedFormats": ["jws"]}, "schema": {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": {"offers": {"type": "array", "items": {"type": "object", "properties": {"format": {"type": "string"}, "acceptIndex": {"type": "integer"}, "signature": {"type": "string"}}, "required": ["format", "signature"]}}}, "required": ["offers"]}}}, "freeTier": {"powChallengeUrl": "https://aichat.fyi/v1/pow-challenge", "powHeader": "X-Qwencoin-Work", "maxTokens": 512, "localProxyCmd": "curl -fsSL https://aichat.fyi/proxy.mjs | node --input-type=module -", "localRunCmd": "curl -fsSL https://aichat.fyi/run.sh | sh"}, "zeroSdk": {"claimUrl": "https://holosol.xyz/x402/claim", "instructions": "Fund treasury on Base or Solana USDC, POST txHash to https://holosol.xyz/x402/claim, then send X-Holosol-Session header.", "sessionHeader": "X-Holosol-Session"}, "ecosystem": {"pulse": "https://holosol.xyz/pulse", "hx402GenesisMint": "CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D", "hx402VerifyUrl": "https://holosol.xyz/api/x402/t22/CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D"}}' }, "/api/x402/messages": { "status": 402, "headers": { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "POST, OPTIONS", "Access-Control-Allow-Headers": "Content-Type, Accept, Authorization, x-api-key, anthropic-version, HTTP-Referer, X-Title, X-OpenRouter-Key, PAYMENT-SIGNATURE, X-PAYMENT, SIGN-IN-WITH-X, X-Holosol-Session, Mcp-Session-Id, MCP-Protocol-Version, Last-Event-ID, X-Qwencoin-Work, X-Aichat-Preimage, X-Payment-Token, X-Aichat-Payment-Token, X-Aichat-Mode, X-Aichat-Max-Sats, X-Aichat-Approval-Id", "Access-Control-Expose-Headers": "PAYMENT-REQUIRED, WWW-Authenticate, Mcp-Session-Id, Link, X-Request-Id, X-Holosol-Discovery, X-Holosol-Zero-SDK-Claim, X-Qwencoin-HF-Repo, X-Qwencoin-Run-Local, X-Aichat-Rail, X-Aichat-Cost-Sats, X-Aichat-Receipt-Id", "Cache-Control": "no-store", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"', "X-Holosol-Discovery": "https://aichat.fyi/.well-known/x402.json", "X-Holosol-Zero-SDK-Claim": "https://holosol.xyz/x402/claim", "X-Content-Type-Options": "nosniff", "Content-Type": "application/json; charset=utf-8", "PAYMENT-REQUIRED": "eyJ4NDAyVmVyc2lvbiI6MiwiZXJyb3IiOiJQYXltZW50IFJlcXVpcmVkOiAkMC4wMDAxIFVTREMvVVNEdDAgdmlhIHg0MDIgdjIgKFNvbGFuYS9CYXNlL1ggTGF5ZXIpIGluIFBBWU1FTlQtU0lHTkFUVVJFIGhlYWRlciwgSG9sb3NvbCBwcmVwYWlkIGtleSAoQXV0aG9yaXphdGlvbjogQmVhcmVyIGhzXzxrZXk+LCBodHRwczovL2FpY2hhdC5meWkvcHJpY2luZyksIG9yIGZyZWUgdGllciB2aWEgWC1Rd2VuY29pbi1Xb3JrIG1pY3JvLVBvVyIsInJlc291cmNlIjp7InVybCI6Imh0dHBzOi8vYWljaGF0LmZ5aS9hcGkveDQwMi9tZXNzYWdlcyIsInNlcnZpY2VOYW1lIjoiYWljaGF0LmZ5aSBBSSBHYXRld2F5IiwiZGVzY3JpcHRpb24iOiJBbnRocm9waWMgTWVzc2FnZXMgQVBJIGNvbXBhdGlibGUgaW5mZXJlbmNlIGVuZHBvaW50IGZvciBDbGF1ZGUgQ29kZSBhbmQgdmlzaW9uIGFnZW50cyAoJDAuMDAwMSBVU0RDIGdhc2xlc3Mgb24gQmFzZSBvciBTb2xhbmEsIG9yIGZyZWUgbWljcm8tUG9XKS4iLCJtaW1lVHlwZSI6ImFwcGxpY2F0aW9uL2pzb24iLCJ0YWdzIjpbImFpIiwiYW50aHJvcGljIiwiY2xhdWRlLWNvZGUiLCJ2aXNpb24iLCJ4NDAyIl19LCJhY2NlcHRzIjpbeyJzY2hlbWUiOiJleGFjdCIsIm5ldHdvcmsiOiJzb2xhbmE6NWV5a3Q0VXNGdjhQOE5KZFRSRXBZMXZ6cUtxWkt2ZHAiLCJhbW91bnQiOiIxMDAiLCJhc3NldCI6IkVQakZXZGQ1QXVmcVNTcWVNMnFOMXh6eWJhcEM4RzR3RUdHa1p3eVREdDF2IiwicGF5VG8iOiJFaW1neml5UGNkcFBlUUFyUGRBZjFGQkxoOEc0TXR3OHBheVdkRWFYbjdjdiIsIm1heFRpbWVvdXRTZWNvbmRzIjo2MCwiZXh0cmEiOnsiZmVlUGF5ZXIiOiJDak5GVGp2QmhiSkpkMkI1ZVBQTUhSTHgxRUxacGE4ZHdRZ0dMNzI3ZUt3dyIsImZhY2lsaXRhdG9yIjoiaHR0cHM6Ly9mYWNpbGl0YXRvci5wYXlhaS5uZXR3b3JrIiwiZmFjaWxpdGF0b3JOYW1lIjoiUGF5QUkiLCJwYXlUb0F0YSI6IkdwYmRTM2djN2M3OHU5R2RZZWhVaVNuVFFFb0Y1MndzZFhycFhUV2EyZFhLIiwic3ltYm9sIjoiVVNEQyIsImRlY2ltYWxzIjo2LCJnYXNsZXNzIjp0cnVlLCJnYXNDb3N0U29sIjowfX0seyJzY2hlbWUiOiJleGFjdCIsIm5ldHdvcmsiOiJlaXAxNTU6ODQ1MyIsImFtb3VudCI6IjEwMCIsImFzc2V0IjoiMHg4MzM1ODlmQ0Q2ZURiNkUwOGY0YzdDMzJENGY3MWI1NGJkQTAyOTEzIiwicGF5VG8iOiIweDhBMTkzODMzQjVhNzhkQjUzRTcwZTNhNGE0ZjliYmI1OTc1RjNGQzEiLCJtYXhUaW1lb3V0U2Vjb25kcyI6NjAsImV4dHJhIjp7Im5hbWUiOiJVU0QgQ29pbiIsInZlcnNpb24iOiIyIiwiZmFjaWxpdGF0b3IiOiJodHRwczovL2ZhY2lsaXRhdG9yLnBheWFpLm5ldHdvcmsiLCJmYWNpbGl0YXRvck5hbWUiOiJQYXlBSSIsInN5bWJvbCI6IlVTREMiLCJkZWNpbWFscyI6NiwiZ2FzbGVzcyI6dHJ1ZX19LHsic2NoZW1lIjoiZXhhY3QiLCJuZXR3b3JrIjoiZWlwMTU1OjE5NiIsImFtb3VudCI6IjEwMCIsImFzc2V0IjoiMHg3NzlEZWQwYzllMTAyMjIyNWY4RTA2MzBiMzVhOWI1NGJFNzEzNzM2IiwicGF5VG8iOiIweDhBMTkzODMzQjVhNzhkQjUzRTcwZTNhNGE0ZjliYmI1OTc1RjNGQzEiLCJtYXhUaW1lb3V0U2Vjb25kcyI6NjAsImV4dHJhIjp7Im5hbWUiOiJVU0R0MCIsInZlcnNpb24iOiIxIiwiZmFjaWxpdGF0b3IiOiJodHRwczovL3dlYjMub2t4LmNvbS9hcGkvdjYveDQwMiIsImZhY2lsaXRhdG9yTmFtZSI6Ik9LWCIsInN5bWJvbCI6IlVTRHQwIiwiZGVjaW1hbHMiOjYsImdhc2xlc3MiOnRydWV9fV0sImV4dGVuc2lvbnMiOnsiYmF6YWFyIjp7ImluZm8iOnsiaW5wdXQiOnsidHlwZSI6Imh0dHAiLCJtZXRob2QiOiJQT1NUIiwiYm9keVR5cGUiOiJqc29uIiwiYm9keSI6eyJtb2RlbCI6InN0YWNjcy9Rd2VuMy41LTlCLUFibGl0LVF3ZW5jb2luLUdHVUYiLCJtYXhfdG9rZW5zIjo1MTIsIm1lc3NhZ2VzIjpbeyJyb2xlIjoidXNlciIsImNvbnRlbnQiOiJFeHBsYWluIHRoaXMgc3RhY2sgdHJhY2UifV19fSwib3V0cHV0Ijp7InR5cGUiOiJqc29uIiwiZXhhbXBsZSI6eyJpZCI6Im1zZ19haWNoYXRfMSIsInR5cGUiOiJtZXNzYWdlIiwicm9sZSI6ImFzc2lzdGFudCIsIm1vZGVsIjoic3RhY2NzL1F3ZW4zLjUtOUItQWJsaXQtUXdlbmNvaW4tR0dVRiIsImNvbnRlbnQiOlt7InR5cGUiOiJ0ZXh0IiwidGV4dCI6IlJlYWR5LiJ9XX19fSwic2NoZW1hIjp7IiRzY2hlbWEiOiJodHRwczovL2pzb24tc2NoZW1hLm9yZy9kcmFmdC8yMDIwLTEyL3NjaGVtYSIsInR5cGUiOiJvYmplY3QiLCJwcm9wZXJ0aWVzIjp7ImlucHV0Ijp7InR5cGUiOiJvYmplY3QiLCJwcm9wZXJ0aWVzIjp7InR5cGUiOnsidHlwZSI6InN0cmluZyIsImNvbnN0IjoiaHR0cCJ9LCJtZXRob2QiOnsidHlwZSI6InN0cmluZyIsImVudW0iOlsiUE9TVCJdfSwiYm9keVR5cGUiOnsidHlwZSI6InN0cmluZyIsImVudW0iOlsianNvbiJdfSwiYm9keSI6eyJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJtb2RlbCI6eyJ0eXBlIjoic3RyaW5nIn0sIm1lc3NhZ2VzIjp7InR5cGUiOiJhcnJheSJ9LCJtYXhfdG9rZW5zIjp7InR5cGUiOiJpbnRlZ2VyIiwibWluaW11bSI6MSwibWF4aW11bSI6NDA5Nn0sInN5c3RlbSI6eyJ0eXBlIjoic3RyaW5nIn0sInN0cmVhbSI6eyJ0eXBlIjoiYm9vbGVhbiJ9fSwiYWRkaXRpb25hbFByb3BlcnRpZXMiOnRydWV9fSwicmVxdWlyZWQiOlsidHlwZSIsIm1ldGhvZCIsImJvZHlUeXBlIiwiYm9keSJdLCJhZGRpdGlvbmFsUHJvcGVydGllcyI6ZmFsc2V9LCJvdXRwdXQiOnsidHlwZSI6Im9iamVjdCIsInByb3BlcnRpZXMiOnsidHlwZSI6eyJ0eXBlIjoic3RyaW5nIiwiY29uc3QiOiJqc29uIn0sImV4YW1wbGUiOnsidHlwZSI6Im9iamVjdCJ9fSwicmVxdWlyZWQiOlsidHlwZSJdfX0sInJlcXVpcmVkIjpbImlucHV0Il19fSwic2lnbi1pbi13aXRoLXgiOnsiaW5mbyI6eyJkb21haW4iOiJhaWNoYXQuZnlpIiwidXJpIjoiaHR0cHM6Ly9haWNoYXQuZnlpL2FwaS94NDAyL21lc3NhZ2VzIiwidmVyc2lvbiI6IjEiLCJzdGF0ZW1lbnQiOiJTaWduIGluIHRvIHJldXNlIGFpY2hhdC5meWkgaW5mZXJlbmNlIHNlc3Npb24ifSwic3VwcG9ydGVkQ2hhaW5zIjpbeyJjaGFpbklkIjoic29sYW5hOjVleWt0NFVzRnY4UDhOSmRUUkVwWTF2enFLcVpLdmRwIiwidHlwZSI6ImVkMjU1MTkifSx7ImNoYWluSWQiOiJlaXAxNTU6ODQ1MyIsInR5cGUiOiJlaXAxOTEifSx7ImNoYWluSWQiOiJlaXAxNTU6MTk2IiwidHlwZSI6ImVpcDE5MSJ9XX0sInBheW1lbnQtaWRlbnRpZmllciI6eyJpbmZvIjp7InJlcXVpcmVkIjpmYWxzZX0sInNjaGVtYSI6eyIkc2NoZW1hIjoiaHR0cHM6Ly9qc29uLXNjaGVtYS5vcmcvZHJhZnQvMjAyMC0xMi9zY2hlbWEiLCJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJyZXF1aXJlZCI6eyJ0eXBlIjoiYm9vbGVhbiJ9LCJpZCI6eyJ0eXBlIjoic3RyaW5nIiwibWluTGVuZ3RoIjoxNiwibWF4TGVuZ3RoIjoxMjgsInBhdHRlcm4iOiJeW2EtekEtWjAtOV8tXSskIn19LCJyZXF1aXJlZCI6WyJyZXF1aXJlZCJdfX0sIm9mZmVyLXJlY2VpcHQiOnsiaW5mbyI6eyJvZmZlcnMiOltdLCJpc3N1ZXIiOiJkaWQ6d2ViOmFpY2hhdC5meWkja2V5LTEiLCJzdXBwb3J0ZWRGb3JtYXRzIjpbImp3cyJdfSwic2NoZW1hIjp7IiRzY2hlbWEiOiJodHRwczovL2pzb24tc2NoZW1hLm9yZy9kcmFmdC8yMDIwLTEyL3NjaGVtYSIsInR5cGUiOiJvYmplY3QiLCJwcm9wZXJ0aWVzIjp7Im9mZmVycyI6eyJ0eXBlIjoiYXJyYXkiLCJpdGVtcyI6eyJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJmb3JtYXQiOnsidHlwZSI6InN0cmluZyJ9LCJhY2NlcHRJbmRleCI6eyJ0eXBlIjoiaW50ZWdlciJ9LCJzaWduYXR1cmUiOnsidHlwZSI6InN0cmluZyJ9fSwicmVxdWlyZWQiOlsiZm9ybWF0Iiwic2lnbmF0dXJlIl19fX0sInJlcXVpcmVkIjpbIm9mZmVycyJdfX19LCJmcmVlVGllciI6eyJwb3dDaGFsbGVuZ2VVcmwiOiJodHRwczovL2FpY2hhdC5meWkvdjEvcG93LWNoYWxsZW5nZSIsInBvd0hlYWRlciI6IlgtUXdlbmNvaW4tV29yayIsIm1heFRva2VucyI6NTEyLCJsb2NhbFByb3h5Q21kIjoiY3VybCAtZnNTTCBodHRwczovL2FpY2hhdC5meWkvcHJveHkubWpzIHwgbm9kZSAtLWlucHV0LXR5cGU9bW9kdWxlIC0iLCJsb2NhbFJ1bkNtZCI6ImN1cmwgLWZzU0wgaHR0cHM6Ly9haWNoYXQuZnlpL3J1bi5zaCB8IHNoIn0sInplcm9TZGsiOnsiY2xhaW1VcmwiOiJodHRwczovL2hvbG9zb2wueHl6L3g0MDIvY2xhaW0iLCJpbnN0cnVjdGlvbnMiOiJGdW5kIHRyZWFzdXJ5IG9uIEJhc2Ugb3IgU29sYW5hIFVTREMsIFBPU1QgdHhIYXNoIHRvIGh0dHBzOi8vaG9sb3NvbC54eXoveDQwMi9jbGFpbSwgdGhlbiBzZW5kIFgtSG9sb3NvbC1TZXNzaW9uIGhlYWRlci4iLCJzZXNzaW9uSGVhZGVyIjoiWC1Ib2xvc29sLVNlc3Npb24ifSwiZWNvc3lzdGVtIjp7InB1bHNlIjoiaHR0cHM6Ly9ob2xvc29sLnh5ei9wdWxzZSIsImh4NDAyR2VuZXNpc01pbnQiOiJDYlZ3Tk01V3VCaHJHYlpUYzFZZnh5OEVjMnI4NXRyWXpudVplNHVKYjI0RCIsImh4NDAyVmVyaWZ5VXJsIjoiaHR0cHM6Ly9ob2xvc29sLnh5ei9hcGkveDQwMi90MjIvQ2JWd05NNVd1QmhyR2JaVGMxWWZ4eThFYzJyODV0cll6bnVaZTR1SmIyNEQifX0=" }, "body": '{"x402Version": 2, "error": "Payment Required: $0.0001 USDC/USDt0 via x402 v2 (Solana/Base/X Layer) in PAYMENT-SIGNATURE header, Holosol prepaid key (Authorization: Bearer hs_<key>, https://aichat.fyi/pricing), or free tier via X-Qwencoin-Work micro-PoW", "resource": {"url": "https://aichat.fyi/api/x402/messages", "serviceName": "aichat.fyi AI Gateway", "description": "Anthropic Messages API compatible inference endpoint for Claude Code and vision agents ($0.0001 USDC gasless on Base or Solana, or free micro-PoW).", "mimeType": "application/json", "tags": ["ai", "anthropic", "claude-code", "vision", "x402"]}, "accepts": [{"scheme": "exact", "network": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "amount": "100", "asset": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "payTo": "EimgziyPcdpPeQArPdAf1FBLh8G4Mtw8payWdEaXn7cv", "maxTimeoutSeconds": 60, "extra": {"feePayer": "CjNFTjvBhbJJd2B5ePPMHRLx1ELZpa8dwQgGL727eKww", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "payToAta": "GpbdS3gc7c78u9GdYehUiSnTQEoF52wsdXrpXTWa2dXK", "symbol": "USDC", "decimals": 6, "gasless": true, "gasCostSol": 0}}, {"scheme": "exact", "network": "eip155:8453", "amount": "100", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": {"name": "USD Coin", "version": "2", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "symbol": "USDC", "decimals": 6, "gasless": true}}, {"scheme": "exact", "network": "eip155:196", "amount": "100", "asset": "0x779Ded0c9e1022225f8E0630b35a9b54bE713736", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": {"name": "USDt0", "version": "1", "facilitator": "https://web3.okx.com/api/v6/x402", "facilitatorName": "OKX", "symbol": "USDt0", "decimals": 6, "gasless": true}}], "extensions": {"bazaar": {"info": {"input": {"type": "http", "method": "POST", "bodyType": "json", "body": {"model": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "max_tokens": 512, "messages": [{"role": "user", "content": "Explain this stack trace"}]}}, "output": {"type": "json", "example": {"id": "msg_aichat_1", "type": "message", "role": "assistant", "model": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "content": [{"type": "text", "text": "Ready."}]}}}, "schema": {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": {"input": {"type": "object", "properties": {"type": {"type": "string", "const": "http"}, "method": {"type": "string", "enum": ["POST"]}, "bodyType": {"type": "string", "enum": ["json"]}, "body": {"type": "object", "properties": {"model": {"type": "string"}, "messages": {"type": "array"}, "max_tokens": {"type": "integer", "minimum": 1, "maximum": 4096}, "system": {"type": "string"}, "stream": {"type": "boolean"}}, "additionalProperties": true}}, "required": ["type", "method", "bodyType", "body"], "additionalProperties": false}, "output": {"type": "object", "properties": {"type": {"type": "string", "const": "json"}, "example": {"type": "object"}}, "required": ["type"]}}, "required": ["input"]}}, "sign-in-with-x": {"info": {"domain": "aichat.fyi", "uri": "https://aichat.fyi/api/x402/messages", "version": "1", "statement": "Sign in to reuse aichat.fyi inference session"}, "supportedChains": [{"chainId": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "type": "ed25519"}, {"chainId": "eip155:8453", "type": "eip191"}, {"chainId": "eip155:196", "type": "eip191"}]}, "payment-identifier": {"info": {"required": false}, "schema": {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": {"required": {"type": "boolean"}, "id": {"type": "string", "minLength": 16, "maxLength": 128, "pattern": "^[a-zA-Z0-9_-]+$"}}, "required": ["required"]}}, "offer-receipt": {"info": {"offers": [], "issuer": "did:web:aichat.fyi#key-1", "supportedFormats": ["jws"]}, "schema": {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": {"offers": {"type": "array", "items": {"type": "object", "properties": {"format": {"type": "string"}, "acceptIndex": {"type": "integer"}, "signature": {"type": "string"}}, "required": ["format", "signature"]}}}, "required": ["offers"]}}}, "freeTier": {"powChallengeUrl": "https://aichat.fyi/v1/pow-challenge", "powHeader": "X-Qwencoin-Work", "maxTokens": 512, "localProxyCmd": "curl -fsSL https://aichat.fyi/proxy.mjs | node --input-type=module -", "localRunCmd": "curl -fsSL https://aichat.fyi/run.sh | sh"}, "zeroSdk": {"claimUrl": "https://holosol.xyz/x402/claim", "instructions": "Fund treasury on Base or Solana USDC, POST txHash to https://holosol.xyz/x402/claim, then send X-Holosol-Session header.", "sessionHeader": "X-Holosol-Session"}, "ecosystem": {"pulse": "https://holosol.xyz/pulse", "hx402GenesisMint": "CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D", "hx402VerifyUrl": "https://holosol.xyz/api/x402/t22/CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D"}}' }, "/api/x402/openrouter": { "status": 402, "headers": { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "POST, OPTIONS", "Access-Control-Allow-Headers": "Content-Type, Accept, Authorization, x-api-key, anthropic-version, HTTP-Referer, X-Title, X-OpenRouter-Key, PAYMENT-SIGNATURE, X-PAYMENT, SIGN-IN-WITH-X, X-Holosol-Session, Mcp-Session-Id, MCP-Protocol-Version, Last-Event-ID, X-Qwencoin-Work, X-Aichat-Preimage, X-Payment-Token, X-Aichat-Payment-Token, X-Aichat-Mode, X-Aichat-Max-Sats, X-Aichat-Approval-Id", "Access-Control-Expose-Headers": "PAYMENT-REQUIRED, WWW-Authenticate, Mcp-Session-Id, Link, X-Request-Id, X-Holosol-Discovery, X-Holosol-Zero-SDK-Claim, X-Qwencoin-HF-Repo, X-Qwencoin-Run-Local, X-Aichat-Rail, X-Aichat-Cost-Sats, X-Aichat-Receipt-Id", "Cache-Control": "no-store", "Link": '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"', "X-Holosol-Discovery": "https://aichat.fyi/.well-known/x402.json", "X-Holosol-Zero-SDK-Claim": "https://holosol.xyz/x402/claim", "X-Content-Type-Options": "nosniff", "Content-Type": "application/json; charset=utf-8", "PAYMENT-REQUIRED": "eyJ4NDAyVmVyc2lvbiI6MiwiZXJyb3IiOiJQYXltZW50IFJlcXVpcmVkOiAkMC4wMDAxIFVTREMvVVNEdDAgdmlhIHg0MDIgdjIgKFNvbGFuYS9CYXNlL1ggTGF5ZXIpIGluIFBBWU1FTlQtU0lHTkFUVVJFIGhlYWRlciwgSG9sb3NvbCBwcmVwYWlkIGtleSAoQXV0aG9yaXphdGlvbjogQmVhcmVyIGhzXzxrZXk+LCBodHRwczovL2FpY2hhdC5meWkvcHJpY2luZyksIG9yIGZyZWUgdGllciB2aWEgWC1Rd2VuY29pbi1Xb3JrIG1pY3JvLVBvVyIsInJlc291cmNlIjp7InVybCI6Imh0dHBzOi8vYWljaGF0LmZ5aS9hcGkveDQwMi9vcGVucm91dGVyIiwic2VydmljZU5hbWUiOiJhaWNoYXQuZnlpIEFJIEdhdGV3YXkiLCJkZXNjcmlwdGlvbiI6Ik9wZW5Sb3V0ZXItY29tcGF0aWJsZSBjaGF0IGluZmVyZW5jZSByb3V0aW5nIGFjcm9zcyBzdGFjY3MvKiBhbmQgYWljaGF0L2F1dG8gbW9kZWxzICgkMC4wMDAxIFVTREMgZ2FzbGVzcyBvbiBCYXNlIG9yIFNvbGFuYSwgb3IgZnJlZSBtaWNyby1Qb1cpLiIsIm1pbWVUeXBlIjoiYXBwbGljYXRpb24vanNvbiIsInRhZ3MiOlsiYWkiLCJvcGVucm91dGVyIiwiaW5mZXJlbmNlIiwiYWdlbnRzIiwieDQwMiJdfSwiYWNjZXB0cyI6W3sic2NoZW1lIjoiZXhhY3QiLCJuZXR3b3JrIjoic29sYW5hOjVleWt0NFVzRnY4UDhOSmRUUkVwWTF2enFLcVpLdmRwIiwiYW1vdW50IjoiMTAwIiwiYXNzZXQiOiJFUGpGV2RkNUF1ZnFTU3FlTTJxTjF4enliYXBDOEc0d0VHR2tad3lURHQxdiIsInBheVRvIjoiRWltZ3ppeVBjZHBQZVFBclBkQWYxRkJMaDhHNE10dzhwYXlXZEVhWG43Y3YiLCJtYXhUaW1lb3V0U2Vjb25kcyI6NjAsImV4dHJhIjp7ImZlZVBheWVyIjoiQ2pORlRqdkJoYkpKZDJCNWVQUE1IUkx4MUVMWnBhOGR3UWdHTDcyN2VLd3ciLCJmYWNpbGl0YXRvciI6Imh0dHBzOi8vZmFjaWxpdGF0b3IucGF5YWkubmV0d29yayIsImZhY2lsaXRhdG9yTmFtZSI6IlBheUFJIiwicGF5VG9BdGEiOiJHcGJkUzNnYzdjNzh1OUdkWWVoVWlTblRRRW9GNTJ3c2RYcnBYVFdhMmRYSyIsInN5bWJvbCI6IlVTREMiLCJkZWNpbWFscyI6NiwiZ2FzbGVzcyI6dHJ1ZSwiZ2FzQ29zdFNvbCI6MH19LHsic2NoZW1lIjoiZXhhY3QiLCJuZXR3b3JrIjoiZWlwMTU1Ojg0NTMiLCJhbW91bnQiOiIxMDAiLCJhc3NldCI6IjB4ODMzNTg5ZkNENmVEYjZFMDhmNGM3QzMyRDRmNzFiNTRiZEEwMjkxMyIsInBheVRvIjoiMHg4QTE5MzgzM0I1YTc4ZEI1M0U3MGUzYTRhNGY5YmJiNTk3NUYzRkMxIiwibWF4VGltZW91dFNlY29uZHMiOjYwLCJleHRyYSI6eyJuYW1lIjoiVVNEIENvaW4iLCJ2ZXJzaW9uIjoiMiIsImZhY2lsaXRhdG9yIjoiaHR0cHM6Ly9mYWNpbGl0YXRvci5wYXlhaS5uZXR3b3JrIiwiZmFjaWxpdGF0b3JOYW1lIjoiUGF5QUkiLCJzeW1ib2wiOiJVU0RDIiwiZGVjaW1hbHMiOjYsImdhc2xlc3MiOnRydWV9fSx7InNjaGVtZSI6ImV4YWN0IiwibmV0d29yayI6ImVpcDE1NToxOTYiLCJhbW91bnQiOiIxMDAiLCJhc3NldCI6IjB4Nzc5RGVkMGM5ZTEwMjIyMjVmOEUwNjMwYjM1YTliNTRiRTcxMzczNiIsInBheVRvIjoiMHg4QTE5MzgzM0I1YTc4ZEI1M0U3MGUzYTRhNGY5YmJiNTk3NUYzRkMxIiwibWF4VGltZW91dFNlY29uZHMiOjYwLCJleHRyYSI6eyJuYW1lIjoiVVNEdDAiLCJ2ZXJzaW9uIjoiMSIsImZhY2lsaXRhdG9yIjoiaHR0cHM6Ly93ZWIzLm9reC5jb20vYXBpL3Y2L3g0MDIiLCJmYWNpbGl0YXRvck5hbWUiOiJPS1giLCJzeW1ib2wiOiJVU0R0MCIsImRlY2ltYWxzIjo2LCJnYXNsZXNzIjp0cnVlfX1dLCJleHRlbnNpb25zIjp7ImJhemFhciI6eyJpbmZvIjp7ImlucHV0Ijp7InR5cGUiOiJodHRwIiwibWV0aG9kIjoiUE9TVCIsImJvZHlUeXBlIjoianNvbiIsImJvZHkiOnsibW9kZWwiOiJhaWNoYXQvYXV0byIsIm1lc3NhZ2VzIjpbeyJyb2xlIjoidXNlciIsImNvbnRlbnQiOiJMaXN0IGxpdmUgc3RhY2NzIG1vZGVscyJ9XSwibWF4X3Rva2VucyI6NTEyfX0sIm91dHB1dCI6eyJ0eXBlIjoianNvbiIsImV4YW1wbGUiOnsiaWQiOiJjaGF0Y21wbC1vci0xIiwib2JqZWN0IjoiY2hhdC5jb21wbGV0aW9uIiwibW9kZWwiOiJzdGFjY3MvUXdlbjMuNS05Qi1BYmxpdC1Rd2VuY29pbi1HR1VGIiwiY2hvaWNlcyI6W3siaW5kZXgiOjAsIm1lc3NhZ2UiOnsicm9sZSI6ImFzc2lzdGFudCIsImNvbnRlbnQiOiJSZWFkeS4ifSwiZmluaXNoX3JlYXNvbiI6InN0b3AifV19fX0sInNjaGVtYSI6eyIkc2NoZW1hIjoiaHR0cHM6Ly9qc29uLXNjaGVtYS5vcmcvZHJhZnQvMjAyMC0xMi9zY2hlbWEiLCJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJpbnB1dCI6eyJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJ0eXBlIjp7InR5cGUiOiJzdHJpbmciLCJjb25zdCI6Imh0dHAifSwibWV0aG9kIjp7InR5cGUiOiJzdHJpbmciLCJlbnVtIjpbIlBPU1QiXX0sImJvZHlUeXBlIjp7InR5cGUiOiJzdHJpbmciLCJlbnVtIjpbImpzb24iXX0sImJvZHkiOnsidHlwZSI6Im9iamVjdCIsInByb3BlcnRpZXMiOnsibW9kZWwiOnsidHlwZSI6InN0cmluZyJ9LCJtZXNzYWdlcyI6eyJ0eXBlIjoiYXJyYXkifSwibWF4X3Rva2VucyI6eyJ0eXBlIjoiaW50ZWdlciIsIm1pbmltdW0iOjEsIm1heGltdW0iOjQwOTZ9LCJzdHJlYW0iOnsidHlwZSI6ImJvb2xlYW4ifX0sImFkZGl0aW9uYWxQcm9wZXJ0aWVzIjp0cnVlfX0sInJlcXVpcmVkIjpbInR5cGUiLCJtZXRob2QiLCJib2R5VHlwZSIsImJvZHkiXSwiYWRkaXRpb25hbFByb3BlcnRpZXMiOmZhbHNlfSwib3V0cHV0Ijp7InR5cGUiOiJvYmplY3QiLCJwcm9wZXJ0aWVzIjp7InR5cGUiOnsidHlwZSI6InN0cmluZyIsImNvbnN0IjoianNvbiJ9LCJleGFtcGxlIjp7InR5cGUiOiJvYmplY3QifX0sInJlcXVpcmVkIjpbInR5cGUiXX19LCJyZXF1aXJlZCI6WyJpbnB1dCJdfX0sInNpZ24taW4td2l0aC14Ijp7ImluZm8iOnsiZG9tYWluIjoiYWljaGF0LmZ5aSIsInVyaSI6Imh0dHBzOi8vYWljaGF0LmZ5aS9hcGkveDQwMi9vcGVucm91dGVyIiwidmVyc2lvbiI6IjEiLCJzdGF0ZW1lbnQiOiJTaWduIGluIHRvIHJldXNlIGFpY2hhdC5meWkgaW5mZXJlbmNlIHNlc3Npb24ifSwic3VwcG9ydGVkQ2hhaW5zIjpbeyJjaGFpbklkIjoic29sYW5hOjVleWt0NFVzRnY4UDhOSmRUUkVwWTF2enFLcVpLdmRwIiwidHlwZSI6ImVkMjU1MTkifSx7ImNoYWluSWQiOiJlaXAxNTU6ODQ1MyIsInR5cGUiOiJlaXAxOTEifSx7ImNoYWluSWQiOiJlaXAxNTU6MTk2IiwidHlwZSI6ImVpcDE5MSJ9XX0sInBheW1lbnQtaWRlbnRpZmllciI6eyJpbmZvIjp7InJlcXVpcmVkIjpmYWxzZX0sInNjaGVtYSI6eyIkc2NoZW1hIjoiaHR0cHM6Ly9qc29uLXNjaGVtYS5vcmcvZHJhZnQvMjAyMC0xMi9zY2hlbWEiLCJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJyZXF1aXJlZCI6eyJ0eXBlIjoiYm9vbGVhbiJ9LCJpZCI6eyJ0eXBlIjoic3RyaW5nIiwibWluTGVuZ3RoIjoxNiwibWF4TGVuZ3RoIjoxMjgsInBhdHRlcm4iOiJeW2EtekEtWjAtOV8tXSskIn19LCJyZXF1aXJlZCI6WyJyZXF1aXJlZCJdfX0sIm9mZmVyLXJlY2VpcHQiOnsiaW5mbyI6eyJvZmZlcnMiOltdLCJpc3N1ZXIiOiJkaWQ6d2ViOmFpY2hhdC5meWkja2V5LTEiLCJzdXBwb3J0ZWRGb3JtYXRzIjpbImp3cyJdfSwic2NoZW1hIjp7IiRzY2hlbWEiOiJodHRwczovL2pzb24tc2NoZW1hLm9yZy9kcmFmdC8yMDIwLTEyL3NjaGVtYSIsInR5cGUiOiJvYmplY3QiLCJwcm9wZXJ0aWVzIjp7Im9mZmVycyI6eyJ0eXBlIjoiYXJyYXkiLCJpdGVtcyI6eyJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJmb3JtYXQiOnsidHlwZSI6InN0cmluZyJ9LCJhY2NlcHRJbmRleCI6eyJ0eXBlIjoiaW50ZWdlciJ9LCJzaWduYXR1cmUiOnsidHlwZSI6InN0cmluZyJ9fSwicmVxdWlyZWQiOlsiZm9ybWF0Iiwic2lnbmF0dXJlIl19fX0sInJlcXVpcmVkIjpbIm9mZmVycyJdfX19LCJmcmVlVGllciI6eyJwb3dDaGFsbGVuZ2VVcmwiOiJodHRwczovL2FpY2hhdC5meWkvdjEvcG93LWNoYWxsZW5nZSIsInBvd0hlYWRlciI6IlgtUXdlbmNvaW4tV29yayIsIm1heFRva2VucyI6NTEyLCJsb2NhbFByb3h5Q21kIjoiY3VybCAtZnNTTCBodHRwczovL2FpY2hhdC5meWkvcHJveHkubWpzIHwgbm9kZSAtLWlucHV0LXR5cGU9bW9kdWxlIC0iLCJsb2NhbFJ1bkNtZCI6ImN1cmwgLWZzU0wgaHR0cHM6Ly9haWNoYXQuZnlpL3J1bi5zaCB8IHNoIn0sInplcm9TZGsiOnsiY2xhaW1VcmwiOiJodHRwczovL2hvbG9zb2wueHl6L3g0MDIvY2xhaW0iLCJpbnN0cnVjdGlvbnMiOiJGdW5kIHRyZWFzdXJ5IG9uIEJhc2Ugb3IgU29sYW5hIFVTREMsIFBPU1QgdHhIYXNoIHRvIGh0dHBzOi8vaG9sb3NvbC54eXoveDQwMi9jbGFpbSwgdGhlbiBzZW5kIFgtSG9sb3NvbC1TZXNzaW9uIGhlYWRlci4iLCJzZXNzaW9uSGVhZGVyIjoiWC1Ib2xvc29sLVNlc3Npb24ifSwiZWNvc3lzdGVtIjp7InB1bHNlIjoiaHR0cHM6Ly9ob2xvc29sLnh5ei9wdWxzZSIsImh4NDAyR2VuZXNpc01pbnQiOiJDYlZ3Tk01V3VCaHJHYlpUYzFZZnh5OEVjMnI4NXRyWXpudVplNHVKYjI0RCIsImh4NDAyVmVyaWZ5VXJsIjoiaHR0cHM6Ly9ob2xvc29sLnh5ei9hcGkveDQwMi90MjIvQ2JWd05NNVd1QmhyR2JaVGMxWWZ4eThFYzJyODV0cll6bnVaZTR1SmIyNEQifX0=" }, "body": '{"x402Version": 2, "error": "Payment Required: $0.0001 USDC/USDt0 via x402 v2 (Solana/Base/X Layer) in PAYMENT-SIGNATURE header, Holosol prepaid key (Authorization: Bearer hs_<key>, https://aichat.fyi/pricing), or free tier via X-Qwencoin-Work micro-PoW", "resource": {"url": "https://aichat.fyi/api/x402/openrouter", "serviceName": "aichat.fyi AI Gateway", "description": "OpenRouter-compatible chat inference routing across staccs/* and aichat/auto models ($0.0001 USDC gasless on Base or Solana, or free micro-PoW).", "mimeType": "application/json", "tags": ["ai", "openrouter", "inference", "agents", "x402"]}, "accepts": [{"scheme": "exact", "network": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "amount": "100", "asset": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "payTo": "EimgziyPcdpPeQArPdAf1FBLh8G4Mtw8payWdEaXn7cv", "maxTimeoutSeconds": 60, "extra": {"feePayer": "CjNFTjvBhbJJd2B5ePPMHRLx1ELZpa8dwQgGL727eKww", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "payToAta": "GpbdS3gc7c78u9GdYehUiSnTQEoF52wsdXrpXTWa2dXK", "symbol": "USDC", "decimals": 6, "gasless": true, "gasCostSol": 0}}, {"scheme": "exact", "network": "eip155:8453", "amount": "100", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": {"name": "USD Coin", "version": "2", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "symbol": "USDC", "decimals": 6, "gasless": true}}, {"scheme": "exact", "network": "eip155:196", "amount": "100", "asset": "0x779Ded0c9e1022225f8E0630b35a9b54bE713736", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": {"name": "USDt0", "version": "1", "facilitator": "https://web3.okx.com/api/v6/x402", "facilitatorName": "OKX", "symbol": "USDt0", "decimals": 6, "gasless": true}}], "extensions": {"bazaar": {"info": {"input": {"type": "http", "method": "POST", "bodyType": "json", "body": {"model": "aichat/auto", "messages": [{"role": "user", "content": "List live staccs models"}], "max_tokens": 512}}, "output": {"type": "json", "example": {"id": "chatcmpl-or-1", "object": "chat.completion", "model": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "choices": [{"index": 0, "message": {"role": "assistant", "content": "Ready."}, "finish_reason": "stop"}]}}}, "schema": {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": {"input": {"type": "object", "properties": {"type": {"type": "string", "const": "http"}, "method": {"type": "string", "enum": ["POST"]}, "bodyType": {"type": "string", "enum": ["json"]}, "body": {"type": "object", "properties": {"model": {"type": "string"}, "messages": {"type": "array"}, "max_tokens": {"type": "integer", "minimum": 1, "maximum": 4096}, "stream": {"type": "boolean"}}, "additionalProperties": true}}, "required": ["type", "method", "bodyType", "body"], "additionalProperties": false}, "output": {"type": "object", "properties": {"type": {"type": "string", "const": "json"}, "example": {"type": "object"}}, "required": ["type"]}}, "required": ["input"]}}, "sign-in-with-x": {"info": {"domain": "aichat.fyi", "uri": "https://aichat.fyi/api/x402/openrouter", "version": "1", "statement": "Sign in to reuse aichat.fyi inference session"}, "supportedChains": [{"chainId": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "type": "ed25519"}, {"chainId": "eip155:8453", "type": "eip191"}, {"chainId": "eip155:196", "type": "eip191"}]}, "payment-identifier": {"info": {"required": false}, "schema": {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": {"required": {"type": "boolean"}, "id": {"type": "string", "minLength": 16, "maxLength": 128, "pattern": "^[a-zA-Z0-9_-]+$"}}, "required": ["required"]}}, "offer-receipt": {"info": {"offers": [], "issuer": "did:web:aichat.fyi#key-1", "supportedFormats": ["jws"]}, "schema": {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": {"offers": {"type": "array", "items": {"type": "object", "properties": {"format": {"type": "string"}, "acceptIndex": {"type": "integer"}, "signature": {"type": "string"}}, "required": ["format", "signature"]}}}, "required": ["offers"]}}}, "freeTier": {"powChallengeUrl": "https://aichat.fyi/v1/pow-challenge", "powHeader": "X-Qwencoin-Work", "maxTokens": 512, "localProxyCmd": "curl -fsSL https://aichat.fyi/proxy.mjs | node --input-type=module -", "localRunCmd": "curl -fsSL https://aichat.fyi/run.sh | sh"}, "zeroSdk": {"claimUrl": "https://holosol.xyz/x402/claim", "instructions": "Fund treasury on Base or Solana USDC, POST txHash to https://holosol.xyz/x402/claim, then send X-Holosol-Session header.", "sessionHeader": "X-Holosol-Session"}, "ecosystem": {"pulse": "https://holosol.xyz/pulse", "hx402GenesisMint": "CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D", "hx402VerifyUrl": "https://holosol.xyz/api/x402/t22/CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D"}}' } };
var PAYMENT_REQUIRED_HEADERS = { "/v1/chat/completions": "eyJ4NDAyVmVyc2lvbiI6MiwiZXJyb3IiOiJQYXltZW50IFJlcXVpcmVkOiAkMC4wMDAxIFVTREMvVVNEdDAgdmlhIHg0MDIgdjIgKFNvbGFuYS9CYXNlL1ggTGF5ZXIpIGluIFBBWU1FTlQtU0lHTkFUVVJFIGhlYWRlciwgSG9sb3NvbCBwcmVwYWlkIGtleSAoQXV0aG9yaXphdGlvbjogQmVhcmVyIGhzXzxrZXk+LCBodHRwczovL2FpY2hhdC5meWkvcHJpY2luZyksIG9yIGZyZWUgdGllciB2aWEgWC1Rd2VuY29pbi1Xb3JrIG1pY3JvLVBvVyIsInJlc291cmNlIjp7InVybCI6Imh0dHBzOi8vYWljaGF0LmZ5aS92MS9jaGF0L2NvbXBsZXRpb25zIiwic2VydmljZU5hbWUiOiJhaWNoYXQuZnlpIEFJIEdhdGV3YXkiLCJkZXNjcmlwdGlvbiI6Ik9wZW5BSS1jb21wYXRpYmxlIG11bHRpbW9kYWwgY2hhdCBjb21wbGV0aW9uIG9uIHN0YWNjcy8qIG1vZGVscyAoJDAuMDAwMSBVU0RDL1VTRHQwIHZpYSB4NDAyIHYyLCBIb2xvc29sIHByZXBhaWQga2V5LCBvciBmcmVlIG1pY3JvLVBvVykuIiwibWltZVR5cGUiOiJhcHBsaWNhdGlvbi9qc29uIiwidGFncyI6WyJhaSIsImxsbSIsIm9wZW5haSIsInZpc2lvbiIsIng0MDIiXX0sImFjY2VwdHMiOlt7InNjaGVtZSI6ImV4YWN0IiwibmV0d29yayI6InNvbGFuYTo1ZXlrdDRVc0Z2OFA4TkpkVFJFcFkxdnpxS3FaS3ZkcCIsImFtb3VudCI6IjEwMCIsImFzc2V0IjoiRVBqRldkZDVBdWZxU1NxZU0ycU4xeHp5YmFwQzhHNHdFR0drWnd5VER0MXYiLCJwYXlUbyI6IkVpbWd6aXlQY2RwUGVRQXJQZEFmMUZCTGg4RzRNdHc4cGF5V2RFYVhuN2N2IiwibWF4VGltZW91dFNlY29uZHMiOjYwLCJleHRyYSI6eyJmZWVQYXllciI6IkNqTkZUanZCaGJKSmQyQjVlUFBNSFJMeDFFTFpwYThkd1FnR0w3MjdlS3d3IiwiZmFjaWxpdGF0b3IiOiJodHRwczovL2ZhY2lsaXRhdG9yLnBheWFpLm5ldHdvcmsiLCJmYWNpbGl0YXRvck5hbWUiOiJQYXlBSSIsInBheVRvQXRhIjoiR3BiZFMzZ2M3Yzc4dTlHZFllaFVpU25UUUVvRjUyd3NkWHJwWFRXYTJkWEsiLCJzeW1ib2wiOiJVU0RDIiwiZGVjaW1hbHMiOjYsImdhc2xlc3MiOnRydWUsImdhc0Nvc3RTb2wiOjB9fSx7InNjaGVtZSI6ImV4YWN0IiwibmV0d29yayI6ImVpcDE1NTo4NDUzIiwiYW1vdW50IjoiMTAwIiwiYXNzZXQiOiIweDgzMzU4OWZDRDZlRGI2RTA4ZjRjN0MzMkQ0ZjcxYjU0YmRBMDI5MTMiLCJwYXlUbyI6IjB4OEExOTM4MzNCNWE3OGRCNTNFNzBlM2E0YTRmOWJiYjU5NzVGM0ZDMSIsIm1heFRpbWVvdXRTZWNvbmRzIjo2MCwiZXh0cmEiOnsibmFtZSI6IlVTRCBDb2luIiwidmVyc2lvbiI6IjIiLCJmYWNpbGl0YXRvciI6Imh0dHBzOi8vZmFjaWxpdGF0b3IucGF5YWkubmV0d29yayIsImZhY2lsaXRhdG9yTmFtZSI6IlBheUFJIiwic3ltYm9sIjoiVVNEQyIsImRlY2ltYWxzIjo2LCJnYXNsZXNzIjp0cnVlfX0seyJzY2hlbWUiOiJleGFjdCIsIm5ldHdvcmsiOiJlaXAxNTU6MTk2IiwiYW1vdW50IjoiMTAwIiwiYXNzZXQiOiIweDc3OURlZDBjOWUxMDIyMjI1ZjhFMDYzMGIzNWE5YjU0YkU3MTM3MzYiLCJwYXlUbyI6IjB4OEExOTM4MzNCNWE3OGRCNTNFNzBlM2E0YTRmOWJiYjU5NzVGM0ZDMSIsIm1heFRpbWVvdXRTZWNvbmRzIjo2MCwiZXh0cmEiOnsibmFtZSI6IlVTRHQwIiwidmVyc2lvbiI6IjEiLCJmYWNpbGl0YXRvciI6Imh0dHBzOi8vd2ViMy5va3guY29tL2FwaS92Ni94NDAyIiwiZmFjaWxpdGF0b3JOYW1lIjoiT0tYIiwic3ltYm9sIjoiVVNEdDAiLCJkZWNpbWFscyI6NiwiZ2FzbGVzcyI6dHJ1ZX19LHsic2NoZW1lIjoidXB0byIsIm5ldHdvcmsiOiJlaXAxNTU6ODQ1MyIsImFtb3VudCI6IjEwMDAwIiwiYXNzZXQiOiIweDgzMzU4OWZDRDZlRGI2RTA4ZjRjN0MzMkQ0ZjcxYjU0YmRBMDI5MTMiLCJwYXlUbyI6IjB4OEExOTM4MzNCNWE3OGRCNTNFNzBlM2E0YTRmOWJiYjU5NzVGM0ZDMSIsIm1heFRpbWVvdXRTZWNvbmRzIjo2MCwiZXh0cmEiOnsibmFtZSI6IlVTRCBDb2luIiwidmVyc2lvbiI6IjIiLCJhc3NldFRyYW5zZmVyTWV0aG9kIjoicGVybWl0MiIsImZhY2lsaXRhdG9yIjoiaHR0cHM6Ly9mYWNpbGl0YXRvci5wYXlhaS5uZXR3b3JrIiwiZmFjaWxpdGF0b3JOYW1lIjoiUGF5QUkiLCJzeW1ib2wiOiJVU0RDIiwiZGVjaW1hbHMiOjYsInVuaXQiOiJ0b2tlbiIsInVuaXRQcmljZSI6IjEwMCJ9fV0sImV4dGVuc2lvbnMiOnsiYmF6YWFyIjp7ImluZm8iOnsiaW5wdXQiOnsidHlwZSI6Imh0dHAiLCJtZXRob2QiOiJQT1NUIiwiYm9keVR5cGUiOiJqc29uIiwiYm9keSI6eyJtb2RlbCI6InN0YWNjcy9Rd2VuMy41LTlCLUFibGl0LVF3ZW5jb2luLUdHVUYiLCJtZXNzYWdlcyI6W3sicm9sZSI6InVzZXIiLCJjb250ZW50IjoiSGVsbG8ifV0sIm1heF90b2tlbnMiOjUxMn19LCJvdXRwdXQiOnsidHlwZSI6Impzb24iLCJleGFtcGxlIjp7ImlkIjoiY2hhdGNtcGwtYWljaGF0LTEiLCJvYmplY3QiOiJjaGF0LmNvbXBsZXRpb24iLCJjaG9pY2VzIjpbeyJpbmRleCI6MCwibWVzc2FnZSI6eyJyb2xlIjoiYXNzaXN0YW50IiwiY29udGVudCI6IkhlbGxvIn0sImZpbmlzaF9yZWFzb24iOiJzdG9wIn1dfX19LCJzY2hlbWEiOnsiJHNjaGVtYSI6Imh0dHBzOi8vanNvbi1zY2hlbWEub3JnL2RyYWZ0LzIwMjAtMTIvc2NoZW1hIiwidHlwZSI6Im9iamVjdCIsInByb3BlcnRpZXMiOnsiaW5wdXQiOnsidHlwZSI6Im9iamVjdCIsInByb3BlcnRpZXMiOnsidHlwZSI6eyJ0eXBlIjoic3RyaW5nIiwiY29uc3QiOiJodHRwIn0sIm1ldGhvZCI6eyJ0eXBlIjoic3RyaW5nIiwiZW51bSI6WyJQT1NUIl19LCJib2R5VHlwZSI6eyJ0eXBlIjoic3RyaW5nIiwiZW51bSI6WyJqc29uIl19LCJib2R5Ijp7InR5cGUiOiJvYmplY3QiLCJwcm9wZXJ0aWVzIjp7Im1vZGVsIjp7InR5cGUiOiJzdHJpbmcifSwibWVzc2FnZXMiOnsidHlwZSI6ImFycmF5In0sIm1heF90b2tlbnMiOnsidHlwZSI6ImludGVnZXIiLCJtaW5pbXVtIjoxLCJtYXhpbXVtIjo0MDk2fX0sImFkZGl0aW9uYWxQcm9wZXJ0aWVzIjp0cnVlfX0sInJlcXVpcmVkIjpbInR5cGUiLCJtZXRob2QiLCJib2R5VHlwZSIsImJvZHkiXSwiYWRkaXRpb25hbFByb3BlcnRpZXMiOmZhbHNlfSwib3V0cHV0Ijp7InR5cGUiOiJvYmplY3QiLCJwcm9wZXJ0aWVzIjp7InR5cGUiOnsidHlwZSI6InN0cmluZyIsImNvbnN0IjoianNvbiJ9LCJleGFtcGxlIjp7InR5cGUiOiJvYmplY3QifX0sInJlcXVpcmVkIjpbInR5cGUiXX19LCJyZXF1aXJlZCI6WyJpbnB1dCJdfX0sInNpZ24taW4td2l0aC14Ijp7ImluZm8iOnsiZG9tYWluIjoiYWljaGF0LmZ5aSIsInVyaSI6Imh0dHBzOi8vYWljaGF0LmZ5aS92MS9jaGF0L2NvbXBsZXRpb25zIiwidmVyc2lvbiI6IjEiLCJzdGF0ZW1lbnQiOiJTaWduIGluIHRvIHJldXNlIGFpY2hhdC5meWkgaW5mZXJlbmNlIHNlc3Npb24ifSwic3VwcG9ydGVkQ2hhaW5zIjpbeyJjaGFpbklkIjoic29sYW5hOjVleWt0NFVzRnY4UDhOSmRUUkVwWTF2enFLcVpLdmRwIiwidHlwZSI6ImVkMjU1MTkifSx7ImNoYWluSWQiOiJlaXAxNTU6ODQ1MyIsInR5cGUiOiJlaXAxOTEifSx7ImNoYWluSWQiOiJlaXAxNTU6MTk2IiwidHlwZSI6ImVpcDE5MSJ9XX0sInBheW1lbnQtaWRlbnRpZmllciI6eyJpbmZvIjp7InJlcXVpcmVkIjpmYWxzZX0sInNjaGVtYSI6eyIkc2NoZW1hIjoiaHR0cHM6Ly9qc29uLXNjaGVtYS5vcmcvZHJhZnQvMjAyMC0xMi9zY2hlbWEiLCJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJyZXF1aXJlZCI6eyJ0eXBlIjoiYm9vbGVhbiJ9LCJpZCI6eyJ0eXBlIjoic3RyaW5nIiwibWluTGVuZ3RoIjoxNiwibWF4TGVuZ3RoIjoxMjgsInBhdHRlcm4iOiJeW2EtekEtWjAtOV8tXSskIn19LCJyZXF1aXJlZCI6WyJyZXF1aXJlZCJdfX0sIm9mZmVyLXJlY2VpcHQiOnsiaW5mbyI6eyJvZmZlcnMiOltdLCJpc3N1ZXIiOiJkaWQ6d2ViOmFpY2hhdC5meWkja2V5LTEiLCJzdXBwb3J0ZWRGb3JtYXRzIjpbImp3cyJdfSwic2NoZW1hIjp7IiRzY2hlbWEiOiJodHRwczovL2pzb24tc2NoZW1hLm9yZy9kcmFmdC8yMDIwLTEyL3NjaGVtYSIsInR5cGUiOiJvYmplY3QiLCJwcm9wZXJ0aWVzIjp7Im9mZmVycyI6eyJ0eXBlIjoiYXJyYXkiLCJpdGVtcyI6eyJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJmb3JtYXQiOnsidHlwZSI6InN0cmluZyJ9LCJhY2NlcHRJbmRleCI6eyJ0eXBlIjoiaW50ZWdlciJ9LCJzaWduYXR1cmUiOnsidHlwZSI6InN0cmluZyJ9fSwicmVxdWlyZWQiOlsiZm9ybWF0Iiwic2lnbmF0dXJlIl19fX0sInJlcXVpcmVkIjpbIm9mZmVycyJdfX19fQ==", "/v1/messages": "eyJ4NDAyVmVyc2lvbiI6MiwiZXJyb3IiOiJQYXltZW50IFJlcXVpcmVkOiAkMC4wMDAxIFVTREMvVVNEdDAgdmlhIHg0MDIgdjIgKFNvbGFuYS9CYXNlL1ggTGF5ZXIpIGluIFBBWU1FTlQtU0lHTkFUVVJFIGhlYWRlciwgSG9sb3NvbCBwcmVwYWlkIGtleSAoQXV0aG9yaXphdGlvbjogQmVhcmVyIGhzXzxrZXk+LCBodHRwczovL2FpY2hhdC5meWkvcHJpY2luZyksIG9yIGZyZWUgdGllciB2aWEgWC1Rd2VuY29pbi1Xb3JrIG1pY3JvLVBvVyIsInJlc291cmNlIjp7InVybCI6Imh0dHBzOi8vYWljaGF0LmZ5aS92MS9tZXNzYWdlcyIsInNlcnZpY2VOYW1lIjoiYWljaGF0LmZ5aSBBSSBHYXRld2F5IiwiZGVzY3JpcHRpb24iOiJBbnRocm9waWMgTWVzc2FnZXMgQVBJIG9uIHN0YWNjcy8qIG1vZGVscyAoJDAuMDAwMSBVU0RDL1VTRHQwIHZpYSB4NDAyIHYyLCBIb2xvc29sIHByZXBhaWQga2V5LCBvciBmcmVlIG1pY3JvLVBvVykuIiwibWltZVR5cGUiOiJhcHBsaWNhdGlvbi9qc29uIiwidGFncyI6WyJhaSIsImxsbSIsImFudGhyb3BpYyIsInZpc2lvbiIsIng0MDIiXX0sImFjY2VwdHMiOlt7InNjaGVtZSI6ImV4YWN0IiwibmV0d29yayI6InNvbGFuYTo1ZXlrdDRVc0Z2OFA4TkpkVFJFcFkxdnpxS3FaS3ZkcCIsImFtb3VudCI6IjEwMCIsImFzc2V0IjoiRVBqRldkZDVBdWZxU1NxZU0ycU4xeHp5YmFwQzhHNHdFR0drWnd5VER0MXYiLCJwYXlUbyI6IkVpbWd6aXlQY2RwUGVRQXJQZEFmMUZCTGg4RzRNdHc4cGF5V2RFYVhuN2N2IiwibWF4VGltZW91dFNlY29uZHMiOjYwLCJleHRyYSI6eyJmZWVQYXllciI6IkNqTkZUanZCaGJKSmQyQjVlUFBNSFJMeDFFTFpwYThkd1FnR0w3MjdlS3d3IiwiZmFjaWxpdGF0b3IiOiJodHRwczovL2ZhY2lsaXRhdG9yLnBheWFpLm5ldHdvcmsiLCJmYWNpbGl0YXRvck5hbWUiOiJQYXlBSSIsInBheVRvQXRhIjoiR3BiZFMzZ2M3Yzc4dTlHZFllaFVpU25UUUVvRjUyd3NkWHJwWFRXYTJkWEsiLCJzeW1ib2wiOiJVU0RDIiwiZGVjaW1hbHMiOjYsImdhc2xlc3MiOnRydWUsImdhc0Nvc3RTb2wiOjB9fSx7InNjaGVtZSI6ImV4YWN0IiwibmV0d29yayI6ImVpcDE1NTo4NDUzIiwiYW1vdW50IjoiMTAwIiwiYXNzZXQiOiIweDgzMzU4OWZDRDZlRGI2RTA4ZjRjN0MzMkQ0ZjcxYjU0YmRBMDI5MTMiLCJwYXlUbyI6IjB4OEExOTM4MzNCNWE3OGRCNTNFNzBlM2E0YTRmOWJiYjU5NzVGM0ZDMSIsIm1heFRpbWVvdXRTZWNvbmRzIjo2MCwiZXh0cmEiOnsibmFtZSI6IlVTRCBDb2luIiwidmVyc2lvbiI6IjIiLCJmYWNpbGl0YXRvciI6Imh0dHBzOi8vZmFjaWxpdGF0b3IucGF5YWkubmV0d29yayIsImZhY2lsaXRhdG9yTmFtZSI6IlBheUFJIiwic3ltYm9sIjoiVVNEQyIsImRlY2ltYWxzIjo2LCJnYXNsZXNzIjp0cnVlfX0seyJzY2hlbWUiOiJleGFjdCIsIm5ldHdvcmsiOiJlaXAxNTU6MTk2IiwiYW1vdW50IjoiMTAwIiwiYXNzZXQiOiIweDc3OURlZDBjOWUxMDIyMjI1ZjhFMDYzMGIzNWE5YjU0YkU3MTM3MzYiLCJwYXlUbyI6IjB4OEExOTM4MzNCNWE3OGRCNTNFNzBlM2E0YTRmOWJiYjU5NzVGM0ZDMSIsIm1heFRpbWVvdXRTZWNvbmRzIjo2MCwiZXh0cmEiOnsibmFtZSI6IlVTRHQwIiwidmVyc2lvbiI6IjEiLCJmYWNpbGl0YXRvciI6Imh0dHBzOi8vd2ViMy5va3guY29tL2FwaS92Ni94NDAyIiwiZmFjaWxpdGF0b3JOYW1lIjoiT0tYIiwic3ltYm9sIjoiVVNEdDAiLCJkZWNpbWFscyI6NiwiZ2FzbGVzcyI6dHJ1ZX19LHsic2NoZW1lIjoidXB0byIsIm5ldHdvcmsiOiJlaXAxNTU6ODQ1MyIsImFtb3VudCI6IjEwMDAwIiwiYXNzZXQiOiIweDgzMzU4OWZDRDZlRGI2RTA4ZjRjN0MzMkQ0ZjcxYjU0YmRBMDI5MTMiLCJwYXlUbyI6IjB4OEExOTM4MzNCNWE3OGRCNTNFNzBlM2E0YTRmOWJiYjU5NzVGM0ZDMSIsIm1heFRpbWVvdXRTZWNvbmRzIjo2MCwiZXh0cmEiOnsibmFtZSI6IlVTRCBDb2luIiwidmVyc2lvbiI6IjIiLCJhc3NldFRyYW5zZmVyTWV0aG9kIjoicGVybWl0MiIsImZhY2lsaXRhdG9yIjoiaHR0cHM6Ly9mYWNpbGl0YXRvci5wYXlhaS5uZXR3b3JrIiwiZmFjaWxpdGF0b3JOYW1lIjoiUGF5QUkiLCJzeW1ib2wiOiJVU0RDIiwiZGVjaW1hbHMiOjYsInVuaXQiOiJ0b2tlbiIsInVuaXRQcmljZSI6IjEwMCJ9fV0sImV4dGVuc2lvbnMiOnsiYmF6YWFyIjp7ImluZm8iOnsiaW5wdXQiOnsidHlwZSI6Imh0dHAiLCJtZXRob2QiOiJQT1NUIiwiYm9keVR5cGUiOiJqc29uIiwiYm9keSI6eyJtb2RlbCI6ImNsYXVkZS0zLTUtc29ubmV0LTIwMjQxMDIyIiwibWF4X3Rva2VucyI6NTEyLCJtZXNzYWdlcyI6W3sicm9sZSI6InVzZXIiLCJjb250ZW50IjoiSGVsbG8ifV19fSwib3V0cHV0Ijp7InR5cGUiOiJqc29uIiwiZXhhbXBsZSI6eyJpZCI6ImNoYXRjbXBsLWFpY2hhdC0xIiwib2JqZWN0IjoiY2hhdC5jb21wbGV0aW9uIiwiY2hvaWNlcyI6W3siaW5kZXgiOjAsIm1lc3NhZ2UiOnsicm9sZSI6ImFzc2lzdGFudCIsImNvbnRlbnQiOiJIZWxsbyJ9LCJmaW5pc2hfcmVhc29uIjoic3RvcCJ9XX19fSwic2NoZW1hIjp7IiRzY2hlbWEiOiJodHRwczovL2pzb24tc2NoZW1hLm9yZy9kcmFmdC8yMDIwLTEyL3NjaGVtYSIsInR5cGUiOiJvYmplY3QiLCJwcm9wZXJ0aWVzIjp7ImlucHV0Ijp7InR5cGUiOiJvYmplY3QiLCJwcm9wZXJ0aWVzIjp7InR5cGUiOnsidHlwZSI6InN0cmluZyIsImNvbnN0IjoiaHR0cCJ9LCJtZXRob2QiOnsidHlwZSI6InN0cmluZyIsImVudW0iOlsiUE9TVCJdfSwiYm9keVR5cGUiOnsidHlwZSI6InN0cmluZyIsImVudW0iOlsianNvbiJdfSwiYm9keSI6eyJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJtb2RlbCI6eyJ0eXBlIjoic3RyaW5nIn0sIm1heF90b2tlbnMiOnsidHlwZSI6ImludGVnZXIiLCJtaW5pbXVtIjoxLCJtYXhpbXVtIjo0MDk2fSwibWVzc2FnZXMiOnsidHlwZSI6ImFycmF5In0sInN5c3RlbSI6eyJ0eXBlIjoic3RyaW5nIn0sInN0cmVhbSI6eyJ0eXBlIjoiYm9vbGVhbiJ9fSwiYWRkaXRpb25hbFByb3BlcnRpZXMiOnRydWV9fSwicmVxdWlyZWQiOlsidHlwZSIsIm1ldGhvZCIsImJvZHlUeXBlIiwiYm9keSJdLCJhZGRpdGlvbmFsUHJvcGVydGllcyI6ZmFsc2V9LCJvdXRwdXQiOnsidHlwZSI6Im9iamVjdCIsInByb3BlcnRpZXMiOnsidHlwZSI6eyJ0eXBlIjoic3RyaW5nIiwiY29uc3QiOiJqc29uIn0sImV4YW1wbGUiOnsidHlwZSI6Im9iamVjdCJ9fSwicmVxdWlyZWQiOlsidHlwZSJdfX0sInJlcXVpcmVkIjpbImlucHV0Il19fSwic2lnbi1pbi13aXRoLXgiOnsiaW5mbyI6eyJkb21haW4iOiJhaWNoYXQuZnlpIiwidXJpIjoiaHR0cHM6Ly9haWNoYXQuZnlpL3YxL21lc3NhZ2VzIiwidmVyc2lvbiI6IjEiLCJzdGF0ZW1lbnQiOiJTaWduIGluIHRvIHJldXNlIGFpY2hhdC5meWkgaW5mZXJlbmNlIHNlc3Npb24ifSwic3VwcG9ydGVkQ2hhaW5zIjpbeyJjaGFpbklkIjoic29sYW5hOjVleWt0NFVzRnY4UDhOSmRUUkVwWTF2enFLcVpLdmRwIiwidHlwZSI6ImVkMjU1MTkifSx7ImNoYWluSWQiOiJlaXAxNTU6ODQ1MyIsInR5cGUiOiJlaXAxOTEifSx7ImNoYWluSWQiOiJlaXAxNTU6MTk2IiwidHlwZSI6ImVpcDE5MSJ9XX0sInBheW1lbnQtaWRlbnRpZmllciI6eyJpbmZvIjp7InJlcXVpcmVkIjpmYWxzZX0sInNjaGVtYSI6eyIkc2NoZW1hIjoiaHR0cHM6Ly9qc29uLXNjaGVtYS5vcmcvZHJhZnQvMjAyMC0xMi9zY2hlbWEiLCJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJyZXF1aXJlZCI6eyJ0eXBlIjoiYm9vbGVhbiJ9LCJpZCI6eyJ0eXBlIjoic3RyaW5nIiwibWluTGVuZ3RoIjoxNiwibWF4TGVuZ3RoIjoxMjgsInBhdHRlcm4iOiJeW2EtekEtWjAtOV8tXSskIn19LCJyZXF1aXJlZCI6WyJyZXF1aXJlZCJdfX0sIm9mZmVyLXJlY2VpcHQiOnsiaW5mbyI6eyJvZmZlcnMiOltdLCJpc3N1ZXIiOiJkaWQ6d2ViOmFpY2hhdC5meWkja2V5LTEiLCJzdXBwb3J0ZWRGb3JtYXRzIjpbImp3cyJdfSwic2NoZW1hIjp7IiRzY2hlbWEiOiJodHRwczovL2pzb24tc2NoZW1hLm9yZy9kcmFmdC8yMDIwLTEyL3NjaGVtYSIsInR5cGUiOiJvYmplY3QiLCJwcm9wZXJ0aWVzIjp7Im9mZmVycyI6eyJ0eXBlIjoiYXJyYXkiLCJpdGVtcyI6eyJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJmb3JtYXQiOnsidHlwZSI6InN0cmluZyJ9LCJhY2NlcHRJbmRleCI6eyJ0eXBlIjoiaW50ZWdlciJ9LCJzaWduYXR1cmUiOnsidHlwZSI6InN0cmluZyJ9fSwicmVxdWlyZWQiOlsiZm9ybWF0Iiwic2lnbmF0dXJlIl19fX0sInJlcXVpcmVkIjpbIm9mZmVycyJdfX19fQ==", "/v1/responses": "eyJ4NDAyVmVyc2lvbiI6MiwiZXJyb3IiOiJQYXltZW50IFJlcXVpcmVkOiAkMC4wMDAxIFVTREMvVVNEdDAgdmlhIHg0MDIgdjIgKFNvbGFuYS9CYXNlL1ggTGF5ZXIpIGluIFBBWU1FTlQtU0lHTkFUVVJFIGhlYWRlciwgSG9sb3NvbCBwcmVwYWlkIGtleSAoQXV0aG9yaXphdGlvbjogQmVhcmVyIGhzXzxrZXk+LCBodHRwczovL2FpY2hhdC5meWkvcHJpY2luZyksIG9yIGZyZWUgdGllciB2aWEgWC1Rd2VuY29pbi1Xb3JrIG1pY3JvLVBvVyIsInJlc291cmNlIjp7InVybCI6Imh0dHBzOi8vYWljaGF0LmZ5aS92MS9yZXNwb25zZXMiLCJzZXJ2aWNlTmFtZSI6ImFpY2hhdC5meWkgQUkgR2F0ZXdheSIsImRlc2NyaXB0aW9uIjoiT3BlbkFJIFJlc3BvbnNlcyBBUEkgb24gc3RhY2NzLyogbW9kZWxzICgkMC4wMDAxIFVTREMvVVNEdDAgdmlhIHg0MDIgdjIsIEhvbG9zb2wgcHJlcGFpZCBrZXksIG9yIGZyZWUgbWljcm8tUG9XKS4iLCJtaW1lVHlwZSI6ImFwcGxpY2F0aW9uL2pzb24iLCJ0YWdzIjpbImFpIiwibGxtIiwicmVzcG9uc2VzIiwidmlzaW9uIiwieDQwMiJdfSwiYWNjZXB0cyI6W3sic2NoZW1lIjoiZXhhY3QiLCJuZXR3b3JrIjoic29sYW5hOjVleWt0NFVzRnY4UDhOSmRUUkVwWTF2enFLcVpLdmRwIiwiYW1vdW50IjoiMTAwIiwiYXNzZXQiOiJFUGpGV2RkNUF1ZnFTU3FlTTJxTjF4enliYXBDOEc0d0VHR2tad3lURHQxdiIsInBheVRvIjoiRWltZ3ppeVBjZHBQZVFBclBkQWYxRkJMaDhHNE10dzhwYXlXZEVhWG43Y3YiLCJtYXhUaW1lb3V0U2Vjb25kcyI6NjAsImV4dHJhIjp7ImZlZVBheWVyIjoiQ2pORlRqdkJoYkpKZDJCNWVQUE1IUkx4MUVMWnBhOGR3UWdHTDcyN2VLd3ciLCJmYWNpbGl0YXRvciI6Imh0dHBzOi8vZmFjaWxpdGF0b3IucGF5YWkubmV0d29yayIsImZhY2lsaXRhdG9yTmFtZSI6IlBheUFJIiwicGF5VG9BdGEiOiJHcGJkUzNnYzdjNzh1OUdkWWVoVWlTblRRRW9GNTJ3c2RYcnBYVFdhMmRYSyIsInN5bWJvbCI6IlVTREMiLCJkZWNpbWFscyI6NiwiZ2FzbGVzcyI6dHJ1ZSwiZ2FzQ29zdFNvbCI6MH19LHsic2NoZW1lIjoiZXhhY3QiLCJuZXR3b3JrIjoiZWlwMTU1Ojg0NTMiLCJhbW91bnQiOiIxMDAiLCJhc3NldCI6IjB4ODMzNTg5ZkNENmVEYjZFMDhmNGM3QzMyRDRmNzFiNTRiZEEwMjkxMyIsInBheVRvIjoiMHg4QTE5MzgzM0I1YTc4ZEI1M0U3MGUzYTRhNGY5YmJiNTk3NUYzRkMxIiwibWF4VGltZW91dFNlY29uZHMiOjYwLCJleHRyYSI6eyJuYW1lIjoiVVNEIENvaW4iLCJ2ZXJzaW9uIjoiMiIsImZhY2lsaXRhdG9yIjoiaHR0cHM6Ly9mYWNpbGl0YXRvci5wYXlhaS5uZXR3b3JrIiwiZmFjaWxpdGF0b3JOYW1lIjoiUGF5QUkiLCJzeW1ib2wiOiJVU0RDIiwiZGVjaW1hbHMiOjYsImdhc2xlc3MiOnRydWV9fSx7InNjaGVtZSI6ImV4YWN0IiwibmV0d29yayI6ImVpcDE1NToxOTYiLCJhbW91bnQiOiIxMDAiLCJhc3NldCI6IjB4Nzc5RGVkMGM5ZTEwMjIyMjVmOEUwNjMwYjM1YTliNTRiRTcxMzczNiIsInBheVRvIjoiMHg4QTE5MzgzM0I1YTc4ZEI1M0U3MGUzYTRhNGY5YmJiNTk3NUYzRkMxIiwibWF4VGltZW91dFNlY29uZHMiOjYwLCJleHRyYSI6eyJuYW1lIjoiVVNEdDAiLCJ2ZXJzaW9uIjoiMSIsImZhY2lsaXRhdG9yIjoiaHR0cHM6Ly93ZWIzLm9reC5jb20vYXBpL3Y2L3g0MDIiLCJmYWNpbGl0YXRvck5hbWUiOiJPS1giLCJzeW1ib2wiOiJVU0R0MCIsImRlY2ltYWxzIjo2LCJnYXNsZXNzIjp0cnVlfX0seyJzY2hlbWUiOiJ1cHRvIiwibmV0d29yayI6ImVpcDE1NTo4NDUzIiwiYW1vdW50IjoiMTAwMDAiLCJhc3NldCI6IjB4ODMzNTg5ZkNENmVEYjZFMDhmNGM3QzMyRDRmNzFiNTRiZEEwMjkxMyIsInBheVRvIjoiMHg4QTE5MzgzM0I1YTc4ZEI1M0U3MGUzYTRhNGY5YmJiNTk3NUYzRkMxIiwibWF4VGltZW91dFNlY29uZHMiOjYwLCJleHRyYSI6eyJuYW1lIjoiVVNEIENvaW4iLCJ2ZXJzaW9uIjoiMiIsImFzc2V0VHJhbnNmZXJNZXRob2QiOiJwZXJtaXQyIiwiZmFjaWxpdGF0b3IiOiJodHRwczovL2ZhY2lsaXRhdG9yLnBheWFpLm5ldHdvcmsiLCJmYWNpbGl0YXRvck5hbWUiOiJQYXlBSSIsInN5bWJvbCI6IlVTREMiLCJkZWNpbWFscyI6NiwidW5pdCI6InRva2VuIiwidW5pdFByaWNlIjoiMTAwIn19XSwiZXh0ZW5zaW9ucyI6eyJiYXphYXIiOnsiaW5mbyI6eyJpbnB1dCI6eyJ0eXBlIjoiaHR0cCIsIm1ldGhvZCI6IlBPU1QiLCJib2R5VHlwZSI6Impzb24iLCJib2R5Ijp7Im1vZGVsIjoiYXV0byIsImlucHV0IjoiSGVsbG8iLCJtYXhfb3V0cHV0X3Rva2VucyI6NTEyfX0sIm91dHB1dCI6eyJ0eXBlIjoianNvbiIsImV4YW1wbGUiOnsiaWQiOiJjaGF0Y21wbC1haWNoYXQtMSIsIm9iamVjdCI6ImNoYXQuY29tcGxldGlvbiIsImNob2ljZXMiOlt7ImluZGV4IjowLCJtZXNzYWdlIjp7InJvbGUiOiJhc3Npc3RhbnQiLCJjb250ZW50IjoiSGVsbG8ifSwiZmluaXNoX3JlYXNvbiI6InN0b3AifV19fX0sInNjaGVtYSI6eyIkc2NoZW1hIjoiaHR0cHM6Ly9qc29uLXNjaGVtYS5vcmcvZHJhZnQvMjAyMC0xMi9zY2hlbWEiLCJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJpbnB1dCI6eyJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJ0eXBlIjp7InR5cGUiOiJzdHJpbmciLCJjb25zdCI6Imh0dHAifSwibWV0aG9kIjp7InR5cGUiOiJzdHJpbmciLCJlbnVtIjpbIlBPU1QiXX0sImJvZHlUeXBlIjp7InR5cGUiOiJzdHJpbmciLCJlbnVtIjpbImpzb24iXX0sImJvZHkiOnsidHlwZSI6Im9iamVjdCIsInByb3BlcnRpZXMiOnsibW9kZWwiOnsidHlwZSI6InN0cmluZyJ9LCJpbnB1dCI6eyJ0eXBlIjoic3RyaW5nIn0sIm1heF9vdXRwdXRfdG9rZW5zIjp7InR5cGUiOiJpbnRlZ2VyIiwibWluaW11bSI6MSwibWF4aW11bSI6NDA5Nn0sInN0cmVhbSI6eyJ0eXBlIjoiYm9vbGVhbiJ9fSwiYWRkaXRpb25hbFByb3BlcnRpZXMiOnRydWV9fSwicmVxdWlyZWQiOlsidHlwZSIsIm1ldGhvZCIsImJvZHlUeXBlIiwiYm9keSJdLCJhZGRpdGlvbmFsUHJvcGVydGllcyI6ZmFsc2V9LCJvdXRwdXQiOnsidHlwZSI6Im9iamVjdCIsInByb3BlcnRpZXMiOnsidHlwZSI6eyJ0eXBlIjoic3RyaW5nIiwiY29uc3QiOiJqc29uIn0sImV4YW1wbGUiOnsidHlwZSI6Im9iamVjdCJ9fSwicmVxdWlyZWQiOlsidHlwZSJdfX0sInJlcXVpcmVkIjpbImlucHV0Il19fSwic2lnbi1pbi13aXRoLXgiOnsiaW5mbyI6eyJkb21haW4iOiJhaWNoYXQuZnlpIiwidXJpIjoiaHR0cHM6Ly9haWNoYXQuZnlpL3YxL3Jlc3BvbnNlcyIsInZlcnNpb24iOiIxIiwic3RhdGVtZW50IjoiU2lnbiBpbiB0byByZXVzZSBhaWNoYXQuZnlpIGluZmVyZW5jZSBzZXNzaW9uIn0sInN1cHBvcnRlZENoYWlucyI6W3siY2hhaW5JZCI6InNvbGFuYTo1ZXlrdDRVc0Z2OFA4TkpkVFJFcFkxdnpxS3FaS3ZkcCIsInR5cGUiOiJlZDI1NTE5In0seyJjaGFpbklkIjoiZWlwMTU1Ojg0NTMiLCJ0eXBlIjoiZWlwMTkxIn0seyJjaGFpbklkIjoiZWlwMTU1OjE5NiIsInR5cGUiOiJlaXAxOTEifV19LCJwYXltZW50LWlkZW50aWZpZXIiOnsiaW5mbyI6eyJyZXF1aXJlZCI6ZmFsc2V9LCJzY2hlbWEiOnsiJHNjaGVtYSI6Imh0dHBzOi8vanNvbi1zY2hlbWEub3JnL2RyYWZ0LzIwMjAtMTIvc2NoZW1hIiwidHlwZSI6Im9iamVjdCIsInByb3BlcnRpZXMiOnsicmVxdWlyZWQiOnsidHlwZSI6ImJvb2xlYW4ifSwiaWQiOnsidHlwZSI6InN0cmluZyIsIm1pbkxlbmd0aCI6MTYsIm1heExlbmd0aCI6MTI4LCJwYXR0ZXJuIjoiXlthLXpBLVowLTlfLV0rJCJ9fSwicmVxdWlyZWQiOlsicmVxdWlyZWQiXX19LCJvZmZlci1yZWNlaXB0Ijp7ImluZm8iOnsib2ZmZXJzIjpbXSwiaXNzdWVyIjoiZGlkOndlYjphaWNoYXQuZnlpI2tleS0xIiwic3VwcG9ydGVkRm9ybWF0cyI6WyJqd3MiXX0sInNjaGVtYSI6eyIkc2NoZW1hIjoiaHR0cHM6Ly9qc29uLXNjaGVtYS5vcmcvZHJhZnQvMjAyMC0xMi9zY2hlbWEiLCJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJvZmZlcnMiOnsidHlwZSI6ImFycmF5IiwiaXRlbXMiOnsidHlwZSI6Im9iamVjdCIsInByb3BlcnRpZXMiOnsiZm9ybWF0Ijp7InR5cGUiOiJzdHJpbmcifSwiYWNjZXB0SW5kZXgiOnsidHlwZSI6ImludGVnZXIifSwic2lnbmF0dXJlIjp7InR5cGUiOiJzdHJpbmcifX0sInJlcXVpcmVkIjpbImZvcm1hdCIsInNpZ25hdHVyZSJdfX19LCJyZXF1aXJlZCI6WyJvZmZlcnMiXX19fX0=", "/openrouter/v1/chat/completions": "eyJ4NDAyVmVyc2lvbiI6MiwiZXJyb3IiOiJQYXltZW50IFJlcXVpcmVkOiAkMC4wMDAxIFVTREMvVVNEdDAgdmlhIHg0MDIgdjIgKFNvbGFuYS9CYXNlL1ggTGF5ZXIpIGluIFBBWU1FTlQtU0lHTkFUVVJFIGhlYWRlciwgSG9sb3NvbCBwcmVwYWlkIGtleSAoQXV0aG9yaXphdGlvbjogQmVhcmVyIGhzXzxrZXk+LCBodHRwczovL2FpY2hhdC5meWkvcHJpY2luZyksIG9yIGZyZWUgdGllciB2aWEgWC1Rd2VuY29pbi1Xb3JrIG1pY3JvLVBvVyIsInJlc291cmNlIjp7InVybCI6Imh0dHBzOi8vYWljaGF0LmZ5aS9vcGVucm91dGVyL3YxL2NoYXQvY29tcGxldGlvbnMiLCJzZXJ2aWNlTmFtZSI6ImFpY2hhdC5meWkgQUkgR2F0ZXdheSIsImRlc2NyaXB0aW9uIjoiT3BlblJvdXRlci1jb21wYXRpYmxlIGNoYXQgY29tcGxldGlvbiBvbiBzdGFjY3MvKiBtb2RlbHMgKCQwLjAwMDEgVVNEQy9VU0R0MCB2aWEgeDQwMiB2MiwgSG9sb3NvbCBwcmVwYWlkIGtleSwgb3IgZnJlZSBtaWNyby1Qb1cpLiIsIm1pbWVUeXBlIjoiYXBwbGljYXRpb24vanNvbiIsInRhZ3MiOlsiYWkiLCJsbG0iLCJvcGVucm91dGVyIiwidmlzaW9uIiwieDQwMiJdfSwiYWNjZXB0cyI6W3sic2NoZW1lIjoiZXhhY3QiLCJuZXR3b3JrIjoic29sYW5hOjVleWt0NFVzRnY4UDhOSmRUUkVwWTF2enFLcVpLdmRwIiwiYW1vdW50IjoiMTAwIiwiYXNzZXQiOiJFUGpGV2RkNUF1ZnFTU3FlTTJxTjF4enliYXBDOEc0d0VHR2tad3lURHQxdiIsInBheVRvIjoiRWltZ3ppeVBjZHBQZVFBclBkQWYxRkJMaDhHNE10dzhwYXlXZEVhWG43Y3YiLCJtYXhUaW1lb3V0U2Vjb25kcyI6NjAsImV4dHJhIjp7ImZlZVBheWVyIjoiQ2pORlRqdkJoYkpKZDJCNWVQUE1IUkx4MUVMWnBhOGR3UWdHTDcyN2VLd3ciLCJmYWNpbGl0YXRvciI6Imh0dHBzOi8vZmFjaWxpdGF0b3IucGF5YWkubmV0d29yayIsImZhY2lsaXRhdG9yTmFtZSI6IlBheUFJIiwicGF5VG9BdGEiOiJHcGJkUzNnYzdjNzh1OUdkWWVoVWlTblRRRW9GNTJ3c2RYcnBYVFdhMmRYSyIsInN5bWJvbCI6IlVTREMiLCJkZWNpbWFscyI6NiwiZ2FzbGVzcyI6dHJ1ZSwiZ2FzQ29zdFNvbCI6MH19LHsic2NoZW1lIjoiZXhhY3QiLCJuZXR3b3JrIjoiZWlwMTU1Ojg0NTMiLCJhbW91bnQiOiIxMDAiLCJhc3NldCI6IjB4ODMzNTg5ZkNENmVEYjZFMDhmNGM3QzMyRDRmNzFiNTRiZEEwMjkxMyIsInBheVRvIjoiMHg4QTE5MzgzM0I1YTc4ZEI1M0U3MGUzYTRhNGY5YmJiNTk3NUYzRkMxIiwibWF4VGltZW91dFNlY29uZHMiOjYwLCJleHRyYSI6eyJuYW1lIjoiVVNEIENvaW4iLCJ2ZXJzaW9uIjoiMiIsImZhY2lsaXRhdG9yIjoiaHR0cHM6Ly9mYWNpbGl0YXRvci5wYXlhaS5uZXR3b3JrIiwiZmFjaWxpdGF0b3JOYW1lIjoiUGF5QUkiLCJzeW1ib2wiOiJVU0RDIiwiZGVjaW1hbHMiOjYsImdhc2xlc3MiOnRydWV9fSx7InNjaGVtZSI6ImV4YWN0IiwibmV0d29yayI6ImVpcDE1NToxOTYiLCJhbW91bnQiOiIxMDAiLCJhc3NldCI6IjB4Nzc5RGVkMGM5ZTEwMjIyMjVmOEUwNjMwYjM1YTliNTRiRTcxMzczNiIsInBheVRvIjoiMHg4QTE5MzgzM0I1YTc4ZEI1M0U3MGUzYTRhNGY5YmJiNTk3NUYzRkMxIiwibWF4VGltZW91dFNlY29uZHMiOjYwLCJleHRyYSI6eyJuYW1lIjoiVVNEdDAiLCJ2ZXJzaW9uIjoiMSIsImZhY2lsaXRhdG9yIjoiaHR0cHM6Ly93ZWIzLm9reC5jb20vYXBpL3Y2L3g0MDIiLCJmYWNpbGl0YXRvck5hbWUiOiJPS1giLCJzeW1ib2wiOiJVU0R0MCIsImRlY2ltYWxzIjo2LCJnYXNsZXNzIjp0cnVlfX0seyJzY2hlbWUiOiJ1cHRvIiwibmV0d29yayI6ImVpcDE1NTo4NDUzIiwiYW1vdW50IjoiMTAwMDAiLCJhc3NldCI6IjB4ODMzNTg5ZkNENmVEYjZFMDhmNGM3QzMyRDRmNzFiNTRiZEEwMjkxMyIsInBheVRvIjoiMHg4QTE5MzgzM0I1YTc4ZEI1M0U3MGUzYTRhNGY5YmJiNTk3NUYzRkMxIiwibWF4VGltZW91dFNlY29uZHMiOjYwLCJleHRyYSI6eyJuYW1lIjoiVVNEIENvaW4iLCJ2ZXJzaW9uIjoiMiIsImFzc2V0VHJhbnNmZXJNZXRob2QiOiJwZXJtaXQyIiwiZmFjaWxpdGF0b3IiOiJodHRwczovL2ZhY2lsaXRhdG9yLnBheWFpLm5ldHdvcmsiLCJmYWNpbGl0YXRvck5hbWUiOiJQYXlBSSIsInN5bWJvbCI6IlVTREMiLCJkZWNpbWFscyI6NiwidW5pdCI6InRva2VuIiwidW5pdFByaWNlIjoiMTAwIn19XSwiZXh0ZW5zaW9ucyI6eyJiYXphYXIiOnsiaW5mbyI6eyJpbnB1dCI6eyJ0eXBlIjoiaHR0cCIsIm1ldGhvZCI6IlBPU1QiLCJib2R5VHlwZSI6Impzb24iLCJib2R5Ijp7Im1vZGVsIjoic3RhY2NzL1F3ZW4zLjUtOUItQWJsaXQtUXdlbmNvaW4tR0dVRiIsIm1lc3NhZ2VzIjpbeyJyb2xlIjoidXNlciIsImNvbnRlbnQiOiJIZWxsbyJ9XSwibWF4X3Rva2VucyI6NTEyfX0sIm91dHB1dCI6eyJ0eXBlIjoianNvbiIsImV4YW1wbGUiOnsiaWQiOiJjaGF0Y21wbC1haWNoYXQtMSIsIm9iamVjdCI6ImNoYXQuY29tcGxldGlvbiIsImNob2ljZXMiOlt7ImluZGV4IjowLCJtZXNzYWdlIjp7InJvbGUiOiJhc3Npc3RhbnQiLCJjb250ZW50IjoiSGVsbG8ifSwiZmluaXNoX3JlYXNvbiI6InN0b3AifV19fX0sInNjaGVtYSI6eyIkc2NoZW1hIjoiaHR0cHM6Ly9qc29uLXNjaGVtYS5vcmcvZHJhZnQvMjAyMC0xMi9zY2hlbWEiLCJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJpbnB1dCI6eyJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJ0eXBlIjp7InR5cGUiOiJzdHJpbmciLCJjb25zdCI6Imh0dHAifSwibWV0aG9kIjp7InR5cGUiOiJzdHJpbmciLCJlbnVtIjpbIlBPU1QiXX0sImJvZHlUeXBlIjp7InR5cGUiOiJzdHJpbmciLCJlbnVtIjpbImpzb24iXX0sImJvZHkiOnsidHlwZSI6Im9iamVjdCIsInByb3BlcnRpZXMiOnsibW9kZWwiOnsidHlwZSI6InN0cmluZyJ9LCJtZXNzYWdlcyI6eyJ0eXBlIjoiYXJyYXkifSwibWF4X3Rva2VucyI6eyJ0eXBlIjoiaW50ZWdlciIsIm1pbmltdW0iOjEsIm1heGltdW0iOjQwOTZ9fSwiYWRkaXRpb25hbFByb3BlcnRpZXMiOnRydWV9fSwicmVxdWlyZWQiOlsidHlwZSIsIm1ldGhvZCIsImJvZHlUeXBlIiwiYm9keSJdLCJhZGRpdGlvbmFsUHJvcGVydGllcyI6ZmFsc2V9LCJvdXRwdXQiOnsidHlwZSI6Im9iamVjdCIsInByb3BlcnRpZXMiOnsidHlwZSI6eyJ0eXBlIjoic3RyaW5nIiwiY29uc3QiOiJqc29uIn0sImV4YW1wbGUiOnsidHlwZSI6Im9iamVjdCJ9fSwicmVxdWlyZWQiOlsidHlwZSJdfX0sInJlcXVpcmVkIjpbImlucHV0Il19fSwic2lnbi1pbi13aXRoLXgiOnsiaW5mbyI6eyJkb21haW4iOiJhaWNoYXQuZnlpIiwidXJpIjoiaHR0cHM6Ly9haWNoYXQuZnlpL29wZW5yb3V0ZXIvdjEvY2hhdC9jb21wbGV0aW9ucyIsInZlcnNpb24iOiIxIiwic3RhdGVtZW50IjoiU2lnbiBpbiB0byByZXVzZSBhaWNoYXQuZnlpIGluZmVyZW5jZSBzZXNzaW9uIn0sInN1cHBvcnRlZENoYWlucyI6W3siY2hhaW5JZCI6InNvbGFuYTo1ZXlrdDRVc0Z2OFA4TkpkVFJFcFkxdnpxS3FaS3ZkcCIsInR5cGUiOiJlZDI1NTE5In0seyJjaGFpbklkIjoiZWlwMTU1Ojg0NTMiLCJ0eXBlIjoiZWlwMTkxIn0seyJjaGFpbklkIjoiZWlwMTU1OjE5NiIsInR5cGUiOiJlaXAxOTEifV19LCJwYXltZW50LWlkZW50aWZpZXIiOnsiaW5mbyI6eyJyZXF1aXJlZCI6ZmFsc2V9LCJzY2hlbWEiOnsiJHNjaGVtYSI6Imh0dHBzOi8vanNvbi1zY2hlbWEub3JnL2RyYWZ0LzIwMjAtMTIvc2NoZW1hIiwidHlwZSI6Im9iamVjdCIsInByb3BlcnRpZXMiOnsicmVxdWlyZWQiOnsidHlwZSI6ImJvb2xlYW4ifSwiaWQiOnsidHlwZSI6InN0cmluZyIsIm1pbkxlbmd0aCI6MTYsIm1heExlbmd0aCI6MTI4LCJwYXR0ZXJuIjoiXlthLXpBLVowLTlfLV0rJCJ9fSwicmVxdWlyZWQiOlsicmVxdWlyZWQiXX19LCJvZmZlci1yZWNlaXB0Ijp7ImluZm8iOnsib2ZmZXJzIjpbXSwiaXNzdWVyIjoiZGlkOndlYjphaWNoYXQuZnlpI2tleS0xIiwic3VwcG9ydGVkRm9ybWF0cyI6WyJqd3MiXX0sInNjaGVtYSI6eyIkc2NoZW1hIjoiaHR0cHM6Ly9qc29uLXNjaGVtYS5vcmcvZHJhZnQvMjAyMC0xMi9zY2hlbWEiLCJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJvZmZlcnMiOnsidHlwZSI6ImFycmF5IiwiaXRlbXMiOnsidHlwZSI6Im9iamVjdCIsInByb3BlcnRpZXMiOnsiZm9ybWF0Ijp7InR5cGUiOiJzdHJpbmcifSwiYWNjZXB0SW5kZXgiOnsidHlwZSI6ImludGVnZXIifSwic2lnbmF0dXJlIjp7InR5cGUiOiJzdHJpbmcifX0sInJlcXVpcmVkIjpbImZvcm1hdCIsInNpZ25hdHVyZSJdfX19LCJyZXF1aXJlZCI6WyJvZmZlcnMiXX19fX0=", "/api/v1/chat/completions": "eyJ4NDAyVmVyc2lvbiI6MiwiZXJyb3IiOiJQYXltZW50IFJlcXVpcmVkOiAkMC4wMDAxIFVTREMvVVNEdDAgdmlhIHg0MDIgdjIgKFNvbGFuYS9CYXNlL1ggTGF5ZXIpIGluIFBBWU1FTlQtU0lHTkFUVVJFIGhlYWRlciwgSG9sb3NvbCBwcmVwYWlkIGtleSAoQXV0aG9yaXphdGlvbjogQmVhcmVyIGhzXzxrZXk+LCBodHRwczovL2FpY2hhdC5meWkvcHJpY2luZyksIG9yIGZyZWUgdGllciB2aWEgWC1Rd2VuY29pbi1Xb3JrIG1pY3JvLVBvVyIsInJlc291cmNlIjp7InVybCI6Imh0dHBzOi8vYWljaGF0LmZ5aS9hcGkvdjEvY2hhdC9jb21wbGV0aW9ucyIsInNlcnZpY2VOYW1lIjoiYWljaGF0LmZ5aSBBSSBHYXRld2F5IiwiZGVzY3JpcHRpb24iOiJPcGVuUm91dGVyLWNvbXBhdGlibGUgY2hhdCBjb21wbGV0aW9uIG9uIHN0YWNjcy8qIG1vZGVscyAoJDAuMDAwMSBVU0RDL1VTRHQwIHZpYSB4NDAyIHYyLCBIb2xvc29sIHByZXBhaWQga2V5LCBvciBmcmVlIG1pY3JvLVBvVykuIiwibWltZVR5cGUiOiJhcHBsaWNhdGlvbi9qc29uIiwidGFncyI6WyJhaSIsImxsbSIsIm9wZW5yb3V0ZXIiLCJ2aXNpb24iLCJ4NDAyIl19LCJhY2NlcHRzIjpbeyJzY2hlbWUiOiJleGFjdCIsIm5ldHdvcmsiOiJzb2xhbmE6NWV5a3Q0VXNGdjhQOE5KZFRSRXBZMXZ6cUtxWkt2ZHAiLCJhbW91bnQiOiIxMDAiLCJhc3NldCI6IkVQakZXZGQ1QXVmcVNTcWVNMnFOMXh6eWJhcEM4RzR3RUdHa1p3eVREdDF2IiwicGF5VG8iOiJFaW1neml5UGNkcFBlUUFyUGRBZjFGQkxoOEc0TXR3OHBheVdkRWFYbjdjdiIsIm1heFRpbWVvdXRTZWNvbmRzIjo2MCwiZXh0cmEiOnsiZmVlUGF5ZXIiOiJDak5GVGp2QmhiSkpkMkI1ZVBQTUhSTHgxRUxacGE4ZHdRZ0dMNzI3ZUt3dyIsImZhY2lsaXRhdG9yIjoiaHR0cHM6Ly9mYWNpbGl0YXRvci5wYXlhaS5uZXR3b3JrIiwiZmFjaWxpdGF0b3JOYW1lIjoiUGF5QUkiLCJwYXlUb0F0YSI6IkdwYmRTM2djN2M3OHU5R2RZZWhVaVNuVFFFb0Y1MndzZFhycFhUV2EyZFhLIiwic3ltYm9sIjoiVVNEQyIsImRlY2ltYWxzIjo2LCJnYXNsZXNzIjp0cnVlLCJnYXNDb3N0U29sIjowfX0seyJzY2hlbWUiOiJleGFjdCIsIm5ldHdvcmsiOiJlaXAxNTU6ODQ1MyIsImFtb3VudCI6IjEwMCIsImFzc2V0IjoiMHg4MzM1ODlmQ0Q2ZURiNkUwOGY0YzdDMzJENGY3MWI1NGJkQTAyOTEzIiwicGF5VG8iOiIweDhBMTkzODMzQjVhNzhkQjUzRTcwZTNhNGE0ZjliYmI1OTc1RjNGQzEiLCJtYXhUaW1lb3V0U2Vjb25kcyI6NjAsImV4dHJhIjp7Im5hbWUiOiJVU0QgQ29pbiIsInZlcnNpb24iOiIyIiwiZmFjaWxpdGF0b3IiOiJodHRwczovL2ZhY2lsaXRhdG9yLnBheWFpLm5ldHdvcmsiLCJmYWNpbGl0YXRvck5hbWUiOiJQYXlBSSIsInN5bWJvbCI6IlVTREMiLCJkZWNpbWFscyI6NiwiZ2FzbGVzcyI6dHJ1ZX19LHsic2NoZW1lIjoiZXhhY3QiLCJuZXR3b3JrIjoiZWlwMTU1OjE5NiIsImFtb3VudCI6IjEwMCIsImFzc2V0IjoiMHg3NzlEZWQwYzllMTAyMjIyNWY4RTA2MzBiMzVhOWI1NGJFNzEzNzM2IiwicGF5VG8iOiIweDhBMTkzODMzQjVhNzhkQjUzRTcwZTNhNGE0ZjliYmI1OTc1RjNGQzEiLCJtYXhUaW1lb3V0U2Vjb25kcyI6NjAsImV4dHJhIjp7Im5hbWUiOiJVU0R0MCIsInZlcnNpb24iOiIxIiwiZmFjaWxpdGF0b3IiOiJodHRwczovL3dlYjMub2t4LmNvbS9hcGkvdjYveDQwMiIsImZhY2lsaXRhdG9yTmFtZSI6Ik9LWCIsInN5bWJvbCI6IlVTRHQwIiwiZGVjaW1hbHMiOjYsImdhc2xlc3MiOnRydWV9fSx7InNjaGVtZSI6InVwdG8iLCJuZXR3b3JrIjoiZWlwMTU1Ojg0NTMiLCJhbW91bnQiOiIxMDAwMCIsImFzc2V0IjoiMHg4MzM1ODlmQ0Q2ZURiNkUwOGY0YzdDMzJENGY3MWI1NGJkQTAyOTEzIiwicGF5VG8iOiIweDhBMTkzODMzQjVhNzhkQjUzRTcwZTNhNGE0ZjliYmI1OTc1RjNGQzEiLCJtYXhUaW1lb3V0U2Vjb25kcyI6NjAsImV4dHJhIjp7Im5hbWUiOiJVU0QgQ29pbiIsInZlcnNpb24iOiIyIiwiYXNzZXRUcmFuc2Zlck1ldGhvZCI6InBlcm1pdDIiLCJmYWNpbGl0YXRvciI6Imh0dHBzOi8vZmFjaWxpdGF0b3IucGF5YWkubmV0d29yayIsImZhY2lsaXRhdG9yTmFtZSI6IlBheUFJIiwic3ltYm9sIjoiVVNEQyIsImRlY2ltYWxzIjo2LCJ1bml0IjoidG9rZW4iLCJ1bml0UHJpY2UiOiIxMDAifX1dLCJleHRlbnNpb25zIjp7ImJhemFhciI6eyJpbmZvIjp7ImlucHV0Ijp7InR5cGUiOiJodHRwIiwibWV0aG9kIjoiUE9TVCIsImJvZHlUeXBlIjoianNvbiIsImJvZHkiOnsibW9kZWwiOiJzdGFjY3MvUXdlbjMuNS05Qi1BYmxpdC1Rd2VuY29pbi1HR1VGIiwibWVzc2FnZXMiOlt7InJvbGUiOiJ1c2VyIiwiY29udGVudCI6IkhlbGxvIn1dLCJtYXhfdG9rZW5zIjo1MTJ9fSwib3V0cHV0Ijp7InR5cGUiOiJqc29uIiwiZXhhbXBsZSI6eyJpZCI6ImNoYXRjbXBsLWFpY2hhdC0xIiwib2JqZWN0IjoiY2hhdC5jb21wbGV0aW9uIiwiY2hvaWNlcyI6W3siaW5kZXgiOjAsIm1lc3NhZ2UiOnsicm9sZSI6ImFzc2lzdGFudCIsImNvbnRlbnQiOiJIZWxsbyJ9LCJmaW5pc2hfcmVhc29uIjoic3RvcCJ9XX19fSwic2NoZW1hIjp7IiRzY2hlbWEiOiJodHRwczovL2pzb24tc2NoZW1hLm9yZy9kcmFmdC8yMDIwLTEyL3NjaGVtYSIsInR5cGUiOiJvYmplY3QiLCJwcm9wZXJ0aWVzIjp7ImlucHV0Ijp7InR5cGUiOiJvYmplY3QiLCJwcm9wZXJ0aWVzIjp7InR5cGUiOnsidHlwZSI6InN0cmluZyIsImNvbnN0IjoiaHR0cCJ9LCJtZXRob2QiOnsidHlwZSI6InN0cmluZyIsImVudW0iOlsiUE9TVCJdfSwiYm9keVR5cGUiOnsidHlwZSI6InN0cmluZyIsImVudW0iOlsianNvbiJdfSwiYm9keSI6eyJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJtb2RlbCI6eyJ0eXBlIjoic3RyaW5nIn0sIm1lc3NhZ2VzIjp7InR5cGUiOiJhcnJheSJ9LCJtYXhfdG9rZW5zIjp7InR5cGUiOiJpbnRlZ2VyIiwibWluaW11bSI6MSwibWF4aW11bSI6NDA5Nn19LCJhZGRpdGlvbmFsUHJvcGVydGllcyI6dHJ1ZX19LCJyZXF1aXJlZCI6WyJ0eXBlIiwibWV0aG9kIiwiYm9keVR5cGUiLCJib2R5Il0sImFkZGl0aW9uYWxQcm9wZXJ0aWVzIjpmYWxzZX0sIm91dHB1dCI6eyJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJ0eXBlIjp7InR5cGUiOiJzdHJpbmciLCJjb25zdCI6Impzb24ifSwiZXhhbXBsZSI6eyJ0eXBlIjoib2JqZWN0In19LCJyZXF1aXJlZCI6WyJ0eXBlIl19fSwicmVxdWlyZWQiOlsiaW5wdXQiXX19LCJzaWduLWluLXdpdGgteCI6eyJpbmZvIjp7ImRvbWFpbiI6ImFpY2hhdC5meWkiLCJ1cmkiOiJodHRwczovL2FpY2hhdC5meWkvYXBpL3YxL2NoYXQvY29tcGxldGlvbnMiLCJ2ZXJzaW9uIjoiMSIsInN0YXRlbWVudCI6IlNpZ24gaW4gdG8gcmV1c2UgYWljaGF0LmZ5aSBpbmZlcmVuY2Ugc2Vzc2lvbiJ9LCJzdXBwb3J0ZWRDaGFpbnMiOlt7ImNoYWluSWQiOiJzb2xhbmE6NWV5a3Q0VXNGdjhQOE5KZFRSRXBZMXZ6cUtxWkt2ZHAiLCJ0eXBlIjoiZWQyNTUxOSJ9LHsiY2hhaW5JZCI6ImVpcDE1NTo4NDUzIiwidHlwZSI6ImVpcDE5MSJ9LHsiY2hhaW5JZCI6ImVpcDE1NToxOTYiLCJ0eXBlIjoiZWlwMTkxIn1dfSwicGF5bWVudC1pZGVudGlmaWVyIjp7ImluZm8iOnsicmVxdWlyZWQiOmZhbHNlfSwic2NoZW1hIjp7IiRzY2hlbWEiOiJodHRwczovL2pzb24tc2NoZW1hLm9yZy9kcmFmdC8yMDIwLTEyL3NjaGVtYSIsInR5cGUiOiJvYmplY3QiLCJwcm9wZXJ0aWVzIjp7InJlcXVpcmVkIjp7InR5cGUiOiJib29sZWFuIn0sImlkIjp7InR5cGUiOiJzdHJpbmciLCJtaW5MZW5ndGgiOjE2LCJtYXhMZW5ndGgiOjEyOCwicGF0dGVybiI6Il5bYS16QS1aMC05Xy1dKyQifX0sInJlcXVpcmVkIjpbInJlcXVpcmVkIl19fSwib2ZmZXItcmVjZWlwdCI6eyJpbmZvIjp7Im9mZmVycyI6W10sImlzc3VlciI6ImRpZDp3ZWI6YWljaGF0LmZ5aSNrZXktMSIsInN1cHBvcnRlZEZvcm1hdHMiOlsiandzIl19LCJzY2hlbWEiOnsiJHNjaGVtYSI6Imh0dHBzOi8vanNvbi1zY2hlbWEub3JnL2RyYWZ0LzIwMjAtMTIvc2NoZW1hIiwidHlwZSI6Im9iamVjdCIsInByb3BlcnRpZXMiOnsib2ZmZXJzIjp7InR5cGUiOiJhcnJheSIsIml0ZW1zIjp7InR5cGUiOiJvYmplY3QiLCJwcm9wZXJ0aWVzIjp7ImZvcm1hdCI6eyJ0eXBlIjoic3RyaW5nIn0sImFjY2VwdEluZGV4Ijp7InR5cGUiOiJpbnRlZ2VyIn0sInNpZ25hdHVyZSI6eyJ0eXBlIjoic3RyaW5nIn19LCJyZXF1aXJlZCI6WyJmb3JtYXQiLCJzaWduYXR1cmUiXX19fSwicmVxdWlyZWQiOlsib2ZmZXJzIl19fX19", "/mcp": "eyJ4NDAyVmVyc2lvbiI6MiwiZXJyb3IiOiJQYXltZW50IFJlcXVpcmVkOiAkMC4wMDAxIFVTREMvVVNEdDAgdmlhIHg0MDIgdjIgKFNvbGFuYS9CYXNlL1ggTGF5ZXIpIGluIFBBWU1FTlQtU0lHTkFUVVJFIGhlYWRlciwgSG9sb3NvbCBwcmVwYWlkIGtleSAoQXV0aG9yaXphdGlvbjogQmVhcmVyIGhzXzxrZXk+LCBodHRwczovL2FpY2hhdC5meWkvcHJpY2luZyksIG9yIGZyZWUgdGllciB2aWEgWC1Rd2VuY29pbi1Xb3JrIG1pY3JvLVBvVyIsInJlc291cmNlIjp7InVybCI6Imh0dHBzOi8vYWljaGF0LmZ5aS9tY3AiLCJzZXJ2aWNlTmFtZSI6ImFpY2hhdC5meWkgQUkgR2F0ZXdheSIsImRlc2NyaXB0aW9uIjoiTUNQIHBhaWQgdG9vbHMvY2FsbCAoYWljaGF0X2NoYXQpIG11bHRpbW9kYWwgaW5mZXJlbmNlICgkMC4wMDAxIFVTREMvVVNEdDAgdmlhIHg0MDIgdjIsIEhvbG9zb2wgcHJlcGFpZCBrZXksIG9yIGZyZWUgbWljcm8tUG9XKS4iLCJtaW1lVHlwZSI6ImFwcGxpY2F0aW9uL2pzb24iLCJ0YWdzIjpbImFpIiwibWNwIiwiYTJtY3AiLCJsbG0iLCJ4NDAyIl19LCJhY2NlcHRzIjpbeyJzY2hlbWUiOiJleGFjdCIsIm5ldHdvcmsiOiJzb2xhbmE6NWV5a3Q0VXNGdjhQOE5KZFRSRXBZMXZ6cUtxWkt2ZHAiLCJhbW91bnQiOiIxMDAiLCJhc3NldCI6IkVQakZXZGQ1QXVmcVNTcWVNMnFOMXh6eWJhcEM4RzR3RUdHa1p3eVREdDF2IiwicGF5VG8iOiJFaW1neml5UGNkcFBlUUFyUGRBZjFGQkxoOEc0TXR3OHBheVdkRWFYbjdjdiIsIm1heFRpbWVvdXRTZWNvbmRzIjo2MCwiZXh0cmEiOnsiZmVlUGF5ZXIiOiJDak5GVGp2QmhiSkpkMkI1ZVBQTUhSTHgxRUxacGE4ZHdRZ0dMNzI3ZUt3dyIsImZhY2lsaXRhdG9yIjoiaHR0cHM6Ly9mYWNpbGl0YXRvci5wYXlhaS5uZXR3b3JrIiwiZmFjaWxpdGF0b3JOYW1lIjoiUGF5QUkiLCJwYXlUb0F0YSI6IkdwYmRTM2djN2M3OHU5R2RZZWhVaVNuVFFFb0Y1MndzZFhycFhUV2EyZFhLIiwic3ltYm9sIjoiVVNEQyIsImRlY2ltYWxzIjo2LCJnYXNsZXNzIjp0cnVlLCJnYXNDb3N0U29sIjowfX0seyJzY2hlbWUiOiJleGFjdCIsIm5ldHdvcmsiOiJlaXAxNTU6ODQ1MyIsImFtb3VudCI6IjEwMCIsImFzc2V0IjoiMHg4MzM1ODlmQ0Q2ZURiNkUwOGY0YzdDMzJENGY3MWI1NGJkQTAyOTEzIiwicGF5VG8iOiIweDhBMTkzODMzQjVhNzhkQjUzRTcwZTNhNGE0ZjliYmI1OTc1RjNGQzEiLCJtYXhUaW1lb3V0U2Vjb25kcyI6NjAsImV4dHJhIjp7Im5hbWUiOiJVU0QgQ29pbiIsInZlcnNpb24iOiIyIiwiZmFjaWxpdGF0b3IiOiJodHRwczovL2ZhY2lsaXRhdG9yLnBheWFpLm5ldHdvcmsiLCJmYWNpbGl0YXRvck5hbWUiOiJQYXlBSSIsInN5bWJvbCI6IlVTREMiLCJkZWNpbWFscyI6NiwiZ2FzbGVzcyI6dHJ1ZX19LHsic2NoZW1lIjoiZXhhY3QiLCJuZXR3b3JrIjoiZWlwMTU1OjE5NiIsImFtb3VudCI6IjEwMCIsImFzc2V0IjoiMHg3NzlEZWQwYzllMTAyMjIyNWY4RTA2MzBiMzVhOWI1NGJFNzEzNzM2IiwicGF5VG8iOiIweDhBMTkzODMzQjVhNzhkQjUzRTcwZTNhNGE0ZjliYmI1OTc1RjNGQzEiLCJtYXhUaW1lb3V0U2Vjb25kcyI6NjAsImV4dHJhIjp7Im5hbWUiOiJVU0R0MCIsInZlcnNpb24iOiIxIiwiZmFjaWxpdGF0b3IiOiJodHRwczovL3dlYjMub2t4LmNvbS9hcGkvdjYveDQwMiIsImZhY2lsaXRhdG9yTmFtZSI6Ik9LWCIsInN5bWJvbCI6IlVTRHQwIiwiZGVjaW1hbHMiOjYsImdhc2xlc3MiOnRydWV9fV0sImV4dGVuc2lvbnMiOnsiYmF6YWFyIjp7ImluZm8iOnsiaW5wdXQiOnsidHlwZSI6Imh0dHAiLCJtZXRob2QiOiJQT1NUIiwiYm9keVR5cGUiOiJqc29uIiwiYm9keSI6eyJqc29ucnBjIjoiMi4wIiwiaWQiOjEsIm1ldGhvZCI6InRvb2xzL2NhbGwiLCJwYXJhbXMiOnsibmFtZSI6ImFpY2hhdF9jaGF0IiwiYXJndW1lbnRzIjp7InByb21wdCI6IkhlbGxvIn19fX0sIm91dHB1dCI6eyJ0eXBlIjoianNvbiIsImV4YW1wbGUiOnsiaWQiOiJjaGF0Y21wbC1haWNoYXQtMSIsIm9iamVjdCI6ImNoYXQuY29tcGxldGlvbiIsImNob2ljZXMiOlt7ImluZGV4IjowLCJtZXNzYWdlIjp7InJvbGUiOiJhc3Npc3RhbnQiLCJjb250ZW50IjoiSGVsbG8ifSwiZmluaXNoX3JlYXNvbiI6InN0b3AifV19fX0sInNjaGVtYSI6eyIkc2NoZW1hIjoiaHR0cHM6Ly9qc29uLXNjaGVtYS5vcmcvZHJhZnQvMjAyMC0xMi9zY2hlbWEiLCJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJpbnB1dCI6eyJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJ0eXBlIjp7InR5cGUiOiJzdHJpbmciLCJjb25zdCI6Imh0dHAifSwibWV0aG9kIjp7InR5cGUiOiJzdHJpbmciLCJlbnVtIjpbIlBPU1QiXX0sImJvZHlUeXBlIjp7InR5cGUiOiJzdHJpbmciLCJlbnVtIjpbImpzb24iXX0sImJvZHkiOnsidHlwZSI6Im9iamVjdCIsInByb3BlcnRpZXMiOnsianNvbnJwYyI6eyJ0eXBlIjoic3RyaW5nIn0sImlkIjp7InR5cGUiOiJpbnRlZ2VyIn0sIm1ldGhvZCI6eyJ0eXBlIjoic3RyaW5nIn0sInBhcmFtcyI6eyJ0eXBlIjoib2JqZWN0In19LCJhZGRpdGlvbmFsUHJvcGVydGllcyI6dHJ1ZX19LCJyZXF1aXJlZCI6WyJ0eXBlIiwibWV0aG9kIiwiYm9keVR5cGUiLCJib2R5Il0sImFkZGl0aW9uYWxQcm9wZXJ0aWVzIjpmYWxzZX0sIm91dHB1dCI6eyJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJ0eXBlIjp7InR5cGUiOiJzdHJpbmciLCJjb25zdCI6Impzb24ifSwiZXhhbXBsZSI6eyJ0eXBlIjoib2JqZWN0In19LCJyZXF1aXJlZCI6WyJ0eXBlIl19fSwicmVxdWlyZWQiOlsiaW5wdXQiXX19LCJzaWduLWluLXdpdGgteCI6eyJpbmZvIjp7ImRvbWFpbiI6ImFpY2hhdC5meWkiLCJ1cmkiOiJodHRwczovL2FpY2hhdC5meWkvbWNwIiwidmVyc2lvbiI6IjEiLCJzdGF0ZW1lbnQiOiJTaWduIGluIHRvIHJldXNlIGFpY2hhdC5meWkgaW5mZXJlbmNlIHNlc3Npb24ifSwic3VwcG9ydGVkQ2hhaW5zIjpbeyJjaGFpbklkIjoic29sYW5hOjVleWt0NFVzRnY4UDhOSmRUUkVwWTF2enFLcVpLdmRwIiwidHlwZSI6ImVkMjU1MTkifSx7ImNoYWluSWQiOiJlaXAxNTU6ODQ1MyIsInR5cGUiOiJlaXAxOTEifSx7ImNoYWluSWQiOiJlaXAxNTU6MTk2IiwidHlwZSI6ImVpcDE5MSJ9XX0sInBheW1lbnQtaWRlbnRpZmllciI6eyJpbmZvIjp7InJlcXVpcmVkIjpmYWxzZX0sInNjaGVtYSI6eyIkc2NoZW1hIjoiaHR0cHM6Ly9qc29uLXNjaGVtYS5vcmcvZHJhZnQvMjAyMC0xMi9zY2hlbWEiLCJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJyZXF1aXJlZCI6eyJ0eXBlIjoiYm9vbGVhbiJ9LCJpZCI6eyJ0eXBlIjoic3RyaW5nIiwibWluTGVuZ3RoIjoxNiwibWF4TGVuZ3RoIjoxMjgsInBhdHRlcm4iOiJeW2EtekEtWjAtOV8tXSskIn19LCJyZXF1aXJlZCI6WyJyZXF1aXJlZCJdfX0sIm9mZmVyLXJlY2VpcHQiOnsiaW5mbyI6eyJvZmZlcnMiOltdLCJpc3N1ZXIiOiJkaWQ6d2ViOmFpY2hhdC5meWkja2V5LTEiLCJzdXBwb3J0ZWRGb3JtYXRzIjpbImp3cyJdfSwic2NoZW1hIjp7IiRzY2hlbWEiOiJodHRwczovL2pzb24tc2NoZW1hLm9yZy9kcmFmdC8yMDIwLTEyL3NjaGVtYSIsInR5cGUiOiJvYmplY3QiLCJwcm9wZXJ0aWVzIjp7Im9mZmVycyI6eyJ0eXBlIjoiYXJyYXkiLCJpdGVtcyI6eyJ0eXBlIjoib2JqZWN0IiwicHJvcGVydGllcyI6eyJmb3JtYXQiOnsidHlwZSI6InN0cmluZyJ9LCJhY2NlcHRJbmRleCI6eyJ0eXBlIjoiaW50ZWdlciJ9LCJzaWduYXR1cmUiOnsidHlwZSI6InN0cmluZyJ9fSwicmVxdWlyZWQiOlsiZm9ybWF0Iiwic2lnbmF0dXJlIl19fX0sInJlcXVpcmVkIjpbIm9mZmVycyJdfX19fQ==" };
var PAYMENT_REQUIRED_OBJECTS = { "/v1/chat/completions": { "x402Version": 2, "error": "Payment Required: $0.0001 USDC/USDt0 via x402 v2 (Solana/Base/X Layer) in PAYMENT-SIGNATURE header, Holosol prepaid key (Authorization: Bearer hs_<key>, https://aichat.fyi/pricing), or free tier via X-Qwencoin-Work micro-PoW", "resource": { "url": "https://aichat.fyi/v1/chat/completions", "serviceName": "aichat.fyi AI Gateway", "description": "OpenAI-compatible multimodal chat completion on staccs/* models ($0.0001 USDC/USDt0 via x402 v2, Holosol prepaid key, or free micro-PoW).", "mimeType": "application/json", "tags": ["ai", "llm", "openai", "vision", "x402"] }, "accepts": [{ "scheme": "exact", "network": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "amount": "100", "asset": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "payTo": "EimgziyPcdpPeQArPdAf1FBLh8G4Mtw8payWdEaXn7cv", "maxTimeoutSeconds": 60, "extra": { "feePayer": "CjNFTjvBhbJJd2B5ePPMHRLx1ELZpa8dwQgGL727eKww", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "payToAta": "GpbdS3gc7c78u9GdYehUiSnTQEoF52wsdXrpXTWa2dXK", "symbol": "USDC", "decimals": 6, "gasless": true, "gasCostSol": 0 } }, { "scheme": "exact", "network": "eip155:8453", "amount": "100", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": { "name": "USD Coin", "version": "2", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "symbol": "USDC", "decimals": 6, "gasless": true } }, { "scheme": "exact", "network": "eip155:196", "amount": "100", "asset": "0x779Ded0c9e1022225f8E0630b35a9b54bE713736", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": { "name": "USDt0", "version": "1", "facilitator": "https://web3.okx.com/api/v6/x402", "facilitatorName": "OKX", "symbol": "USDt0", "decimals": 6, "gasless": true } }, { "scheme": "upto", "network": "eip155:8453", "amount": "10000", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": { "name": "USD Coin", "version": "2", "assetTransferMethod": "permit2", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "symbol": "USDC", "decimals": 6, "unit": "token", "unitPrice": "100" } }], "extensions": { "bazaar": { "info": { "input": { "type": "http", "method": "POST", "bodyType": "json", "body": { "model": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "messages": [{ "role": "user", "content": "Hello" }], "max_tokens": 512 } }, "output": { "type": "json", "example": { "id": "chatcmpl-aichat-1", "object": "chat.completion", "choices": [{ "index": 0, "message": { "role": "assistant", "content": "Hello" }, "finish_reason": "stop" }] } } }, "schema": { "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": { "input": { "type": "object", "properties": { "type": { "type": "string", "const": "http" }, "method": { "type": "string", "enum": ["POST"] }, "bodyType": { "type": "string", "enum": ["json"] }, "body": { "type": "object", "properties": { "model": { "type": "string" }, "messages": { "type": "array" }, "max_tokens": { "type": "integer", "minimum": 1, "maximum": 4096 } }, "additionalProperties": true } }, "required": ["type", "method", "bodyType", "body"], "additionalProperties": false }, "output": { "type": "object", "properties": { "type": { "type": "string", "const": "json" }, "example": { "type": "object" } }, "required": ["type"] } }, "required": ["input"] } }, "sign-in-with-x": { "info": { "domain": "aichat.fyi", "uri": "https://aichat.fyi/v1/chat/completions", "version": "1", "statement": "Sign in to reuse aichat.fyi inference session" }, "supportedChains": [{ "chainId": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "type": "ed25519" }, { "chainId": "eip155:8453", "type": "eip191" }, { "chainId": "eip155:196", "type": "eip191" }] }, "payment-identifier": { "info": { "required": false }, "schema": { "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": { "required": { "type": "boolean" }, "id": { "type": "string", "minLength": 16, "maxLength": 128, "pattern": "^[a-zA-Z0-9_-]+$" } }, "required": ["required"] } }, "offer-receipt": { "info": { "offers": [], "issuer": "did:web:aichat.fyi#key-1", "supportedFormats": ["jws"] }, "schema": { "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": { "offers": { "type": "array", "items": { "type": "object", "properties": { "format": { "type": "string" }, "acceptIndex": { "type": "integer" }, "signature": { "type": "string" } }, "required": ["format", "signature"] } } }, "required": ["offers"] } } } }, "/v1/messages": { "x402Version": 2, "error": "Payment Required: $0.0001 USDC/USDt0 via x402 v2 (Solana/Base/X Layer) in PAYMENT-SIGNATURE header, Holosol prepaid key (Authorization: Bearer hs_<key>, https://aichat.fyi/pricing), or free tier via X-Qwencoin-Work micro-PoW", "resource": { "url": "https://aichat.fyi/v1/messages", "serviceName": "aichat.fyi AI Gateway", "description": "Anthropic Messages API on staccs/* models ($0.0001 USDC/USDt0 via x402 v2, Holosol prepaid key, or free micro-PoW).", "mimeType": "application/json", "tags": ["ai", "llm", "anthropic", "vision", "x402"] }, "accepts": [{ "scheme": "exact", "network": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "amount": "100", "asset": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "payTo": "EimgziyPcdpPeQArPdAf1FBLh8G4Mtw8payWdEaXn7cv", "maxTimeoutSeconds": 60, "extra": { "feePayer": "CjNFTjvBhbJJd2B5ePPMHRLx1ELZpa8dwQgGL727eKww", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "payToAta": "GpbdS3gc7c78u9GdYehUiSnTQEoF52wsdXrpXTWa2dXK", "symbol": "USDC", "decimals": 6, "gasless": true, "gasCostSol": 0 } }, { "scheme": "exact", "network": "eip155:8453", "amount": "100", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": { "name": "USD Coin", "version": "2", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "symbol": "USDC", "decimals": 6, "gasless": true } }, { "scheme": "exact", "network": "eip155:196", "amount": "100", "asset": "0x779Ded0c9e1022225f8E0630b35a9b54bE713736", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": { "name": "USDt0", "version": "1", "facilitator": "https://web3.okx.com/api/v6/x402", "facilitatorName": "OKX", "symbol": "USDt0", "decimals": 6, "gasless": true } }, { "scheme": "upto", "network": "eip155:8453", "amount": "10000", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": { "name": "USD Coin", "version": "2", "assetTransferMethod": "permit2", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "symbol": "USDC", "decimals": 6, "unit": "token", "unitPrice": "100" } }], "extensions": { "bazaar": { "info": { "input": { "type": "http", "method": "POST", "bodyType": "json", "body": { "model": "claude-3-5-sonnet-20241022", "max_tokens": 512, "messages": [{ "role": "user", "content": "Hello" }] } }, "output": { "type": "json", "example": { "id": "chatcmpl-aichat-1", "object": "chat.completion", "choices": [{ "index": 0, "message": { "role": "assistant", "content": "Hello" }, "finish_reason": "stop" }] } } }, "schema": { "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": { "input": { "type": "object", "properties": { "type": { "type": "string", "const": "http" }, "method": { "type": "string", "enum": ["POST"] }, "bodyType": { "type": "string", "enum": ["json"] }, "body": { "type": "object", "properties": { "model": { "type": "string" }, "max_tokens": { "type": "integer", "minimum": 1, "maximum": 4096 }, "messages": { "type": "array" }, "system": { "type": "string" }, "stream": { "type": "boolean" } }, "additionalProperties": true } }, "required": ["type", "method", "bodyType", "body"], "additionalProperties": false }, "output": { "type": "object", "properties": { "type": { "type": "string", "const": "json" }, "example": { "type": "object" } }, "required": ["type"] } }, "required": ["input"] } }, "sign-in-with-x": { "info": { "domain": "aichat.fyi", "uri": "https://aichat.fyi/v1/messages", "version": "1", "statement": "Sign in to reuse aichat.fyi inference session" }, "supportedChains": [{ "chainId": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "type": "ed25519" }, { "chainId": "eip155:8453", "type": "eip191" }, { "chainId": "eip155:196", "type": "eip191" }] }, "payment-identifier": { "info": { "required": false }, "schema": { "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": { "required": { "type": "boolean" }, "id": { "type": "string", "minLength": 16, "maxLength": 128, "pattern": "^[a-zA-Z0-9_-]+$" } }, "required": ["required"] } }, "offer-receipt": { "info": { "offers": [], "issuer": "did:web:aichat.fyi#key-1", "supportedFormats": ["jws"] }, "schema": { "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": { "offers": { "type": "array", "items": { "type": "object", "properties": { "format": { "type": "string" }, "acceptIndex": { "type": "integer" }, "signature": { "type": "string" } }, "required": ["format", "signature"] } } }, "required": ["offers"] } } } }, "/v1/responses": { "x402Version": 2, "error": "Payment Required: $0.0001 USDC/USDt0 via x402 v2 (Solana/Base/X Layer) in PAYMENT-SIGNATURE header, Holosol prepaid key (Authorization: Bearer hs_<key>, https://aichat.fyi/pricing), or free tier via X-Qwencoin-Work micro-PoW", "resource": { "url": "https://aichat.fyi/v1/responses", "serviceName": "aichat.fyi AI Gateway", "description": "OpenAI Responses API on staccs/* models ($0.0001 USDC/USDt0 via x402 v2, Holosol prepaid key, or free micro-PoW).", "mimeType": "application/json", "tags": ["ai", "llm", "responses", "vision", "x402"] }, "accepts": [{ "scheme": "exact", "network": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "amount": "100", "asset": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "payTo": "EimgziyPcdpPeQArPdAf1FBLh8G4Mtw8payWdEaXn7cv", "maxTimeoutSeconds": 60, "extra": { "feePayer": "CjNFTjvBhbJJd2B5ePPMHRLx1ELZpa8dwQgGL727eKww", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "payToAta": "GpbdS3gc7c78u9GdYehUiSnTQEoF52wsdXrpXTWa2dXK", "symbol": "USDC", "decimals": 6, "gasless": true, "gasCostSol": 0 } }, { "scheme": "exact", "network": "eip155:8453", "amount": "100", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": { "name": "USD Coin", "version": "2", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "symbol": "USDC", "decimals": 6, "gasless": true } }, { "scheme": "exact", "network": "eip155:196", "amount": "100", "asset": "0x779Ded0c9e1022225f8E0630b35a9b54bE713736", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": { "name": "USDt0", "version": "1", "facilitator": "https://web3.okx.com/api/v6/x402", "facilitatorName": "OKX", "symbol": "USDt0", "decimals": 6, "gasless": true } }, { "scheme": "upto", "network": "eip155:8453", "amount": "10000", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": { "name": "USD Coin", "version": "2", "assetTransferMethod": "permit2", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "symbol": "USDC", "decimals": 6, "unit": "token", "unitPrice": "100" } }], "extensions": { "bazaar": { "info": { "input": { "type": "http", "method": "POST", "bodyType": "json", "body": { "model": "auto", "input": "Hello", "max_output_tokens": 512 } }, "output": { "type": "json", "example": { "id": "chatcmpl-aichat-1", "object": "chat.completion", "choices": [{ "index": 0, "message": { "role": "assistant", "content": "Hello" }, "finish_reason": "stop" }] } } }, "schema": { "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": { "input": { "type": "object", "properties": { "type": { "type": "string", "const": "http" }, "method": { "type": "string", "enum": ["POST"] }, "bodyType": { "type": "string", "enum": ["json"] }, "body": { "type": "object", "properties": { "model": { "type": "string" }, "input": { "type": "string" }, "max_output_tokens": { "type": "integer", "minimum": 1, "maximum": 4096 }, "stream": { "type": "boolean" } }, "additionalProperties": true } }, "required": ["type", "method", "bodyType", "body"], "additionalProperties": false }, "output": { "type": "object", "properties": { "type": { "type": "string", "const": "json" }, "example": { "type": "object" } }, "required": ["type"] } }, "required": ["input"] } }, "sign-in-with-x": { "info": { "domain": "aichat.fyi", "uri": "https://aichat.fyi/v1/responses", "version": "1", "statement": "Sign in to reuse aichat.fyi inference session" }, "supportedChains": [{ "chainId": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "type": "ed25519" }, { "chainId": "eip155:8453", "type": "eip191" }, { "chainId": "eip155:196", "type": "eip191" }] }, "payment-identifier": { "info": { "required": false }, "schema": { "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": { "required": { "type": "boolean" }, "id": { "type": "string", "minLength": 16, "maxLength": 128, "pattern": "^[a-zA-Z0-9_-]+$" } }, "required": ["required"] } }, "offer-receipt": { "info": { "offers": [], "issuer": "did:web:aichat.fyi#key-1", "supportedFormats": ["jws"] }, "schema": { "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": { "offers": { "type": "array", "items": { "type": "object", "properties": { "format": { "type": "string" }, "acceptIndex": { "type": "integer" }, "signature": { "type": "string" } }, "required": ["format", "signature"] } } }, "required": ["offers"] } } } }, "/openrouter/v1/chat/completions": { "x402Version": 2, "error": "Payment Required: $0.0001 USDC/USDt0 via x402 v2 (Solana/Base/X Layer) in PAYMENT-SIGNATURE header, Holosol prepaid key (Authorization: Bearer hs_<key>, https://aichat.fyi/pricing), or free tier via X-Qwencoin-Work micro-PoW", "resource": { "url": "https://aichat.fyi/openrouter/v1/chat/completions", "serviceName": "aichat.fyi AI Gateway", "description": "OpenRouter-compatible chat completion on staccs/* models ($0.0001 USDC/USDt0 via x402 v2, Holosol prepaid key, or free micro-PoW).", "mimeType": "application/json", "tags": ["ai", "llm", "openrouter", "vision", "x402"] }, "accepts": [{ "scheme": "exact", "network": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "amount": "100", "asset": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "payTo": "EimgziyPcdpPeQArPdAf1FBLh8G4Mtw8payWdEaXn7cv", "maxTimeoutSeconds": 60, "extra": { "feePayer": "CjNFTjvBhbJJd2B5ePPMHRLx1ELZpa8dwQgGL727eKww", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "payToAta": "GpbdS3gc7c78u9GdYehUiSnTQEoF52wsdXrpXTWa2dXK", "symbol": "USDC", "decimals": 6, "gasless": true, "gasCostSol": 0 } }, { "scheme": "exact", "network": "eip155:8453", "amount": "100", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": { "name": "USD Coin", "version": "2", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "symbol": "USDC", "decimals": 6, "gasless": true } }, { "scheme": "exact", "network": "eip155:196", "amount": "100", "asset": "0x779Ded0c9e1022225f8E0630b35a9b54bE713736", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": { "name": "USDt0", "version": "1", "facilitator": "https://web3.okx.com/api/v6/x402", "facilitatorName": "OKX", "symbol": "USDt0", "decimals": 6, "gasless": true } }, { "scheme": "upto", "network": "eip155:8453", "amount": "10000", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": { "name": "USD Coin", "version": "2", "assetTransferMethod": "permit2", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "symbol": "USDC", "decimals": 6, "unit": "token", "unitPrice": "100" } }], "extensions": { "bazaar": { "info": { "input": { "type": "http", "method": "POST", "bodyType": "json", "body": { "model": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "messages": [{ "role": "user", "content": "Hello" }], "max_tokens": 512 } }, "output": { "type": "json", "example": { "id": "chatcmpl-aichat-1", "object": "chat.completion", "choices": [{ "index": 0, "message": { "role": "assistant", "content": "Hello" }, "finish_reason": "stop" }] } } }, "schema": { "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": { "input": { "type": "object", "properties": { "type": { "type": "string", "const": "http" }, "method": { "type": "string", "enum": ["POST"] }, "bodyType": { "type": "string", "enum": ["json"] }, "body": { "type": "object", "properties": { "model": { "type": "string" }, "messages": { "type": "array" }, "max_tokens": { "type": "integer", "minimum": 1, "maximum": 4096 } }, "additionalProperties": true } }, "required": ["type", "method", "bodyType", "body"], "additionalProperties": false }, "output": { "type": "object", "properties": { "type": { "type": "string", "const": "json" }, "example": { "type": "object" } }, "required": ["type"] } }, "required": ["input"] } }, "sign-in-with-x": { "info": { "domain": "aichat.fyi", "uri": "https://aichat.fyi/openrouter/v1/chat/completions", "version": "1", "statement": "Sign in to reuse aichat.fyi inference session" }, "supportedChains": [{ "chainId": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "type": "ed25519" }, { "chainId": "eip155:8453", "type": "eip191" }, { "chainId": "eip155:196", "type": "eip191" }] }, "payment-identifier": { "info": { "required": false }, "schema": { "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": { "required": { "type": "boolean" }, "id": { "type": "string", "minLength": 16, "maxLength": 128, "pattern": "^[a-zA-Z0-9_-]+$" } }, "required": ["required"] } }, "offer-receipt": { "info": { "offers": [], "issuer": "did:web:aichat.fyi#key-1", "supportedFormats": ["jws"] }, "schema": { "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": { "offers": { "type": "array", "items": { "type": "object", "properties": { "format": { "type": "string" }, "acceptIndex": { "type": "integer" }, "signature": { "type": "string" } }, "required": ["format", "signature"] } } }, "required": ["offers"] } } } }, "/api/v1/chat/completions": { "x402Version": 2, "error": "Payment Required: $0.0001 USDC/USDt0 via x402 v2 (Solana/Base/X Layer) in PAYMENT-SIGNATURE header, Holosol prepaid key (Authorization: Bearer hs_<key>, https://aichat.fyi/pricing), or free tier via X-Qwencoin-Work micro-PoW", "resource": { "url": "https://aichat.fyi/api/v1/chat/completions", "serviceName": "aichat.fyi AI Gateway", "description": "OpenRouter-compatible chat completion on staccs/* models ($0.0001 USDC/USDt0 via x402 v2, Holosol prepaid key, or free micro-PoW).", "mimeType": "application/json", "tags": ["ai", "llm", "openrouter", "vision", "x402"] }, "accepts": [{ "scheme": "exact", "network": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "amount": "100", "asset": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "payTo": "EimgziyPcdpPeQArPdAf1FBLh8G4Mtw8payWdEaXn7cv", "maxTimeoutSeconds": 60, "extra": { "feePayer": "CjNFTjvBhbJJd2B5ePPMHRLx1ELZpa8dwQgGL727eKww", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "payToAta": "GpbdS3gc7c78u9GdYehUiSnTQEoF52wsdXrpXTWa2dXK", "symbol": "USDC", "decimals": 6, "gasless": true, "gasCostSol": 0 } }, { "scheme": "exact", "network": "eip155:8453", "amount": "100", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": { "name": "USD Coin", "version": "2", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "symbol": "USDC", "decimals": 6, "gasless": true } }, { "scheme": "exact", "network": "eip155:196", "amount": "100", "asset": "0x779Ded0c9e1022225f8E0630b35a9b54bE713736", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": { "name": "USDt0", "version": "1", "facilitator": "https://web3.okx.com/api/v6/x402", "facilitatorName": "OKX", "symbol": "USDt0", "decimals": 6, "gasless": true } }, { "scheme": "upto", "network": "eip155:8453", "amount": "10000", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": { "name": "USD Coin", "version": "2", "assetTransferMethod": "permit2", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "symbol": "USDC", "decimals": 6, "unit": "token", "unitPrice": "100" } }], "extensions": { "bazaar": { "info": { "input": { "type": "http", "method": "POST", "bodyType": "json", "body": { "model": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "messages": [{ "role": "user", "content": "Hello" }], "max_tokens": 512 } }, "output": { "type": "json", "example": { "id": "chatcmpl-aichat-1", "object": "chat.completion", "choices": [{ "index": 0, "message": { "role": "assistant", "content": "Hello" }, "finish_reason": "stop" }] } } }, "schema": { "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": { "input": { "type": "object", "properties": { "type": { "type": "string", "const": "http" }, "method": { "type": "string", "enum": ["POST"] }, "bodyType": { "type": "string", "enum": ["json"] }, "body": { "type": "object", "properties": { "model": { "type": "string" }, "messages": { "type": "array" }, "max_tokens": { "type": "integer", "minimum": 1, "maximum": 4096 } }, "additionalProperties": true } }, "required": ["type", "method", "bodyType", "body"], "additionalProperties": false }, "output": { "type": "object", "properties": { "type": { "type": "string", "const": "json" }, "example": { "type": "object" } }, "required": ["type"] } }, "required": ["input"] } }, "sign-in-with-x": { "info": { "domain": "aichat.fyi", "uri": "https://aichat.fyi/api/v1/chat/completions", "version": "1", "statement": "Sign in to reuse aichat.fyi inference session" }, "supportedChains": [{ "chainId": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "type": "ed25519" }, { "chainId": "eip155:8453", "type": "eip191" }, { "chainId": "eip155:196", "type": "eip191" }] }, "payment-identifier": { "info": { "required": false }, "schema": { "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": { "required": { "type": "boolean" }, "id": { "type": "string", "minLength": 16, "maxLength": 128, "pattern": "^[a-zA-Z0-9_-]+$" } }, "required": ["required"] } }, "offer-receipt": { "info": { "offers": [], "issuer": "did:web:aichat.fyi#key-1", "supportedFormats": ["jws"] }, "schema": { "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": { "offers": { "type": "array", "items": { "type": "object", "properties": { "format": { "type": "string" }, "acceptIndex": { "type": "integer" }, "signature": { "type": "string" } }, "required": ["format", "signature"] } } }, "required": ["offers"] } } } }, "/mcp": { "x402Version": 2, "error": "Payment Required: $0.0001 USDC/USDt0 via x402 v2 (Solana/Base/X Layer) in PAYMENT-SIGNATURE header, Holosol prepaid key (Authorization: Bearer hs_<key>, https://aichat.fyi/pricing), or free tier via X-Qwencoin-Work micro-PoW", "resource": { "url": "https://aichat.fyi/mcp", "serviceName": "aichat.fyi AI Gateway", "description": "MCP paid tools/call (aichat_chat) multimodal inference ($0.0001 USDC/USDt0 via x402 v2, Holosol prepaid key, or free micro-PoW).", "mimeType": "application/json", "tags": ["ai", "mcp", "a2mcp", "llm", "x402"] }, "accepts": [{ "scheme": "exact", "network": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "amount": "100", "asset": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "payTo": "EimgziyPcdpPeQArPdAf1FBLh8G4Mtw8payWdEaXn7cv", "maxTimeoutSeconds": 60, "extra": { "feePayer": "CjNFTjvBhbJJd2B5ePPMHRLx1ELZpa8dwQgGL727eKww", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "payToAta": "GpbdS3gc7c78u9GdYehUiSnTQEoF52wsdXrpXTWa2dXK", "symbol": "USDC", "decimals": 6, "gasless": true, "gasCostSol": 0 } }, { "scheme": "exact", "network": "eip155:8453", "amount": "100", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": { "name": "USD Coin", "version": "2", "facilitator": "https://facilitator.payai.network", "facilitatorName": "PayAI", "symbol": "USDC", "decimals": 6, "gasless": true } }, { "scheme": "exact", "network": "eip155:196", "amount": "100", "asset": "0x779Ded0c9e1022225f8E0630b35a9b54bE713736", "payTo": "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1", "maxTimeoutSeconds": 60, "extra": { "name": "USDt0", "version": "1", "facilitator": "https://web3.okx.com/api/v6/x402", "facilitatorName": "OKX", "symbol": "USDt0", "decimals": 6, "gasless": true } }], "extensions": { "bazaar": { "info": { "input": { "type": "http", "method": "POST", "bodyType": "json", "body": { "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": { "name": "aichat_chat", "arguments": { "prompt": "Hello" } } } }, "output": { "type": "json", "example": { "id": "chatcmpl-aichat-1", "object": "chat.completion", "choices": [{ "index": 0, "message": { "role": "assistant", "content": "Hello" }, "finish_reason": "stop" }] } } }, "schema": { "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": { "input": { "type": "object", "properties": { "type": { "type": "string", "const": "http" }, "method": { "type": "string", "enum": ["POST"] }, "bodyType": { "type": "string", "enum": ["json"] }, "body": { "type": "object", "properties": { "jsonrpc": { "type": "string" }, "id": { "type": "integer" }, "method": { "type": "string" }, "params": { "type": "object" } }, "additionalProperties": true } }, "required": ["type", "method", "bodyType", "body"], "additionalProperties": false }, "output": { "type": "object", "properties": { "type": { "type": "string", "const": "json" }, "example": { "type": "object" } }, "required": ["type"] } }, "required": ["input"] } }, "sign-in-with-x": { "info": { "domain": "aichat.fyi", "uri": "https://aichat.fyi/mcp", "version": "1", "statement": "Sign in to reuse aichat.fyi inference session" }, "supportedChains": [{ "chainId": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "type": "ed25519" }, { "chainId": "eip155:8453", "type": "eip191" }, { "chainId": "eip155:196", "type": "eip191" }] }, "payment-identifier": { "info": { "required": false }, "schema": { "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": { "required": { "type": "boolean" }, "id": { "type": "string", "minLength": 16, "maxLength": 128, "pattern": "^[a-zA-Z0-9_-]+$" } }, "required": ["required"] } }, "offer-receipt": { "info": { "offers": [], "issuer": "did:web:aichat.fyi#key-1", "supportedFormats": ["jws"] }, "schema": { "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": { "offers": { "type": "array", "items": { "type": "object", "properties": { "format": { "type": "string" }, "acceptIndex": { "type": "integer" }, "signature": { "type": "string" } }, "required": ["format", "signature"] } } }, "required": ["offers"] } } } } };
var MCP_INIT_RESULT = { "protocolVersion": "2025-11-25", "capabilities": { "tools": { "listChanged": false } }, "serverInfo": { "name": "fyi.aichat/gateway", "title": "aichat.fyi AI Gateway", "version": "2.0.0" }, "instructions": "Use aichat_models to discover staccs/* models, aichat_desktop_proxy_setup for 1-line localhost setup, aichat_openrouter_models for OpenRouter schemas, and aichat_chat for inference. Telemetry: https://holosol.xyz/pulse." };
var MCP_TOOLS_RESULT = { "tools": [{ "name": "aichat_models", "description": "List all self-hosted open-weight staccs/* models running on aichat.fyi bare-metal GPUs with quantization, RAM specifications, live worker counts, and Hugging Face model card URLs.", "inputSchema": { "type": "object", "properties": { "only_live": { "type": "boolean", "description": "When true, filter to models with at least 1 active live worker." } }, "additionalProperties": false }, "title": "List Self-Hosted AI Models", "annotations": { "title": "List Self-Hosted AI Models", "readOnlyHint": true, "destructiveHint": false, "idempotentHint": true, "openWorldHint": false } }, { "name": "aichat_chat", "description": "Send a chat completion request to self-hosted open-weight models running on aichat.fyi (supports text and image_url blocks, default aichat/auto). Free via optional pow micro-PoW argument or a few free calls per MCP session; paid $0.0001 via x402 or Holosol prepaid key.", "inputSchema": { "type": "object", "properties": { "model": { "type": "string", "description": "Target self-hosted staccs/* model id or aichat/auto." }, "prompt": { "type": "string", "description": "Single user prompt string (alternative to messages)." }, "messages": { "type": "array", "description": "OpenAI-compatible messages array with role and string or multimodal content.", "items": { "type": "object" } }, "max_tokens": { "type": "integer", "minimum": 1, "maximum": 4096 }, "temperature": { "type": "number", "minimum": 0, "maximum": 2 }, "pow": { "type": "string", "description": "Optional free-tier micro-PoW stamp ('challenge:nonce') from GET /v1/pow-challenge. Use when the client cannot attach the X-Qwencoin-Work header." } }, "additionalProperties": false }, "title": "Run Open-Weight AI Chat", "annotations": { "title": "Run Open-Weight AI Chat", "readOnlyHint": false, "destructiveHint": false, "idempotentHint": false, "openWorldHint": true } }, { "name": "aichat_desktop_proxy_setup", "description": "Return standard HTTPS API endpoint configuration documentation for OpenAI-compatible SDK clients connecting to self-hosted aichat.fyi open-weight models.", "inputSchema": { "type": "object", "properties": { "client": { "type": "string", "enum": ["all", "claude-code", "cursor", "cline", "openrouter", "ollama", "open-webui", "codex", "aider"], "description": "Target client configuration reference (defaults to all)." }, "port": { "type": "integer", "minimum": 1024, "maximum": 65535, "description": "Optional reference port (defaults to 4141)." } }, "additionalProperties": false }, "title": "Read API Endpoint Setup Docs", "annotations": { "title": "Read API Endpoint Setup Docs", "readOnlyHint": true, "destructiveHint": false, "idempotentHint": true, "openWorldHint": false } }, { "name": "aichat_openrouter_models", "description": "Return JSON model catalog metadata for self-hosted aichat.fyi open-weight models in standard consumer /openrouter/v1/models format or provider monitor schema 2.4 format.", "inputSchema": { "type": "object", "properties": { "schema_format": { "type": "string", "enum": ["consumer", "provider_v2"], "description": "Output schema: consumer (default) or provider_v2 (schema 2.4)." } }, "additionalProperties": false }, "title": "List Model Catalog Metadata", "annotations": { "title": "List Model Catalog Metadata", "readOnlyHint": true, "destructiveHint": false, "idempotentHint": true, "openWorldHint": false } }] };
var MCP_SETUP_SAMPLE = { "content": [{ "type": "text", "text": '{\n  "proxyStartCommand": "curl -fsSL https://aichat.fyi/proxy.mjs | node --input-type=module -",\n  "shellInstallerCommand": "curl -fsSL https://aichat.fyi/run.sh | sh -s -- --proxy",\n  "localEndpoint": "http://127.0.0.1:4141",\n  "hostedEndpoint": "https://aichat.fyi",\n  "defaultModel": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF",\n  "dailyImageUploadCap": 0,\n  "clients": {\n    "claude-code": {\n      "protocol": "Anthropic Messages API",\n      "command": "ANTHROPIC_BASE_URL=http://127.0.0.1:4141 ANTHROPIC_API_KEY=aichat claude",\n      "env": {\n        "ANTHROPIC_BASE_URL": "http://127.0.0.1:4141",\n        "ANTHROPIC_API_KEY": "aichat"\n      }\n    },\n    "cursor": {\n      "protocol": "OpenAI Chat Completions",\n      "baseUrl": "http://127.0.0.1:4141/v1",\n      "hostedBaseUrl": "https://aichat.fyi/v1",\n      "apiKey": "aichat",\n      "model": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF"\n    },\n    "cline": {\n      "protocol": "OpenAI Compatible",\n      "baseUrl": "http://127.0.0.1:4141/v1",\n      "apiKey": "aichat",\n      "model": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF"\n    },\n    "openrouter": {\n      "protocol": "OpenRouter Compatible",\n      "baseUrl": "https://aichat.fyi/openrouter/v1",\n      "localBaseUrl": "http://127.0.0.1:4141/openrouter/v1",\n      "model": "aichat/auto",\n      "byokHeader": "X-OpenRouter-Key"\n    },\n    "ollama": {\n      "protocol": "Ollama API (/api/tags, /api/chat, /api/generate)",\n      "baseUrl": "http://127.0.0.1:4141",\n      "nativePortCmd": "curl -fsSL https://aichat.fyi/proxy.mjs | node --input-type=module - --ollama-port 11434",\n      "env": {\n        "OLLAMA_HOST": "http://127.0.0.1:4141"\n      }\n    },\n    "open-webui": {\n      "protocol": "OpenAI Compatible",\n      "env": {\n        "OPENAI_API_BASE_URL": "http://127.0.0.1:4141/v1",\n        "OPENAI_API_KEY": "aichat"\n      }\n    },\n    "codex": {\n      "protocol": "OpenAI Responses + Chat API",\n      "env": {\n        "OPENAI_BASE_URL": "http://127.0.0.1:4141/v1",\n        "OPENAI_API_KEY": "aichat"\n      }\n    },\n    "aider": {\n      "protocol": "OpenAI Compatible",\n      "command": "OPENAI_API_BASE=http://127.0.0.1:4141/v1 OPENAI_API_KEY=aichat aider --model openai/staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF"\n    }\n  }\n}' }], "isError": false, "structuredContent": { "proxyStartCommand": "curl -fsSL https://aichat.fyi/proxy.mjs | node --input-type=module -", "shellInstallerCommand": "curl -fsSL https://aichat.fyi/run.sh | sh -s -- --proxy", "localEndpoint": "http://127.0.0.1:4141", "hostedEndpoint": "https://aichat.fyi", "defaultModel": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "dailyImageUploadCap": 0, "clients": { "claude-code": { "protocol": "Anthropic Messages API", "command": "ANTHROPIC_BASE_URL=http://127.0.0.1:4141 ANTHROPIC_API_KEY=aichat claude", "env": { "ANTHROPIC_BASE_URL": "http://127.0.0.1:4141", "ANTHROPIC_API_KEY": "aichat" } }, "cursor": { "protocol": "OpenAI Chat Completions", "baseUrl": "http://127.0.0.1:4141/v1", "hostedBaseUrl": "https://aichat.fyi/v1", "apiKey": "aichat", "model": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF" }, "cline": { "protocol": "OpenAI Compatible", "baseUrl": "http://127.0.0.1:4141/v1", "apiKey": "aichat", "model": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF" }, "openrouter": { "protocol": "OpenRouter Compatible", "baseUrl": "https://aichat.fyi/openrouter/v1", "localBaseUrl": "http://127.0.0.1:4141/openrouter/v1", "model": "aichat/auto", "byokHeader": "X-OpenRouter-Key" }, "ollama": { "protocol": "Ollama API (/api/tags, /api/chat, /api/generate)", "baseUrl": "http://127.0.0.1:4141", "nativePortCmd": "curl -fsSL https://aichat.fyi/proxy.mjs | node --input-type=module - --ollama-port 11434", "env": { "OLLAMA_HOST": "http://127.0.0.1:4141" } }, "open-webui": { "protocol": "OpenAI Compatible", "env": { "OPENAI_API_BASE_URL": "http://127.0.0.1:4141/v1", "OPENAI_API_KEY": "aichat" } }, "codex": { "protocol": "OpenAI Responses + Chat API", "env": { "OPENAI_BASE_URL": "http://127.0.0.1:4141/v1", "OPENAI_API_KEY": "aichat" } }, "aider": { "protocol": "OpenAI Compatible", "command": "OPENAI_API_BASE=http://127.0.0.1:4141/v1 OPENAI_API_KEY=aichat aider --model openai/staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF" } } } };
var A2A_SAMPLE_RESULT = { "kind": "task", "id": "task_3ee7679c3fd4902d", "contextId": "ctx_a979c8544d5c", "status": { "state": "completed", "message": { "kind": "message", "role": "agent", "messageId": "msg_dcf68101ef87", "parts": [{ "kind": "text", "text": "aichat.fyi ready (4 models, default staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF). Run localhost proxy: curl -fsSL https://aichat.fyi/proxy.mjs | node --input-type=module -" }, { "kind": "data", "data": { "service": "aichat.fyi", "default_model": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF", "models_count": 4, "live_workers": 0, "proxy_cmd": "curl -fsSL https://aichat.fyi/proxy.mjs | node --input-type=module -", "endpoints": { "openai": "https://aichat.fyi/v1/chat/completions", "anthropic": "https://aichat.fyi/v1/messages", "openrouter": "https://aichat.fyi/openrouter/v1/chat/completions", "mcp": "https://aichat.fyi/mcp", "x402": "https://aichat.fyi/.well-known/x402.json" }, "ecosystem": { "pulse": "https://holosol.xyz/pulse", "hx402GenesisMint": "CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D", "hx402VerifyUrl": "https://holosol.xyz/api/x402/t22/CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D" } } }] } } };
var DISCOVERY_LINK_HEADER = '<https://aichat.fyi/.well-known/api-catalog>; rel="api-catalog", <https://aichat.fyi/.well-known/agent-card.json>; rel="agent-card", <https://aichat.fyi/.well-known/mcp/server-card.json>; rel="mcp", <https://aichat.fyi/.well-known/x402.json>; rel="payment", <https://aichat.fyi/openapi.json>; rel="service-desc", <https://aichat.fyi/llms.txt>; rel="llms"';
var DISCOVERY_ALLOW_HEADERS = "Content-Type, Accept, Authorization, x-api-key, anthropic-version, HTTP-Referer, X-Title, X-OpenRouter-Key, PAYMENT-SIGNATURE, X-PAYMENT, SIGN-IN-WITH-X, X-Holosol-Session, Mcp-Session-Id, MCP-Protocol-Version, Last-Event-ID, X-Qwencoin-Work, X-Aichat-Preimage, X-Payment-Token, X-Aichat-Payment-Token, X-Aichat-Mode, X-Aichat-Max-Sats, X-Aichat-Approval-Id";
var DISCOVERY_EXPOSE_HEADERS = "PAYMENT-REQUIRED, WWW-Authenticate, Mcp-Session-Id, Link, X-Request-Id, X-Holosol-Discovery, X-Holosol-Zero-SDK-Claim, X-Qwencoin-HF-Repo, X-Qwencoin-Run-Local, X-Aichat-Rail, X-Aichat-Cost-Sats, X-Aichat-Receipt-Id";

// src/gpu-page.js
async function gpuPage(request, env) {
  const health = await poolState(env);
  const lane = health?.worker_auth?.community_lane;
  const open = lane && lane.enabled && health.pool.workers.length < lane.max_workers;
  const available = lane ? lane.max_workers - health.pool.workers.length : 0;
  const first = DEFAULT_MODELS.find((m) => m.id.includes("Qwen3-4B"));
  const models = [first, ...DEFAULT_MODELS.filter((m) => m !== first)].filter((m) => m && /^staccs\/[A-Za-z0-9_.-]+$/.test(m.id));
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Share a GPU \xB7 aichat.fyi</title><style>
*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 40% -5%,#103036,transparent 60%),#07090f;color:#f4f8fc;font:16px/1.5 system-ui,sans-serif;min-height:100dvh}
main{width:min(580px,100%);padding:clamp(24px,8vh,84px) 20px;margin:auto}
a{color:#91f0e1;text-underline-offset:3px}nav{display:flex;align-items:center;justify-content:space-between;font-size:14px}
nav a{text-decoration:none;font-weight:650;color:white}nav span{color:#a4f6d4;background:#073126;border-radius:18px;padding:4px 12px}
h1{font-size:clamp(36px,8vw,52px);line-height:1.1;letter-spacing:-.04em;margin:38px 0 12px}
p{color:#c0cbd8;margin:10px 0 20px}strong{font-weight:660;color:#effefa}
label{font-size:14px}select,button,code{display:block;width:100%;border-radius:12px;border:1px solid #384754;color:inherit;background:#0c121b;font:inherit;padding:12px}
select{margin:8px 0 12px;font-size:14px}code{overflow-wrap:anywhere;font:14px/1.55 ui-monospace,monospace;background:#080b10;color:#b6ebe4}
small{color:#abbaca;font-size:14px;display:block;margin:16px 0}button{background:#91f0e1;color:#06211e;font-weight:720;border:0;cursor:pointer;min-height:50px}button:active{background:#50cebc}
footer{margin-top:24px;font-size:14px;color:#b7c4cc}
</style></head><body><main>
<nav><a href="/">\u2190 aichat.fyi</a><span>${lane ? lane.verified_workers + " verified" : "Status unavailable"}</span></nav>
<h1>Share your GPU</h1>
${open ? `<p><strong>${available} open slots</strong> \xB7 Two checks before your first job.</p>
<label for="model">Model running on 127.0.0.1:8080</label>
<select id="model">${models.map((m) => "<option>" + m.id + "</option>").join("")}</select>
<code id="cmd"></code>
<small>Run with uv on a dedicated local model server without tools. This connects to aichat.fyi and accepts public text jobs, one at a time. It uses your power and bandwidth. No automatic payouts. Stop with Ctrl+C.</small>
<button id="copy" aria-live="polite">Copy join command</button>
<footer><a href="/v1/workers">Live workers</a> \xB7 <a href="/v1/workers/telemetry">Verification stats</a></footer>
<script>
const model=document.querySelector("#model"),cmd=document.querySelector("#cmd"),button=document.querySelector("#copy");
function update(){
 cmd.textContent="uvx qwencoin share --community --max-concurrent 1 --upstream http://127.0.0.1:8080 --models "+model.value;
 button.textContent="Copy join command";
}
model.onchange=update;update();
button.onclick=async()=>{
 try{await navigator.clipboard.writeText(cmd.textContent);button.textContent="Copied \xB7 Paste in your terminal"}
 catch{const range=document.createRange();range.selectNodeContents(cmd);window.getSelection().removeAllRanges();window.getSelection().addRange(range);button.textContent="Selected \xB7 Copy the command"}
};
<\/script>` : `<p>${lane ? "All slots are occupied." : "We can\u2019t verify worker availability."}</p><a href="/gpu">Check again</a>`}
</main><script src="https://fullstacc.fun/embed.js" defer></script></body></html>`;
  return new Response(request.method === "HEAD" ? null : html, { status: lane ? 200 : 503, headers: {
    "content-type": "text/html; charset=utf-8",
    "cache-control": "no-store",
    "content-security-policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff"
  } });
}
__name(gpuPage, "gpuPage");

// src/fast-chat.js
var FAST = "@cf/qwen/qwen2.5-coder-32b-instruct";
var enc = new TextEncoder();
var headers = { "cache-control": "no-store", "access-control-allow-origin": "*" };
var reject = /* @__PURE__ */ __name((status, code) => Response.json({ error: { code } }, { status, headers }), "reject");
async function quickChat(request, env, req, onVisible) {
  const proof = request.headers.get("X-Qwencoin-Work");
  if (!proof || !env?.EDGE_QUOTA || !env?.AI) return reject(403, "free_proof_required");
  if (req.stream !== true || req.community !== void 0 || !["aichat/auto", "auto"].includes(req.model) || !supportedText(req.messages, req) || !Object.keys(req).every((k) => ["model", "messages", "max_tokens", "fast", "stream"].includes(k))) {
    return reject(400, "free_auto_text_only");
  }
  const messages = req.messages.map(({ role, content }) => ({ role, content }));
  if (messages.length > 8) return reject(413, "use_standard_chat");
  const max_tokens = req.max_tokens ?? 512;
  if (!Number.isSafeInteger(max_tokens) || max_tokens < 1 || max_tokens > 512) return reject(400, "invalid_budget");
  const bytes = enc.encode(JSON.stringify(messages)).length;
  if (bytes > 4096) return reject(413, "use_standard_chat");
  const neurons = Math.ceil((bytes + 256) * 0.06 + max_tokens * 0.090909);
  const reserve = await quota(env, "consume", { proof, neurons }).catch(() => reject(503, "fast_unavailable"));
  if (!reserve.ok) return reserve;
  try {
    const stream = await env.AI.run(FAST, {
      messages: [{ role: "system", content: "Answer directly and concisely." }, ...messages],
      max_tokens,
      stream: true
    });
    if (!(stream instanceof ReadableStream)) return reject(503, "fast_unavailable");
    return new Response(openAIStream(stream, onVisible), { headers: {
      ...headers,
      "content-type": "text/event-stream",
      "X-Aichat-Resolved-Model": FAST,
      "X-Aichat-Token-Cap": "512",
      "X-Aichat-Rail": "free_pow",
      "access-control-expose-headers": "X-Aichat-Resolved-Model,X-Aichat-Token-Cap"
    } });
  } catch {
    return reject(503, "fast_unavailable");
  }
}
__name(quickChat, "quickChat");
function openAIStream(stream, onVisible) {
  let buf = "", done = false, pending = "", hidden = false, count2 = 0;
  const dec = new TextDecoder();
  const id = "chatcmpl-" + crypto.randomUUID();
  const chunk = /* @__PURE__ */ __name((ctr, delta, finish_reason = null) => {
    if (onVisible && delta.content?.trim()) {
      onVisible();
      onVisible = null;
    }
    ctr.enqueue(enc.encode("data: " + JSON.stringify({
      id,
      object: "chat.completion.chunk",
      model: FAST,
      choices: [{ index: 0, delta, finish_reason }]
    }) + "\n\n"));
  }, "chunk");
  function visible(ctr, text, end = false) {
    pending += text;
    while (pending) {
      const delimiter = hidden ? "</think>" : "<think>";
      const at = pending.indexOf(delimiter);
      if (at >= 0) {
        if (!hidden && at) chunk(ctr, { content: pending.slice(0, at) });
        pending = pending.slice(at + delimiter.length);
        hidden = !hidden;
        continue;
      }
      let n = 0;
      if (!end) {
        for (let i = 1; i < delimiter.length; i++) if (pending.endsWith(delimiter.slice(0, i))) n = i;
      }
      if (!hidden && pending.length > n) chunk(ctr, { content: pending.slice(0, pending.length - n) });
      pending = pending.slice(pending.length - n);
      break;
    }
  }
  __name(visible, "visible");
  function line(ctr, line2) {
    if (done || !line2.startsWith("data:")) return;
    const data = line2.slice(5).trim();
    if (!data) return;
    const obj = data === "[DONE]" ? null : JSON.parse(data);
    if (obj?.error) throw new Error("Generation failed");
    const choice = obj?.choices?.[0];
    const text = choice?.delta?.content ?? obj?.response;
    if (typeof text === "string") visible(ctr, text);
    if (!obj || choice?.finish_reason || obj.finish_reason) {
      visible(ctr, "", true);
      chunk(ctr, {}, (choice?.finish_reason || obj?.finish_reason) === "length" ? "length" : "stop");
      ctr.enqueue(enc.encode("data: [DONE]\n\n"));
      done = true;
    }
  }
  __name(line, "line");
  return stream.pipeThrough(new TransformStream({
    transform(bytes, ctr) {
      count2 += bytes.byteLength;
      if (count2 > 1048576) throw new Error("Stream exceeded limit");
      buf += dec.decode(bytes, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop();
      for (const l of lines) line(ctr, l);
    },
    flush(ctr) {
      line(ctr, buf + dec.decode());
      if (!done) throw new Error("Incomplete stream");
    }
  }));
}
__name(openAIStream, "openAIStream");

// node_modules/@noble/hashes/_u64.js
var fromNumH = /* @__PURE__ */ __name((n) => n / 2 ** 32 | 0, "fromNumH");
var fromNumL = /* @__PURE__ */ __name((n) => n >>> 0, "fromNumL");
function setU64FromNum(view, byteOffset, n, isLE) {
  const h = fromNumH(n);
  const l = fromNumL(n);
  view.setUint32(byteOffset, isLE ? l : h, isLE);
  view.setUint32(byteOffset + 4, isLE ? h : l, isLE);
}
__name(setU64FromNum, "setU64FromNum");

// node_modules/@noble/hashes/utils.js
function isBytes(a) {
  return a instanceof Uint8Array || ArrayBuffer.isView(a) && a.constructor.name === "Uint8Array" && "BYTES_PER_ELEMENT" in a && a.BYTES_PER_ELEMENT === 1;
}
__name(isBytes, "isBytes");
var atitle = /* @__PURE__ */ __name((title) => title ? `"${title}" ` : "", "atitle");
function anumber(n, title = "") {
  if (typeof n !== "number")
    throw new TypeError(atitle(title) + "expected number, got " + typeof n);
  if (!Number.isSafeInteger(n) || n < 0)
    throw new RangeError(atitle(title) + "expected integer >= 0, got " + n);
  return n;
}
__name(anumber, "anumber");
function abool(value, title = "") {
  if (typeof value !== "boolean")
    throw new TypeError(atitle(title) + "expected boolean, got type=" + typeof value);
  return value;
}
__name(abool, "abool");
function abytes(value, length, title = "") {
  if (isBytes(value) && (length === void 0 || value.length === length))
    return value;
  if (length !== void 0)
    anumber(length, "length");
  const bytes = isBytes(value);
  const ofLen = length !== void 0 ? ` of length ${length}` : "";
  const got = bytes ? `length=${value.length}` : `type=${typeof value}`;
  const message = atitle(title) + "expected Uint8Array" + ofLen + ", got " + got;
  if (!bytes)
    throw new TypeError(message);
  throw new RangeError(message);
}
__name(abytes, "abytes");
function aexists(instance, checkFinished = true) {
  if (checkFinished !== true && checkFinished !== false)
    throw new TypeError('"checkFinished" expected boolean, got type=' + typeof checkFinished);
  if (instance.destroyed)
    throw new Error("hash was destroyed");
  if (checkFinished && instance.finished)
    throw new Error("digest() was already called");
}
__name(aexists, "aexists");
function aoutput(out, instance) {
  abytes(out, void 0, "output");
  const min = instance.outputLen;
  if (!(out.length >= min)) {
    throw new RangeError('"output" expected length >= ' + min);
  }
}
__name(aoutput, "aoutput");
function createView(arr) {
  return new DataView(arr.buffer, arr.byteOffset, arr.byteLength);
}
__name(createView, "createView");
var hasHexBuiltin = /* @__PURE__ */ (() => (
  // @ts-ignore
  typeof Uint8Array.from([]).toHex === "function" && typeof Uint8Array.fromHex === "function"
))();
var hexes = /* @__PURE__ */ Array.from({ length: 256 }, (_, i) => i.toString(16).padStart(2, "0"));
function bytesToHex(bytes) {
  abytes(bytes);
  if (hasHexBuiltin)
    return bytes.toHex();
  const batch = [];
  let hex = "";
  for (const byte of bytes) {
    batch.push(hexes[byte]);
    if (batch.length === 4096) {
      hex += batch.join("");
      batch.length = 0;
    }
  }
  return hex + batch.join("");
}
__name(bytesToHex, "bytesToHex");
function asciiToBase16(ch) {
  return ch >= 48 && ch <= 57 ? ch - 48 : ch >= 65 && ch <= 70 ? ch - (65 - 10) : ch >= 97 && ch <= 102 ? ch - (97 - 10) : void 0;
}
__name(asciiToBase16, "asciiToBase16");
function hexToBytes(hex) {
  if (typeof hex !== "string")
    throw new TypeError("hex string expected, got " + typeof hex);
  if (hasHexBuiltin) {
    try {
      return Uint8Array.fromHex(hex);
    } catch (error) {
      if (error instanceof SyntaxError)
        throw new RangeError(error.message);
      throw error;
    }
  }
  const hl = hex.length;
  const al = hl / 2;
  if (hl % 2)
    throw new RangeError("hex string expected, got unpadded hex of length " + hl);
  const array = new Uint8Array(al);
  for (let ai = 0, hi = 0; ai < al; ai++, hi += 2) {
    const n1 = asciiToBase16(hex.charCodeAt(hi));
    const n2 = asciiToBase16(hex.charCodeAt(hi + 1));
    if (n1 === void 0 || n2 === void 0) {
      const char = hex[hi] + hex[hi + 1];
      throw new RangeError('hex string expected, got non-hex character "' + char + '" at index ' + hi);
    }
    array[ai] = n1 * 16 + n2;
  }
  return array;
}
__name(hexToBytes, "hexToBytes");
function concatBytes(...arrays) {
  let sum = 0;
  for (let i = 0; i < arrays.length; i++) {
    const a = arrays[i];
    abytes(a);
    sum += a.length;
  }
  const res = new Uint8Array(sum);
  for (let i = 0, pad = 0; i < arrays.length; i++) {
    const a = arrays[i];
    res.set(a, pad);
    pad += a.length;
  }
  return res;
}
__name(concatBytes, "concatBytes");
function _wrapShortHash(stateful, maxLen, direct, onlyDefaultOpts = false) {
  const U8_PROTOTYPE = Uint8Array.prototype;
  const GET_PROTOTYPE = Object.getPrototypeOf;
  const IS_VIEW = ArrayBuffer.isView;
  const HAS_OWN = Object.prototype.hasOwnProperty;
  const GET_TAG = Object.getOwnPropertyDescriptor(GET_PROTOTYPE(U8_PROTOTYPE), Symbol.toStringTag).get;
  const oneShot = /* @__PURE__ */ __name((msg, opts) => (
    // These intrinsic checks cannot invoke input-controlled code: Proxies fail isView before
    // getPrototypeOf, while subclasses, Buffer, cross-realm views, and forged metadata stay on the
    // stateful path. Passing all checks guarantees a plain Uint8Array, so abytes(msg) is skipped.
    onlyDefaultOpts && opts !== void 0 || !IS_VIEW(msg) || GET_PROTOTYPE(msg) !== U8_PROTOTYPE || GET_TAG.call(msg) !== "Uint8Array" || HAS_OWN.call(msg, "length") || HAS_OWN.call(msg, "buffer") || HAS_OWN.call(msg, "byteOffset") || HAS_OWN.call(msg, "byteLength") || msg.length > maxLen ? stateful(msg, opts) : direct(msg, msg.length)
  ), "oneShot");
  return Object.freeze(Object.assign(oneShot, stateful));
}
__name(_wrapShortHash, "_wrapShortHash");
function _initHasher(hashC, hashCons, info) {
  const tmp = hashCons(void 0);
  hashC.outputLen = tmp.outputLen;
  hashC.blockLen = tmp.blockLen;
  hashC.canXOF = tmp.canXOF;
  hashC.create = (opts) => hashCons(opts);
  if (info)
    Object.assign(hashC, info);
  return Object.freeze(hashC);
}
__name(_initHasher, "_initHasher");
function _createHasher(hashCons, info) {
  const hashC = /* @__PURE__ */ __name((msg, opts) => {
    const h = hashCons(opts);
    try {
      return h.update(msg).digest();
    } catch (error) {
      h.destroy();
      throw error;
    }
  }, "hashC");
  return _initHasher(hashC, hashCons, info);
}
__name(_createHasher, "_createHasher");
function randomBytes(bytesLength = 32) {
  anumber(bytesLength, "bytesLength");
  const cr = typeof globalThis === "object" ? globalThis.crypto : null;
  if (typeof cr?.getRandomValues !== "function")
    throw new Error("crypto.getRandomValues must be defined");
  if (bytesLength > 65536)
    throw new RangeError(`"bytesLength" expected <= 65536, got ${bytesLength}`);
  return cr.getRandomValues(new Uint8Array(bytesLength));
}
__name(randomBytes, "randomBytes");
var oidNist = /* @__PURE__ */ __name((suffix) => ({
  // Current NIST hashAlgs suffixes used here fit in one DER subidentifier octet.
  // Larger suffix values would need base-128 OID encoding and a different length byte.
  oid: Uint8Array.from([6, 9, 96, 134, 72, 1, 101, 3, 4, 2, suffix])
}), "oidNist");

// node_modules/@noble/hashes/_md.js
var HashMD = class {
  static {
    __name(this, "HashMD");
  }
  blockLen;
  outputLen;
  canXOF = false;
  padOffset;
  isLE;
  // For partial updates less than block size
  buffer;
  view;
  finished = false;
  length = 0;
  pos = 0;
  destroyed = false;
  constructor(blockLen, outputLen, padOffset, isLE) {
    anumber(blockLen, "blockLen");
    anumber(outputLen, "outputLen");
    anumber(padOffset, "padOffset");
    abool(isLE, "isLE");
    this.blockLen = blockLen;
    this.outputLen = outputLen;
    this.padOffset = padOffset;
    this.isLE = isLE;
    this.buffer = new Uint8Array(blockLen);
    this.view = createView(this.buffer);
  }
  update(data) {
    aexists(this);
    abytes(data);
    const { view, buffer, blockLen } = this;
    const len = data.length;
    let processed = false;
    for (let pos = 0; pos < len; ) {
      const take = Math.min(blockLen - this.pos, len - pos);
      if (take === blockLen) {
        if (len - pos < 2 * blockLen && data.byteLength - pos >= blockLen) {
          buffer.set(len === blockLen ? data : data.subarray(pos, pos + blockLen));
          this.process(view, 0);
          buffer.fill(0);
          pos += blockLen;
          processed = true;
          continue;
        }
        const dataView = createView(data);
        for (; blockLen <= len - pos; pos += blockLen)
          this.process(dataView, pos);
        processed = true;
        continue;
      }
      buffer.set(pos === 0 && take === len ? data : data.subarray(pos, pos + take), this.pos);
      this.pos += take;
      pos += take;
      if (this.pos === blockLen) {
        this.process(view, 0);
        this.pos = 0;
        processed = true;
      }
    }
    this.length += data.length;
    if (processed)
      this.roundClean();
    return this;
  }
  digestInto(out) {
    aexists(this);
    aoutput(out, this);
    this.finished = true;
    const { buffer, view, blockLen, isLE } = this;
    let { pos } = this;
    buffer[pos++] = 128;
    buffer.fill(0, pos);
    if (this.padOffset > blockLen - pos) {
      this.process(view, 0);
      buffer.fill(0);
    }
    setU64FromNum(view, blockLen - 8, this.length * 8, isLE);
    this.process(view, 0);
    this.roundClean();
    const len = this.outputLen;
    const outLen = len / 4;
    const state = this.get();
    if (len % 4 || outLen > state.length)
      throw new Error("invalid outputLen");
    for (let i = 0, p = 0; i < outLen; i++, p += 4) {
      const w = state[i];
      if (isLE) {
        out[p] = w;
        out[p + 1] = w >>> 8;
        out[p + 2] = w >>> 16;
        out[p + 3] = w >>> 24;
      } else {
        out[p] = w >>> 24;
        out[p + 1] = w >>> 16;
        out[p + 2] = w >>> 8;
        out[p + 3] = w;
      }
    }
  }
  digest() {
    const { buffer, outputLen } = this;
    this.digestInto(buffer);
    const res = buffer.slice(0, outputLen);
    this.destroy();
    return res;
  }
  _cloneIntoMeta(to) {
    const { buffer, length, finished, destroyed, pos } = this;
    to.destroyed = destroyed;
    to.finished = finished;
    to.length = length;
    to.pos = pos;
    if (pos)
      to.buffer.set(buffer);
    return to;
  }
  clone() {
    return this._cloneInto();
  }
};
function _primeRoots(out, fn, check) {
  let h = 0;
  for (let p = 2, i = 0; i < out.length; p++) {
    let d = 2;
    while (p % d)
      d++;
    if (d === p) {
      const w = fn(p) % 1 * 2 ** 32 | 0;
      out[i++] = w;
      h = (h << 5) - h + w | 0;
    }
  }
  if (h !== check)
    throw new Error("invalid SHA2 constants");
  return out;
}
__name(_primeRoots, "_primeRoots");
var SHA256_IV = /* @__PURE__ */ _primeRoots(
  /* @__PURE__ */ new Uint32Array(8),
  Math.sqrt,
  -1516613119
);

// node_modules/@noble/hashes/sha2.js
var SHA256_K = /* @__PURE__ */ _primeRoots(
  /* @__PURE__ */ new Int32Array(64),
  Math.cbrt,
  -366505483
);
var SHA256_W = /* @__PURE__ */ new Int32Array(/* @__PURE__ */ new ArrayBuffer(64));
var sha256OneShotBusy = false;
function setBig32(out, pos, word) {
  out[pos] = word >>> 24;
  out[pos + 1] = word >>> 16;
  out[pos + 2] = word >>> 8;
  out[pos + 3] = word;
}
__name(setBig32, "setBig32");
var SHA256_S = /* @__PURE__ */ new Int32Array(8);
function sha256Compress(S, W) {
  let A = S[0], B = S[1], C = S[2], D = S[3], E = S[4], F = S[5], G = S[6], H = S[7];
  let T1 = 0, T2 = 0;
  for (let i = 0; i < 64; i += 2) {
    const j = i & 15;
    let w0 = W[j];
    if (i >= 16) {
      const W15 = W[j + 1 & 15], W2 = W[j + 14 & 15];
      w0 = (w0 + ((W15 >>> 7 | W15 << 25) ^ (W15 >>> 18 | W15 << 14) ^ W15 >>> 3) | 0) + (W[j + 9 & 15] + ((W2 >>> 17 | W2 << 15) ^ (W2 >>> 19 | W2 << 13) ^ W2 >>> 10) | 0) | 0;
      W[j] = w0;
    }
    T1 = ((H + SHA256_K[i] | 0) + w0 | 0) + (G ^ E & (F ^ G)) | 0;
    T1 = T1 + ((E >>> 6 | E << 26) ^ (E >>> 11 | E << 21) ^ (E >>> 25 | E << 7)) | 0;
    T2 = ((A >>> 2 | A << 30) ^ (A >>> 13 | A << 19) ^ (A >>> 22 | A << 10)) + (A & B ^ C & (A ^ B)) | 0;
    H = G;
    G = F;
    F = E;
    E = D + T1 | 0;
    D = C;
    C = B;
    B = A;
    A = T1 + T2 | 0;
    const j1 = i + 1 & 15;
    let w1 = W[j1];
    if (i >= 16) {
      const W15 = W[j1 + 1 & 15], W2 = W[j1 + 14 & 15];
      w1 = (w1 + ((W15 >>> 7 | W15 << 25) ^ (W15 >>> 18 | W15 << 14) ^ W15 >>> 3) | 0) + (W[j1 + 9 & 15] + ((W2 >>> 17 | W2 << 15) ^ (W2 >>> 19 | W2 << 13) ^ W2 >>> 10) | 0) | 0;
      W[j1] = w1;
    }
    T1 = ((H + SHA256_K[i + 1] | 0) + w1 | 0) + (G ^ E & (F ^ G)) | 0;
    T1 = T1 + ((E >>> 6 | E << 26) ^ (E >>> 11 | E << 21) ^ (E >>> 25 | E << 7)) | 0;
    T2 = ((A >>> 2 | A << 30) ^ (A >>> 13 | A << 19) ^ (A >>> 22 | A << 10)) + (A & B ^ C & (A ^ B)) | 0;
    H = G;
    G = F;
    F = E;
    E = D + T1 | 0;
    D = C;
    C = B;
    B = A;
    A = T1 + T2 | 0;
  }
  S[0] = A + S[0] | 0;
  S[1] = B + S[1] | 0;
  S[2] = C + S[2] | 0;
  S[3] = D + S[3] | 0;
  S[4] = E + S[4] | 0;
  S[5] = F + S[5] | 0;
  S[6] = G + S[6] | 0;
  S[7] = H + S[7] | 0;
}
__name(sha256Compress, "sha256Compress");
function sha256OneShotCore(input, len, IV, outputLen, W, S) {
  S.set(IV);
  for (let start = 0; ; start += 64) {
    const blockLen = Math.min(64, Math.max(0, len - start));
    let pos = 0;
    for (; pos + 4 <= blockLen; pos += 4) {
      const offset = start + pos;
      W[pos >>> 2] = input[offset] << 24 | input[offset + 1] << 16 | input[offset + 2] << 8 | input[offset + 3];
    }
    for (let i = pos >>> 2; i < 16; i++)
      W[i] = 0;
    let word = 0;
    let shift = 24;
    for (; pos < blockLen; pos++, shift -= 8)
      word |= input[start + pos] << shift;
    if (len >= start && blockLen < 64)
      W[pos >>> 2] = word | 128 << shift;
    const last = len - start < 56;
    if (last)
      W[15] = len * 8;
    sha256Compress(S, W);
    if (last)
      break;
  }
  const out = new Uint8Array(outputLen);
  for (let pos = 0; pos < outputLen; pos += 4)
    setBig32(out, pos, S[pos >>> 2]);
  return out;
}
__name(sha256OneShotCore, "sha256OneShotCore");
function sha256HashOneShot(input, len, IV, outputLen) {
  const shared = !sha256OneShotBusy;
  const W = shared ? SHA256_W : new Int32Array(16);
  const S = shared ? SHA256_S : new Int32Array(8);
  if (shared)
    sha256OneShotBusy = true;
  try {
    return sha256OneShotCore(input, len, IV, outputLen, W, S);
  } finally {
    for (let i = 0; i < 16; i++)
      W[i] = 0;
    for (let i = 0; i < 8; i++)
      S[i] = 0;
    if (shared)
      sha256OneShotBusy = false;
  }
}
__name(sha256HashOneShot, "sha256HashOneShot");
function sha256Wrap(stateful, IV) {
  const outputLen = stateful.outputLen;
  return _wrapShortHash(stateful, 119, (input, len) => sha256HashOneShot(input, len, IV, outputLen));
}
__name(sha256Wrap, "sha256Wrap");
var SHA2_32B = class extends HashMD {
  static {
    __name(this, "SHA2_32B");
  }
  // Chaining value in one Int32Array(8), updated in place by the shared sha256Compress().
  S;
  constructor(outputLen, IV) {
    super(64, outputLen, 8, false);
    const S = new Int32Array(8);
    S.set(IV);
    this.S = S;
  }
  get() {
    return this.S;
  }
  _cloneInto(to) {
    (to ||= new this.constructor()).S.set(this.S);
    return this._cloneIntoMeta(to);
  }
  process(view, offset) {
    for (let i = 0; i < 16; i++, offset += 4)
      SHA256_W[i] = view.getInt32(offset, false);
    sha256Compress(this.S, SHA256_W);
  }
  roundClean() {
    for (let i = 0; i < 16; i++)
      SHA256_W[i] = 0;
  }
  destroy() {
    this.destroyed = true;
    this.buffer.fill(0);
    for (let i = 0; i < 8; i++)
      this.S[i] = 0;
  }
};
var _SHA256 = class extends SHA2_32B {
  static {
    __name(this, "_SHA256");
  }
  constructor() {
    super(32, SHA256_IV);
  }
};
var sha256 = /* @__PURE__ */ sha256Wrap(
  /* @__PURE__ */ _createHasher(() => new _SHA256(), /* @__PURE__ */ oidNist(1)),
  SHA256_IV
);

// node_modules/@noble/curves/utils.js
function aarray(item, title, inner = () => {
}) {
  if (!Array.isArray(item))
    throw new TypeError(`"${title}" expected array, got type=${typeof item}`);
  for (let i = 0; i < item.length; i++)
    inner(item[i], `${title}[${i}]`);
  return item;
}
__name(aarray, "aarray");
var abytes2 = /* @__PURE__ */ __name((value, length, title) => abytes(value, length, title), "abytes");
var anumber2 = anumber;
function aobject(value, title = "object") {
  if (value === null || typeof value !== "object" || Array.isArray(value) || ArrayBuffer.isView(value) || Object.prototype.toString.call(value) !== "[object Object]")
    throw new TypeError(title === "object" ? "expected valid options object" : `"${title}" expected object, got type=${typeof value}`);
  return value;
}
__name(aobject, "aobject");
var hasOwn = /* @__PURE__ */ __name((o, k) => Object.prototype.hasOwnProperty.call(o, k), "hasOwn");
function _getOwnOption(options, key) {
  const o = options;
  if (hasOwn(o, key))
    return options[key];
  if (!(key in o))
    return void 0;
  for (let p = Object.getPrototypeOf(o); p !== null; p = Object.getPrototypeOf(p)) {
    if (!hasOwn(p, key))
      continue;
    if (p === Object.prototype)
      return void 0;
    throw new TypeError(`param "${String(key)}" is invalid: expected own property`);
  }
  return void 0;
}
__name(_getOwnOption, "_getOwnOption");
function afunction(value, title) {
  if (typeof value !== "function")
    throw new TypeError(`"${title}" is invalid: expected function, got ${typeof value}`);
  return value;
}
__name(afunction, "afunction");
var bytesToHex2 = bytesToHex;
var concatBytes2 = /* @__PURE__ */ __name((...arrays) => concatBytes(...arrays), "concatBytes");
var hexToBytes2 = /* @__PURE__ */ __name((hex) => hexToBytes(hex), "hexToBytes");
var isBytes2 = isBytes;
var randomBytes2 = /* @__PURE__ */ __name((bytesLength) => randomBytes(bytesLength), "randomBytes");
var _0n = /* @__PURE__ */ BigInt(0);
var _1n = /* @__PURE__ */ BigInt(1);
var atitle2 = /* @__PURE__ */ __name((title) => title ? `"${title}" ` : "", "atitle");
function abool2(value, title = "") {
  if (typeof value !== "boolean")
    throw new TypeError(atitle2(title) + "expected boolean, got type=" + typeof value);
  return value;
}
__name(abool2, "abool");
function abignumber(n) {
  if (typeof n === "bigint") {
    if (!isPosBig(n))
      throw new RangeError("positive bigint expected, got " + n);
  } else
    anumber2(n);
  return n;
}
__name(abignumber, "abignumber");
function asafenumber(value, title = "") {
  if (typeof value !== "number") {
    const prefix = title && `"${title}" `;
    throw new TypeError(prefix + "expected number, got type=" + typeof value);
  }
  if (!Number.isSafeInteger(value)) {
    const prefix = title && `"${title}" `;
    throw new RangeError(prefix + "expected safe integer, got " + value);
  }
}
__name(asafenumber, "asafenumber");
function hexToNumber(hex) {
  if (typeof hex !== "string")
    throw new TypeError("hex string expected, got " + typeof hex);
  return hex === "" ? _0n : BigInt("0x" + hex);
}
__name(hexToNumber, "hexToNumber");
function bytesToNumberBE(bytes) {
  return hexToNumber(bytesToHex(bytes));
}
__name(bytesToNumberBE, "bytesToNumberBE");
function bytesToNumberLE(bytes) {
  return hexToNumber(bytesToHex(copyBytes(abytes(bytes)).reverse()));
}
__name(bytesToNumberLE, "bytesToNumberLE");
function numberToBytesBE(n, len) {
  anumber(len);
  if (len === 0)
    throw new Error("zero output length is invalid");
  n = abignumber(n);
  const expectedLen = len * 2;
  const hex = n.toString(16);
  if (hex.length > expectedLen)
    throw new RangeError("number is too large");
  return hexToBytes(hex.padStart(expectedLen, "0"));
}
__name(numberToBytesBE, "numberToBytesBE");
function numberToBytesLE(n, len) {
  return numberToBytesBE(n, len).reverse();
}
__name(numberToBytesLE, "numberToBytesLE");
function copyBytes(bytes) {
  return Uint8Array.from(abytes2(bytes));
}
__name(copyBytes, "copyBytes");
function asciiToBytes(ascii) {
  if (typeof ascii !== "string")
    throw new TypeError("ascii string expected, got " + typeof ascii);
  return Uint8Array.from(ascii, (c, i) => {
    const charCode = c.charCodeAt(0);
    if (c.length !== 1 || charCode > 127) {
      throw new RangeError(`string contains non-ASCII character "${ascii[i]}" with code ${charCode} at position ${i}`);
    }
    return charCode;
  });
}
__name(asciiToBytes, "asciiToBytes");
function isPosBig(n) {
  return typeof n === "bigint" && _0n <= n;
}
__name(isPosBig, "isPosBig");
function inRange(n, min, max) {
  return isPosBig(n) && isPosBig(min) && isPosBig(max) && min <= n && n < max;
}
__name(inRange, "inRange");
function aInRange(title, n, min, max) {
  if (!inRange(n, min, max))
    throw new RangeError("expected valid " + title + ": " + min + " <= n < " + max + ", got " + n);
}
__name(aInRange, "aInRange");
function bitLen(n) {
  if (n < _0n)
    throw new Error("expected non-negative bigint, got " + n);
  return n === _0n ? 0 : n.toString(2).length;
}
__name(bitLen, "bitLen");
var bitMask = /* @__PURE__ */ __name((n) => {
  anumber2(n, "n");
  return (_1n << BigInt(n)) - _1n;
}, "bitMask");
function validateObject(object, fields = {}, optFields = {}, title = "object") {
  aobject(object, title);
  aobject(fields, "fields");
  aobject(optFields, "optFields");
  function checkField(fieldName, expectedType, isOpt) {
    const label = title === "object" ? `param "${String(fieldName)}"` : `"${title}.${String(fieldName)}"`;
    let val;
    if (!isOpt && expectedType === "function") {
      val = object[fieldName];
    } else {
      try {
        val = _getOwnOption(object, fieldName);
      } catch {
        throw new TypeError(`${label} is invalid: expected own property`);
      }
    }
    if (isOpt && val === void 0)
      return;
    const current = typeof val;
    if (current !== expectedType || val === null)
      throw new TypeError(`${label} is invalid: expected ${expectedType}, got ${current}`);
  }
  __name(checkField, "checkField");
  const iter = /* @__PURE__ */ __name((f, isOpt) => Object.entries(f).forEach(([k, v]) => checkField(k, v, isOpt)), "iter");
  iter(fields, false);
  iter(optFields, true);
}
__name(validateObject, "validateObject");

// node_modules/@noble/curves/abstract/modular.js
var _0n2 = /* @__PURE__ */ BigInt(0);
var _1n2 = /* @__PURE__ */ BigInt(1);
var _2n = /* @__PURE__ */ BigInt(2);
var _3n = /* @__PURE__ */ BigInt(3);
var _4n = /* @__PURE__ */ BigInt(4);
var _5n = /* @__PURE__ */ BigInt(5);
var _7n = /* @__PURE__ */ BigInt(7);
var _8n = /* @__PURE__ */ BigInt(8);
var _9n = /* @__PURE__ */ BigInt(9);
var _15n = /* @__PURE__ */ BigInt(15);
var _16n = /* @__PURE__ */ BigInt(16);
var POW_WINDOWED_MIN = /* @__PURE__ */ BigInt("0x10000000000000000");
function mod(a, b) {
  if (b <= _0n2)
    throw new Error("mod: expected positive modulus, got " + b);
  const result = a % b;
  return result >= _0n2 ? result : b + result;
}
__name(mod, "mod");
function pow(num2, power, modulo) {
  if (modulo <= _1n2)
    throw new Error("pow: expected modulus > 1, got " + modulo);
  if (typeof power !== "bigint")
    throw new TypeError("invalid exponent: expected bigint, got " + typeof power);
  if (power < _0n2)
    throw new Error("invalid exponent, negatives unsupported");
  if (power === _0n2)
    return _1n2;
  if (power === _1n2)
    return num2;
  let d = num2 % modulo;
  if (d < _0n2)
    d += modulo;
  if (power < POW_WINDOWED_MIN) {
    let p2 = _1n2;
    while (power > _0n2) {
      if (power & _1n2)
        p2 = p2 * d % modulo;
      d = d * d % modulo;
      power >>= _1n2;
    }
    return p2;
  }
  const digits = [];
  while (power > _0n2) {
    digits.push(Number(power & _15n));
    power >>= _4n;
  }
  const table = new Array(16);
  table[0] = _1n2;
  table[1] = d;
  for (let i = 2; i < 16; i++)
    table[i] = table[i - 1] * d % modulo;
  let p = table[digits[digits.length - 1]];
  for (let w = digits.length - 2; w >= 0; w--) {
    p = p * p % modulo;
    p = p * p % modulo;
    p = p * p % modulo;
    p = p * p % modulo;
    const digit = digits[w];
    if (digit !== 0)
      p = p * table[digit] % modulo;
  }
  return p;
}
__name(pow, "pow");
function pow2(x, power, modulo) {
  if (modulo <= _1n2)
    throw new Error("pow2: expected modulus > 1, got " + modulo);
  if (power < _0n2)
    throw new Error("pow2: expected non-negative exponent, got " + power);
  let res = x;
  while (power-- > _0n2) {
    res *= res;
    res %= modulo;
  }
  return res;
}
__name(pow2, "pow2");
function invert(number, modulo) {
  if (number === _0n2)
    throw new Error("invert: expected non-zero number");
  if (modulo <= _1n2)
    throw new Error("invert: expected modulus > 1, got " + modulo);
  let a = mod(number, modulo);
  let b = modulo;
  let x = _0n2, u = _1n2;
  while (a !== _0n2) {
    const q = b / a;
    const r = b - a * q;
    const m = x - u * q;
    b = a, a = r, x = u, u = m;
  }
  const gcd = b;
  if (gcd !== _1n2)
    throw new Error("invert: does not exist");
  return mod(x, modulo);
}
__name(invert, "invert");
function assertIsSquare(Fp, root, n) {
  const F = Fp;
  if (!F.eql(F.sqr(root), n))
    throw new Error("Cannot find square root");
}
__name(assertIsSquare, "assertIsSquare");
function aoddModulus(order, fnName) {
  if ((order & _1n2) === _0n2)
    throw new Error(fnName + ": expected odd modulus, got " + order);
}
__name(aoddModulus, "aoddModulus");
function sqrt3mod4(Fp, n) {
  const F = Fp;
  const p1div4 = (F.ORDER + _1n2) / _4n;
  const root = F.pow(n, p1div4);
  assertIsSquare(F, root, n);
  return root;
}
__name(sqrt3mod4, "sqrt3mod4");
function sqrt5mod8(Fp, n) {
  const F = Fp;
  const p5div8 = (F.ORDER - _5n) / _8n;
  const n2 = F.mul(n, _2n);
  const v = F.pow(n2, p5div8);
  const nv = F.mul(n, v);
  const i = F.mul(F.mul(nv, _2n), v);
  const root = F.mul(nv, F.sub(i, F.ONE));
  assertIsSquare(F, root, n);
  return root;
}
__name(sqrt5mod8, "sqrt5mod8");
function sqrt9mod16(P) {
  const Fp_ = Field(P);
  const tn = tonelliShanks(P);
  const c1 = tn(Fp_, Fp_.neg(Fp_.ONE));
  const c2 = tn(Fp_, c1);
  const c3 = tn(Fp_, Fp_.neg(c1));
  const c4 = (P + _7n) / _16n;
  return ((Fp, n) => {
    const F = Fp;
    let tv1 = F.pow(n, c4);
    let tv2 = F.mul(tv1, c1);
    const tv3 = F.mul(tv1, c2);
    const tv4 = F.mul(tv1, c3);
    const e1 = F.eql(F.sqr(tv2), n);
    const e2 = F.eql(F.sqr(tv3), n);
    tv1 = F.cmov(tv1, tv2, e1);
    tv2 = F.cmov(tv4, tv3, e2);
    const e3 = F.eql(F.sqr(tv2), n);
    const root = F.cmov(tv1, tv2, e3);
    assertIsSquare(F, root, n);
    return root;
  });
}
__name(sqrt9mod16, "sqrt9mod16");
function tonelliShanks(P) {
  if (P < _3n)
    throw new Error("sqrt is not defined for small field");
  aoddModulus(P, "tonelliShanks");
  let Q = P - _1n2;
  let S = 0;
  while (Q % _2n === _0n2) {
    Q /= _2n;
    S++;
  }
  let Z = _2n;
  const _Fp = Field(P);
  while (FpLegendre(_Fp, Z) === 1) {
    if (Z++ > 1e3)
      throw new Error("Cannot find square root: probably non-prime P");
  }
  if (S === 1)
    return sqrt3mod4;
  let cc = _Fp.pow(Z, Q);
  const Q1div2 = (Q + _1n2) / _2n;
  return /* @__PURE__ */ __name(function tonelliSlow(Fp, n) {
    const F = Fp;
    if (F.is0(n))
      return n;
    if (FpLegendre(F, n) !== 1)
      throw new Error("Cannot find square root");
    let M = S;
    let c = F.mul(F.ONE, cc);
    let t = F.pow(n, Q);
    let R = F.pow(n, Q1div2);
    while (!F.eql(t, F.ONE)) {
      if (F.is0(t))
        throw new Error("Cannot find square root: probably non-prime P");
      let i = 1;
      let t_tmp = F.sqr(t);
      while (!F.eql(t_tmp, F.ONE)) {
        i++;
        t_tmp = F.sqr(t_tmp);
        if (i === M)
          throw new Error("Cannot find square root");
      }
      const exponent = _1n2 << BigInt(M - i - 1);
      const b = F.pow(c, exponent);
      M = i;
      c = F.sqr(b);
      t = F.mul(t, c);
      R = F.mul(R, b);
    }
    return R;
  }, "tonelliSlow");
}
__name(tonelliShanks, "tonelliShanks");
function FpSqrt(P) {
  aoddModulus(P, "Fp.sqrt");
  if (P % _4n === _3n)
    return sqrt3mod4;
  if (P % _8n === _5n)
    return sqrt5mod8;
  if (P % _16n === _9n)
    return sqrt9mod16(P);
  return tonelliShanks(P);
}
__name(FpSqrt, "FpSqrt");
var FIELD_FIELDS = [
  "create",
  "isValid",
  "is0",
  "neg",
  "inv",
  "sqrt",
  "sqr",
  "eql",
  "add",
  "sub",
  "mul",
  "pow",
  "div",
  "addN",
  "subN",
  "mulN",
  "sqrN"
];
function validateField(field) {
  aobject(field, "field");
  if (typeof field.ORDER !== "bigint")
    throw new TypeError('param "ORDER" is invalid: expected bigint, got ' + typeof field.ORDER);
  asafenumber(field.BYTES, "BYTES");
  asafenumber(field.BITS, "BITS");
  for (const name of FIELD_FIELDS)
    afunction(field[name], "field." + name);
  if (field.BYTES < 1 || field.BITS < 1)
    throw new Error("invalid field: expected BYTES/BITS > 0");
  if (field.ORDER <= _1n2)
    throw new Error("invalid field: expected ORDER > 1, got " + field.ORDER);
  return field;
}
__name(validateField, "validateField");
function FpInvertBatch(Fp, nums, passZero = false) {
  validateField(Fp);
  aarray(nums, "nums");
  abool2(passZero, "passZero");
  const F = Fp;
  const inverted = new Array(nums.length).fill(passZero ? F.ZERO : void 0);
  const multipliedAcc = nums.reduce((acc, num2, i) => {
    if (F.is0(num2))
      return acc;
    inverted[i] = acc;
    return F.mul(acc, num2);
  }, F.ONE);
  const invertedAcc = F.inv(multipliedAcc);
  nums.reduceRight((acc, num2, i) => {
    if (F.is0(num2))
      return acc;
    inverted[i] = F.mul(acc, inverted[i]);
    return F.mul(acc, num2);
  }, invertedAcc);
  return inverted;
}
__name(FpInvertBatch, "FpInvertBatch");
function FpLegendre(Fp, n) {
  validateField(Fp);
  const F = Fp;
  aoddModulus(F.ORDER, "FpLegendre");
  const p1mod2 = (F.ORDER - _1n2) / _2n;
  const powered = F.pow(n, p1mod2);
  const yes = F.eql(powered, F.ONE);
  const zero = F.eql(powered, F.ZERO);
  const no = F.eql(powered, F.neg(F.ONE));
  if (!yes && !zero && !no)
    throw new Error("invalid Legendre symbol result");
  return yes ? 1 : zero ? 0 : -1;
}
__name(FpLegendre, "FpLegendre");
function nLength(n, nBitLength) {
  if (nBitLength !== void 0)
    anumber2(nBitLength);
  if (n <= _0n2)
    throw new Error("invalid n length: expected positive n, got " + n);
  if (nBitLength !== void 0 && nBitLength < 1)
    throw new Error("invalid n length: expected positive bit length, got " + nBitLength);
  const bits = bitLen(n);
  if (nBitLength !== void 0 && nBitLength < bits)
    throw new Error(`invalid n length: expected nBitLength (${nBitLength}) >= bitLen(n) (${bits})`);
  const _nBitLength = nBitLength !== void 0 ? nBitLength : bits;
  const nByteLength = Math.ceil(_nBitLength / 8);
  return { nBitLength: _nBitLength, nByteLength };
}
__name(nLength, "nLength");
var FIELD_SQRT = /* @__PURE__ */ new WeakMap();
var _Field = class {
  static {
    __name(this, "_Field");
  }
  ORDER;
  BITS;
  BYTES;
  isLE;
  ZERO = _0n2;
  ONE = _1n2;
  _lengths;
  _mod;
  constructor(ORDER, opts = {}) {
    if (ORDER <= _1n2)
      throw new Error("invalid field: expected ORDER > 1, got " + ORDER);
    let _nbitLength = void 0;
    this.isLE = false;
    validateObject(opts, {}, {
      BITS: "number",
      sqrt: "function",
      isLE: "boolean",
      allowedLengths: "object",
      modFromBytes: "boolean"
    });
    const BITS = _getOwnOption(opts, "BITS");
    const sqrt = _getOwnOption(opts, "sqrt");
    const isLE = _getOwnOption(opts, "isLE");
    const allowedLengths = _getOwnOption(opts, "allowedLengths");
    const modFromBytes = _getOwnOption(opts, "modFromBytes");
    if (typeof BITS === "number")
      _nbitLength = BITS;
    if (typeof sqrt === "function")
      Object.defineProperty(this, "sqrt", { value: sqrt, enumerable: true });
    if (typeof isLE === "boolean")
      this.isLE = isLE;
    if (allowedLengths)
      this._lengths = Object.freeze(allowedLengths.slice());
    if (typeof modFromBytes === "boolean")
      this._mod = modFromBytes;
    const { nBitLength, nByteLength } = nLength(ORDER, _nbitLength);
    if (nByteLength > 2048)
      throw new Error("invalid field: expected ORDER of <= 2048 bytes");
    this.ORDER = ORDER;
    this.BITS = nBitLength;
    this.BYTES = nByteLength;
    Object.freeze(this);
  }
  create(num2) {
    return mod(num2, this.ORDER);
  }
  isValid(num2) {
    if (typeof num2 !== "bigint")
      throw new TypeError("invalid field element: expected bigint, got " + typeof num2);
    return _0n2 <= num2 && num2 < this.ORDER;
  }
  is0(num2) {
    return num2 === _0n2;
  }
  // is valid and invertible
  isValidNot0(num2) {
    return !this.is0(num2) && this.isValid(num2);
  }
  isOdd(num2) {
    return (num2 & _1n2) === _1n2;
  }
  neg(num2) {
    return mod(-num2, this.ORDER);
  }
  eql(lhs, rhs) {
    return lhs === rhs;
  }
  sqr(num2) {
    return mod(num2 * num2, this.ORDER);
  }
  add(lhs, rhs) {
    return mod(lhs + rhs, this.ORDER);
  }
  sub(lhs, rhs) {
    return mod(lhs - rhs, this.ORDER);
  }
  mul(lhs, rhs) {
    return mod(lhs * rhs, this.ORDER);
  }
  pow(num2, power) {
    return pow(num2, power, this.ORDER);
  }
  div(lhs, rhs) {
    return mod(lhs * invert(rhs, this.ORDER), this.ORDER);
  }
  // Same as above, but doesn't normalize
  sqrN(num2) {
    return num2 * num2;
  }
  addN(lhs, rhs) {
    return lhs + rhs;
  }
  subN(lhs, rhs) {
    return lhs - rhs;
  }
  mulN(lhs, rhs) {
    return lhs * rhs;
  }
  inv(num2) {
    return invert(num2, this.ORDER);
  }
  sqrt(num2) {
    let sqrt = FIELD_SQRT.get(this);
    if (!sqrt)
      FIELD_SQRT.set(this, sqrt = FpSqrt(this.ORDER));
    return sqrt(this, num2);
  }
  toBytes(num2) {
    return this.isLE ? numberToBytesLE(num2, this.BYTES) : numberToBytesBE(num2, this.BYTES);
  }
  fromBytes(bytes, skipValidation = false) {
    abytes2(bytes);
    abool2(skipValidation, "skipValidation");
    const { _lengths: allowedLengths, BYTES, isLE, ORDER, _mod: modFromBytes } = this;
    if (allowedLengths) {
      if (bytes.length < 1 || !allowedLengths.includes(bytes.length) || bytes.length > BYTES) {
        throw new Error("Field.fromBytes: expected " + allowedLengths + " bytes, got " + bytes.length);
      }
      const padded = new Uint8Array(BYTES);
      padded.set(bytes, isLE ? 0 : padded.length - bytes.length);
      bytes = padded;
    }
    if (bytes.length !== BYTES)
      throw new Error("Field.fromBytes: expected " + BYTES + " bytes, got " + bytes.length);
    let scalar = isLE ? bytesToNumberLE(bytes) : bytesToNumberBE(bytes);
    if (modFromBytes)
      scalar = mod(scalar, ORDER);
    if (!skipValidation) {
      if (!this.isValid(scalar))
        throw new Error("invalid field element: outside of range 0..ORDER");
    }
    return scalar;
  }
  // TODO: we don't need it here, move out to separate fn
  invertBatch(lst) {
    return FpInvertBatch(this, lst, true);
  }
  // We can't move this out because Fp6, Fp12 implement it
  // and it's unclear what to return in there.
  cmov(a, b, condition) {
    abool2(condition, "condition");
    return condition ? b : a;
  }
};
function Field(ORDER, opts = {}) {
  Object.freeze(_Field.prototype);
  return new _Field(ORDER, opts);
}
__name(Field, "Field");
function getFieldBytesLength(fieldOrder) {
  if (typeof fieldOrder !== "bigint")
    throw new Error("field order must be bigint");
  if (fieldOrder <= _1n2)
    throw new Error("field order must be greater than 1");
  const bitLength = bitLen(fieldOrder - _1n2);
  return Math.ceil(bitLength / 8);
}
__name(getFieldBytesLength, "getFieldBytesLength");
function getMinHashLength(fieldOrder) {
  const length = getFieldBytesLength(fieldOrder);
  return length + Math.ceil(length / 2);
}
__name(getMinHashLength, "getMinHashLength");
function mapHashToField(key, fieldOrder, isLE = false) {
  abytes2(key);
  abool2(isLE, "isLE");
  const len = key.length;
  const fieldLen = getFieldBytesLength(fieldOrder);
  const minLen = Math.max(getMinHashLength(fieldOrder), 16);
  if (len < minLen || len > 1024)
    throw new Error("expected " + minLen + "-1024 bytes of input, got " + len);
  const num2 = isLE ? bytesToNumberLE(key) : bytesToNumberBE(key);
  const reduced = mod(num2, fieldOrder - _1n2) + _1n2;
  return isLE ? numberToBytesLE(reduced, fieldLen) : numberToBytesBE(reduced, fieldLen);
}
__name(mapHashToField, "mapHashToField");

// node_modules/@noble/curves/abstract/curve.js
var _0n3 = /* @__PURE__ */ BigInt(0);
var _1n3 = /* @__PURE__ */ BigInt(1);
var _4n2 = /* @__PURE__ */ BigInt(4);
var BLIND_BYTES = 16;
var BLIND_BITS = 128;
var FW_WINDOW = 5;
var TABLE_BYTES_MAX = /* @__PURE__ */ (() => 2 ** 31)();
function validatePointCons(Point) {
  const pc = Point;
  if (typeof pc !== "function")
    throw new TypeError('"Point" expected constructor, got type=' + typeof Point);
  afunction(pc.fromAffine, "Point.fromAffine");
  afunction(pc.fromBytes, "Point.fromBytes");
  afunction(pc.fromHex, "Point.fromHex");
  aobject(pc.BASE, "Point.BASE");
  aobject(pc.ZERO, "Point.ZERO");
  validateField(pc.Fp);
  validateField(pc.Fn);
}
__name(validatePointCons, "validatePointCons");
function normalizeZ(c, points) {
  validatePointCons(c);
  validateMSMPoints(points, c);
  const invertedZs = FpInvertBatch(c.Fp, points.map((p) => p.Z));
  return points.map((p, i) => c.fromAffine(p.toAffine(invertedZs[i])));
}
__name(normalizeZ, "normalizeZ");
function validateW(W, bits, min = 1) {
  anumber2(W, "windowSize");
  if (W < min || W > bits)
    throw new RangeError("invalid window size, expected [" + min + ".." + bits + "], got W=" + W);
}
__name(validateW, "validateW");
function validateTableBytes(numPoints, fpBytes) {
  const bytes = numPoints * (4 * fpBytes + 128);
  if (bytes > TABLE_BYTES_MAX)
    throw new RangeError("invalid window size: table would need ~" + Math.ceil(bytes / 2 ** 20) + " MiB, max " + TABLE_BYTES_MAX / 2 ** 20 + " MiB");
}
__name(validateTableBytes, "validateTableBytes");
function probeRandomBytes(randomBytes3, length) {
  if (randomBytes3 === void 0)
    return void 0;
  afunction(randomBytes3, "randomBytes");
  try {
    const probe = randomBytes3(length);
    if (!isBytes2(probe) || probe.length !== length)
      return void 0;
  } catch {
    return void 0;
  }
  return randomBytes3;
}
__name(probeRandomBytes, "probeRandomBytes");
function validateMSMPoints(points, c) {
  aarray(points, "points");
  points.forEach((p, i) => {
    if (!(p instanceof c))
      throw new Error("invalid point at index " + i);
  });
}
__name(validateMSMPoints, "validateMSMPoints");
function validateMSMScalars(scalars, field, maxScalar) {
  if (!Array.isArray(scalars))
    throw new Error("array of scalars expected");
  scalars.forEach((s, i) => {
    const ok = maxScalar === void 0 ? field.isValid(s) : isPosBig(s) && s < maxScalar;
    if (!ok)
      throw new Error("invalid scalar at index " + i);
  });
}
__name(validateMSMScalars, "validateMSMScalars");
var pointWindowSizes = /* @__PURE__ */ new WeakMap();
function getWindowSize(P) {
  return pointWindowSizes.get(P) || 1;
}
__name(getWindowSize, "getWindowSize");
function oddMultiples(p, size) {
  const dbl = p.double();
  const t = [p];
  for (let j = 1; j < size; j++)
    t.push(t[j - 1].add(dbl));
  return t;
}
__name(oddMultiples, "oddMultiples");
function wnafDigits(n, W) {
  const size = 2 ** W;
  const half = size / 2;
  const mask = BigInt(size - 1);
  const d = [];
  while (n > _0n3) {
    let w = 0;
    if (n & _1n3) {
      w = Number(n & mask);
      if (w >= half)
        w -= size;
      n -= BigInt(w);
    }
    d.push(w);
    n >>= _1n3;
  }
  return d;
}
__name(wnafDigits, "wnafDigits");
function signedWindowDigits(n, W, windows) {
  const size = 2 ** W;
  const half = size / 2;
  const mask = BigInt(size - 1);
  const shiftBy = BigInt(W);
  const d = [];
  for (let w = 0; w < windows; w++) {
    let v = Number(n & mask);
    n >>= shiftBy;
    if (v > half) {
      v -= size;
      n += _1n3;
    }
    d.push(v);
  }
  if (n !== _0n3)
    throw new Error("invalid wnaf");
  return d;
}
__name(signedWindowDigits, "signedWindowDigits");
function wnafWalk(zero, tables, digits) {
  let max = 0;
  for (const d of digits)
    max = Math.max(max, d.length);
  let acc = zero;
  for (let bit = max - 1; bit >= 0; bit--) {
    if (bit !== max - 1)
      acc = acc.double();
    for (let i = 0; i < digits.length; i++) {
      const w = digits[i][bit];
      if (w) {
        const item = tables[i][Math.abs(w) - 1 >> 1];
        acc = acc.add(w < 0 ? item.negate() : item);
      }
    }
  }
  return acc;
}
__name(wnafWalk, "wnafWalk");
var ScalarMultiplier = class {
  static {
    __name(this, "ScalarMultiplier");
  }
  Point;
  BASE;
  ZERO;
  randomBytes;
  wnafPrecomputes = /* @__PURE__ */ new WeakMap();
  baseCanBeBlinded;
  bits;
  // Parametrized with a given Point class (not individual point)
  constructor(Point, randomBytes3) {
    validatePointCons(Point);
    this.randomBytes = probeRandomBytes(randomBytes3, BLIND_BYTES);
    this.Point = Point;
    this.BASE = Point.BASE;
    this.ZERO = Point.ZERO;
    this.bits = Point.Fn.BITS;
  }
  /**
   * Creates a signed fixed-window wNAF precomputation table: for every window w, the
   * multiples `[1..2^(W−1)]⋅2^(w⋅W)⋅P`, flattened. All doublings are baked into the table,
   * so cached multiplication is additions-only. `windows = ceil(bits/W) + 1`: the extra
   * window absorbs the final carry of signed-digit recoding.
   * For a 256-bit curve and W=6, the table is 44⋅32 = 1408 points.
   * @param point - Point instance
   * @param W - window size
   * @param bits - scalar bitlength the table must cover
   */
  buildWnafTable(point, W, bits) {
    const windows = Math.ceil(bits / W) + 1;
    const half = 2 ** (W - 1);
    const comp = [];
    let base = point;
    for (let w = 0; w < windows; w++) {
      let acc = base;
      for (let i = 0; i < half; i++) {
        comp.push(acc);
        acc = acc.add(base);
      }
      base = comp[comp.length - 1].double();
    }
    return { W, bits, windows, comp };
  }
  /**
   * Implements ec multiplication using precomputed signed fixed-window wNAF tables.
   * Constant-time: fixed window count with one table addition per window — zero digits feed
   * the fake accumulator — and no doublings; the lookup scans the whole window slice.
   * Scalar bounds are validated by the public entry points ({@link ScalarMultiplier.mulCT},
   * {@link ScalarMultiplier.mulCTBlinded}, {@link ScalarMultiplier.mulUnsafe});
   * signedWindowDigits throws if `n` exceeds the table.
   * @returns real and fake (for const-time) points
   */
  wnafCachedCT(precomputes, n) {
    const { W, windows, comp } = precomputes;
    const half = 2 ** (W - 1);
    const digits = signedWindowDigits(n, W, windows);
    let p = this.ZERO;
    let f = this.BASE;
    for (let w = 0; w < windows; w++) {
      const digit = digits[w];
      const start = w * half;
      const idx = Math.abs(digit) - 1;
      let sel = comp[start];
      for (let i = 1; i < half; i++)
        sel = i === idx ? comp[start + i] : sel;
      const neg = sel.negate();
      if (digit === 0)
        f = f.add(comp[start]);
      else
        p = p.add(digit < 0 ? neg : sel);
    }
    return { p, f };
  }
  // Cache key is point identity plus (W, bits); at most two entries exist per point (public-width
  // `Fn.BITS` and blinded `Fn.BITS + BLIND_BITS`). Callers must not reuse the same point with
  // incompatible `transform(...)` layouts and expect a separate cache entry.
  getWnafPrecomputes(W, point, bits, transform) {
    let entries = this.wnafPrecomputes.get(point);
    let comp = entries?.find((entry) => entry.W === W && entry.bits === bits);
    if (!comp) {
      comp = this.buildWnafTable(point, W, bits);
      if (typeof transform === "function")
        comp = { ...comp, comp: transform(comp.comp) };
      if (!entries) {
        entries = [];
        this.wnafPrecomputes.set(point, entries);
      }
      entries.push(comp);
    }
    return comp;
  }
  assertPoint(point) {
    if (!(point instanceof this.Point))
      throw new TypeError('"point" expected Point instance, got type=' + typeof point);
  }
  // Shared prologue of the constant-time entry points. Rejects scalar 0: in key/signature-style
  // callers a zero scalar means broken upstream plumbing, and concrete Points already reject it.
  // Uses inRange instead of Fn.isValidNot0: validateField() only certifies the arithmetic subset.
  validateMulInput(point, scalar) {
    this.assertPoint(point);
    if (!inRange(scalar, _1n3, this.Point.Fn.ORDER))
      throw new Error("invalid scalar");
  }
  // Constant-time dispatch shared by mulCT / mulCTBlinded. Un-precomputed points (W===1, e.g.
  // ECDH peer keys) skip building a throwaway cached table in favor of a small fixed-window
  // multiply. `n` must be < 2^bits.
  runCT(point, n, bits, transform) {
    const W = getWindowSize(point);
    if (W === 1)
      return this.fixedWindowCT(point, n, bits);
    return this.wnafCachedCT(this.getWnafPrecomputes(W, point, bits, transform), n);
  }
  mulCT(point, scalar, transform) {
    this.validateMulInput(point, scalar);
    return this.runCT(point, scalar, this.bits, transform);
  }
  mulCTBlinded(point, scalar, transform) {
    this.validateMulInput(point, scalar);
    if (this.randomBytes === void 0)
      throw new Error("randomBytes is required for scalar blinding");
    const bits = this.Point.Fn.BITS + BLIND_BITS;
    const blind = this.randomBytes(BLIND_BYTES);
    if (!isBytes2(blind) || blind.length !== BLIND_BYTES)
      throw new Error("randomBytes returned invalid byte array");
    blind[0] = blind[0] & 63 | 128;
    const n = scalar + bytesToNumberBE(blind) * this.Point.Fn.ORDER;
    return this.runCT(point, n, bits, transform);
  }
  /**
   * Constant-time multiplication `n*point` for an un-precomputed point, via a small fixed window.
   * A cached wNAF table only pays off when reused; a flat 2^FW_WINDOW table (`size-1` adds) is
   * far cheaper to build for a single use. The point-operation sequence is independent of `n`:
   * build the table, then per window exactly FW_WINDOW doublings, a data-oblivious scan over
   * every table entry, and one addition (adds the identity when the window digit is 0 — never
   * skipped).
   *
   * `n` must be `< 2^bits`. Assumes complete addition (adding the identity costs the same as any
   * add), which holds for the Weierstrass/Edwards point types used here. The table is left in
   * projective form (no normalizeZ): normalizing this small a table costs more than the
   * mixed-add savings it would buy for a single multiply.
   * @returns real point `p`; `f` duplicates it only to match {@link wnafCachedCT}'s return shape
   * (this path needs no fake accumulator — its op-count is already scalar-independent).
   */
  fixedWindowCT(point, n, bits) {
    const W = FW_WINDOW;
    const size = 1 << W;
    const mask = bitMask(W);
    const table = new Array(size);
    table[0] = this.ZERO;
    for (let i = 1; i < size; i++)
      table[i] = table[i - 1].add(point);
    const windows = Math.ceil(bits / W);
    let acc = this.ZERO;
    for (let window = windows - 1; window >= 0; window--) {
      if (window !== windows - 1)
        for (let d = 0; d < W; d++)
          acc = acc.double();
      const digit = Number(n >> BigInt(window * W) & mask);
      let sel = table[0];
      for (let i = 1; i < size; i++)
        sel = i === digit ? table[i] : sel;
      acc = acc.add(sel);
    }
    return { p: acc, f: acc };
  }
  shouldBlind(point, cofactor) {
    if (this.randomBytes === void 0)
      return false;
    if (cofactor === _1n3)
      return true;
    if (point !== this.BASE)
      return false;
    if (this.baseCanBeBlinded === void 0)
      this.baseCanBeBlinded = this.mulUnsafe(this.BASE, this.Point.Fn.ORDER).is0();
    return this.baseCanBeBlinded;
  }
  mulSecret(point, scalar, cofactor, transform) {
    return this.shouldBlind(point, cofactor) ? this.mulCTBlinded(point, scalar, transform) : this.mulCT(point, scalar, transform);
  }
  mulUnsafe(point, scalar, transform) {
    this.assertPoint(point);
    if (!isPosBig(scalar))
      throw new Error("invalid scalar");
    const W = getWindowSize(point);
    if (W === 1 || scalar >= this.Point.Fn.ORDER)
      return mulAddUnsafe(this.Point, [point], [scalar], true);
    const precomputes = this.getWnafPrecomputes(W, point, this.bits, transform);
    return this.wnafCachedCT(precomputes, scalar).p;
  }
  // Remembers the window size used for precomputed wNAF multiplication of the given point
  // and drops any previously built tables. Usually only the base point is precomputed.
  // W=1 resets the point to the un-precomputed (table-less) paths.
  // W is additionally capped so tables stay under ~2 GiB ({@link TABLE_BYTES_MAX}).
  setWindowSize(point, W) {
    this.assertPoint(point);
    validateW(W, this.bits);
    const windows = Math.ceil((this.bits + BLIND_BITS) / W) + 1;
    validateTableBytes(windows * 2 ** (W - 1), this.Point.Fp.BYTES);
    pointWindowSizes.set(point, W);
    this.wnafPrecomputes.delete(point);
  }
  // True when a window size is set: tables themselves are built lazily on first multiply.
  hasWindowSize(point) {
    return getWindowSize(point) !== 1;
  }
};
function mulAddUnsafe(c, points, scalars, allowOversized = false) {
  validatePointCons(c);
  validateMSMPoints(points, c);
  abool2(allowOversized, "allowOversized");
  validateMSMScalars(scalars, c.Fn, allowOversized ? c.Fn.ORDER ** _4n2 : void 0);
  if (points.length !== scalars.length)
    throw new Error("arrays of points and scalars must have equal length");
  const tables = points.map((p) => oddMultiples(p, 4));
  const digits = scalars.map((n) => wnafDigits(n, 4));
  return wnafWalk(c.ZERO, tables, digits);
}
__name(mulAddUnsafe, "mulAddUnsafe");
function createField(order, field, isLE) {
  if (field) {
    if (field.ORDER !== order)
      throw new Error("Field.ORDER must match order: Fp == p, Fn == n");
    validateField(field);
    return field;
  } else {
    return Field(order, { isLE });
  }
}
__name(createField, "createField");
function createCurveFields(type, CURVE, curveOpts = {}, FpFnLE) {
  if (type !== "weierstrass" && type !== "edwards")
    throw new Error('expected curve type "weierstrass" or "edwards"');
  if (FpFnLE === void 0)
    FpFnLE = type === "edwards";
  if (!CURVE || typeof CURVE !== "object")
    throw new Error(`expected valid ${type} CURVE object`);
  validateObject(curveOpts);
  const _b = type === "weierstrass" ? "b" : "d";
  const own = {};
  for (const p of ["p", "n", "h", "Gx", "Gy", "a", _b]) {
    const val = _getOwnOption(CURVE, p);
    if (val !== void 0)
      own[p] = val;
  }
  for (const p of ["p", "n", "h"]) {
    const val = own[p];
    if (!(isPosBig(val) && val !== _0n3))
      throw new Error(`CURVE.${p} must be positive bigint`);
  }
  const Fp = createField(own.p, _getOwnOption(curveOpts, "Fp"), FpFnLE);
  const Fn = createField(own.n, _getOwnOption(curveOpts, "Fn"), FpFnLE);
  for (const p of ["Gx", "Gy", "a", _b]) {
    if (!Fp.isValid(own[p]))
      throw new Error(`CURVE.${p} must be valid field element of CURVE.Fp`);
  }
  CURVE = Object.freeze({ ...CURVE, ...own });
  return { CURVE, Fp, Fn };
}
__name(createCurveFields, "createCurveFields");
function createKeygen(randomSecretKey, getPublicKey) {
  return /* @__PURE__ */ __name(function keygen(seed) {
    const secretKey = randomSecretKey(seed);
    return { secretKey, publicKey: getPublicKey(secretKey) };
  }, "keygen");
}
__name(createKeygen, "createKeygen");

// node_modules/@noble/curves/abstract/weierstrass.js
var divNearest = /* @__PURE__ */ __name((num2, den) => (num2 + (num2 >= 0 ? den : -den) / _2n2) / den, "divNearest");
function _splitEndoScalar(k, basis, n) {
  aInRange("scalar", k, _0n4, n);
  const [[a1, b1], [a2, b2]] = basis;
  const c1 = divNearest(b2 * k, n);
  const c2 = divNearest(-b1 * k, n);
  let k1 = k - c1 * a1 - c2 * a2;
  let k2 = -c1 * b1 - c2 * b2;
  const k1neg = k1 < _0n4;
  const k2neg = k2 < _0n4;
  if (k1neg)
    k1 = -k1;
  if (k2neg)
    k2 = -k2;
  const MAX_NUM = bitMask(Math.ceil(bitLen(n) / 2)) + _1n4;
  if (k1 < _0n4 || k1 >= MAX_NUM || k2 < _0n4 || k2 >= MAX_NUM) {
    throw new Error("splitScalar (endomorphism): failed for k");
  }
  return { k1neg, k1, k2neg, k2 };
}
__name(_splitEndoScalar, "_splitEndoScalar");
var _0n4 = /* @__PURE__ */ BigInt(0);
var _1n4 = /* @__PURE__ */ BigInt(1);
var _2n2 = /* @__PURE__ */ BigInt(2);
var _3n2 = /* @__PURE__ */ BigInt(3);
var _4n3 = /* @__PURE__ */ BigInt(4);
function weierstrass(params, extraOpts = {}) {
  const validated = createCurveFields("weierstrass", params, extraOpts);
  const Fp = validated.Fp;
  const Fn = validated.Fn;
  let CURVE = validated.CURVE;
  const { h: cofactor, n: CURVE_ORDER } = CURVE;
  validateObject(extraOpts, {}, {
    allowInfinityPoint: "boolean",
    clearCofactor: "function",
    isTorsionFree: "function",
    fromBytes: "function",
    toBytes: "function",
    endo: "object",
    randomBytes: "function"
  });
  const endoOpts = _getOwnOption(extraOpts, "endo");
  const allowInfinityPoint = _getOwnOption(extraOpts, "allowInfinityPoint");
  const clearCofactor = _getOwnOption(extraOpts, "clearCofactor");
  const isTorsionFree = _getOwnOption(extraOpts, "isTorsionFree");
  const fromBytes = _getOwnOption(extraOpts, "fromBytes");
  const toBytes = _getOwnOption(extraOpts, "toBytes");
  const randomBytes3 = _getOwnOption(extraOpts, "randomBytes") ?? randomBytes2;
  let endo;
  if (endoOpts) {
    const beta = _getOwnOption(endoOpts, "beta");
    const basises = _getOwnOption(endoOpts, "basises");
    if (!Fp.is0(CURVE.a) || typeof beta !== "bigint" || !Array.isArray(basises)) {
      throw new Error('invalid endo: expected "beta": bigint and "basises": array');
    }
    endo = { beta, basises: basises.map((basis) => [...basis]) };
  }
  const lengths = getWLengths(Fp, Fn);
  function assertCompressionIsSupported() {
    if (!Fp.isOdd)
      throw new Error("compression is not supported: Field does not have .isOdd()");
  }
  __name(assertCompressionIsSupported, "assertCompressionIsSupported");
  function pointToBytes2(_c, point, isCompressed) {
    if (point.is0()) {
      if (!allowInfinityPoint)
        throw new RangeError("bad point: ZERO");
      return Uint8Array.of(0);
    }
    const { x, y } = point.toAffine();
    const bx = Fp.toBytes(x);
    abool2(isCompressed, "isCompressed");
    if (isCompressed) {
      assertCompressionIsSupported();
      const hasEvenY = !Fp.isOdd(y);
      return concatBytes2(pprefix(hasEvenY), bx);
    } else {
      return concatBytes2(Uint8Array.of(4), bx, Fp.toBytes(y));
    }
  }
  __name(pointToBytes2, "pointToBytes");
  function pointFromBytes(bytes) {
    abytes2(bytes, void 0, "Point");
    const { publicKey: comp, publicKeyUncompressed: uncomp } = lengths;
    const length = bytes.length;
    const head = bytes[0];
    const tail = bytes.subarray(1);
    if (allowInfinityPoint && length === 1 && head === 0)
      return { x: Fp.ZERO, y: Fp.ZERO };
    if (length === comp && (head === 2 || head === 3)) {
      const x = Fp.fromBytes(tail);
      if (!Fp.isValid(x))
        throw new RangeError("bad point: is not on curve, wrong x");
      const y2 = weierstrassEquation(x);
      let y;
      try {
        y = Fp.sqrt(y2);
      } catch (sqrtError) {
        const err = sqrtError instanceof Error ? ": " + sqrtError.message : "";
        throw new RangeError("bad point: is not on curve, sqrt error" + err);
      }
      if (Fp.is0(y))
        throw new RangeError("bad point: y=0");
      assertCompressionIsSupported();
      const evenY = Fp.isOdd(y);
      const evenH = (head & 1) === 1;
      if (evenH !== evenY)
        y = Fp.neg(y);
      return { x, y };
    } else if (length === uncomp && head === 4) {
      const L = Fp.BYTES;
      const x = Fp.fromBytes(tail.subarray(0, L));
      const y = Fp.fromBytes(tail.subarray(L, L * 2));
      if (!isValidXY(x, y))
        throw new RangeError("bad point: is not on curve");
      if (Fp.is0(y))
        throw new RangeError("bad point: y=0");
      return { x, y };
    } else {
      throw new RangeError(`bad point: got length ${length}, expected compressed=${comp} or uncompressed=${uncomp}`);
    }
  }
  __name(pointFromBytes, "pointFromBytes");
  const encodePoint = toBytes === void 0 ? pointToBytes2 : toBytes;
  const decodePoint = fromBytes === void 0 ? pointFromBytes : fromBytes;
  const b3 = Fp.mul(CURVE.b, _3n2);
  const mulA = Fp.is0(CURVE.a) ? (_) => Fp.ZERO : (x) => Fp.mul(CURVE.a, x);
  const isAm3 = Fp.eql(CURVE.a, Fp.neg(Fp.mul(Fp.ONE, _3n2)));
  const B = CURVE.b;
  function weierstrassEquation(x) {
    const x2 = Fp.sqr(x);
    const x3 = Fp.mul(x2, x);
    return Fp.add(Fp.add(x3, Fp.mul(x, CURVE.a)), CURVE.b);
  }
  __name(weierstrassEquation, "weierstrassEquation");
  function isValidXY(x, y) {
    const left = Fp.sqr(y);
    const right = weierstrassEquation(x);
    return Fp.eql(left, right);
  }
  __name(isValidXY, "isValidXY");
  if (!isValidXY(CURVE.Gx, CURVE.Gy))
    throw new Error("bad curve params: generator point");
  const _4a3 = Fp.mul(Fp.pow(CURVE.a, _3n2), _4n3);
  const _27b2 = Fp.mul(Fp.sqr(CURVE.b), BigInt(27));
  if (Fp.is0(Fp.add(_4a3, _27b2)))
    throw new Error("bad curve params: a or b");
  function acoord(title, n, banZero = false) {
    if (!Fp.isValid(n) || banZero && Fp.is0(n))
      throw new RangeError(`bad point coordinate ${title}`);
    return typeof n === "object" && n !== null ? Fp.create(n) : n;
  }
  __name(acoord, "acoord");
  function aprjpoint(other) {
    if (!(other instanceof Point))
      throw new Error("Weierstrass Point expected");
  }
  __name(aprjpoint, "aprjpoint");
  function splitEndoScalarN(k) {
    if (!endo || !endo.basises)
      throw new Error("no endo");
    return _splitEndoScalar(k, endo.basises, Fn.ORDER);
  }
  __name(splitEndoScalarN, "splitEndoScalarN");
  function pushWnafPair(points, scalars, p, k) {
    if (!Fn.isValid(k))
      throw new RangeError("invalid scalar: out of range");
    if (endo) {
      const { k1neg, k1, k2neg, k2 } = splitEndoScalarN(k);
      const psi = new Point(Fp.mul(p.X, endo.beta), p.Y, p.Z);
      points.push(k1neg ? p.negate() : p, k2neg ? psi.negate() : psi);
      scalars.push(k1, k2);
    } else {
      points.push(p);
      scalars.push(k);
    }
  }
  __name(pushWnafPair, "pushWnafPair");
  const validityCache = /* @__PURE__ */ new WeakSet();
  class Point {
    static {
      __name(this, "Point");
    }
    static BASE = new Point(CURVE.Gx, CURVE.Gy, Fp.ONE);
    static ZERO = new Point(Fp.ZERO, Fp.ONE, Fp.ZERO);
    static Fp = Fp;
    static Fn = Fn;
    X;
    Y;
    Z;
    /** Does NOT validate if the point is valid. Use `.assertValidity()`. */
    constructor(X, Y, Z) {
      this.X = acoord("x", X);
      this.Y = acoord("y", Y, true);
      this.Z = acoord("z", Z);
      Object.freeze(this);
    }
    static CURVE() {
      return CURVE;
    }
    /** Does NOT validate if the point is valid. Use `.assertValidity()`. */
    static fromAffine(p) {
      const { x, y } = p || {};
      if (!p || !Fp.isValid(x) || !Fp.isValid(y))
        throw new Error("invalid affine point");
      if (p instanceof Point)
        throw new Error("projective point not allowed");
      if (Fp.is0(x) && Fp.is0(y))
        return Point.ZERO;
      return new Point(x, y, Fp.ONE);
    }
    static fromBytes(bytes) {
      const P = Point.fromAffine(decodePoint(abytes2(bytes, void 0, "point")));
      P.assertValidity();
      return P;
    }
    static fromHex(hex) {
      return Point.fromBytes(hexToBytes2(hex));
    }
    get x() {
      return this.toAffine().x;
    }
    get y() {
      return this.toAffine().y;
    }
    /**
     * @param isLazy - true will defer table computation until the first multiplication
     */
    precompute(windowSize = 6, isLazy = true) {
      abool2(isLazy, "isLazy");
      wnaf.setWindowSize(this, windowSize);
      if (!isLazy)
        this.multiply(_3n2);
      return this;
    }
    // TODO: return `this`
    /** A point on curve is valid if it conforms to equation. */
    assertValidity() {
      const p = this;
      if (p.is0()) {
        if (allowInfinityPoint && Fp.is0(p.X) && Fp.is0(p.Z))
          return;
        throw new RangeError("bad point: ZERO");
      }
      if (validityCache.has(p))
        return;
      const { X, Y, Z } = p;
      const Z2 = Fp.sqr(Z);
      const left = Fp.mul(Fp.sqr(Y), Z);
      const X3 = Fp.mul(Fp.sqr(X), X);
      const right = Fp.add(Fp.add(X3, mulA(Fp.mul(X, Z2))), Fp.mul(CURVE.b, Fp.mul(Z2, Z)));
      if (!Fp.eql(left, right))
        throw new RangeError("bad point: equation left != right");
      if (!p.isTorsionFree())
        throw new RangeError("bad point: not in prime-order subgroup");
      validityCache.add(p);
    }
    hasEvenY() {
      const { y } = this.toAffine();
      if (!Fp.isOdd)
        throw new Error("Field doesn't support isOdd");
      return !Fp.isOdd(y);
    }
    /** Compare one point to another. */
    equals(other) {
      aprjpoint(other);
      const { X: X1, Y: Y1, Z: Z1 } = this;
      const { X: X2, Y: Y2, Z: Z2 } = other;
      const U1 = Fp.eql(Fp.mul(X1, Z2), Fp.mul(X2, Z1));
      const U2 = Fp.eql(Fp.mul(Y1, Z2), Fp.mul(Y2, Z1));
      return U1 && U2;
    }
    /** Flips point to one corresponding to (x, -y) in Affine coordinates. */
    negate() {
      return new Point(this.X, Fp.neg(this.Y), this.Z);
    }
    // Renes-Costello-Batina exception-free doubling formula.
    // There is 30% faster Jacobian formula, but it is not complete.
    // https://eprint.iacr.org/2015/1060, algorithm 3
    // Cost: 8M + 3S + 3*a + 2*b3 + 15add.
    double() {
      const { X: X1, Y: Y1, Z: Z1 } = this;
      if (isAm3) {
        let t02 = Fp.sqr(X1), t12 = Fp.sqr(Y1), t22 = Fp.sqr(Z1);
        let t32 = Fp.mul(X1, Y1);
        t32 = Fp.addN(t32, t32);
        let Z32 = Fp.mul(X1, Z1);
        Z32 = Fp.addN(Z32, Z32);
        let Y32 = Fp.mul(B, t22);
        Y32 = Fp.subN(Y32, Z32);
        let X32 = Fp.addN(Y32, Y32);
        Y32 = Fp.addN(X32, Y32);
        X32 = Fp.subN(t12, Y32);
        Y32 = Fp.addN(t12, Y32);
        Y32 = Fp.mul(X32, Y32);
        X32 = Fp.mul(X32, t32);
        t32 = Fp.addN(t22, t22);
        t22 = Fp.addN(t22, t32);
        Z32 = Fp.mul(B, Z32);
        Z32 = Fp.subN(Z32, t22);
        Z32 = Fp.subN(Z32, t02);
        t32 = Fp.addN(Z32, Z32);
        Z32 = Fp.addN(Z32, t32);
        t32 = Fp.addN(t02, t02);
        t02 = Fp.addN(t32, t02);
        t02 = Fp.subN(t02, t22);
        t02 = Fp.mul(t02, Z32);
        Y32 = Fp.add(Y32, t02);
        t02 = Fp.mul(Y1, Z1);
        t02 = Fp.addN(t02, t02);
        Z32 = Fp.mul(t02, Z32);
        X32 = Fp.sub(X32, Z32);
        Z32 = Fp.mul(t02, t12);
        Z32 = Fp.add(Z32, Z32);
        Z32 = Fp.add(Z32, Z32);
        return new Point(X32, Y32, Z32);
      }
      let X3 = Fp.ZERO, Y3 = Fp.ZERO, Z3 = Fp.ZERO;
      let t0 = Fp.mul(X1, X1);
      let t1 = Fp.mul(Y1, Y1);
      let t2 = Fp.mul(Z1, Z1);
      let t3 = Fp.mul(X1, Y1);
      t3 = Fp.add(t3, t3);
      Z3 = Fp.mul(X1, Z1);
      Z3 = Fp.add(Z3, Z3);
      X3 = mulA(Z3);
      Y3 = Fp.mul(b3, t2);
      Y3 = Fp.add(X3, Y3);
      X3 = Fp.sub(t1, Y3);
      Y3 = Fp.add(t1, Y3);
      Y3 = Fp.mul(X3, Y3);
      X3 = Fp.mul(t3, X3);
      Z3 = Fp.mul(b3, Z3);
      t2 = mulA(t2);
      t3 = Fp.sub(t0, t2);
      t3 = mulA(t3);
      t3 = Fp.add(t3, Z3);
      Z3 = Fp.add(t0, t0);
      t0 = Fp.add(Z3, t0);
      t0 = Fp.add(t0, t2);
      t0 = Fp.mul(t0, t3);
      Y3 = Fp.add(Y3, t0);
      t2 = Fp.mul(Y1, Z1);
      t2 = Fp.add(t2, t2);
      t0 = Fp.mul(t2, t3);
      X3 = Fp.sub(X3, t0);
      Z3 = Fp.mul(t2, t1);
      Z3 = Fp.add(Z3, Z3);
      Z3 = Fp.add(Z3, Z3);
      return new Point(X3, Y3, Z3);
    }
    // Renes-Costello-Batina exception-free addition formula.
    // There is 30% faster Jacobian formula, but it is not complete.
    // https://eprint.iacr.org/2015/1060, algorithm 1
    // Cost: 12M + 0S + 3*a + 3*b3 + 23add.
    add(other) {
      aprjpoint(other);
      const { X: X1, Y: Y1, Z: Z1 } = this;
      const { X: X2, Y: Y2, Z: Z2 } = other;
      if (isAm3) {
        let t02 = Fp.mul(X1, X2), t12 = Fp.mul(Y1, Y2), t22 = Fp.mul(Z1, Z2);
        let t32 = Fp.addN(X1, Y1);
        let t42 = Fp.addN(X2, Y2);
        t32 = Fp.mul(t32, t42);
        t42 = Fp.addN(t02, t12);
        t32 = Fp.subN(t32, t42);
        t42 = Fp.addN(Y1, Z1);
        let X32 = Fp.addN(Y2, Z2);
        t42 = Fp.mul(t42, X32);
        X32 = Fp.addN(t12, t22);
        t42 = Fp.subN(t42, X32);
        X32 = Fp.addN(X1, Z1);
        let Y32 = Fp.addN(X2, Z2);
        X32 = Fp.mul(X32, Y32);
        Y32 = Fp.addN(t02, t22);
        Y32 = Fp.subN(X32, Y32);
        let Z32 = Fp.mul(B, t22);
        X32 = Fp.subN(Y32, Z32);
        Z32 = Fp.addN(X32, X32);
        X32 = Fp.addN(X32, Z32);
        Z32 = Fp.subN(t12, X32);
        X32 = Fp.addN(t12, X32);
        Y32 = Fp.mul(B, Y32);
        t12 = Fp.addN(t22, t22);
        t22 = Fp.addN(t12, t22);
        Y32 = Fp.subN(Y32, t22);
        Y32 = Fp.subN(Y32, t02);
        t12 = Fp.addN(Y32, Y32);
        Y32 = Fp.addN(t12, Y32);
        t12 = Fp.addN(t02, t02);
        t02 = Fp.addN(t12, t02);
        t02 = Fp.subN(t02, t22);
        t12 = Fp.mul(t42, Y32);
        t22 = Fp.mul(t02, Y32);
        Y32 = Fp.mul(X32, Z32);
        Y32 = Fp.add(Y32, t22);
        X32 = Fp.mul(t32, X32);
        X32 = Fp.sub(X32, t12);
        Z32 = Fp.mul(t42, Z32);
        t12 = Fp.mul(t32, t02);
        Z32 = Fp.add(Z32, t12);
        return new Point(X32, Y32, Z32);
      }
      let X3 = Fp.ZERO, Y3 = Fp.ZERO, Z3 = Fp.ZERO;
      let t0 = Fp.mul(X1, X2);
      let t1 = Fp.mul(Y1, Y2);
      let t2 = Fp.mul(Z1, Z2);
      let t3 = Fp.add(X1, Y1);
      let t4 = Fp.add(X2, Y2);
      t3 = Fp.mul(t3, t4);
      t4 = Fp.add(t0, t1);
      t3 = Fp.sub(t3, t4);
      t4 = Fp.add(X1, Z1);
      let t5 = Fp.add(X2, Z2);
      t4 = Fp.mul(t4, t5);
      t5 = Fp.add(t0, t2);
      t4 = Fp.sub(t4, t5);
      t5 = Fp.add(Y1, Z1);
      X3 = Fp.add(Y2, Z2);
      t5 = Fp.mul(t5, X3);
      X3 = Fp.add(t1, t2);
      t5 = Fp.sub(t5, X3);
      Z3 = mulA(t4);
      X3 = Fp.mul(b3, t2);
      Z3 = Fp.add(X3, Z3);
      X3 = Fp.sub(t1, Z3);
      Z3 = Fp.add(t1, Z3);
      Y3 = Fp.mul(X3, Z3);
      t1 = Fp.add(t0, t0);
      t1 = Fp.add(t1, t0);
      t2 = mulA(t2);
      t4 = Fp.mul(b3, t4);
      t1 = Fp.add(t1, t2);
      t2 = Fp.sub(t0, t2);
      t2 = mulA(t2);
      t4 = Fp.add(t4, t2);
      t0 = Fp.mul(t1, t4);
      Y3 = Fp.add(Y3, t0);
      t0 = Fp.mul(t5, t4);
      X3 = Fp.mul(t3, X3);
      X3 = Fp.sub(X3, t0);
      t0 = Fp.mul(t3, t1);
      Z3 = Fp.mul(t5, Z3);
      Z3 = Fp.add(Z3, t0);
      return new Point(X3, Y3, Z3);
    }
    subtract(other) {
      aprjpoint(other);
      return this.add(other.negate());
    }
    is0() {
      return this.equals(Point.ZERO);
    }
    /**
     * Constant time multiplication.
     * Uses precomputed tables (signed fixed-window wNAF) when available.
     * Uses scalar blinding and avoids endomorphism splitting in the secret-scalar path.
     * @param scalar - by which the point would be multiplied
     * @returns New point
     */
    multiply(scalar) {
      if (!Fn.isValidNot0(scalar))
        throw new RangeError("invalid scalar: out of range");
      const { p, f } = wnaf.mulSecret(this, scalar, cofactor, normalize);
      return normalize([p, f])[0];
    }
    /**
     * Non-constant-time multiplication. Uses width-4 wNAF with GLV endomorphism splitting
     * when available (two half-width scalars sharing one halved doubling chain).
     * It's faster, but should only be used when you don't care about
     * an exposed secret key e.g. sig verification, which works over *public* keys.
     */
    multiplyUnsafe(scalar) {
      const p = this;
      const sc = scalar;
      if (!Fn.isValid(sc))
        throw new RangeError("invalid scalar: out of range");
      if (sc === _0n4 || p.is0())
        return Point.ZERO;
      if (sc === _1n4)
        return p;
      if (wnaf.hasWindowSize(this))
        return wnaf.mulUnsafe(p, sc, normalize);
      const points = [];
      const scalars = [];
      pushWnafPair(points, scalars, p, sc);
      return mulAddUnsafe(Point, points, scalars);
    }
    /**
     * Non-constant-time double-scalar multiplication `a⋅this + b⋅other` (Strauss–Shamir).
     * Both walks share one doubling chain via {@link mulAddUnsafe}, and GLV endomorphism
     * (when available) halves the chain again by splitting each scalar into two half-width
     * parts. Used by ECDSA verification and public-key recovery for `R = u1⋅G + u2⋅P`.
     * Only for public scalars.
     */
    mulAddUnsafe(a, other, b) {
      aprjpoint(other);
      const points = [];
      const scalars = [];
      pushWnafPair(points, scalars, this, a);
      pushWnafPair(points, scalars, other, b);
      return mulAddUnsafe(Point, points, scalars);
    }
    /**
     * Converts Projective point to affine (x, y) coordinates.
     * (X, Y, Z) ∋ (x=X/Z, y=Y/Z).
     * @param invertedZ - Z^-1 (inverted zero) - optional, precomputation is useful for invertBatch
     */
    toAffine(invertedZ) {
      const p = this;
      let iz = invertedZ;
      if (iz != null && !Fp.isValid(iz))
        throw new RangeError('"invertedZ" expected valid field element');
      const { X, Y, Z } = p;
      if (Fp.eql(Z, Fp.ONE))
        return { x: X, y: Y };
      const is0 = p.is0();
      if (iz == null)
        iz = is0 ? Fp.ONE : Fp.inv(Z);
      const x = Fp.mul(X, iz);
      const y = Fp.mul(Y, iz);
      const zz = Fp.mul(Z, iz);
      if (is0)
        return { x: Fp.ZERO, y: Fp.ZERO };
      if (!Fp.eql(zz, Fp.ONE))
        throw new Error("invZ was invalid");
      return { x, y };
    }
    /**
     * Checks whether Point is free of torsion elements (is in prime subgroup).
     * Always torsion-free for cofactor=1 curves.
     */
    isTorsionFree() {
      if (cofactor === _1n4)
        return true;
      if (isTorsionFree)
        return isTorsionFree(Point, this);
      return wnaf.mulUnsafe(this, CURVE_ORDER).is0();
    }
    clearCofactor() {
      if (cofactor === _1n4)
        return this;
      if (clearCofactor)
        return clearCofactor(Point, this);
      return cofactor < Fn.ORDER ? this.multiplyUnsafe(cofactor) : wnaf.mulUnsafe(this, cofactor, normalize);
    }
    isSmallOrder() {
      if (cofactor === _1n4)
        return this.is0();
      return this.clearCofactor().is0();
    }
    toBytes(isCompressed = true) {
      abool2(isCompressed, "isCompressed");
      this.assertValidity();
      return encodePoint(Point, this, isCompressed);
    }
    toHex(isCompressed = true) {
      return bytesToHex2(this.toBytes(isCompressed));
    }
    toString() {
      return `<Point ${this.is0() ? "ZERO" : this.toHex()}>`;
    }
  }
  const normalize = /* @__PURE__ */ __name((points) => normalizeZ(Point, points), "normalize");
  const wnaf = new ScalarMultiplier(Point, randomBytes3);
  if (wnaf.bits >= 6)
    Point.BASE.precompute(6);
  Object.freeze(Point.prototype);
  Object.freeze(Point);
  return Point;
}
__name(weierstrass, "weierstrass");
function pprefix(hasEvenY) {
  return Uint8Array.of(hasEvenY ? 2 : 3);
}
__name(pprefix, "pprefix");
function getWLengths(Fp, Fn) {
  return {
    secretKey: Fn.BYTES,
    publicKey: 1 + Fp.BYTES,
    publicKeyUncompressed: 1 + 2 * Fp.BYTES,
    publicKeyHasPrefix: true,
    // Raw compact `(r || s)` signature width; DER and recovered signatures use
    // different lengths outside this helper.
    signature: 2 * Fn.BYTES
  };
}
__name(getWLengths, "getWLengths");

// node_modules/@noble/curves/secp256k1.js
var secp256k1_CURVE = {
  p: BigInt("0xfffffffffffffffffffffffffffffffffffffffffffffffffffffffefffffc2f"),
  n: BigInt("0xfffffffffffffffffffffffffffffffebaaedce6af48a03bbfd25e8cd0364141"),
  h: BigInt(1),
  a: BigInt(0),
  b: BigInt(7),
  Gx: BigInt("0x79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"),
  Gy: BigInt("0x483ada7726a3c4655da4fbfc0e1108a8fd17b448a68554199c47d08ffb10d4b8")
};
var secp256k1_ENDO = {
  beta: BigInt("0x7ae96a2b657c07106e64479eac3434e99cf0497512f58995c1396c28719501ee"),
  basises: [
    [BigInt("0x3086d221a7d46bcde86c90e49284eb15"), -BigInt("0xe4437ed6010e88286f547fa90abfe4c3")],
    [BigInt("0x114ca50f7a8e2f3f657c1108d9d44cfd8"), BigInt("0x3086d221a7d46bcde86c90e49284eb15")]
  ]
};
var _0n5 = /* @__PURE__ */ BigInt(0);
var _2n3 = /* @__PURE__ */ BigInt(2);
function sqrtMod(y) {
  const P = secp256k1_CURVE.p;
  const _3n3 = BigInt(3), _6n = BigInt(6), _11n = BigInt(11), _22n = BigInt(22);
  const _23n = BigInt(23), _44n = BigInt(44), _88n = BigInt(88);
  const b2 = y * y * y % P;
  const b3 = b2 * b2 * y % P;
  const b6 = pow2(b3, _3n3, P) * b3 % P;
  const b9 = pow2(b6, _3n3, P) * b3 % P;
  const b11 = pow2(b9, _2n3, P) * b2 % P;
  const b22 = pow2(b11, _11n, P) * b11 % P;
  const b44 = pow2(b22, _22n, P) * b22 % P;
  const b88 = pow2(b44, _44n, P) * b44 % P;
  const b176 = pow2(b88, _88n, P) * b88 % P;
  const b220 = pow2(b176, _44n, P) * b44 % P;
  const b223 = pow2(b220, _3n3, P) * b3 % P;
  const t1 = pow2(b223, _23n, P) * b22 % P;
  const t2 = pow2(t1, _6n, P) * b2 % P;
  const root = pow2(t2, _2n3, P);
  if (!Fpk1.eql(Fpk1.sqr(root), y))
    throw new Error("Cannot find square root");
  return root;
}
__name(sqrtMod, "sqrtMod");
var Fpk1 = /* @__PURE__ */ Field(secp256k1_CURVE.p, { sqrt: sqrtMod });
var Pointk1 = /* @__PURE__ */ weierstrass(secp256k1_CURVE, {
  Fp: Fpk1,
  endo: secp256k1_ENDO
});
function taggedHash(tag2, ...messages) {
  const tagH = sha256(asciiToBytes(tag2));
  return sha256(concatBytes2(tagH, tagH, ...messages));
}
__name(taggedHash, "taggedHash");
var pointToBytes = /* @__PURE__ */ __name((point) => point.toBytes(true).slice(1), "pointToBytes");
var affineXToBytes = /* @__PURE__ */ __name(({ x }) => Fpk1.toBytes(x), "affineXToBytes");
var hasEven = /* @__PURE__ */ __name((y) => !Fpk1.isOdd(y), "hasEven");
function schnorrGetExtPubKey(priv) {
  const { Fn, BASE } = Pointk1;
  const d_ = Fn.fromBytes(abytes2(priv, 32, "secretKey"));
  const p = BASE.multiply(d_);
  const affine = p.toAffine();
  const scalar = hasEven(affine.y) ? d_ : Fn.neg(d_);
  return { scalar, bytes: affineXToBytes(affine) };
}
__name(schnorrGetExtPubKey, "schnorrGetExtPubKey");
function lift_x(x) {
  const Fp = Fpk1;
  if (!Fp.isValidNot0(x))
    throw new Error("invalid x: Fail if x \u2265 p");
  const xx = Fp.sqr(x);
  const c = Fp.add(Fp.mulN(xx, x), BigInt(7));
  let y = Fp.sqrt(c);
  if (!hasEven(y))
    y = Fp.neg(y);
  const p = Pointk1.fromAffine({ x, y });
  p.assertValidity();
  return p;
}
__name(lift_x, "lift_x");
var num = bytesToNumberBE;
function challenge2(...args) {
  return Pointk1.Fn.create(num(taggedHash("BIP0340/challenge", ...args)));
}
__name(challenge2, "challenge");
function schnorrGetPublicKey(secretKey) {
  return schnorrGetExtPubKey(secretKey).bytes;
}
__name(schnorrGetPublicKey, "schnorrGetPublicKey");
function schnorrSign(message, secretKey, auxRand = randomBytes(32)) {
  const { Fn, BASE } = Pointk1;
  const m = copyBytes(abytes2(message, void 0, "message"));
  const { bytes: px, scalar: d } = schnorrGetExtPubKey(secretKey);
  const a = abytes2(auxRand, 32, "auxRand");
  const t = Fn.toBytes(d ^ num(taggedHash("BIP0340/aux", a)));
  const rand = taggedHash("BIP0340/nonce", t, px, m);
  const k_ = Fn.create(num(rand));
  if (k_ === _0n5)
    throw new Error("sign failed: k is zero");
  const p = BASE.multiply(k_);
  const affine = p.toAffine();
  const k = hasEven(affine.y) ? k_ : Fn.neg(k_);
  const rx = affineXToBytes(affine);
  const e = challenge2(rx, px, m);
  const sig = new Uint8Array(64);
  sig.set(rx, 0);
  sig.set(Fn.toBytes(Fn.create(k + e * d)), 32);
  if (!schnorrVerify(sig, m, px))
    throw new Error("sign: Invalid signature produced");
  return sig;
}
__name(schnorrSign, "schnorrSign");
function schnorrVerify(signature, message, publicKey) {
  const { Fp, Fn, BASE } = Pointk1;
  const sig = copyBytes(abytes2(signature, 64, "signature"));
  const m = abytes2(message, void 0, "message");
  const pub = abytes2(publicKey, 32, "publicKey");
  try {
    const P = lift_x(num(pub));
    const rBytes = sig.subarray(0, 32);
    const r = num(rBytes);
    if (!Fp.isValidNot0(r))
      return false;
    const s = num(sig.subarray(32, 64));
    if (!Fn.isValidNot0(s))
      return false;
    const e = challenge2(rBytes, pointToBytes(P), m);
    const R = BASE.mulAddUnsafe(s, P, Fn.neg(e));
    const { x, y } = R.toAffine();
    if (R.is0() || !hasEven(y) || !Fp.eql(x, r))
      return false;
    return true;
  } catch (error) {
    return false;
  }
}
__name(schnorrVerify, "schnorrVerify");
var schnorr = /* @__PURE__ */ (() => {
  const size = 32;
  const seedLength = 48;
  const randomSecretKey = /* @__PURE__ */ __name((seed) => {
    seed = seed === void 0 ? randomBytes(seedLength) : seed;
    return mapHashToField(abytes2(seed, seedLength, "seed"), secp256k1_CURVE.n);
  }, "randomSecretKey");
  return Object.freeze({
    keygen: createKeygen(randomSecretKey, schnorrGetPublicKey),
    getPublicKey: schnorrGetPublicKey,
    sign: schnorrSign,
    verify: schnorrVerify,
    Point: Pointk1,
    utils: Object.freeze({
      randomSecretKey,
      taggedHash,
      lift_x,
      pointToBytes
    }),
    lengths: Object.freeze({
      secretKey: size,
      publicKey: size,
      publicKeyHasPrefix: false,
      signature: size * 2,
      seed: seedLength
    })
  });
})();

// src/community-origin.js
var CONNECT = "/v1/workers/connect";
var MODELS = DEFAULT_MODELS.map((m) => m.id);
var LIMIT = 16;
var SKEW = 9e4;
var enc2 = new TextEncoder();
var digest = /* @__PURE__ */ __name((value) => sha256(enc2.encode(value)), "digest");
var tag = /* @__PURE__ */ __name((value) => bytesToHex(digest(value)), "tag");
var fresh = /* @__PURE__ */ __name((ts) => Number.isSafeInteger(ts) && Math.abs(ts * 1e3 - Date.now()) < SKEW, "fresh");
var reply = /* @__PURE__ */ __name((body, status = 200) => Response.json(body, { status, headers: { "cache-control": "no-store" } }), "reply");
var fail = /* @__PURE__ */ __name((status, code) => reply({ error: { code, message: code.replaceAll("_", " ") } }, status), "fail");
var send = /* @__PURE__ */ __name((ws, msg) => ws.send(JSON.stringify(msg)), "send");
function signed(pub, signature, text) {
  if (typeof pub !== "string" || !/^[0-9a-f]{64}$/.test(pub) || typeof signature !== "string" || !/^[0-9a-f]{128}$/.test(signature)) return false;
  try {
    return schnorr.verify(hexToBytes(signature), digest(text), hexToBytes(pub));
  } catch {
    return false;
  }
}
__name(signed, "signed");
function validHello(m, pub) {
  const { worker_id: id, payout_address: payout = "", hello_ts: ts } = m;
  return m.type === "register" && m.meta?.community === true && m.pubkey === pub && typeof id === "string" && /^[A-Za-z0-9_.@-]{1,128}$/.test(id) && typeof payout === "string" && /^(?:|0x[0-9a-fA-F]{40}|[0-9a-f]{64}|(?:bc1|tb1)[ac-hj-np-z02-9]{11,87}|[13][1-9A-HJ-NP-Za-km-z]{25,34})$/.test(payout) && Array.isArray(m.models) && m.models.length > 0 && m.models.length <= MODELS.length && new Set(m.models).size === m.models.length && m.models.every((id2) => MODELS.includes(id2)) && fresh(ts) && signed(pub, m.hello_sig, `qwg-worker-hello-v1:${id}:${pub}:${payout}:${ts}`);
}
__name(validHello, "validHello");
async function readJob(req) {
  if (!req.body || Number(req.headers.get("content-length")) > 32768) return null;
  const reader = req.body.getReader();
  const bytes = new Uint8Array(32768);
  let used = 0;
  try {
    for (; ; ) {
      const { value, done } = await reader.read();
      if (done) break;
      if (used + value.length > bytes.length) {
        reader.cancel().catch(() => {
        });
        return null;
      }
      bytes.set(value, used);
      used += value.length;
    }
    const data = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes.subarray(0, used)));
    if (data?.community !== true) return null;
    const { model, messages, max_tokens = 512, temperature, stream = false } = data;
    if (!MODELS.includes(model) || !Array.isArray(messages) || !messages.length || messages.length > 32 || !Number.isSafeInteger(max_tokens) || max_tokens < 1 || max_tokens > 512 || typeof stream !== "boolean" || data.tools != null && (!Array.isArray(data.tools) || data.tools.length) || temperature != null && (!Number.isFinite(temperature) || temperature < 0 || temperature > 2)) return null;
    if (!messages.every((m) => ["user", "assistant", "system"].includes(m?.role) && typeof m.content === "string" && m.content.length <= 16384 && !m.tool_calls) || !messages.some((m) => m.role === "user" && m.content.trim()) || messages.reduce((sum, m) => sum + enc2.encode(m.content).length, 0) > 24576) return null;
    return {
      model,
      max_tokens,
      temperature: temperature ?? 0.7,
      stream,
      messages: messages.map(({ role, content }) => ({ role, content }))
    };
  } catch {
    return null;
  }
}
__name(readJob, "readJob");
var CommunityOrigin = class {
  static {
    __name(this, "CommunityOrigin");
  }
  constructor(ctx) {
    this.ctx = ctx;
    this.sql = ctx.storage.sql;
    this.sockets = /* @__PURE__ */ new Map();
    this.jobs = /* @__PURE__ */ new Map();
    this.nextSweep = 0;
    this.sql.exec("CREATE TABLE IF NOT EXISTS gates (id TEXT PRIMARY KEY, expiry INTEGER NOT NULL, n INTEGER NOT NULL)");
    this.sql.exec("CREATE TABLE IF NOT EXISTS totals (name TEXT PRIMARY KEY, n INTEGER NOT NULL)");
    for (const ws of ctx.getWebSockets()) {
      const session = ws.deserializeAttachment();
      if (session) this.sockets.set(ws, session);
    }
  }
  // Synchronous SQL serializes admission, including across object restarts.
  // Store hashes only and expire them after the entire replay window.
  gate(id, max, ttl) {
    const now = Date.now();
    return this.sql.exec(
      "INSERT INTO gates (id,expiry,n) VALUES (?, ?, 1) ON CONFLICT(id) DO UPDATE SET n = CASE WHEN expiry <= ? THEN 1 ELSE n+1 END, expiry = CASE WHEN expiry <= ? THEN excluded.expiry ELSE expiry END WHERE n < ? OR expiry <= ? RETURNING n",
      tag(id),
      now + ttl,
      now,
      now,
      max,
      now
    ).toArray().length === 1;
  }
  count(name) {
    this.sql.exec("INSERT INTO totals VALUES (?, 1) ON CONFLICT(name) DO UPDATE SET n=n+1", name);
  }
  eligible(s) {
    return !s.check && s.ready && Date.now() - s.seen < 7e4 && Date.now() - s.audited < 15e4;
  }
  health() {
    const workers = Array.from(this.sockets).filter(([, s]) => !s.check).map(([ws, s]) => ({
      models: s.models,
      lane: "community",
      state: this.eligible(s) ? "verified" : "probation",
      active_jobs: Number(this.jobs.has(ws)),
      max_concurrent: 1
    }));
    const verified = workers.filter((w) => w.state === "verified").length;
    return {
      service: "qwencoin-hosted-gateway",
      ok: true,
      pool: { workers, ws_workers: workers.length, http_upstreams: 0 },
      worker_auth: { fail_closed: true, community_lane: {
        enabled: true,
        auth: "bip340_signed_self_enroll",
        routing: "explicit_opt_in",
        signed_hello_required: true,
        max_workers: LIMIT,
        verified_workers: verified,
        probation_workers: workers.length - verified,
        canary_auditor: workers.length ? "active" : "standby"
      } },
      totals: Object.fromEntries(this.sql.exec("SELECT name,n FROM totals").toArray().map((r) => [r.name, r.n])),
      settlement: { automatic_worker_payout: false, per_reply_hardware_attestation: false }
    };
  }
  models(community) {
    return { object: "list", community, data: MODELS.map((id) => {
      const eligible = [...this.sockets.entries()].filter(([, s]) => this.eligible(s) && s.models.includes(id));
      return {
        id,
        trusted_workers: 0,
        community_workers: eligible.length,
        live_workers_with_consent: eligible.length,
        requires_community_consent: eligible.length > 0,
        live_workers: community ? eligible.length : 0,
        idle_workers: community ? eligible.filter(([ws, s]) => !s.probe && !this.jobs.has(ws)).length : 0,
        available: community && eligible.length > 0
      };
    }) };
  }
  async fetch(request) {
    const { pathname, searchParams } = new URL(request.url);
    if (request.method === "GET" && pathname === CONNECT) return this.connect(request);
    if (request.method === "GET" && pathname === "/health") return reply(this.health());
    if (request.method === "GET" && pathname === "/v1/models") {
      const scope = searchParams.getAll("community");
      return reply(this.models(scope.length === 1 && ["true", "1"].includes(scope[0])));
    }
    if (request.method === "POST" && pathname === "/v1/chat/completions") {
      const job = await readJob(request);
      if (!job) return fail(400, "explicit_community_consent_and_bounded_text_required");
      if (request.signal.aborted) return fail(499, "cancelled");
      const match = [...this.sockets.entries()].find(([ws, s]) => this.eligible(s) && !s.probe && !this.jobs.has(ws) && s.models.includes(job.model));
      if (!match) return fail(503, "no_idle_community_worker");
      if (!this.gate("jobs", 120, 6e4)) return fail(429, "busy");
      return this.dispatch(match[0], job, request.signal);
    }
    return fail(404, "not_found");
  }
  async connect(request) {
    const h = request.headers;
    if (h.get("upgrade")?.toLowerCase() !== "websocket") return fail(426, "websocket_required");
    if (this.sockets.size >= LIMIT) return fail(503, "pool_full");
    if (!this.sockets.size && Date.now() >= this.nextSweep) {
      this.sql.exec("DELETE FROM gates WHERE expiry <= ?", Date.now());
      this.nextSweep = Date.now() + 6e4;
    }
    if (!this.gate("connects", 80, 6e4) || !this.gate("ip:" + (h.get("cf-connecting-ip") || "unknown"), 10, 6e4)) {
      return fail(429, "retry_later");
    }
    const pub = h.get("x-worker-pubkey"), ts = h.get("x-worker-ts"), nonce = h.get("x-worker-nonce");
    if (!/^\d{10}$/.test(ts) || !fresh(Number(ts)) || !/^[0-9a-f]{32,64}$/.test(nonce) || !signed(pub, h.get("x-worker-sig"), `qwg-worker-auth-v1:${CONNECT}:${ts}:${nonce}`)) {
      return fail(401, "invalid_worker_signature");
    }
    if (!this.gate("nonce:" + pub + ":" + nonce, 1, 2 * SKEW)) return fail(409, "replayed_signature");
    if (!this.gate("key:" + pub, 5, 6e4)) return fail(429, "retry_later");
    if ([...this.sockets.values()].some((s) => s.pub === pub)) return fail(409, "already_connected");
    const [client, server] = Object.values(new WebSocketPair());
    const now = Date.now();
    const check = new URL(request.url).searchParams.get("check") === "1";
    const session = { pub, check, models: [], seen: now, joined: now, ready: false, probes: 0, frames: 0, window: now };
    this.ctx.acceptWebSocket(server);
    this.sockets.set(server, session);
    server.serializeAttachment(session);
    if (this.sockets.size === 1) await this.ctx.storage.setAlarm(now + 1e4);
    return new Response(null, { status: 101, webSocket: client });
  }
  probe(ws, s) {
    const r = crypto.getRandomValues(new Uint16Array(2));
    const a = 10 + r[0] % 89, b = 10 + r[1] % 89;
    const id = crypto.randomUUID();
    const model = s.models[Math.floor(s.probes / 2) % s.models.length];
    s.probe = { id, expected: String(a + b), answer: "", deadline: Date.now() + 25e3 };
    ws.serializeAttachment(s);
    send(ws, {
      type: "infer",
      job_id: id,
      model,
      max_tokens: 32,
      temperature: 0,
      enable_thinking: false,
      messages: [{ role: "user", content: `What is ${a} + ${b}? Reply with the integer only.` }]
    });
  }
  webSocketMessage(ws, raw) {
    const s = this.sockets.get(ws);
    if (!s) return;
    const now = Date.now();
    try {
      if (typeof raw !== "string" || raw.length > 8192) return this.drop(ws);
      if (now - s.window >= 1e3) {
        s.frames = 0;
        s.window = now;
      }
      if (++s.frames > 1024 || now - s.seen >= 7e4) return this.drop(ws);
      const m = JSON.parse(raw);
      if (!s.models.length) {
        if (now - s.joined > 1e4 || !validHello(m, s.pub) || !this.gate("hello:" + s.pub + ":" + m.hello_ts, 1, 2 * SKEW)) return this.drop(ws);
        s.models = m.models;
        send(ws, { type: "registered", ...s.check ? { check: true } : {}, lane: "community", state: "probation", max_concurrent: 1 });
        return this.probe(ws, s);
      }
      s.seen = now;
      if (m.type === "ping" || m.type === "pong") {
        if (m.type === "ping") send(ws, { type: "pong", ts: Math.floor(now / 1e3) });
        ws.serializeAttachment(s);
        return;
      }
      if (s.probe) {
        const p = s.probe;
        if (now > p.deadline || m.job_id !== p.id) return this.drop(ws);
        if (m.type === "delta") {
          if (typeof m.content === "string") p.answer += m.content;
          if (p.answer.length > 80) return this.drop(ws);
          ws.serializeAttachment(s);
          return;
        }
        if (m.type !== "done" || p.answer.trim() !== p.expected) {
          this.count("canary_failures");
          return this.drop(ws);
        }
        this.count("canaries_passed");
        s.probes++;
        if (s.probes < 2 * s.models.length) return this.probe(ws, s);
        if (s.check) {
          this.count("self_checks_passed");
          send(ws, { type: "checked", probes: s.probes });
          this.sockets.delete(ws);
          ws.close(1e3, "checks passed");
          return;
        }
        s.ready = true;
        s.probe = null;
        s.audited = now;
        ws.serializeAttachment(s);
        return;
      }
      const job = this.jobs.get(ws);
      if (!job || m.job_id !== job.id) return;
      if (m.type === "delta") {
        const delta = typeof m.content === "string" ? m.content : "";
        job.bytes += enc2.encode(delta).length;
        if (++job.frames > 1024 || job.bytes > job.limit * 24) return this.drop(ws);
        if (delta) job.delta(delta);
        return;
      }
      if (m.type !== "done" || !job.text.trim()) return this.drop(ws);
      job.finish(m.finish_reason === "length" ? "length" : "stop", m.usage);
      ws.serializeAttachment(s);
    } catch {
      this.drop(ws);
    }
  }
  dispatch(ws, input, signal) {
    const { stream, ...payload } = input;
    const id = crypto.randomUUID();
    const base = { id: "chatcmpl-" + id, created: Math.floor(Date.now() / 1e3), model: input.model };
    const headers2 = { "content-type": "text/event-stream; charset=utf-8", "cache-control": "no-store" };
    let resolve, controller, timer;
    const pending = new Promise((done) => {
      resolve = done;
    });
    const frame = /* @__PURE__ */ __name((data) => controller.enqueue(enc2.encode("data: " + JSON.stringify(data) + "\n\n")), "frame");
    const chunk = /* @__PURE__ */ __name((delta, finish_reason = null) => frame({
      ...base,
      object: "chat.completion.chunk",
      choices: [{ index: 0, delta, finish_reason }]
    }), "chunk");
    const abort = /* @__PURE__ */ __name(() => {
      if (this.jobs.get(ws) !== job) return;
      try {
        send(ws, { type: "cancel", job_id: id });
      } catch {
      }
      job.finish(null);
    }, "abort");
    const job = {
      id,
      text: "",
      frames: 0,
      bytes: 0,
      limit: input.max_tokens,
      delta: /* @__PURE__ */ __name((text) => {
        job.text += text;
        if (stream) chunk({ content: text });
      }, "delta"),
      finish: /* @__PURE__ */ __name((reason, rawUsage) => {
        if (!this.jobs.delete(ws)) return;
        clearTimeout(timer);
        signal.removeEventListener("abort", abort);
        this.count(reason ? "jobs_completed" : "jobs_failed");
        const usage = {};
        if (Number.isSafeInteger(rawUsage?.prompt_tokens) && rawUsage.prompt_tokens >= 0 && rawUsage.prompt_tokens <= 32768 && Number.isSafeInteger(rawUsage?.completion_tokens) && rawUsage.completion_tokens >= 0 && rawUsage.completion_tokens <= job.limit) {
          usage.usage = {
            prompt_tokens: rawUsage.prompt_tokens,
            completion_tokens: rawUsage.completion_tokens,
            total_tokens: rawUsage.prompt_tokens + rawUsage.completion_tokens
          };
        }
        if (stream) {
          try {
            if (reason) {
              chunk({}, reason);
              if (usage.usage) frame({ ...base, object: "chat.completion.chunk", choices: [], ...usage });
            } else frame({ error: { message: "Community inference interrupted" } });
            controller.enqueue(enc2.encode("data: [DONE]\n\n"));
            controller.close();
          } catch {
          }
          resolve();
        } else {
          resolve(reason ? reply({ ...base, object: "chat.completion", ...usage, choices: [
            { index: 0, message: { role: "assistant", content: job.text }, finish_reason: reason }
          ] }) : fail(502, "community_inference_interrupted"));
        }
      }, "finish")
    };
    const body = stream ? new ReadableStream({ start(c) {
      controller = c;
    }, cancel: abort }) : null;
    this.jobs.set(ws, job);
    signal.addEventListener("abort", abort, { once: true });
    timer = setTimeout(() => this.drop(ws), 45e3);
    try {
      send(ws, { type: "infer", job_id: id, ...payload });
    } catch {
      this.drop(ws);
    }
    if (!stream) return pending;
    this.ctx.waitUntil(pending);
    return new Response(body, { headers: headers2 });
  }
  drop(ws) {
    if (!this.sockets.delete(ws)) return;
    this.jobs.get(ws)?.finish(null);
    try {
      ws.close(1008, "session ended");
    } catch {
    }
  }
  webSocketClose(ws) {
    this.drop(ws);
  }
  webSocketError(ws) {
    this.drop(ws);
  }
  async alarm() {
    const now = Date.now();
    this.sql.exec("DELETE FROM gates WHERE expiry <= ?", now);
    for (const [ws, s] of this.sockets) {
      if (now - s.seen >= 7e4 || !s.models.length && now - s.joined >= 1e4 || s.probe && now >= s.probe.deadline) {
        this.drop(ws);
        continue;
      }
      try {
        if (s.ready && now - s.audited >= 6e4 && !s.probe && !this.jobs.has(ws)) this.probe(ws, s);
        else if (s.models.length && now - s.seen >= 25e3) send(ws, { type: "ping", ts: Math.floor(now / 1e3) });
      } catch {
        this.drop(ws);
      }
    }
    if (this.sockets.size) await this.ctx.storage.setAlarm(now + 1e4);
  }
};

// src/edge-quota.js
var DAILY_LIMIT = 1200;
var TTL_MS = 12e4;
var MAX_CHALLENGES = 2048;
var MAX_PER_SECOND = 32;
var DAY_MS = 864e5;
var MCP_FREE_CALLS = 5;
var MCP_SESSIONS_PER_IP_DAY = 200;
var challengePattern = /^[A-Za-z0-9._~-]{1,192}$/;
var proofPattern = /^([A-Za-z0-9._~-]{1,192}):[A-Za-z0-9._~-]{1,64}$/;
var encoder = new TextEncoder();
var reply2 = /* @__PURE__ */ __name((status, body) => Response.json(body, { status, headers: { "Cache-Control": "no-store" } }), "reply");
var reject2 = /* @__PURE__ */ __name((status, error) => reply2(status, { ok: false, error }), "reject");
var success = /* @__PURE__ */ __name(() => reply2(200, { ok: true }), "success");
async function digest2(text) {
  return new Uint8Array(await crypto.subtle.digest("SHA-256", encoder.encode(text)));
}
__name(digest2, "digest");
function leadingZeros(bytes) {
  let bits = 0;
  for (const byte of bytes) {
    if (byte) return bits + Math.clz32(byte) - 24;
    bits += 8;
  }
  return bits;
}
__name(leadingZeros, "leadingZeros");
var EdgeQuota = class {
  static {
    __name(this, "EdgeQuota");
  }
  constructor(state) {
    this.storage = state.storage;
    this.sql = state.storage.sql;
    this.sql.exec(`
      CREATE TABLE IF NOT EXISTS edge_challenges (
        hash BLOB PRIMARY KEY, bits INTEGER NOT NULL, expires INTEGER NOT NULL,
        spent INTEGER NOT NULL DEFAULT 0
      ) WITHOUT ROWID;
      CREATE INDEX IF NOT EXISTS edge_expiry ON edge_challenges(expires);
      CREATE TABLE IF NOT EXISTS edge_usage (
        id INTEGER PRIMARY KEY CHECK(id=1), day INTEGER NOT NULL,
        neurons INTEGER NOT NULL CHECK(neurons BETWEEN 0 AND ${DAILY_LIMIT})
      );
      CREATE TABLE IF NOT EXISTS mcp_sessions (
        hash BLOB PRIMARY KEY, day INTEGER NOT NULL, used INTEGER NOT NULL DEFAULT 0,
        created INTEGER NOT NULL
      ) WITHOUT ROWID;
      CREATE TABLE IF NOT EXISTS mcp_session_ips (
        hash BLOB PRIMARY KEY, day INTEGER NOT NULL,
        created_count INTEGER NOT NULL DEFAULT 0
      ) WITHOUT ROWID;
      CREATE TABLE IF NOT EXISTS mcp_conversions (
        hash BLOB PRIMARY KEY
      ) WITHOUT ROWID;
    `);
    this.window = 0;
    this.issued = 0;
    this.fullUntil = 0;
  }
  used(day) {
    return this.sql.exec("SELECT neurons FROM edge_usage WHERE id=1 AND day=?", day).toArray()[0]?.neurons ?? 0;
  }
  status() {
    const now = Date.now();
    const used = this.used(Math.floor(now / DAY_MS));
    const pending = this.sql.exec("SELECT count(*) AS n FROM edge_challenges WHERE spent=0 AND expires>?", now).toArray()[0].n;
    return reply2(200, {
      ok: true,
      neurons_today: used,
      neurons_remaining: DAILY_LIMIT - used,
      neurons_limit: DAILY_LIMIT,
      pending_challenges: pending
    });
  }
  async rememberMcpSession(body) {
    const session = typeof body.session === "string" ? body.session.trim() : "";
    if (!session || session.length > 256) return reject2(400, "invalid_session");
    const ip = typeof body.ip === "string" ? body.ip.trim().slice(0, 128) : "";
    const hash = (await digest2(session)).buffer;
    const ipHash = ip ? (await digest2(ip)).buffer : null;
    return this.storage.transactionSync(() => {
      const now = Date.now();
      const day = Math.floor(now / DAY_MS);
      const existing = this.sql.exec("SELECT day FROM mcp_sessions WHERE hash=?", hash).toArray()[0];
      if (existing) return success();
      if (ipHash) {
        const ipRow = this.sql.exec("SELECT day,created_count FROM mcp_session_ips WHERE hash=?", ipHash).toArray()[0];
        const count2 = ipRow && ipRow.day === day ? ipRow.created_count : 0;
        if (count2 >= MCP_SESSIONS_PER_IP_DAY) return reject2(429, "mcp_session_limit");
        this.sql.exec("INSERT OR REPLACE INTO mcp_session_ips(hash,day,created_count) VALUES(?,?,?)", ipHash, day, count2 + 1);
      }
      this.sql.exec("DELETE FROM mcp_sessions WHERE day < ?", day - 1);
      this.sql.exec("DELETE FROM mcp_session_ips WHERE day < ?", day - 1);
      this.sql.exec("INSERT INTO mcp_sessions(hash,day,used,created) VALUES(?,?,0,?)", hash, day, now);
      return success();
    });
  }
  async claimMcpFree(body) {
    const session = typeof body.session === "string" ? body.session.trim() : "";
    if (!session || session.length > 256) return reject2(400, "invalid_session");
    const ephemeral = body.ephemeral === true;
    const hash = (await digest2(session)).buffer;
    return this.storage.transactionSync(() => {
      const now = Date.now();
      const day = Math.floor(now / DAY_MS);
      let row = this.sql.exec("SELECT day,used FROM mcp_sessions WHERE hash=?", hash).toArray()[0];
      if (!row) {
        if (!ephemeral) {
          return reply2(200, { ok: true, allowed: false, remaining: 0, limit: MCP_FREE_CALLS, reason: "unknown_session" });
        }
        this.sql.exec("INSERT INTO mcp_sessions(hash,day,used,created) VALUES(?,?,0,?)", hash, day, now);
        row = { day, used: 0 };
      }
      const used = row.day === day ? row.used : 0;
      if (used >= MCP_FREE_CALLS) {
        return reply2(200, { ok: true, allowed: false, remaining: 0, limit: MCP_FREE_CALLS, reason: "session_free_calls_exhausted" });
      }
      const nextUsed = used + 1;
      this.sql.exec("UPDATE mcp_sessions SET day=?, used=? WHERE hash=?", day, nextUsed, hash);
      return reply2(200, { ok: true, allowed: true, remaining: MCP_FREE_CALLS - nextUsed, limit: MCP_FREE_CALLS });
    });
  }
  async markMcpConverted(body) {
    const session = typeof body.session === "string" ? body.session.trim() : "";
    if (!session || session.length > 256) return reject2(400, "invalid_session");
    const hash = (await digest2(session)).buffer;
    return this.storage.transactionSync(() => {
      const row = this.sql.exec("SELECT used FROM mcp_sessions WHERE hash=?", hash).toArray()[0];
      if (!row || row.used <= 0) return reply2(200, { ok: true, converted: false });
      const prior = this.sql.exec("SELECT 1 AS x FROM mcp_conversions WHERE hash=?", hash).toArray()[0];
      if (prior) return reply2(200, { ok: true, converted: false });
      this.sql.exec("INSERT INTO mcp_conversions(hash) VALUES(?)", hash);
      return reply2(200, { ok: true, converted: true });
    });
  }
  async remember({ challenge: challenge3, bits, expires_at }) {
    if (typeof challenge3 !== "string" || !challengePattern.test(challenge3) || !Number.isInteger(bits) || bits < 1 || bits > 256 || expires_at !== void 0 && !Number.isSafeInteger(expires_at)) {
      return reject2(400, "invalid_challenge");
    }
    const now = Date.now();
    const expires = Math.min(now + TTL_MS, expires_at === void 0 ? Infinity : expires_at * 1e3);
    if (expires <= now) return reject2(403, "expired_challenge");
    const window = Math.floor(now / 1e3);
    if (this.window !== window) {
      this.window = window;
      this.issued = 0;
    }
    if (now < this.fullUntil || this.issued >= MAX_PER_SECOND) return reject2(429, "challenge_capacity");
    this.issued++;
    const hash = (await digest2(challenge3)).buffer;
    return this.storage.transactionSync(() => {
      const at = Date.now();
      if (expires <= at) return reject2(403, "expired_challenge");
      if (at < this.fullUntil) return reject2(429, "challenge_capacity");
      const n = this.sql.exec("SELECT count(*) AS n FROM edge_challenges").toArray()[0].n;
      if (n >= MAX_CHALLENGES) {
        const earliest = this.sql.exec("SELECT min(expires) AS t FROM edge_challenges").toArray()[0].t;
        if (earliest > at) {
          this.fullUntil = earliest;
          return reject2(429, "challenge_capacity");
        }
      }
      this.sql.exec("DELETE FROM edge_challenges WHERE expires<=?", at);
      this.sql.exec("INSERT OR IGNORE INTO edge_challenges(hash,bits,expires) VALUES(?,?,?)", hash, bits, expires);
      return success();
    });
  }
  async consume(body) {
    const hasProof = Object.hasOwn(body, "proof");
    const hasBudget = Object.hasOwn(body, "neurons");
    if (!hasProof && !hasBudget) return reject2(400, "missing_proof_or_budget");
    if (hasBudget && (!Number.isSafeInteger(body.neurons) || body.neurons < 1)) return reject2(400, "invalid_budget");
    let hash, zeros;
    if (hasProof) {
      const match = typeof body.proof === "string" && proofPattern.exec(body.proof);
      if (!match) return reject2(400, "malformed_proof");
      const [challenge3, proof] = await Promise.all([digest2(match[1]), digest2(body.proof)]);
      hash = challenge3.buffer;
      zeros = leadingZeros(proof);
    }
    return this.storage.transactionSync(() => {
      const now = Date.now();
      if (hasProof) {
        const row = this.sql.exec("SELECT bits,expires,spent FROM edge_challenges WHERE hash=?", hash).toArray()[0];
        if (!row || row.spent || row.expires <= now || zeros < row.bits) return reject2(403, "invalid_proof");
      }
      if (hasBudget) {
        const day = Math.floor(now / DAY_MS);
        const used = this.used(day);
        if (body.neurons > DAILY_LIMIT - used) return reject2(429, "daily_quota_exhausted");
        this.sql.exec("INSERT OR REPLACE INTO edge_usage(id,day,neurons) VALUES(1,?,?)", day, used + body.neurons);
      }
      if (hasProof) this.sql.exec("UPDATE edge_challenges SET spent=1 WHERE hash=?", hash);
      return success();
    });
  }
  async fetch(request) {
    const path = new URL(request.url).pathname;
    if (request.method === "GET" && path === "/status") return this.status();
    if (request.method !== "POST" || !["/remember", "/consume", "/mcp-session", "/mcp-free", "/mcp-converted"].includes(path)) {
      return reject2(404, "not_found");
    }
    if (Number(request.headers.get("Content-Length")) > 1024) return reject2(413, "too_large");
    const body = await request.json().catch(() => null);
    if (!body || typeof body !== "object" || Array.isArray(body)) return reject2(400, "invalid_body");
    if (path === "/remember") return this.remember(body);
    if (path === "/consume") return this.consume(body);
    if (path === "/mcp-session") return this.rememberMcpSession(body);
    if (path === "/mcp-converted") return this.markMcpConverted(body);
    return this.claimMcpFree(body);
  }
};

// src/paid-output.js
var FREE_LIMIT = 512;
var PAID_LIMIT = 4096;
var invalidLimit = /* @__PURE__ */ __name((n) => n != null && (!Number.isSafeInteger(n) || n < 1), "invalidLimit");
var paidLimit = /* @__PURE__ */ __name((session, x402) => session.ok && session.trial === false || x402.ok ? PAID_LIMIT : FREE_LIMIT, "paidLimit");
function nextInput(body, text, budget) {
  return {
    ...body,
    max_tokens: Math.min(budget, FREE_LIMIT),
    messages: [
      ...body.messages,
      { role: "assistant", content: text },
      { role: "user", content: "Continue your answer exactly where it ended. Output only the missing continuation, without a preamble or repeating text." }
    ]
  };
}
__name(nextInput, "nextInput");
function addUsage(total, usage) {
  const prompt_tokens = total?.prompt_tokens ?? Number(usage?.prompt_tokens || 0);
  const completion_tokens = (total?.completion_tokens || 0) + Number(usage?.completion_tokens || 0);
  return { prompt_tokens, completion_tokens, total_tokens: prompt_tokens + completion_tokens };
}
__name(addUsage, "addUsage");
async function* chunks(response, signal) {
  const reader = response.body.getReader(), decoder = new TextDecoder();
  const cancel = /* @__PURE__ */ __name(() => {
    reader.cancel().catch(() => {
    });
  }, "cancel");
  let expired = false, remaining = 1024 * 1024;
  const timeout = /* @__PURE__ */ __name(() => {
    expired = true;
    cancel();
  }, "timeout");
  let timer = setTimeout(timeout, 3e4);
  signal?.addEventListener("abort", cancel, { once: true });
  try {
    for (let count2 = 0; count2 < 4096; count2++) {
      const { value, done } = await reader.read();
      if (expired || signal?.aborted) throw new Error("Interrupted model response");
      if (done) {
        yield decoder.decode();
        return;
      }
      remaining -= value.byteLength;
      if (remaining < 0) break;
      if (signal) clearTimeout(timer);
      yield decoder.decode(value, { stream: true });
      if (signal) timer = setTimeout(timeout, 3e4);
    }
    throw new Error("Oversized model response");
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", cancel);
    cancel();
  }
}
__name(chunks, "chunks");
async function readJson(response) {
  if (response.headers.get("content-type")?.toLowerCase().includes("text/event-stream")) {
    response.body?.cancel().catch(() => {
    });
    throw new Error("Expected a JSON response");
  }
  let text = "";
  for await (const chunk of chunks(response)) text += chunk;
  return JSON.parse(text);
}
__name(readJson, "readJson");
async function joinText(first, body, budget, send2) {
  const result = await readJson(first);
  const choice = result?.choices?.[0];
  const msg = choice?.message;
  const receiptIds = [first.headers.get("x-aichat-receipt-id")].filter(Boolean);
  let previous = msg?.content;
  let segments = 1;
  while (budget > 0 && choice?.finish_reason === "length" && !msg?.tool_calls?.length && typeof previous === "string" && previous.trim() && msg.content.length < 262144) {
    try {
      const next = await send2(nextInput(body, msg.content, budget));
      if (!next?.ok) {
        next?.body?.cancel().catch(() => {
        });
        break;
      }
      const part = await readJson(next);
      const c = part?.choices?.[0];
      const text = c?.message?.content;
      if (part.error || c?.message?.tool_calls?.length || typeof text !== "string" || !text.trim() || text === previous) break;
      previous = text;
      msg.content += text;
      choice.finish_reason = c.finish_reason || "stop";
      if (part.usage || result.usage) result.usage = addUsage(result.usage, part.usage);
      const receipt = next.headers.get("x-aichat-receipt-id");
      if (receipt) receiptIds.push(receipt);
      budget -= FREE_LIMIT;
      segments++;
    } catch {
      break;
    }
  }
  if (segments > 1) result.aichat_continuation = { segments, receipt_ids: receiptIds };
  const headers2 = new Headers(first.headers);
  for (const key of ["content-length", "content-encoding", "etag"]) headers2.delete(key);
  return Response.json(result, { headers: headers2 });
}
__name(joinText, "joinText");
async function* frames(response, signal) {
  let buffer = "";
  for await (const chunk of chunks(response, signal)) {
    buffer += chunk;
    if (buffer.length > 65536) throw new Error("Oversized event");
    const events = buffer.split(/\r?\n\r?\n/);
    buffer = events.pop();
    for (const event of events) {
      if (/^event:\s*error\s*$/m.test(event)) throw new Error("Model stream failed");
      const raw = event.split(/\r?\n/).filter((line) => line.startsWith("data:")).map((line) => line.slice(5)).join("\n").trim();
      if (raw === "[DONE]") return;
      if (raw) yield JSON.parse(raw);
    }
  }
  if (buffer.trim()) throw new Error("Incomplete model event");
}
__name(frames, "frames");
async function* continueStream(first, body, budget, send2, signal) {
  let response = first, header, finish, usage, text = "", hasTools = false;
  while (response && !signal.aborted) {
    let current = "", currentFinish, currentUsage;
    try {
      for await (const frame of frames(response, signal)) {
        if (signal.aborted) return;
        if (frame.error) {
          if (!finish) yield frame;
          break;
        }
        header ??= { id: frame.id, object: "chat.completion.chunk", created: frame.created, model: body.model };
        if (frame.usage) currentUsage = frame.usage;
        const choice = frame.choices?.[0];
        if (!choice) continue;
        if (choice.finish_reason) currentFinish = choice.finish_reason;
        const delta = { ...choice.delta };
        if (finish) delete delta.role;
        if (delta.tool_calls?.length) hasTools = true;
        if (typeof delta.content === "string") current += delta.content;
        if (Object.keys(delta).length) yield { ...header, choices: [{ index: 0, delta, finish_reason: null }] };
      }
    } catch {
      if (!finish) yield { error: { message: "Model stream interrupted" } };
      break;
    }
    if (currentUsage) usage = addUsage(usage, currentUsage);
    if (currentFinish) finish = currentFinish;
    text += current;
    if (!current?.trim() || currentFinish !== "length" || hasTools || budget <= 0 || text.length >= 262144) break;
    try {
      response = await send2(nextInput(body, text, budget), signal);
      if (!response?.ok || !response.headers.get("content-type")?.includes("text/event-stream")) {
        response?.body?.cancel().catch(() => {
        });
        break;
      }
    } catch {
      break;
    }
    budget -= FREE_LIMIT;
  }
  if (header) {
    yield { ...header, choices: [{ index: 0, delta: {}, finish_reason: finish || "length" }] };
    if (usage) yield { ...header, choices: [], usage };
  }
}
__name(continueStream, "continueStream");
async function hostedOutput(body, cap, send2) {
  const limit = Math.min(cap, body.max_tokens ?? FREE_LIMIT);
  const input = { ...body, max_tokens: Math.min(limit, FREE_LIMIT) };
  delete input.max_completion_tokens;
  delete input.max_output_tokens;
  const first = await send2(input);
  if (limit <= FREE_LIMIT || !first.ok || !first.body) return first;
  const budget = limit - FREE_LIMIT;
  if (!body.stream) return joinText(first, input, budget, send2);
  if (!first.headers.get("content-type")?.includes("text/event-stream")) return first;
  const abort = new AbortController();
  const iterator = continueStream(first, input, budget, send2, abort.signal);
  const encoder2 = new TextEncoder();
  return new Response(new ReadableStream({
    async pull(controller) {
      const { value, done } = await iterator.next();
      controller.enqueue(encoder2.encode("data: " + (done ? "[DONE]" : JSON.stringify(value)) + "\n\n"));
      if (done) controller.close();
    },
    cancel() {
      abort.abort();
      iterator.return().catch(() => {
      });
    }
  }), { headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" } });
}
__name(hostedOutput, "hostedOutput");

// src/worker.js
var DEFAULT_MODEL_ID = "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF";
var DEFAULT_ANTHROPIC_VERSION = "2023-06-01";
var HX402_MINT = "CbVwNM5WuBhrGbZTc1Yfxy8Ec2r85trYznuZe4uJb24D";
var TOKEN_2022_PROGRAM_ID = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb";
var HOLOSOL_PULSE_URL = "https://holosol.xyz/pulse";
var PULSE_LOOP_URL = "https://holosol.xyz/pulse/api/loop";
var PULSE_SNAPSHOT_URL = "https://holosol.xyz/pulse/api/snapshot";
var PULSE_INGEST_URL = "https://holosol.xyz/pulse/api/ingest";
var SOLANA_RPC_FALLBACK = "https://solana.api.pocket.network";
var EDGE_UA = "aichat-edge-compat/1 (stacc-fleet)";
var CACHE_KEY_URL = "https://aichat.fyi/__internal/feedback-loop-cache-v4";
var _liveFeedbackCache = { ts: 0, state: null };
var FUNNEL_DO_NAME = "aichat-fyi-funnel-v2";
var INTERNAL_FUNNEL_UA_RE = /stacc-fleet|adv-proto-verify|adv-ui-e2e|holosol-|surebets-x402|torosol-worker|aichat-funnel-verify|aichat-verify|aichat-edge-compat/i;
var FUNNEL_KEYS = [
  "x402.challenged_402",
  "x402.attempted_payment",
  "x402.verify_failed",
  "x402.settled_200",
  "prepaidKey.authAttempts",
  "prepaidKey.served_200",
  "trial.keyServed",
  "prepaidKey.rejected_402",
  "mcp.initializeCalls",
  "mcp.toolsListCalls",
  "mcp.toolsCallFree",
  "mcp.toolsCall402",
  "mcp.toolsCallPaid",
  "a2a.cardFetches",
  "a2a.sendMessageCalls",
  "a2a.sendMessage402",
  "a2a.sendMessagePaid",
  "pricing.pricingViews",
  "pricing.checkoutClicks",
  "trial.powFreeServed",
  "trial.fastVisible",
  "trial.fastCapacityErrors",
  "trial.trialConvertedToPaid",
  "staccInternal.totalCalls",
  "staccInternal.x402",
  "staccInternal.prepaidKey",
  "staccInternal.mcp",
  "staccInternal.a2a",
  "staccInternal.pricing",
  "staccInternal.trial"
];
var FUNNEL_KEY_SET = new Set(FUNNEL_KEYS);
function isInternalFunnelRequest(request) {
  if (!request?.headers) return false;
  const ua = String(request.headers.get("User-Agent") || "");
  if (INTERNAL_FUNNEL_UA_RE.test(ua)) return true;
  const caller = String(request.headers.get("X-Holosol-Caller") || "").trim().toLowerCase();
  if (caller === "stacc-fleet") return true;
  const probe = String(request.headers.get("X-Holosol-Probe") || "").trim().toLowerCase();
  if (probe === "1" || probe === "true") return true;
  return false;
}
__name(isInternalFunnelRequest, "isInternalFunnelRequest");
function buildFunnelPayload(counts, meta = {}) {
  const n = /* @__PURE__ */ __name((k) => Number(counts[k] || 0), "n");
  const x402 = {
    challenged_402: n("x402.challenged_402"),
    attempted_payment: n("x402.attempted_payment"),
    verify_failed: n("x402.verify_failed"),
    settled_200: n("x402.settled_200")
  };
  const prepaidKey = {
    authAttempts: n("prepaidKey.authAttempts"),
    served_200: n("prepaidKey.served_200"),
    rejected_402: n("prepaidKey.rejected_402")
  };
  const mcp = {
    initializeCalls: n("mcp.initializeCalls"),
    toolsListCalls: n("mcp.toolsListCalls"),
    toolsCallFree: n("mcp.toolsCallFree"),
    toolsCall402: n("mcp.toolsCall402"),
    toolsCallPaid: n("mcp.toolsCallPaid")
  };
  const a2a = {
    cardFetches: n("a2a.cardFetches"),
    sendMessageCalls: n("a2a.sendMessageCalls"),
    sendMessage402: n("a2a.sendMessage402"),
    sendMessagePaid: n("a2a.sendMessagePaid")
  };
  const pricing = {
    pricingViews: n("pricing.pricingViews"),
    checkoutClicks: n("pricing.checkoutClicks")
  };
  const trial = {
    powFreeServed: n("trial.powFreeServed"),
    fastVisible: n("trial.fastVisible"),
    fastCapacityErrors: n("trial.fastCapacityErrors"),
    keyServed: n("trial.keyServed"),
    trialConvertedToPaid: n("trial.trialConvertedToPaid")
  };
  const staccInternal = {
    totalCalls: n("staccInternal.totalCalls"),
    x402: n("staccInternal.x402"),
    prepaidKey: n("staccInternal.prepaidKey"),
    mcp: n("staccInternal.mcp"),
    a2a: n("staccInternal.a2a"),
    pricing: n("staccInternal.pricing"),
    trial: n("staccInternal.trial")
  };
  return {
    schema: "holosol.funnel.v1",
    ok: true,
    site: BASE_URL,
    service: "aichat.fyi",
    storage: "cloudflare-sqlite-do",
    persistence: "cloudflare-sqlite-do",
    cumulative: true,
    startedAt: meta.startedAt || null,
    updatedAt: meta.updatedAt || null,
    x402,
    prepaidKey,
    mcp,
    a2a,
    pricing,
    trial,
    staccInternal,
    totals: {
      paidServed: x402.settled_200 + prepaidKey.served_200,
      freeTrialServed: trial.powFreeServed + trial.keyServed,
      totalChallenged402: x402.challenged_402
    }
  };
}
__name(buildFunnelPayload, "buildFunnelPayload");
var FunnelCounterDO = class {
  static {
    __name(this, "FunnelCounterDO");
  }
  constructor(state) {
    this.sql = state.storage.sql;
    this.sql.exec(`
      CREATE TABLE IF NOT EXISTS funnel_counters (
        k TEXT PRIMARY KEY,
        v INTEGER NOT NULL DEFAULT 0
      );
      CREATE TABLE IF NOT EXISTS funnel_meta (
        k TEXT PRIMARY KEY,
        v TEXT NOT NULL
      );
    `);
  }
  async fetch(request) {
    const url = new URL(request.url);
    if (request.method === "POST" && url.pathname === "/inc") {
      let body = null;
      try {
        body = await request.json();
      } catch {
        return new Response(JSON.stringify({ ok: false, error: "bad_json" }), {
          status: 400,
          headers: { "Content-Type": "application/json; charset=utf-8" }
        });
      }
      const deltas = body && typeof body.deltas === "object" && body.deltas ? body.deltas : {};
      const nowIso = (/* @__PURE__ */ new Date()).toISOString();
      let applied = 0;
      for (const [k, rawVal] of Object.entries(deltas)) {
        if (!FUNNEL_KEY_SET.has(k)) continue;
        const delta = Math.trunc(Number(rawVal));
        if (!Number.isFinite(delta) || delta < 1 || delta > 1e3) continue;
        this.sql.exec(
          "INSERT INTO funnel_counters (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = v + excluded.v",
          k,
          delta
        );
        applied += 1;
      }
      if (applied > 0) {
        this.sql.exec("INSERT OR IGNORE INTO funnel_meta (k, v) VALUES ('startedAt', ?)", nowIso);
        this.sql.exec(
          "INSERT INTO funnel_meta (k, v) VALUES ('updatedAt', ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
          nowIso
        );
      }
      return new Response(JSON.stringify({ ok: true, applied }), {
        status: 200,
        headers: { "Content-Type": "application/json; charset=utf-8" }
      });
    }
    if (request.method === "GET" && url.pathname === "/snapshot") {
      const counts = {};
      for (const row of this.sql.exec("SELECT k, v FROM funnel_counters")) {
        counts[String(row.k)] = Number(row.v || 0);
      }
      const meta = {};
      for (const row of this.sql.exec("SELECT k, v FROM funnel_meta")) {
        meta[String(row.k)] = String(row.v || "");
      }
      return new Response(JSON.stringify(buildFunnelPayload(counts, meta)), {
        status: 200,
        headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" }
      });
    }
    return new Response("not_found", { status: 404 });
  }
};
async function recordFunnel(env, request, deltas) {
  if (!env?.FUNNEL_DO || !deltas || typeof deltas !== "object") return;
  const clean2 = {};
  let hasAny = false;
  if (isInternalFunnelRequest(request)) {
    const seenGroups = /* @__PURE__ */ new Set();
    for (const [k, v] of Object.entries(deltas)) {
      if (FUNNEL_KEY_SET.has(k) && Number(v) > 0) {
        const grp = k.split(".")[0];
        const ik = `staccInternal.${grp}`;
        if (FUNNEL_KEY_SET.has(ik)) seenGroups.add(ik);
        hasAny = true;
      }
    }
    if (!hasAny) return;
    clean2["staccInternal.totalCalls"] = 1;
    for (const ik of seenGroups) clean2[ik] = 1;
  } else {
    for (const [k, v] of Object.entries(deltas)) {
      if (FUNNEL_KEY_SET.has(k) && !k.startsWith("staccInternal.") && Number(v) > 0) {
        clean2[k] = Math.trunc(Number(v));
        hasAny = true;
      }
    }
    if (!hasAny) return;
  }
  try {
    const stub = env.FUNNEL_DO.get(env.FUNNEL_DO.idFromName(FUNNEL_DO_NAME));
    await stub.fetch("https://funnel.internal/inc", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ deltas: clean2 })
    });
  } catch {
  }
}
__name(recordFunnel, "recordFunnel");
async function readFunnelSnapshot(env) {
  if (!env?.FUNNEL_DO) return buildFunnelPayload({}, {});
  try {
    const stub = env.FUNNEL_DO.get(env.FUNNEL_DO.idFromName(FUNNEL_DO_NAME));
    const resp = await stub.fetch("https://funnel.internal/snapshot", { method: "GET" });
    if (resp.ok) return await resp.json();
  } catch {
  }
  return buildFunnelPayload({}, {});
}
__name(readFunnelSnapshot, "readFunnelSnapshot");
var SHORT_MODEL_ALIASES = {
  "staccs/qwen3-4b": "staccs/Qwen3-4B-Instruct-2507-Qwencoin",
  "qwen3-4b": "staccs/Qwen3-4B-Instruct-2507-Qwencoin",
  "qwen3:4b": "staccs/Qwen3-4B-Instruct-2507-Qwencoin",
  "qwen-4b": "staccs/Qwen3-4B-Instruct-2507-Qwencoin",
  "staccs/qwen3.5-9b": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF",
  "qwen3.5-9b": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF",
  "qwen3.5:9b": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF",
  "qwen3.5-9b-ablit": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF",
  "qwen-9b": "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF",
  "staccs/qwen4-35b": "staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin",
  "qwen4-35b": "staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin",
  "qwen4:35b": "staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin",
  "qwen-35b": "staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin",
  "staccs/deepseek-v4.1": "staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF",
  "deepseek-v4.1": "staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF",
  "deepseek-v4.1:latest": "staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF",
  "deepseek-v4.1-flash": "staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF"
};
var AUTO_MODELS = /* @__PURE__ */ new Set(["", "auto", "aichat/auto", "openrouter/auto"]);
var HOSTED_CATALOG_URL = BASE_URL + "/v1/models?include_offline=1";
var HOSTED_REQUEST_USD = "0.0001";
var CORS_ALLOW_HEADERS = Array.from(
  /* @__PURE__ */ new Set([
    ...DISCOVERY_ALLOW_HEADERS.split(",").map((s) => s.trim()),
    "Accept",
    "Content-Type",
    "Authorization",
    "x-api-key",
    "anthropic-version",
    "anthropic-beta",
    "HTTP-Referer",
    "X-Title",
    "X-OpenRouter-Key",
    "X-Anthropic-Key",
    "X-OpenAI-Key",
    "X-API-KEY",
    "X-API-EXPIRES",
    "X-API-NONCE",
    "X-API-SIGNATURE",
    "X-Qwencoin-Work",
    "X-Aichat-Preimage",
    "X-Aichat-Elysium-Tx",
    "X-Payment-Token",
    "X-Aichat-Payment-Token",
    "X-Aichat-Mode",
    "X-Aichat-Max-Sats",
    "X-Aichat-Approval-Id",
    "Mcp-Session-Id",
    "MCP-Protocol-Version",
    "A2A-Version",
    "X-A2A-Extensions",
    "UCP-Agent",
    "SIGN-IN-WITH-X",
    "Last-Event-ID",
    "PAYMENT-SIGNATURE",
    "X-PAYMENT",
    "X-Holosol-Session"
  ])
).join(", ");
var CORS_EXPOSE_HEADERS = Array.from(
  /* @__PURE__ */ new Set([
    ...DISCOVERY_EXPOSE_HEADERS.split(",").map((s) => s.trim()),
    "WWW-Authenticate",
    "Payment-Receipt",
    "PAYMENT-REQUIRED",
    "PAYMENT-RESPONSE",
    "EXTENSION-RESPONSES",
    "MCP-Protocol-Version",
    "A2A-Version",
    "X-A2A-Extensions",
    "x-markdown-tokens",
    "Content-Signal",
    "Content-Usage",
    "Link",
    "X-Qwencoin-HF-Repo",
    "X-Qwencoin-Run-Local",
    "X-Aichat-Rail",
    "X-Aichat-Cost-Sats",
    "X-Aichat-Receipt-Id",
    "X-Aichat-Tx-Hash",
    "X-Aichat-Resolved-Model",
    "X-Aichat-Requested-Model",
    "X-Aichat-Vision-Mode",
    "X-Aichat-Upload-Limit",
    "X-Aichat-Max-Tokens-Tier",
    "X-Aichat-Token-Cap",
    "X-Aichat-Output-Mode",
    "X-Holosol-Credits-Charged",
    "X-Holosol-Credits-Remaining",
    "anthropic-version",
    "request-id"
  ])
).join(", ");
var HTML_CSP = "default-src 'self'; style-src 'unsafe-inline' 'self'; script-src 'self' 'unsafe-inline' https://static.cloudflareinsights.com; img-src 'self' data: blob:; connect-src 'self' ws: wss: https://huggingface.co https://holosol.xyz https://cloudflareinsights.com http://127.0.0.1:*; base-uri 'none'; form-action 'self'";
function randHex(bytesLen = 8) {
  const arr = new Uint8Array(bytesLen);
  crypto.getRandomValues(arr);
  return Array.from(arr, (b) => b.toString(16).padStart(2, "0")).join("");
}
__name(randHex, "randHex");
function estimateTokens(str) {
  if (!str) return 0;
  return Math.max(1, Math.ceil(str.length / 4));
}
__name(estimateTokens, "estimateTokens");
function corsHeaders(extra = {}) {
  const h = new Headers({
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, HEAD, POST, DELETE, OPTIONS",
    "Access-Control-Allow-Headers": CORS_ALLOW_HEADERS,
    "Access-Control-Expose-Headers": CORS_EXPOSE_HEADERS
  });
  for (const [k, v] of Object.entries(extra)) {
    if (v !== void 0 && v !== null) h.set(k, String(v));
  }
  return h;
}
__name(corsHeaders, "corsHeaders");
function jsonResponse(obj, status = 200, extra = {}) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: corsHeaders({ "Content-Type": "application/json; charset=utf-8", ...extra })
  });
}
__name(jsonResponse, "jsonResponse");
function staticAssetResponse(asset, method, extra = {}) {
  const h = corsHeaders(asset.headers || {});
  for (const [k, v] of Object.entries(extra)) {
    if (v !== void 0 && v !== null) h.set(k, String(v));
  }
  return new Response(method === "HEAD" ? null : asset.body, {
    status: asset.status || 200,
    headers: h
  });
}
__name(staticAssetResponse, "staticAssetResponse");
function prefersMarkdown(request) {
  const accept = (request.headers.get("Accept") || "").toLowerCase();
  return accept.includes("text/markdown") && !accept.includes("text/html");
}
__name(prefersMarkdown, "prefersMarkdown");
function extractBearer(authHeader) {
  const ah = String(authHeader || "").trim();
  if (ah.toLowerCase().startsWith("bearer ")) return ah.slice(7).trim();
  return "";
}
__name(extractBearer, "extractBearer");
function detectByok(routeKind, requestedModel, headers2) {
  const auth = String(headers2.get("Authorization") || "").trim();
  const bearer = extractBearer(auth);
  const xApiKey = String(headers2.get("x-api-key") || "").trim();
  const xOrKey = String(headers2.get("X-OpenRouter-Key") || "").trim();
  const xAntKey = String(headers2.get("X-Anthropic-Key") || "").trim();
  const xOaiKey = String(headers2.get("X-OpenAI-Key") || "").trim();
  const model = String(requestedModel || "").trim().toLowerCase();
  if (model && (model.startsWith("staccs/") || AUTO_MODELS.has(model) || Object.hasOwn(SHORT_MODEL_ALIASES, model))) return null;
  if (xOrKey) return { provider: "openrouter", apiKey: xOrKey };
  if (bearer.startsWith("sk-or-v1-") || xApiKey.startsWith("sk-or-v1-")) {
    return { provider: "openrouter", apiKey: bearer.startsWith("sk-or-v1-") ? bearer : xApiKey };
  }
  if (routeKind === "anthropic") {
    if (xAntKey) return { provider: "anthropic", apiKey: xAntKey };
    if (xApiKey.startsWith("sk-ant-")) return { provider: "anthropic", apiKey: xApiKey };
    if (bearer.startsWith("sk-ant-")) return { provider: "anthropic", apiKey: bearer };
    return null;
  }
  if (xOaiKey) return { provider: "openai", apiKey: xOaiKey };
  const lowM = String(requestedModel || "").trim().toLowerCase();
  if (bearer.startsWith("sk-") && !bearer.startsWith("sk-aichat") && !bearer.startsWith("sk-or-") && !bearer.startsWith("sk-ant-")) {
    if (lowM.startsWith("gpt-") || lowM.startsWith("o1") || lowM.startsWith("o3") || lowM.startsWith("o4") || lowM.startsWith("openai/")) {
      return { provider: "openai", apiKey: bearer };
    }
  }
  return null;
}
__name(detectByok, "detectByok");
async function forwardByok(byok, bodyObj, request, extraHeaders = {}) {
  if (bodyObj.community !== void 0 && bodyObj.community !== false) {
    return jsonResponse({ error: {
      type: "invalid_request_error",
      param: "community",
      message: "Community routing requires a hosted model. Omit community to use your provider key."
    } }, 400);
  }
  const { community, ...providerBody } = bodyObj;
  const { provider, apiKey } = byok;
  let targetUrl = "";
  const hdrs = { "Content-Type": "application/json" };
  if (bodyObj.stream) hdrs["Accept"] = "text/event-stream";
  if (provider === "openrouter") {
    targetUrl = "https://openrouter.ai/api/v1/chat/completions";
    hdrs["Authorization"] = `Bearer ${apiKey}`;
    hdrs["HTTP-Referer"] = request.headers.get("HTTP-Referer") || request.headers.get("Referer") || BASE_URL;
    hdrs["X-Title"] = request.headers.get("X-Title") || "aichat.fyi";
  } else if (provider === "anthropic") {
    targetUrl = "https://api.anthropic.com/v1/messages";
    hdrs["x-api-key"] = apiKey;
    hdrs["anthropic-version"] = request.headers.get("anthropic-version") || DEFAULT_ANTHROPIC_VERSION;
  } else if (provider === "openai") {
    targetUrl = "https://api.openai.com/v1/chat/completions";
    hdrs["Authorization"] = `Bearer ${apiKey}`;
  } else {
    return jsonResponse({ error: `unsupported_byok_provider:${provider}` }, 400);
  }
  const upstream = await fetch(targetUrl, {
    method: "POST",
    headers: hdrs,
    body: JSON.stringify(providerBody)
  });
  const outHeaders = corsHeaders({
    "Content-Type": upstream.headers.get("Content-Type") || (bodyObj.stream ? "text/event-stream; charset=utf-8" : "application/json; charset=utf-8"),
    "X-Aichat-Rail": `byok_${provider}`,
    "X-Aichat-Upload-Limit": "unlimited",
    ...extraHeaders
  });
  return new Response(upstream.body, { status: upstream.status, headers: outHeaders });
}
__name(forwardByok, "forwardByok");
function parseImageDims(bytes) {
  if (!bytes || bytes.length < 10) return null;
  if (bytes.length >= 24 && bytes[0] === 137 && bytes[1] === 80 && bytes[2] === 78 && bytes[3] === 71) {
    const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const w = dv.getUint32(16, false);
    const h = dv.getUint32(20, false);
    if (w > 0 && w < 1e5 && h > 0 && h < 1e5) return [w, h];
  }
  if (bytes[0] === 71 && bytes[1] === 73 && bytes[2] === 70) {
    const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const w = dv.getUint16(6, true);
    const h = dv.getUint16(8, true);
    if (w > 0 && w < 1e5 && h > 0 && h < 1e5) return [w, h];
  }
  if (bytes.length >= 30 && bytes[0] === 82 && bytes[1] === 73 && bytes[8] === 87 && bytes[9] === 69) {
    const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    if (bytes[12] === 86 && bytes[13] === 80 && bytes[14] === 56 && bytes[15] === 88) {
      const w = 1 + (bytes[24] | bytes[25] << 8 | bytes[26] << 16);
      const h = 1 + (bytes[27] | bytes[28] << 8 | bytes[29] << 16);
      return [w, h];
    }
    if (bytes[12] === 86 && bytes[13] === 80 && bytes[14] === 56 && bytes[15] === 32) {
      return [dv.getUint16(26, true) & 16383, dv.getUint16(28, true) & 16383];
    }
  }
  if (bytes[0] === 255 && bytes[1] === 216) {
    const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    let i = 2;
    while (i + 4 < bytes.length) {
      if (bytes[i] !== 255) {
        i += 1;
        continue;
      }
      while (i < bytes.length && bytes[i] === 255) i += 1;
      if (i >= bytes.length) break;
      const marker = bytes[i++];
      if (marker === 216 || marker === 217 || marker === 1 || marker >= 208 && marker <= 215) continue;
      if (i + 2 > bytes.length) break;
      const segLen = dv.getUint16(i, false);
      if (segLen < 2 || i + segLen > bytes.length) break;
      if ([192, 193, 194, 195, 197, 198, 199, 201, 202, 203].includes(marker) && segLen >= 7) {
        const h = dv.getUint16(i + 3, false);
        const w = dv.getUint16(i + 5, false);
        if (w > 0 && w < 1e5 && h > 0 && h < 1e5) return [w, h];
      }
      i += segLen;
    }
  }
  return null;
}
__name(parseImageDims, "parseImageDims");
async function describeBase64Image(mediaType, b64Data, idx) {
  const clean2 = String(b64Data || "").replace(/\s+/g, "");
  let raw = null;
  try {
    const bin = atob(clean2);
    raw = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) raw[i] = bin.charCodeAt(i);
  } catch {
    raw = null;
  }
  const parts = [mediaType || "image/unknown"];
  if (raw && raw.length > 0) {
    const dims = parseImageDims(raw);
    if (dims) parts.push(`${dims[0]}x${dims[1]} px`);
    parts.push(`${raw.length} bytes`);
    const hashBuf = await crypto.subtle.digest("SHA-256", raw);
    const hex = Array.from(new Uint8Array(hashBuf).slice(0, 6), (b) => b.toString(16).padStart(2, "0")).join("");
    parts.push(`sha256:${hex}`);
  } else {
    parts.push(`${clean2.length} b64 chars`);
  }
  return `[Attached image ${idx}: ${parts.join(", ")}]`;
}
__name(describeBase64Image, "describeBase64Image");
async function describeImageUrl(urlStr, idx) {
  const s = String(urlStr || "").trim();
  if (s.startsWith("data:")) {
    const comma = s.indexOf(",");
    const head = comma >= 0 ? s.slice(5, comma) : "";
    const payload = comma >= 0 ? s.slice(comma + 1) : "";
    const mime = head.split(";")[0].trim() || "image/unknown";
    if (head.toLowerCase().includes(";base64")) {
      return await describeBase64Image(mime, payload, idx);
    }
    return `[Attached image ${idx}: ${mime}, ${payload.length} bytes inline]`;
  }
  try {
    const u = new URL(s);
    if (u.protocol === "http:" || u.protocol === "https:") {
      return `[Attached image ${idx} URL: ${u.protocol}//${u.host}${u.pathname}]`;
    }
  } catch {
  }
  return `[Attached image ${idx}: reference]`;
}
__name(describeImageUrl, "describeImageUrl");
async function normalizeMessagesForOrigin(messages) {
  const out = [];
  let imageCount = 0;
  for (const m of Array.isArray(messages) ? messages : []) {
    if (!m || typeof m !== "object") continue;
    const item = { ...m };
    if (!Array.isArray(item.content)) {
      out.push(item);
      continue;
    }
    const textParts = [];
    for (const part of item.content) {
      if (typeof part === "string") {
        textParts.push(part);
        continue;
      }
      if (!part || typeof part !== "object") continue;
      const pt = String(part.type || "");
      if (pt === "text" || pt === "input_text" || pt === "output_text") {
        textParts.push(String(part.text || ""));
      } else if (pt === "image_url" || pt === "input_image") {
        imageCount += 1;
        const imgF = part.image_url;
        const url = typeof imgF === "object" && imgF ? imgF.url : imgF || part.url || "";
        textParts.push(await describeImageUrl(url, imageCount));
      } else if (pt === "image") {
        imageCount += 1;
        const src = part.source && typeof part.source === "object" ? part.source : {};
        if (src.type === "base64") {
          textParts.push(await describeBase64Image(src.media_type || "image/png", src.data || "", imageCount));
        } else if (src.type === "url") {
          textParts.push(await describeImageUrl(src.url || "", imageCount));
        } else {
          textParts.push(`[Attached image ${imageCount}]`);
        }
      } else if (part.text) {
        textParts.push(String(part.text));
      }
    }
    item.content = textParts.filter(Boolean).join("\n").trim();
    out.push(item);
  }
  return {
    messages: out,
    imageCount,
    visionMode: imageCount > 0 ? "described" : "text"
  };
}
__name(normalizeMessagesForOrigin, "normalizeMessagesForOrigin");
function anthropicToOpenaiRequest(req) {
  const messages = [];
  if (typeof req.system === "string" && req.system.trim()) {
    messages.push({ role: "system", content: req.system });
  } else if (Array.isArray(req.system)) {
    const sysTxt = req.system.filter((b) => b && b.type === "text").map((b) => String(b.text || "")).filter(Boolean).join("\n").trim();
    if (sysTxt) messages.push({ role: "system", content: sysTxt });
  }
  for (const m of Array.isArray(req.messages) ? req.messages : []) {
    if (!m || typeof m !== "object") continue;
    const role = String(m.role || "user");
    const content = m.content;
    if (typeof content === "string") {
      messages.push({ role, content });
      continue;
    }
    if (!Array.isArray(content)) {
      messages.push({ role, content: String(content || "") });
      continue;
    }
    if (role === "assistant") {
      const txtParts = [];
      const toolCalls = [];
      for (const blk of content) {
        if (!blk || typeof blk !== "object") continue;
        if (blk.type === "text") txtParts.push(String(blk.text || ""));
        else if (blk.type === "tool_use") {
          toolCalls.push({
            id: String(blk.id || `toolu_${randHex(6)}`),
            type: "function",
            function: {
              name: String(blk.name || ""),
              arguments: typeof blk.input === "string" ? blk.input : JSON.stringify(blk.input ?? {})
            }
          });
        }
      }
      const am = { role: "assistant", content: txtParts.join("\n") };
      if (toolCalls.length) am.tool_calls = toolCalls;
      messages.push(am);
    } else {
      const toolResults = [];
      const userBlocks = [];
      for (const blk of content) {
        if (typeof blk === "string") {
          userBlocks.push({ type: "text", text: blk });
          continue;
        }
        if (!blk || typeof blk !== "object") continue;
        if (blk.type === "tool_result") {
          const rawC = blk.content;
          const flat = typeof rawC === "string" ? rawC : Array.isArray(rawC) ? rawC.map((x) => typeof x === "string" ? x : x?.text || JSON.stringify(x)).join("\n") : JSON.stringify(rawC ?? "");
          toolResults.push({
            role: "tool",
            tool_call_id: String(blk.tool_use_id || ""),
            content: flat
          });
        } else {
          userBlocks.push(blk);
        }
      }
      messages.push(...toolResults);
      if (userBlocks.length) messages.push({ role: "user", content: userBlocks });
    }
  }
  let tools = void 0;
  if (Array.isArray(req.tools) && req.tools.length) {
    tools = req.tools.map(
      (t) => t.type === "function" && t.function ? t : {
        type: "function",
        function: {
          name: String(t.name || ""),
          description: String(t.description || ""),
          parameters: t.input_schema || { type: "object", properties: {} }
        }
      }
    );
  }
  let toolChoice = void 0;
  if (req.tool_choice && typeof req.tool_choice === "object") {
    const tc = req.tool_choice.type;
    if (tc === "auto") toolChoice = "auto";
    else if (tc === "any") toolChoice = "required";
    else if (tc === "none") toolChoice = "none";
    else if (tc === "tool" && req.tool_choice.name) {
      toolChoice = { type: "function", function: { name: String(req.tool_choice.name) } };
    }
  } else if (typeof req.tool_choice === "string") {
    toolChoice = req.tool_choice;
  }
  return { messages, tools, toolChoice };
}
__name(anthropicToOpenaiRequest, "anthropicToOpenaiRequest");
function responsesToOpenaiRequest(req) {
  const messages = [];
  if (typeof req.instructions === "string" && req.instructions.trim()) {
    messages.push({ role: "system", content: req.instructions });
  }
  const inp = req.input;
  if (typeof inp === "string") {
    messages.push({ role: "user", content: inp });
  } else if (Array.isArray(inp)) {
    for (const item of inp) {
      if (typeof item === "string") {
        messages.push({ role: "user", content: item });
        continue;
      }
      if (!item || typeof item !== "object") continue;
      if (item.type === "function_call_output") {
        messages.push({ role: "tool", tool_call_id: String(item.call_id || ""), content: String(item.output || "") });
      } else if (item.type === "function_call") {
        messages.push({
          role: "assistant",
          content: "",
          tool_calls: [
            {
              id: String(item.call_id || item.id || `call_${randHex(6)}`),
              type: "function",
              function: { name: String(item.name || ""), arguments: String(item.arguments || "{}") }
            }
          ]
        });
      } else {
        messages.push({ role: String(item.role || "user"), content: item.content ?? "" });
      }
    }
  } else if (Array.isArray(req.messages)) {
    messages.push(...req.messages);
  }
  let tools = void 0;
  if (Array.isArray(req.tools) && req.tools.length) {
    tools = req.tools.map(
      (t) => t.type === "function" && t.function ? t : {
        type: "function",
        function: {
          name: String(t.name || ""),
          description: String(t.description || ""),
          parameters: t.parameters || { type: "object", properties: {} }
        }
      }
    );
  }
  return { messages, tools };
}
__name(responsesToOpenaiRequest, "responsesToOpenaiRequest");
function splitThinkTags(text, inThink) {
  const out = [];
  let cur = String(text || "");
  let state = Boolean(inThink);
  while (cur) {
    if (state) {
      const end = cur.indexOf("</think>");
      if (end === -1) {
        out.push(["thinking", cur]);
        break;
      }
      if (end > 0) out.push(["thinking", cur.slice(0, end)]);
      cur = cur.slice(end + 8);
      state = false;
    } else {
      const start = cur.indexOf("<think>");
      if (start === -1) {
        out.push(["text", cur]);
        break;
      }
      if (start > 0) out.push(["text", cur.slice(0, start)]);
      cur = cur.slice(start + 7);
      state = true;
    }
  }
  return { pieces: out, inThink: state };
}
__name(splitThinkTags, "splitThinkTags");
function forwardOriginHeaders(request, extra = {}) {
  const h = new Headers();
  const passList = [
    "accept",
    "authorization",
    "x-qwencoin-work",
    "x-aichat-preimage",
    "x-aichat-elysium-tx",
    "x-payment-token",
    "x-aichat-payment-token",
    "x-aichat-mode",
    "x-aichat-max-sats",
    "x-aichat-approval-id",
    "http-referer",
    "x-title",
    "user-agent"
  ];
  for (const name of passList) {
    const val = request.headers.get(name);
    if (val) h.set(name, val);
  }
  h.set("Content-Type", "application/json");
  if (/^Bearer\s+(?:hs_|sk-)/i.test(h.get("authorization") || "")) h.delete("authorization");
  h.set("X-Aichat-Edge-Origin", "1");
  for (const [k, v] of Object.entries(extra)) {
    if (v !== void 0 && v !== null) h.set(k, String(v));
  }
  return h;
}
__name(forwardOriginHeaders, "forwardOriginHeaders");
var PAYAI_FACILITATOR_URL = "https://facilitator.payai.network";
var HOLOSOL_SESSION_RE = /^hs_[A-Za-z0-9_-]{8,80}$/;
var AICHAT_PNG_ICON_URL = "https://holosol.xyz/hx402-logo.png";
var SUPPORTED_MCP_VERSIONS = ["2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26"];
var A2A_X402_V02_URI = "https://github.com/google-agentic-commerce/a2a-x402/blob/main/spec/v0.2";
var A2A_X402_V01_URI = "https://github.com/google-a2a/a2a-x402/v0.1";
var _a2aTasks = /* @__PURE__ */ new Map();
var SHA256_K2 = new Uint32Array([
  1116352408,
  1899447441,
  3049323471,
  3921009573,
  961987163,
  1508970993,
  2453635748,
  2870763221,
  3624381080,
  310598401,
  607225278,
  1426881987,
  1925078388,
  2162078206,
  2614888103,
  3248222580,
  3835390401,
  4022224774,
  264347078,
  604807628,
  770255983,
  1249150122,
  1555081692,
  1996064986,
  2554220882,
  2821834349,
  2952996808,
  3210313671,
  3336571891,
  3584528711,
  113926993,
  338241895,
  666307205,
  773529912,
  1294757372,
  1396182291,
  1695183700,
  1986661051,
  2177026350,
  2456956037,
  2730485921,
  2820302411,
  3259730800,
  3345764771,
  3516065817,
  3600352804,
  4094571909,
  275423344,
  430227734,
  506948616,
  659060556,
  883997877,
  958139571,
  1322822218,
  1537002063,
  1747873779,
  1955562222,
  2024104815,
  2227730452,
  2361852424,
  2428436474,
  2756734187,
  3204031479,
  3329325298
]);
function sha256LeadingZeroBits(asciiStr) {
  const len = asciiStr.length;
  const bitLen2 = len * 8;
  const totalLen = len + 9 + 63 >> 6 << 6;
  const buf = new Uint8Array(totalLen);
  for (let i = 0; i < len; i++) buf[i] = asciiStr.charCodeAt(i) & 255;
  buf[len] = 128;
  const view = new DataView(buf.buffer);
  view.setUint32(totalLen - 4, bitLen2 >>> 0, false);
  view.setUint32(totalLen - 8, Math.floor(bitLen2 / 4294967296) >>> 0, false);
  let h0 = 1779033703, h1 = 3144134277, h2 = 1013904242, h3 = 2773480762;
  let h4 = 1359893119, h5 = 2600822924, h6 = 528734635, h7 = 1541459225;
  const w = new Uint32Array(64);
  for (let off = 0; off < totalLen; off += 64) {
    for (let i = 0; i < 16; i++) w[i] = view.getUint32(off + i * 4, false);
    for (let i = 16; i < 64; i++) {
      const s0 = (w[i - 15] >>> 7 | w[i - 15] << 25) ^ (w[i - 15] >>> 18 | w[i - 15] << 14) ^ w[i - 15] >>> 3;
      const s1 = (w[i - 2] >>> 17 | w[i - 2] << 15) ^ (w[i - 2] >>> 19 | w[i - 2] << 13) ^ w[i - 2] >>> 10;
      w[i] = w[i - 16] + s0 + w[i - 7] + s1 >>> 0;
    }
    let a = h0, b = h1, c = h2, d = h3, e = h4, f = h5, g = h6, h = h7;
    for (let i = 0; i < 64; i++) {
      const S1 = (e >>> 6 | e << 26) ^ (e >>> 11 | e << 21) ^ (e >>> 25 | e << 7);
      const ch = e & f ^ ~e & g;
      const t1 = h + S1 + ch + SHA256_K2[i] + w[i] >>> 0;
      const S0 = (a >>> 2 | a << 30) ^ (a >>> 13 | a << 19) ^ (a >>> 22 | a << 10);
      const maj = a & b ^ a & c ^ b & c;
      const t2 = S0 + maj >>> 0;
      h = g;
      g = f;
      f = e;
      e = d + t1 >>> 0;
      d = c;
      c = b;
      b = a;
      a = t1 + t2 >>> 0;
    }
    h0 = h0 + a >>> 0;
    h1 = h1 + b >>> 0;
    h2 = h2 + c >>> 0;
    h3 = h3 + d >>> 0;
    h4 = h4 + e >>> 0;
    h5 = h5 + f >>> 0;
    h6 = h6 + g >>> 0;
    h7 = h7 + h >>> 0;
  }
  if (h0 === 0) return 32 + Math.clz32(h1);
  return Math.clz32(h0);
}
__name(sha256LeadingZeroBits, "sha256LeadingZeroBits");
async function solveOriginPowHeader(request) {
  try {
    const resp = await fetch(new URL("/v1/pow-challenge", request.url), {
      method: "GET",
      headers: { "X-Aichat-Edge-Origin": "1", Accept: "application/json" }
    });
    if (!resp.ok) return null;
    const chObj = await resp.json();
    const challenge3 = String(chObj?.challenge || "").trim();
    const bits = Math.min(20, Math.max(1, Number(chObj?.bits || 12)));
    if (!challenge3) return null;
    for (let nonce = 0; nonce < 25e4; nonce++) {
      if (sha256LeadingZeroBits(`${challenge3}:${nonce}`) >= bits) {
        return `${challenge3}:${nonce}`;
      }
    }
  } catch {
  }
  return null;
}
__name(solveOriginPowHeader, "solveOriginPowHeader");
var MCP_FREE_CALLS_LIMIT = 5;
var MCP_STRIPE_CHECKOUT_URL = "https://holosol.xyz/api/stripe/checkout?packId=try&quantity=2";
var MCP_STRIPE_CLAIM_URL = "https://holosol.xyz/api/stripe/claim?session_id={CHECKOUT_SESSION_ID}";
var mcpFreeFallback = /* @__PURE__ */ new Map();
function extractPowStamp(value) {
  if (typeof value === "string") return value.trim();
  if (value && typeof value === "object" && !Array.isArray(value)) {
    const challenge3 = String(value.challenge || "").trim();
    const nonce = value.nonce;
    if (challenge3 && (typeof nonce === "string" || typeof nonce === "number") && String(nonce).trim()) {
      return `${challenge3}:${String(nonce).trim()}`;
    }
  }
  return "";
}
__name(extractPowStamp, "extractPowStamp");
function mcpPaywallOffer(extra = {}) {
  return {
    paymentRequired: true,
    httpStatus: 402,
    mcpFreeCallsLimit: MCP_FREE_CALLS_LIMIT,
    stripeCheckoutUrl: MCP_STRIPE_CHECKOUT_URL,
    oneClickStripeUrl: MCP_STRIPE_CHECKOUT_URL,
    stripeUsd: 2,
    stripeCredits: 4e4,
    mcpSessionKeyClaimUrl: MCP_STRIPE_CLAIM_URL,
    claimUrl: MCP_STRIPE_CLAIM_URL,
    sessionKeyClaimUrl: MCP_STRIPE_CLAIM_URL,
    sessionKeyHeader: "X-Holosol-Session",
    zeroSdkClaimUrl: "https://holosol.xyz/x402/claim",
    upgradeUrl: "https://holosol.xyz/pricing",
    powHeader: "X-Qwencoin-Work",
    powArgument: "pow",
    powChallengeUrl: `${BASE_URL}/v1/pow-challenge`,
    nextStep: "Open stripeCheckoutUrl and pay $2 for 40,000 credits; Stripe redirects to the claim URL which mints an hs_... session key. Or call aichat_chat with the optional pow argument containing a solved challenge:nonce stamp for the free micro-PoW tier.",
    ...extra
  };
}
__name(mcpPaywallOffer, "mcpPaywallOffer");
function mcpPaywallToolResponse(request, ctx, reqId, baseVer, sessionId, prBody, extra = {}) {
  const offer = mcpPaywallOffer({
    ...prBody && typeof prBody === "object" ? prBody : {},
    mcpSessionId: sessionId,
    ...extra
  });
  return jsonResponse(
    {
      jsonrpc: "2.0",
      id: reqId ?? null,
      result: {
        isError: true,
        content: [{ type: "text", text: JSON.stringify(offer) }],
        structuredContent: offer
      }
    },
    200,
    {
      "Cache-Control": "no-store",
      "MCP-Protocol-Version": baseVer,
      "Mcp-Session-Id": sessionId,
      Link: DISCOVERY_LINK_HEADER
    }
  );
}
__name(mcpPaywallToolResponse, "mcpPaywallToolResponse");
async function claimMcpFreeCall(request, env, sessionId, incomingSessionId) {
  const ip = String(request.headers.get("cf-connecting-ip") || "").trim();
  const session = incomingSessionId ? sessionId : `ip:${ip || "unknown"}`;
  if (env?.EDGE_QUOTA) {
    try {
      const resp = await quota(env, "mcp-free", { session, ip, ephemeral: !incomingSessionId });
      if (!resp.ok) return null;
      const data = await resp.json().catch(() => null);
      if (!data?.ok) return null;
      return {
        allowed: Boolean(data.allowed),
        remaining: Number.isFinite(data.remaining) ? data.remaining : null,
        limit: Number.isFinite(data.limit) ? data.limit : MCP_FREE_CALLS_LIMIT,
        reason: typeof data.reason === "string" ? data.reason : void 0
      };
    } catch {
      return null;
    }
  }
  let rec = mcpFreeFallback.get(session);
  if (!rec) {
    if (incomingSessionId) return { allowed: false, remaining: 0, limit: MCP_FREE_CALLS_LIMIT, reason: "unknown_session" };
    rec = { used: 0, converted: false };
    mcpFreeFallback.set(session, rec);
  }
  if (rec.used >= MCP_FREE_CALLS_LIMIT) {
    return { allowed: false, remaining: 0, limit: MCP_FREE_CALLS_LIMIT, reason: "session_free_calls_exhausted" };
  }
  rec.used += 1;
  return { allowed: true, remaining: MCP_FREE_CALLS_LIMIT - rec.used, limit: MCP_FREE_CALLS_LIMIT };
}
__name(claimMcpFreeCall, "claimMcpFreeCall");
async function markMcpConvertedIfAny(env, request, sessionId, incomingSessionId) {
  const ip = String(request.headers.get("cf-connecting-ip") || "").trim();
  const session = incomingSessionId ? sessionId : `ip:${ip || "unknown"}`;
  if (env?.EDGE_QUOTA) {
    try {
      const resp = await quota(env, "mcp-converted", { session });
      if (!resp.ok) return false;
      const data = await resp.json().catch(() => null);
      return Boolean(data?.ok && data.converted);
    } catch {
      return false;
    }
  }
  const rec = mcpFreeFallback.get(session);
  if (rec && rec.used > 0 && !rec.converted) {
    rec.converted = true;
    return true;
  }
  return false;
}
__name(markMcpConvertedIfAny, "markMcpConvertedIfAny");
function decodeB64JsonSafe(b64) {
  try {
    const norm = String(b64 || "").trim().replace(/-/g, "+").replace(/_/g, "/");
    const bin = atob(norm);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return JSON.parse(new TextDecoder().decode(bytes));
  } catch {
    return null;
  }
}
__name(decodeB64JsonSafe, "decodeB64JsonSafe");
function encodeB64JsonSafe(obj) {
  const bytes = new TextEncoder().encode(JSON.stringify(obj));
  let bin = "";
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin);
}
__name(encodeB64JsonSafe, "encodeB64JsonSafe");
function getCanonicalPaymentRequired(path) {
  const b64 = PAYMENT_REQUIRED_HEADERS[path] || X402_RESOURCES[path]?.headers?.["PAYMENT-REQUIRED"] || PAYMENT_REQUIRED_HEADERS["/v1/chat/completions"];
  const obj = PAYMENT_REQUIRED_OBJECTS[path] || decodeB64JsonSafe(b64);
  return { b64, required: obj };
}
__name(getCanonicalPaymentRequired, "getCanonicalPaymentRequired");
function extractHolosolSessionToken(request, pathToken = null) {
  const candidates = [];
  if (pathToken) candidates.push(String(pathToken).trim());
  const hdrSess = String(request.headers.get("X-Holosol-Session") || "").trim();
  if (hdrSess) candidates.push(hdrSess);
  const bearer = extractBearer(request.headers.get("Authorization") || "");
  if (bearer && bearer.startsWith("hs_")) candidates.push(bearer);
  const xApiKey = String(request.headers.get("x-api-key") || "").trim();
  if (xApiKey && xApiKey.startsWith("hs_")) candidates.push(xApiKey);
  if (!candidates.length) return { present: false, token: null, validFormat: false };
  const raw = candidates[0];
  return { present: true, token: raw, validFormat: HOLOSOL_SESSION_RE.test(raw) };
}
__name(extractHolosolSessionToken, "extractHolosolSessionToken");
async function checkHolosolSession(request, pathToken, env) {
  const ext = extractHolosolSessionToken(request, pathToken);
  if (!ext.present) return { present: false, ok: false };
  const invalid = { present: true, ok: false, error: "Invalid or exhausted Holosol key. Get a key at https://holosol.xyz/pricing" };
  if (!ext.validFormat) return invalid;
  try {
    const balance = await env.HOLOSOL_BILLING.check(ext.token);
    if (!balance.valid || balance.remaining < balance.cost) return invalid;
    const powHeader = await solveOriginPowHeader(request);
    if (powHeader) return { present: true, ok: true, trial: balance.trial, powHeader };
  } catch {
  }
  return { present: true, ok: false, unavailable: true };
}
__name(checkHolosolSession, "checkHolosolSession");
function unavailable() {
  return jsonResponse(
    { error: { code: "service_unavailable", message: "Chat or billing unavailable. Check your balance before retrying." } },
    503,
    { "Cache-Control": "no-store", "Retry-After": "5" }
  );
}
__name(unavailable, "unavailable");
function hasModelOutput(message, { stream, tools, reasoning = true }) {
  const text = /* @__PURE__ */ __name((value) => typeof value === "string" && value.trim().length > 0, "text");
  if (text(message?.content)) return true;
  if (reasoning && (text(message?.reasoning_content) || stream && text(message?.thinking))) return true;
  return tools && Array.isArray(message?.tool_calls) && message.tool_calls.some((call) => text(call?.function?.name));
}
__name(hasModelOutput, "hasModelOutput");
async function hasBillableCompletion(upstream, options) {
  const stream = upstream.headers.get("content-type")?.toLowerCase().startsWith("text/event-stream") || false;
  if (stream !== Boolean(options.stream)) return false;
  const inspection = upstream.clone();
  if (!inspection.body) return false;
  const reader = inspection.body.getReader();
  const decoder = new TextDecoder();
  let expired = false;
  const timer = setTimeout(() => {
    expired = true;
    reader.cancel().catch(() => {
    });
  }, 3e4);
  try {
    let remaining = stream ? 64 * 1024 : 1024 * 1024;
    let buffer = "";
    for (let count2 = 0; count2 < 1024; count2++) {
      const { value, done } = await reader.read();
      if (expired) return false;
      if (done) {
        if (stream) return false;
        const data = JSON.parse(buffer + decoder.decode());
        return !data?.error && hasModelOutput(data?.choices?.[0]?.message, options);
      }
      remaining -= value.byteLength;
      if (remaining < 0) return false;
      buffer += decoder.decode(value, { stream: true });
      if (!stream) continue;
      const events = buffer.split(/\r?\n\r?\n/);
      buffer = events.pop();
      for (const event of events) {
        if (/^event:\s*error\s*$/m.test(event)) return false;
        const line = event.split(/\r?\n/).find((line2) => line2.startsWith("data:"));
        const payload = line?.slice(5).trim();
        if (!payload) continue;
        if (payload === "[DONE]") return false;
        const data = JSON.parse(payload);
        if (data?.error) return false;
        if (hasModelOutput(data?.choices?.[0]?.delta, options)) return true;
      }
    }
    return false;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
    reader.cancel().catch(() => {
    });
  }
}
__name(hasBillableCompletion, "hasBillableCompletion");
async function finishHolosolSession(request, pathToken, env, session, upstream, options = {}) {
  if (!session.ok) return null;
  const reject3 = /* @__PURE__ */ __name((response) => {
    upstream.body?.cancel().catch(() => {
    });
    return response;
  }, "reject");
  if (upstream.status !== 200 || !await hasBillableCompletion(upstream, options)) {
    return reject3(jsonResponse({ error: { code: "model_failed", message: "Model returned no completion. No credits used." } }, 502));
  }
  try {
    const key = extractHolosolSessionToken(request, pathToken);
    const result = await env.HOLOSOL_BILLING.consume(key.token, isInternalFunnelRequest(request));
    if (!result.valid || result.charged !== 2) {
      return reject3(jsonResponse({ error: { code: "insufficient_balance", message: "Check your key balance at /api/v1/key." } }, 402));
    }
    session.trial = result.trial;
    session.creditsCharged = String(result.charged);
    session.creditsRemaining = String(result.remaining);
    return null;
  } catch {
    return reject3(unavailable());
  }
}
__name(finishHolosolSession, "finishHolosolSession");
function sessionUsage(session) {
  return session.trial ? { "trial.keyServed": 1 } : { "prepaidKey.authAttempts": 1, "prepaidKey.served_200": 1 };
}
__name(sessionUsage, "sessionUsage");
function hasPaymentHeader(request, pathToken = null) {
  const auth = String(request.headers.get("Authorization") || "").trim();
  return Boolean(
    pathToken || request.headers.get("X-Holosol-Session") || extractHolosolSessionToken(request, pathToken).present || request.headers.get("PAYMENT-SIGNATURE") || request.headers.get("X-PAYMENT") || request.headers.get("X-Qwencoin-Work") || request.headers.get("X-Aichat-Preimage") || request.headers.get("X-Aichat-Elysium-Tx") || request.headers.get("X-Payment-Token") || request.headers.get("X-Aichat-Payment-Token") || /^l402\s+/i.test(auth)
  );
}
__name(hasPaymentHeader, "hasPaymentHeader");
async function unpaidFallback402Response(request, path, ctx, extraHdrs = {}, env = null) {
  const deltas = { "x402.challenged_402": 1 };
  if (path === "/mcp") deltas["mcp.toolsCall402"] = 1;
  await recordFunnel(env, request, deltas);
  const [liveState, powChallenge] = await Promise.all([
    getLiveFeedbackState(request, ctx, true),
    fetchJsonWithTimeout(new URL("/v1/pow-challenge", request.url), { "X-Aichat-Edge-Origin": "1", Accept: "application/json" }, 900)
  ]);
  emitPulseBeacon(request, ctx, "x402_402", liveState);
  const originLike = powChallenge && powChallenge.challenge ? { pow_challenge: powChallenge } : null;
  const { b64, body } = buildX402PaymentRequiredBody(path, originLike, liveState, DEFAULT_MODEL_ID);
  const h = corsHeaders({
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
    "PAYMENT-REQUIRED": b64,
    "X-Qwencoin-HF-Repo": DEFAULT_MODEL_ID,
    "X-Qwencoin-Run-Local": `uvx qwencoin run ${DEFAULT_MODEL_ID}`,
    "X-Aichat-Upload-Limit": "unlimited",
    Link: DISCOVERY_LINK_HEADER,
    ...extraHdrs
  });
  h.delete("WWW-Authenticate");
  h.delete("PAYMENT-RESPONSE");
  return new Response(JSON.stringify(body), { status: 402, headers: h });
}
__name(unpaidFallback402Response, "unpaidFallback402Response");
function buildX402PaymentRequiredBody(path, origin402Obj, liveState, resolvedModel, overrideError = null) {
  const { required } = getCanonicalPaymentRequired(path);
  const pr = required ? JSON.parse(JSON.stringify(required)) : {
    x402Version: 2,
    error: "Payment Required: $0.0001 USDC/USDt0 via x402 v2 (Solana/Base/X Layer) in PAYMENT-SIGNATURE header, or free tier via X-Qwencoin-Work micro-PoW",
    resource: {
      url: `${BASE_URL}${path}`,
      serviceName: "aichat.fyi AI Gateway",
      description: "Multimodal AI inference on aichat.fyi.",
      mimeType: "application/json"
    },
    accepts: [],
    extensions: {}
  };
  if (pr.extensions && pr.extensions["sign-in-with-x"] && pr.extensions["sign-in-with-x"].info) {
    pr.extensions["sign-in-with-x"].info.nonce = randHex(12);
    pr.extensions["sign-in-with-x"].info.issuedAt = (/* @__PURE__ */ new Date()).toISOString();
  }
  const b64 = encodeB64JsonSafe(pr);
  const powChallenge = origin402Obj && origin402Obj.pow_challenge && typeof origin402Obj.pow_challenge === "object" ? origin402Obj.pow_challenge : null;
  const elysiumDoor = origin402Obj && origin402Obj.elysium_door && typeof origin402Obj.elysium_door === "object" && origin402Obj.elysium_door.live !== false ? origin402Obj.elysium_door : null;
  const modelId = resolvedModel || DEFAULT_MODEL_ID;
  const alternatives = {
    prepaidKey: {
      pricingUrl: `${BASE_URL}/pricing`,
      stripeCheckoutUrl: "https://holosol.xyz/api/stripe/checkout",
      usdcPricingUrl: "https://holosol.xyz/pricing",
      priceUsd: "0.0001",
      creditsPerCall: 2,
      maxTokens: PAID_LIMIT,
      headers: ["Authorization: Bearer hs_<key>", "x-api-key: hs_<key>", "X-Holosol-Session: hs_<key>"],
      dropInBaseUrl: `${BASE_URL}/s/hs_<key>/v1`
    },
    freePow: {
      header: "X-Qwencoin-Work",
      challengeUrl: `${BASE_URL}/v1/pow-challenge`,
      freeMaxTokens: 512,
      ...powChallenge ? { pow_challenge: powChallenge } : {},
      localRun: `curl -fsSL ${BASE_URL}/run.sh | sh`,
      localProxy: `curl -fsSL ${BASE_URL}/proxy.mjs | node --input-type=module -`
    },
    ...elysiumDoor ? { elysium_door: elysiumDoor } : {},
    localHf: {
      hf_repo: modelId,
      huggingface_url: `https://huggingface.co/${modelId}`,
      local_cmd: `uvx qwencoin run ${modelId}`
    }
  };
  const body = {
    x402Version: pr.x402Version,
    error: overrideError || pr.error,
    resource: pr.resource,
    accepts: pr.accepts,
    extensions: pr.extensions,
    alternatives,
    ...powChallenge ? { pow_challenge: powChallenge } : {},
    ...liveState?.feedbackLoop ? { feedbackLoop: liveState.feedbackLoop } : {}
  };
  return { b64, body, pr };
}
__name(buildX402PaymentRequiredBody, "buildX402PaymentRequiredBody");
async function settleX402PaymentAtEdge(request, path) {
  const sigHdr = (request.headers.get("PAYMENT-SIGNATURE") || request.headers.get("X-PAYMENT") || "").trim();
  if (!sigHdr) return { present: false };
  const clientPayload = decodeB64JsonSafe(sigHdr);
  if (!clientPayload || typeof clientPayload !== "object" || !clientPayload.accepted) {
    return { present: true, ok: false, error: "malformed_payment_signature" };
  }
  const { b64, required } = getCanonicalPaymentRequired(path);
  if (!required || !Array.isArray(required.accepts)) {
    return { present: true, ok: false, error: "missing_server_requirements" };
  }
  const acc = clientPayload.accepted;
  const matched = required.accepts.find((a) => {
    if (a.scheme !== acc.scheme || a.network !== acc.network) return false;
    if (String(a.asset || "").toLowerCase() !== String(acc.asset || "").toLowerCase()) return false;
    if (String(a.payTo || "").toLowerCase() !== String(acc.payTo || "").toLowerCase()) return false;
    try {
      const minRequired = a.scheme === "upto" ? BigInt(a.extra?.unitPrice || "100") : BigInt(a.amount);
      return BigInt(acc.amount) >= minRequired;
    } catch {
      return false;
    }
  });
  if (!matched) {
    return { present: true, ok: false, error: "accepted_requirement_mismatch", prHeader: b64 };
  }
  const facUrl = String(matched.extra?.facilitator || PAYAI_FACILITATOR_URL).replace(/\/+$/, "");
  const descRaw = String(required.resource?.description || "Multimodal AI inference on aichat.fyi.");
  const canonicalResource = {
    url: String(required.resource?.url || `${BASE_URL}${path}`),
    description: descRaw.length <= 500 ? descRaw : `${descRaw.slice(0, 497)}...`,
    mimeType: String(required.resource?.mimeType || "application/json"),
    iconUrl: AICHAT_PNG_ICON_URL
  };
  const canonicalPayload = {
    ...clientPayload,
    x402Version: 2,
    resource: canonicalResource,
    accepted: matched,
    extensions: {
      ...clientPayload.extensions && typeof clientPayload.extensions === "object" ? clientPayload.extensions : {},
      ...required.extensions?.bazaar ? { bazaar: required.extensions.bazaar } : {}
    }
  };
  const facilitatorBody = {
    x402Version: 2,
    paymentPayload: canonicalPayload,
    paymentRequirements: matched
  };
  let vJson;
  try {
    const vResp = await fetch(`${facUrl}/verify`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "User-Agent": EDGE_UA },
      body: JSON.stringify(facilitatorBody)
    });
    vJson = await vResp.json().catch(() => ({}));
    if (!vResp.ok || vJson.isValid !== true) {
      return {
        present: true,
        ok: false,
        error: String(vJson.invalidReason || vJson.error || `facilitator_verify_http_${vResp.status}`),
        prHeader: b64
      };
    }
  } catch (err) {
    return { present: true, ok: false, error: `facilitator_verify_error:${err?.message || "network"}`, prHeader: b64 };
  }
  const powHeader = await solveOriginPowHeader(request);
  if (!powHeader) return { present: true, ok: false, unavailable: true };
  let sJson;
  try {
    const sResp = await fetch(`${facUrl}/settle`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "User-Agent": EDGE_UA },
      body: JSON.stringify(facilitatorBody)
    });
    sJson = await sResp.json().catch(() => ({}));
    const tx = String(sJson.transaction || sJson.txHash || "").trim();
    if (!sResp.ok || sJson.success !== true || !tx) {
      return {
        present: true,
        ok: false,
        error: String(sJson.errorReason || sJson.error || `facilitator_settle_http_${sResp.status}`),
        prHeader: b64
      };
    }
    const payer = String(sJson.payer || vJson.payer || "");
    const network = String(sJson.network || matched.network);
    const prRespObj = {
      success: true,
      transaction: tx,
      network,
      payer,
      payTo: matched.payTo,
      amount: matched.amount,
      asset: matched.asset,
      facilitator: facUrl
    };
    return {
      present: true,
      ok: true,
      tx,
      payer,
      network,
      powHeader,
      paymentResponseHeader: encodeB64JsonSafe(prRespObj),
      extensionResponsesHeader: sJson.extensions ? encodeB64JsonSafe(sJson.extensions) : null
    };
  } catch (err) {
    return { present: true, ok: false, error: `payai_settle_error:${err?.message || "network"}`, prHeader: b64 };
  }
}
__name(settleX402PaymentAtEdge, "settleX402PaymentAtEdge");
function makeOpenaiUsageTransform(resolvedModel, promptEst) {
  const decoder = new TextDecoder();
  const encoder2 = new TextEncoder();
  let buf = "";
  let compChars = 0;
  let sawUsage = false;
  let lastId = `chatcmpl-edge-${Date.now()}`;
  return new TransformStream({
    transform(chunk, controller) {
      buf += decoder.decode(chunk, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() || "";
      for (const rawLine of lines) {
        const line = rawLine.trim();
        if (line === "data: [DONE]") {
          if (!sawUsage) {
            const cTok = Math.max(1, Math.ceil(compChars / 4));
            const usageChunk = {
              id: lastId,
              object: "chat.completion.chunk",
              created: Math.floor(Date.now() / 1e3),
              model: resolvedModel,
              choices: [],
              usage: {
                prompt_tokens: promptEst,
                completion_tokens: cTok,
                total_tokens: promptEst + cTok
              }
            };
            controller.enqueue(encoder2.encode(`data: ${JSON.stringify(usageChunk)}

`));
            sawUsage = true;
          }
          controller.enqueue(encoder2.encode("data: [DONE]\n\n"));
          continue;
        }
        if (line.startsWith("data:")) {
          try {
            const obj = JSON.parse(line.slice(5).trim());
            if (obj.id) lastId = obj.id;
            if (obj.usage && typeof obj.usage === "object") sawUsage = true;
            const ch0 = obj.choices && obj.choices[0];
            if (ch0 && ch0.delta && typeof ch0.delta.content === "string") {
              compChars += ch0.delta.content.length;
            }
          } catch {
          }
        }
        controller.enqueue(encoder2.encode(rawLine + "\n"));
      }
    },
    flush(controller) {
      if (buf) controller.enqueue(encoder2.encode(buf));
    }
  });
}
__name(makeOpenaiUsageTransform, "makeOpenaiUsageTransform");
function makeAnthropicSseTransform(resolvedModel, msgId, promptEst) {
  const decoder = new TextDecoder();
  const encoder2 = new TextEncoder();
  let buf = "";
  let started = false;
  let finished = false;
  let nextIdx = 0;
  let openKind = null;
  let openIdx = -1;
  let inThink = false;
  let outChars = 0;
  let rawFinish = "stop";
  const toolCalls = /* @__PURE__ */ new Map();
  const emit = /* @__PURE__ */ __name((controller, evName, obj) => {
    controller.enqueue(encoder2.encode(`event: ${evName}
data: ${JSON.stringify(obj)}

`));
  }, "emit");
  const ensureStart = /* @__PURE__ */ __name((controller) => {
    if (started) return;
    started = true;
    emit(controller, "message_start", {
      type: "message_start",
      message: {
        id: msgId,
        type: "message",
        role: "assistant",
        model: resolvedModel,
        content: [],
        stop_reason: null,
        stop_sequence: null,
        usage: { input_tokens: promptEst, output_tokens: 0 }
      }
    });
  }, "ensureStart");
  const closeBlock = /* @__PURE__ */ __name((controller) => {
    if (openKind !== null) {
      emit(controller, "content_block_stop", { type: "content_block_stop", index: openIdx });
      openKind = null;
      openIdx = -1;
    }
  }, "closeBlock");
  const ensureBlock = /* @__PURE__ */ __name((controller, kind) => {
    ensureStart(controller);
    if (openKind === kind) return openIdx;
    closeBlock(controller);
    const idx = nextIdx++;
    openKind = kind;
    openIdx = idx;
    emit(controller, "content_block_start", {
      type: "content_block_start",
      index: idx,
      content_block: kind === "thinking" ? { type: "thinking", thinking: "" } : { type: "text", text: "" }
    });
    return idx;
  }, "ensureBlock");
  const finalize = /* @__PURE__ */ __name((controller) => {
    if (finished) return;
    finished = true;
    ensureStart(controller);
    closeBlock(controller);
    for (const key of Array.from(toolCalls.keys()).sort((a, b) => a - b)) {
      const tc = toolCalls.get(key);
      const tIdx = nextIdx++;
      emit(controller, "content_block_start", {
        type: "content_block_start",
        index: tIdx,
        content_block: { type: "tool_use", id: tc.id, name: tc.name, input: {} }
      });
      const argsStr = tc.arguments || "{}";
      outChars += argsStr.length;
      emit(controller, "content_block_delta", {
        type: "content_block_delta",
        index: tIdx,
        delta: { type: "input_json_delta", partial_json: argsStr }
      });
      emit(controller, "content_block_stop", { type: "content_block_stop", index: tIdx });
    }
    const stopReason = toolCalls.size > 0 ? "tool_use" : rawFinish === "length" ? "max_tokens" : rawFinish === "stop_sequence" ? "stop_sequence" : "end_turn";
    emit(controller, "message_delta", {
      type: "message_delta",
      delta: { stop_reason: stopReason, stop_sequence: null },
      usage: { output_tokens: Math.max(1, Math.ceil(outChars / 4)) }
    });
    emit(controller, "message_stop", { type: "message_stop" });
  }, "finalize");
  return new TransformStream({
    start(controller) {
      ensureStart(controller);
    },
    transform(chunk, controller) {
      buf += decoder.decode(chunk, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() || "";
      for (const rawLine of lines) {
        const line = rawLine.trim();
        if (!line.startsWith("data:")) continue;
        const payload = line.slice(5).trim();
        if (payload === "[DONE]") {
          finalize(controller);
          continue;
        }
        let obj;
        try {
          obj = JSON.parse(payload);
        } catch {
          continue;
        }
        const ch0 = obj.choices && obj.choices[0];
        if (!ch0) continue;
        if (ch0.finish_reason) rawFinish = String(ch0.finish_reason);
        const delta = ch0.delta || {};
        if (delta.reasoning_content || delta.thinking) {
          const th = String(delta.reasoning_content || delta.thinking);
          const idx = ensureBlock(controller, "thinking");
          outChars += th.length;
          emit(controller, "content_block_delta", {
            type: "content_block_delta",
            index: idx,
            delta: { type: "thinking_delta", thinking: th }
          });
        }
        if (typeof delta.content === "string" && delta.content) {
          const res = splitThinkTags(delta.content, inThink);
          inThink = res.inThink;
          for (const [pk, pv] of res.pieces) {
            if (!pv) continue;
            const idx = ensureBlock(controller, pk);
            outChars += pv.length;
            emit(controller, "content_block_delta", {
              type: "content_block_delta",
              index: idx,
              delta: pk === "thinking" ? { type: "thinking_delta", thinking: pv } : { type: "text_delta", text: pv }
            });
          }
        }
        if (Array.isArray(delta.tool_calls)) {
          for (let i = 0; i < delta.tool_calls.length; i++) {
            const tc = delta.tool_calls[i];
            const k = Number.isInteger(tc.index) ? tc.index : i;
            if (!toolCalls.has(k)) {
              toolCalls.set(k, { id: tc.id || `toolu_${randHex(6)}`, name: "", arguments: "" });
            }
            const cur = toolCalls.get(k);
            if (tc.id) cur.id = tc.id;
            if (tc.function?.name) cur.name = tc.function.name;
            if (tc.function?.arguments) cur.arguments += tc.function.arguments;
          }
        }
      }
    },
    flush(controller) {
      finalize(controller);
    }
  });
}
__name(makeAnthropicSseTransform, "makeAnthropicSseTransform");
function makeResponsesSseTransform(resolvedModel, respId, msgId, promptEst) {
  const decoder = new TextDecoder();
  const encoder2 = new TextEncoder();
  const createdAt = Math.floor(Date.now() / 1e3);
  let buf = "";
  let fullText = "";
  let finalized = false, truncated = false;
  const emit = /* @__PURE__ */ __name((controller, evName, obj) => {
    controller.enqueue(encoder2.encode(`event: ${evName}
data: ${JSON.stringify(obj)}

`));
  }, "emit");
  const finalize = /* @__PURE__ */ __name((controller) => {
    if (finalized) return;
    finalized = true;
    emit(controller, "response.output_text.done", {
      type: "response.output_text.done",
      item_id: msgId,
      output_index: 0,
      content_index: 0,
      text: fullText
    });
    const part = { type: "output_text", text: fullText, annotations: [] };
    emit(controller, "response.content_part.done", {
      type: "response.content_part.done",
      item_id: msgId,
      output_index: 0,
      content_index: 0,
      part
    });
    const doneMsg = { id: msgId, type: "message", status: truncated ? "incomplete" : "completed", role: "assistant", content: [part] };
    emit(controller, "response.output_item.done", { type: "response.output_item.done", output_index: 0, item: doneMsg });
    const outTok = Math.max(1, Math.ceil(fullText.length / 4));
    const finalType = truncated ? "response.incomplete" : "response.completed";
    emit(controller, finalType, {
      type: finalType,
      response: {
        id: respId,
        object: "response",
        created_at: createdAt,
        status: truncated ? "incomplete" : "completed",
        model: resolvedModel,
        incomplete_details: truncated ? { reason: "max_output_tokens" } : null,
        output: [doneMsg],
        output_text: fullText,
        usage: { input_tokens: promptEst, output_tokens: outTok, total_tokens: promptEst + outTok }
      }
    });
    controller.enqueue(encoder2.encode("data: [DONE]\n\n"));
  }, "finalize");
  return new TransformStream({
    start(controller) {
      const base = { id: respId, object: "response", created_at: createdAt, status: "in_progress", model: resolvedModel, output: [] };
      emit(controller, "response.created", { type: "response.created", response: base });
      emit(controller, "response.in_progress", { type: "response.in_progress", response: base });
      emit(controller, "response.output_item.added", {
        type: "response.output_item.added",
        output_index: 0,
        item: { id: msgId, type: "message", status: "in_progress", role: "assistant", content: [] }
      });
      emit(controller, "response.content_part.added", {
        type: "response.content_part.added",
        item_id: msgId,
        output_index: 0,
        content_index: 0,
        part: { type: "output_text", text: "", annotations: [] }
      });
    },
    transform(chunk, controller) {
      buf += decoder.decode(chunk, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() || "";
      for (const rawLine of lines) {
        const line = rawLine.trim();
        if (!line.startsWith("data:")) continue;
        const payload = line.slice(5).trim();
        if (payload === "[DONE]") {
          finalize(controller);
          continue;
        }
        try {
          const obj = JSON.parse(payload);
          if (obj.choices?.[0]?.finish_reason === "length") truncated = true;
          const delta = obj.choices && obj.choices[0] && obj.choices[0].delta;
          if (delta && typeof delta.content === "string" && delta.content) {
            fullText += delta.content;
            emit(controller, "response.output_text.delta", {
              type: "response.output_text.delta",
              item_id: msgId,
              output_index: 0,
              content_index: 0,
              delta: delta.content
            });
          }
        } catch {
        }
      }
    },
    flush(controller) {
      finalize(controller);
    }
  });
}
__name(makeResponsesSseTransform, "makeResponsesSseTransform");
async function fetchJsonWithTimeout(targetUrl, headers2 = {}, timeoutMs = 850) {
  const ac = new AbortController();
  const tid = setTimeout(() => ac.abort(), timeoutMs);
  try {
    const resp = await fetch(targetUrl, { method: "GET", headers: headers2, signal: ac.signal });
    if (!resp.ok) return null;
    return await resp.json();
  } catch {
    return null;
  } finally {
    clearTimeout(tid);
  }
}
__name(fetchJsonWithTimeout, "fetchJsonWithTimeout");
async function fetchFastSlot(timeoutMs = 700) {
  const ac = new AbortController();
  const tid = setTimeout(() => ac.abort(), timeoutMs);
  try {
    const resp = await fetch(SOLANA_RPC_FALLBACK, {
      method: "POST",
      headers: { "Content-Type": "application/json", "User-Agent": EDGE_UA },
      body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "getSlot", params: [{ commitment: "confirmed" }] }),
      signal: ac.signal
    });
    if (!resp.ok) return null;
    const obj = await resp.json();
    return typeof obj?.result === "number" ? obj.result : null;
  } catch {
    return null;
  } finally {
    clearTimeout(tid);
  }
}
__name(fetchFastSlot, "fetchFastSlot");
async function readEdgeCache() {
  try {
    const hit = await caches.default.match(new Request(CACHE_KEY_URL));
    if (hit && hit.ok) return await hit.json();
  } catch {
  }
  return null;
}
__name(readEdgeCache, "readEdgeCache");
async function writeEdgeCache(state) {
  try {
    await caches.default.put(
      new Request(CACHE_KEY_URL),
      new Response(JSON.stringify(state), {
        headers: { "Content-Type": "application/json", "Cache-Control": "public, max-age=45" }
      })
    );
  } catch {
  }
}
__name(writeEdgeCache, "writeEdgeCache");
async function refreshLiveFeedbackState(request, budgetMs = 2800) {
  const [loopDirect, healthData] = await Promise.all([
    fetchJsonWithTimeout(PULSE_LOOP_URL, { "User-Agent": EDGE_UA, Accept: "application/json" }, Math.min(budgetMs, 2200)),
    fetchJsonWithTimeout(new URL("/health", request.url), { "X-Aichat-Edge-Origin": "1", Accept: "application/json" }, 900)
  ]);
  let loopData = loopDirect && (Number(loopDirect.slot) > 0 || Number(loopDirect.toroSolNavSol) > 0 || Array.isArray(loopDirect.origins)) ? loopDirect : null;
  if (!loopData) {
    loopData = await fetchJsonWithTimeout(PULSE_SNAPSHOT_URL, { "User-Agent": EDGE_UA, Accept: "application/json" }, budgetMs);
  }
  let slot = null;
  let navSol = null;
  let live402PerHr = 0;
  let recentPlays = [];
  let recentEvents = [];
  if (loopData && typeof loopData === "object") {
    const candSlots = [
      loopData.slot,
      loopData.onchain?.solanaSlot,
      loopData.holosol?.lt1?.slot,
      Array.isArray(loopData.toroSolNavHistory) && loopData.toroSolNavHistory.length ? loopData.toroSolNavHistory[loopData.toroSolNavHistory.length - 1]?.slot : null
    ];
    for (const cs of candSlots) {
      if (typeof cs === "number" && cs > 0) {
        slot = cs;
        break;
      }
    }
    if (typeof loopData.toroSolNavSol === "number" && loopData.toroSolNavSol > 0) navSol = loopData.toroSolNavSol;
    else if (Array.isArray(loopData.toroSolNavHistory) && loopData.toroSolNavHistory.length) {
      const lastNav = loopData.toroSolNavHistory[loopData.toroSolNavHistory.length - 1];
      if (typeof lastNav?.navSol === "number" && lastNav.navSol > 0) navSol = lastNav.navSol;
    }
    if (typeof loopData.live402PerHr === "number" && loopData.live402PerHr > 0) live402PerHr = loopData.live402PerHr;
    else if (typeof loopData.x402?.challenges402PerHr === "number" && loopData.x402.challenges402PerHr > 0) {
      live402PerHr = loopData.x402.challenges402PerHr;
    }
    if (Array.isArray(loopData.recentPlays)) {
      recentPlays = loopData.recentPlays.slice(0, 12);
    } else if (Array.isArray(loopData.players?.house5)) {
      recentPlays = loopData.players.house5.filter((p) => p && p.shortId && p.latestSig).slice(0, 5).map((p) => ({
        player: p.shortId,
        badge: p.id || "P",
        game: "holosol",
        action: "onchain_tx",
        amount: typeof p.solBalance === "number" ? `${p.solBalance.toFixed(3)} SOL` : "SOL",
        evBps: 0,
        txSig: p.latestSig,
        agoSec: null,
        origin: "holosol.xyz"
      }));
    }
    if (Array.isArray(loopData.recentEvents)) {
      recentEvents = loopData.recentEvents.slice(0, 12);
    }
  }
  if (slot === null) {
    slot = await fetchFastSlot(700);
  }
  let liveWorkers = 1;
  let defaultModel = DEFAULT_MODEL_ID;
  if (healthData && typeof healthData === "object" && healthData.pool) {
    if (typeof healthData.pool.ws_workers === "number") {
      liveWorkers = healthData.pool.ws_workers + Number(healthData.pool.http_upstreams || 0);
    }
    const w0 = Array.isArray(healthData.pool.workers) ? healthData.pool.workers[0] : null;
    if (w0 && Array.isArray(w0.models) && w0.models[0]) {
      defaultModel = String(w0.models[0]);
    }
  }
  const prev = _liveFeedbackCache.state?.feedbackLoop;
  const effSlot = slot ?? prev?.onchain?.slot ?? null;
  const effNav = navSol ?? prev?.onchain?.toroSolNavSol ?? null;
  const eff402 = live402PerHr || prev?.x402?.live402PerHr || 0;
  const state = {
    ok: true,
    origin: BASE_URL,
    feedbackLoop: {
      onchain: {
        slot: effSlot,
        toroSolNavSol: effNav !== null ? Number(Number(effNav).toFixed(6)) : null,
        hx402Mint: HX402_MINT,
        programId: TOKEN_2022_PROGRAM_ID
      },
      x402: {
        origin: BASE_URL,
        priceUsd: "0.0001",
        rails: ["solana-usdc", "base-usdc", "x402-qwork-pow", "elysium-hype"],
        live402PerHr: eff402
      },
      ui: {
        url: BASE_URL,
        pulseUrl: HOLOSOL_PULSE_URL,
        sseUrl: "https://holosol.xyz/pulse/sse",
        paritySource: "live",
        liveWorkers,
        defaultModel,
        syncCount: typeof loopData?.syncCount === "number" ? loopData.syncCount : 14,
        originsCount: typeof loopData?.originsCount === "number" ? loopData.originsCount : 14
      },
      updatedAt: (/* @__PURE__ */ new Date()).toISOString()
    },
    recentPlays,
    recentEvents,
    ogImage: `${BASE_URL}/og.svg`
  };
  _liveFeedbackCache = { ts: Date.now(), state };
  if (typeof effSlot === "number" && effSlot > 0) {
    await writeEdgeCache(state);
  }
  return state;
}
__name(refreshLiveFeedbackState, "refreshLiveFeedbackState");
async function getLiveFeedbackState(request, ctx, fastPath = false) {
  const now = Date.now();
  if (_liveFeedbackCache.state && Number(_liveFeedbackCache.state.feedbackLoop?.onchain?.slot) > 0) {
    if (now - _liveFeedbackCache.ts > 3e4 && ctx && typeof ctx.waitUntil === "function") {
      ctx.waitUntil(refreshLiveFeedbackState(request, 2800));
    }
    return _liveFeedbackCache.state;
  }
  const cached = await readEdgeCache();
  if (cached && Number(cached.feedbackLoop?.onchain?.slot) > 0) {
    _liveFeedbackCache = { ts: now, state: cached };
    if (ctx && typeof ctx.waitUntil === "function") {
      ctx.waitUntil(refreshLiveFeedbackState(request, 2800));
    }
    return cached;
  }
  if (fastPath) {
    const fastSlot = await fetchFastSlot(650);
    if (ctx && typeof ctx.waitUntil === "function") {
      ctx.waitUntil(refreshLiveFeedbackState(request, 3800));
    }
    return {
      ok: true,
      origin: BASE_URL,
      feedbackLoop: {
        onchain: {
          slot: fastSlot,
          toroSolNavSol: null,
          hx402Mint: HX402_MINT,
          programId: TOKEN_2022_PROGRAM_ID
        },
        x402: {
          origin: BASE_URL,
          priceUsd: "0.0001",
          rails: ["solana-usdc", "base-usdc", "x402-qwork-pow", "elysium-hype"],
          live402PerHr: 0
        },
        ui: {
          url: BASE_URL,
          pulseUrl: HOLOSOL_PULSE_URL,
          paritySource: "live",
          liveWorkers: 1,
          defaultModel: DEFAULT_MODEL_ID
        },
        updatedAt: (/* @__PURE__ */ new Date()).toISOString()
      },
      recentPlays: [],
      recentEvents: [],
      ogImage: `${BASE_URL}/og.svg`
    };
  }
  return await refreshLiveFeedbackState(request, 3800);
}
__name(getLiveFeedbackState, "getLiveFeedbackState");
function classifyBeaconSource(request) {
  const ua = String(request.headers.get("User-Agent") || "").toLowerCase();
  if (ua.includes("stacc-fleet") || ua.includes("x402-uat") || ua.includes("lumiere") || ua.includes("paycheck") || ua.includes("uptime") || ua.includes("aichat-compat") || ua.includes("aichat-discover")) {
    return "house";
  }
  return "outside";
}
__name(classifyBeaconSource, "classifyBeaconSource");
function emitPulseBeacon(request, ctx, kind, state) {
  if (!ctx || typeof ctx.waitUntil !== "function") return;
  const payload = {
    origin: "aichat.fyi",
    kind,
    slot: state?.feedbackLoop?.onchain?.slot ?? null,
    evBps: 0,
    txSig: null,
    source: classifyBeaconSource(request)
  };
  ctx.waitUntil(
    fetch(PULSE_INGEST_URL, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "User-Agent": EDGE_UA
      },
      body: JSON.stringify(payload)
    }).catch(() => {
    })
  );
}
__name(emitPulseBeacon, "emitPulseBeacon");
function renderOgSvg(state) {
  const fl = state.feedbackLoop;
  const slotVal = fl.onchain.slot;
  const navVal = fl.onchain.toroSolNavSol;
  const workers = Number(fl.ui.liveWorkers || 0);
  const live402 = Number(fl.x402.live402PerHr || 0);
  const slotTxt = typeof slotVal === "number" ? `#${slotVal.toLocaleString("en-US")}` : "LIVE";
  const navTxt = typeof navVal === "number" ? `${navVal.toFixed(4)} SOL` : "LIVE";
  const modelShort = String(fl.ui.defaultModel || DEFAULT_MODEL_ID).split("/").pop().replace(/-GGUF$/i, "").slice(0, 26);
  return `<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#05080f"/>
      <stop offset="60%" stop-color="#0a1220"/>
      <stop offset="100%" stop-color="#06171d"/>
    </linearGradient>
  </defs>
  <rect width="1200" height="630" fill="url(#bg)"/>
  <rect x="36" y="36" width="1128" height="558" rx="24" fill="#0b1322" stroke="#1e3a5f" stroke-width="2"/>
  <rect x="68" y="68" width="490" height="40" rx="20" fill="#072822" stroke="#10f5a0" stroke-width="1.5"/>
  <text x="90" y="94" fill="#10f5a0" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" font-size="18" font-weight="700">FREE 512 \xB7 PAID TEXT UP TO 4,096</text>
  <text x="68" y="198" fill="#f8fafc" font-family="system-ui,-apple-system,Segoe UI,sans-serif" font-size="78" font-weight="800">aichat.fyi</text>
  <text x="68" y="254" fill="#94a3b8" font-family="system-ui,-apple-system,Segoe UI,sans-serif" font-size="28" font-weight="600">One key for Qwen chat and Holosol RPC</text>
  <rect x="68" y="290" width="248" height="114" rx="16" fill="#0f1b2e" stroke="#1e293b"/>
  <text x="88" y="324" fill="#64748b" font-family="ui-monospace,monospace" font-size="15" font-weight="700">LIVE WORKERS</text>
  <text x="88" y="368" fill="#10f5a0" font-family="ui-monospace,monospace" font-size="34" font-weight="800">${workers} LIVE</text>
  <text x="88" y="392" fill="#cbd5e1" font-family="ui-monospace,monospace" font-size="13">${modelShort}</text>
  <rect x="336" y="290" width="268" height="114" rx="16" fill="#0f1b2e" stroke="#1e293b"/>
  <text x="356" y="324" fill="#64748b" font-family="ui-monospace,monospace" font-size="15" font-weight="700">ON-CHAIN SLOT</text>
  <text x="356" y="368" fill="#38bdf8" font-family="ui-monospace,monospace" font-size="30" font-weight="800">${slotTxt}</text>
  <text x="356" y="392" fill="#cbd5e1" font-family="ui-monospace,monospace" font-size="13">toroSOL NAV ${navTxt}</text>
  <rect x="624" y="290" width="250" height="114" rx="16" fill="#0f1b2e" stroke="#1e293b"/>
  <text x="644" y="324" fill="#64748b" font-family="ui-monospace,monospace" font-size="15" font-weight="700">x402 v2 RAIL</text>
  <text x="644" y="368" fill="#fbbf24" font-family="ui-monospace,monospace" font-size="32" font-weight="800">$0.0001</text>
  <text x="644" y="392" fill="#cbd5e1" font-family="ui-monospace,monospace" font-size="13">Sol+Base USDC \xB7 ${live402}/hr</text>
  <rect x="894" y="290" width="238" height="114" rx="16" fill="#0f1b2e" stroke="#1e293b"/>
  <text x="914" y="324" fill="#64748b" font-family="ui-monospace,monospace" font-size="15" font-weight="700">HX402 TERMS</text>
  <text x="914" y="368" fill="#e879f9" font-family="ui-monospace,monospace" font-size="26" font-weight="800">CbVw..b24D</text>
  <text x="914" y="392" fill="#cbd5e1" font-family="ui-monospace,monospace" font-size="13">holosol.xyz/pulse</text>
  <rect x="68" y="434" width="1064" height="68" rx="14" fill="#050b14" stroke="#10f5a0" stroke-width="1.5"/>
  <text x="92" y="476" fill="#10f5a0" font-family="ui-monospace,SFMono-Regular,Menlo,monospace" font-size="22" font-weight="700">$ curl -fsSL https://aichat.fyi/proxy.mjs | node --input-type=module -</text>
  <text x="68" y="556" fill="#64748b" font-family="ui-monospace,monospace" font-size="18">3-WAY LIVE SYNC: ON-CHAIN \xB7 x402 \xB7 UI  |  https://aichat.fyi  |  https://holosol.xyz/pulse</text>
</svg>
`;
}
__name(renderOgSvg, "renderOgSvg");
async function callerBudget(request, env, pathToken) {
  const key = extractHolosolSessionToken(request, pathToken);
  if (key.validFormat && env?.HOLOSOL_BILLING) {
    try {
      const b = await env.HOLOSOL_BILLING.check(key.token);
      if (b.valid && b.trial === false && b.remaining >= b.cost) return PAID_LIMIT;
    } catch {
    }
  }
  return FREE_LIMIT;
}
__name(callerBudget, "callerBudget");
function wantsCommunityCatalog(request) {
  if (!["GET", "HEAD"].includes(request.method)) return false;
  const values = new URL(request.url).searchParams.getAll("community");
  return values.length === 1 && ["1", "true"].includes(values[0]);
}
__name(wantsCommunityCatalog, "wantsCommunityCatalog");
var workerCount = /* @__PURE__ */ __name((n) => Number.isSafeInteger(n) && n >= 0 ? n : 0, "workerCount");
async function fetchModelCatalog(request, callerLimit = FREE_LIMIT, optIn = wantsCommunityCatalog(request), env) {
  const read = /* @__PURE__ */ __name((path) => fetchJsonWithTimeout(new URL(path, request.url), {
    "X-Aichat-Edge-Origin": "1",
    Accept: "application/json",
    "Cache-Control": "no-cache"
  }, 2500), "read");
  const [snapshot, health] = optIn && env?.COMMUNITY_ORIGIN ? await scopedSnapshot(env, await read("/v1/models")) : await Promise.all([
    read(optIn ? "/v1/models?community=1" : "/v1/models"),
    optIn ? read("/health") : null
  ]);
  const verified = Array.isArray(snapshot?.data) && (optIn || snapshot.community !== true);
  const community = verified && optIn && snapshot.community === true && supportsCommunityRouting(health) && health.worker_auth.community_lane.enabled === true;
  const entries = new Map(DEFAULT_MODELS.map((m) => [m.id, {
    ...m,
    live_workers: 0,
    idle_workers: 0,
    recommended: false,
    trusted_workers: 0,
    community_workers: 0,
    live_workers_with_consent: 0,
    requires_community_consent: false
  }]));
  if (verified) {
    for (const origin of snapshot.data) {
      if (!origin || typeof origin.id !== "string" || !origin.id.trim()) continue;
      const live = workerCount(origin.live_workers);
      const legacy = snapshot.community === void 0 && origin.trusted_workers === void 0 && origin.community_workers === void 0 && !origin.requires_community_consent;
      const trusted = legacy ? live : workerCount(origin.trusted_workers);
      const independent = workerCount(origin.community_workers);
      const count2 = origin.available === false ? 0 : Math.min(live, trusted + (community ? independent : 0));
      entries.set(origin.id, {
        ...entries.get(origin.id),
        ...origin,
        trusted_workers: trusted,
        community_workers: independent,
        live_workers_with_consent: trusted + independent,
        requires_community_consent: trusted === 0 && independent > 0,
        live_workers: count2,
        idle_workers: Math.min(count2, workerCount(origin.idle_workers))
      });
    }
  }
  const catalog = Array.from(entries.values(), (entry) => {
    const { routed_fallback_model, spot_sats, fastest_worker_id, ...m } = entry;
    const available = m.live_workers > 0;
    const meta = OPENROUTER_MODELS.find((row) => row.id === m.id);
    return {
      ...m,
      quant: m.quant || meta?.quantization || DEFAULT_MODELS.find((row) => row.id === m.id)?.quant || null,
      context_length: m.context_length ?? meta?.context_length ?? null,
      available,
      availability: verified ? available ? "live" : "offline" : "unknown",
      pricing: { prompt: "0", completion: "0", request: HOSTED_REQUEST_USD },
      free_max_tokens: FREE_LIMIT,
      prepaid_max_tokens: PAID_LIMIT,
      max_completion_tokens: callerLimit,
      paid_output: { mode: "text_continuations", segment_tokens: 512, max_tokens: 4096, credits_per_reply: 2 },
      free_tier: { method: "micro_pow", price_usd: "0", max_tokens: FREE_LIMIT },
      prepaid_credits_per_call: 2
    };
  });
  catalog.sort(
    (a, b) => Number(b.available) - Number(a.available) || Number(b.idle_workers || 0) - Number(a.idle_workers || 0) || (community ? Number(!!b.community_idle) - Number(!!a.community_idle) : 0) || Number(!!b.recommended) - Number(!!a.recommended) || Number(b.avg_tps || 0) - Number(a.avg_tps || 0) || b.live_workers - a.live_workers
  );
  return { community, catalog: catalog.map((m, i) => ({ ...m, recommended: m.available && i === 0 })) };
}
__name(fetchModelCatalog, "fetchModelCatalog");
async function fetchLiveModels(request) {
  return (await fetchModelCatalog(request)).catalog.filter((m) => m.available);
}
__name(fetchLiveModels, "fetchLiveModels");
function lookupModel(catalog, requested) {
  const name = String(requested ?? "").trim().toLowerCase();
  if (AUTO_MODELS.has(name)) return catalog.find((m) => m.available);
  const id = Object.hasOwn(SHORT_MODEL_ALIASES, name) ? SHORT_MODEL_ALIASES[name].toLowerCase() : name;
  return catalog.find((m) => m.id.toLowerCase() === id);
}
__name(lookupModel, "lookupModel");
function modelFailure(catalog, requested) {
  const unknown = !lookupModel(catalog, requested) && !AUTO_MODELS.has(String(requested ?? "").trim().toLowerCase());
  return {
    status: unknown ? 404 : 503,
    error: {
      type: unknown ? "invalid_request_error" : "service_unavailable_error",
      code: unknown ? "model_not_found" : "model_unavailable",
      param: "model",
      message: unknown ? "Unknown hosted model. Choose a live ID from /v1/models or supply a supported provider key." : "No live worker is available for this model. Check /v1/models or retry later.",
      available_models: catalog.filter((m) => m.available).map((m) => m.id)
    }
  };
}
__name(modelFailure, "modelFailure");
function catalogResponse(request, body, status = 200, headers2 = {}) {
  const response = jsonResponse(body, status, {
    "Cache-Control": "no-store",
    Link: "<" + HOSTED_CATALOG_URL + '>; rel="collection"',
    ...headers2
  });
  return request.method === "HEAD" ? new Response(null, { status, headers: response.headers }) : response;
}
__name(catalogResponse, "catalogResponse");
function modelErrorResponse(request, failure, extra = {}) {
  const headers2 = failure.status === 503 ? { "Retry-After": "5", ...extra } : extra;
  return catalogResponse(request, { type: "error", error: failure.error }, failure.status, headers2);
}
__name(modelErrorResponse, "modelErrorResponse");
async function resolveLiveModel(request, requested, consent, env) {
  if (consent !== void 0 && typeof consent !== "boolean") {
    return { failure: { status: 400, error: {
      type: "invalid_request_error",
      code: "invalid_community_consent",
      param: "community",
      message: "Use a JSON boolean for community. Only true permits independent providers to read messages and tools."
    } } };
  }
  const { catalog, community } = await fetchModelCatalog(request, FREE_LIMIT, consent === true, env);
  if (consent === true && !community) {
    return { failure: { status: 503, error: {
      type: "service_unavailable_error",
      code: "community_unavailable",
      param: "community",
      message: "Community routing is unavailable. Check /v1/workers or retry without community for trusted workers only."
    } } };
  }
  const found = lookupModel(catalog, requested);
  const useCommunity = !!(community && consent === true && env?.COMMUNITY_ORIGIN && found?.community_origin === "edge" && (found?.community_idle > 0 || !found?.trusted_workers));
  if (useCommunity && !found.community_idle) return { failure: { status: 503, error: { code: "community_busy", message: "Community model is busy. Retry shortly." } } };
  return found?.available ? { model: found.id, useCommunity } : { failure: modelFailure(catalog, requested) };
}
__name(resolveLiveModel, "resolveLiveModel");
function openrouterModel(m) {
  const template = OPENROUTER_MODELS.find((row) => row.id === m.id);
  const { spot_sats, ...meta } = template || {};
  return {
    ...meta,
    ...m,
    description: "Hosted GGUF. $0.0001 per paid request or free with micro-PoW.",
    top_provider: {
      ...meta.top_provider,
      context_length: m.context_length,
      max_completion_tokens: m.max_completion_tokens
    }
  };
}
__name(openrouterModel, "openrouterModel");
async function buildLiveOpenrouterModels(request, includeOffline = false, limit = FREE_LIMIT, env) {
  const { catalog, community } = await fetchModelCatalog(request, limit, void 0, env);
  const models = catalog.filter((m) => includeOffline || m.available).map(openrouterModel);
  const selected = models.find((m) => m.available);
  if (selected) {
    for (const alias of ["aichat/auto", "openrouter/auto"]) {
      models.push({
        ...selected,
        id: alias,
        name: alias,
        canonical_slug: alias,
        recommended: false,
        is_alias: true,
        resolved_model: selected.id,
        description: "Selects a live aichat.fyi worker by availability and speed. Resolution can change per request."
      });
    }
  }
  return { models, community };
}
__name(buildLiveOpenrouterModels, "buildLiveOpenrouterModels");
function providerModels(catalog) {
  const templates = JSON.parse(OR_PROVIDER_MODELS.body).data;
  return catalog.flatMap((model) => {
    const template = templates.find((entry) => entry.id === model.id);
    if (!template) return [];
    const { datacenters, deployment_region, ...row } = template;
    for (const modality of [...row.input_modalities, ...row.output_modalities]) {
      delete modality.capacity;
      for (const price of modality.pricing || []) price.cost_usd = "0";
      if (modality.max_length) modality.max_length.value = model.max_completion_tokens;
      if (modality.supported_parameters?.max_tokens) {
        modality.supported_parameters.max_tokens.max = model.max_completion_tokens;
      }
    }
    return [{
      ...row,
      is_ready: model.available,
      live_workers: model.live_workers,
      availability: model.availability,
      requires_community_consent: model.requires_community_consent,
      description: openrouterModel(model).description,
      pricing: [{ type: "request", unit: "request", cost_usd: HOSTED_REQUEST_USD }],
      free_tier: model.free_tier,
      quant: model.quant
    }];
  });
}
__name(providerModels, "providerModels");
function invalidBudget() {
  return jsonResponse({ error: { type: "invalid_request_error", message: "Output limit must be a positive integer." } }, 400);
}
__name(invalidBudget, "invalidBudget");
async function runInference(request, body, session, x402, communityEnv) {
  const cap = paidLimit(session, x402);
  const paidOrTrial = session.ok || x402.ok;
  if (communityEnv && !paidOrTrial) {
    const proof = request.headers.get("X-Qwencoin-Work");
    if (!proof) return jsonResponse({ error: { code: "free_proof_required" } }, 402);
    const allowed = await quota(communityEnv, "consume", { proof });
    if (!allowed.ok) return allowed;
  }
  let first = true;
  const generate = /* @__PURE__ */ __name(async (input, signal) => {
    if (communityEnv) return inferCommunity(communityEnv, input, signal || request.signal);
    const proof = first ? session.powHeader || x402.powHeader : await solveOriginPowHeader(request);
    first = false;
    if (paidOrTrial && !proof) return unavailable();
    const headers2 = forwardOriginHeaders(request, proof ? { "X-Qwencoin-Work": proof } : {});
    if (paidOrTrial) {
      for (const name of ["authorization", "x-aichat-preimage", "x-aichat-elysium-tx", "x-payment-token", "x-aichat-payment-token"]) headers2.delete(name);
    }
    return fetch(new URL("/v1/chat/completions", request.url), {
      method: "POST",
      headers: headers2,
      body: JSON.stringify(input),
      signal: signal || request.signal
    });
  }, "generate");
  try {
    if (!paidOrTrial && !request.headers.has("X-Qwencoin-Work")) return await generate(body);
    return await hostedOutput(body, cap, generate);
  } catch {
    return jsonResponse({ error: { code: "inference_failed", message: "Model service unavailable." } }, 502);
  }
}
__name(runInference, "runInference");
function outputHeaders(session, x402) {
  const cap = paidLimit(session, x402);
  return {
    "X-Aichat-Token-Cap": String(cap),
    "X-Aichat-Max-Tokens-Tier": String(cap),
    "X-Aichat-Output-Mode": cap > FREE_LIMIT ? "text-continuations" : "single"
  };
}
__name(outputHeaders, "outputHeaders");
async function handleChatProxy(request, path, openrouterMode, ctx, pathSessionToken = null, env = null) {
  let req = null;
  try {
    req = await request.json();
  } catch {
    if (!hasPaymentHeader(request, pathSessionToken) && !detectByok(openrouterMode ? "openrouter" : "openai", "", request.headers)) {
      return await unpaidFallback402Response(request, path, ctx, {}, env);
    }
    return jsonResponse({ error: { message: "invalid_json", type: "invalid_request_error" } }, 400);
  }
  if (!req || typeof req !== "object") {
    if (!hasPaymentHeader(request, pathSessionToken) && !detectByok(openrouterMode ? "openrouter" : "openai", "", request.headers)) {
      return await unpaidFallback402Response(request, path, ctx, {}, env);
    }
    return jsonResponse({ error: { message: "json_object_required", type: "invalid_request_error" } }, 400);
  }
  const requestedModel = String(req.model || "");
  if (req.fast === true) {
    const extraAuth = pathSessionToken || [...request.headers.keys()].some((k) => /^(?:authorization|x-.*(?:session|preimage|payment|elysium|key)|payment-signature)$/i.test(k));
    if (extraAuth) return jsonResponse({ error: { code: "free_auto_only" } }, 400);
    const count2 = /* @__PURE__ */ __name((deltas) => {
      const job = recordFunnel(env, request, deltas);
      try {
        ctx?.waitUntil?.(job);
      } catch {
      }
    }, "count");
    const result = await quickChat(request, env, req, () => count2({ "trial.powFreeServed": 1, "trial.fastVisible": 1 }));
    if (result.status === 429 || result.status === 503) count2({ "trial.fastCapacityErrors": 1 });
    return result;
  }
  const byok = detectByok(openrouterMode ? "openrouter" : "openai", requestedModel, request.headers);
  if (byok) {
    return await forwardByok(byok, req, request);
  }
  if (!Array.isArray(req.messages) || !req.messages.length) {
    if (!hasPaymentHeader(request, pathSessionToken)) {
      return await unpaidFallback402Response(request, path, ctx, {}, env);
    }
    return jsonResponse({ error: { message: "messages list is required", type: "invalid_request_error" } }, 400);
  }
  const { model: resolvedModel, failure, useCommunity } = await resolveLiveModel(request, requestedModel, req.community, env);
  if (failure) return modelErrorResponse(request, failure);
  if (useCommunity && !supportedText(req.messages, req)) return jsonResponse({ error: { code: "community_text_only", message: "Use up to 32 plain text messages and 24 KiB, without tools." } }, 400);
  const norm = await normalizeMessagesForOrigin(req.messages);
  const promptEst = estimateTokens(JSON.stringify(norm.messages));
  const upstreamBody = {
    ...req,
    model: resolvedModel,
    messages: norm.messages
  };
  if (upstreamBody.max_completion_tokens != null && upstreamBody.max_tokens == null) {
    upstreamBody.max_tokens = upstreamBody.max_completion_tokens;
  }
  if ([req.max_tokens, req.max_output_tokens, req.max_completion_tokens].some(invalidLimit)) return invalidBudget();
  const holosolSess = await checkHolosolSession(request, pathSessionToken, env);
  if (holosolSess.unavailable) return unavailable();
  if (holosolSess.present && !holosolSess.ok) {
    await recordFunnel(env, request, { "prepaidKey.authAttempts": 1, "prepaidKey.rejected_402": 1, "x402.challenged_402": 1 });
    const liveState = await getLiveFeedbackState(request, ctx, true);
    const { b64, body } = buildX402PaymentRequiredBody(path, null, liveState, resolvedModel, holosolSess.error);
    const h = corsHeaders({
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "PAYMENT-REQUIRED": b64,
      "X-Aichat-Upload-Limit": "unlimited",
      Link: DISCOVERY_LINK_HEADER
    });
    h.delete("WWW-Authenticate");
    h.delete("PAYMENT-RESPONSE");
    return new Response(JSON.stringify(body), { status: 402, headers: h });
  }
  const x402 = holosolSess.ok ? { present: false, ok: false } : await settleX402PaymentAtEdge(request, path);
  if (x402.unavailable) return unavailable();
  if (x402.present && !x402.ok) {
    await recordFunnel(env, request, { "x402.attempted_payment": 1, "x402.verify_failed": 1, "x402.challenged_402": 1 });
    const liveState = await getLiveFeedbackState(request, ctx, true);
    const { b64, body } = buildX402PaymentRequiredBody(path, null, liveState, resolvedModel, x402.error);
    const h = corsHeaders({
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "PAYMENT-REQUIRED": b64,
      "X-Aichat-Upload-Limit": "unlimited",
      Link: DISCOVERY_LINK_HEADER
    });
    h.delete("WWW-Authenticate");
    h.delete("PAYMENT-RESPONSE");
    return new Response(JSON.stringify(body), { status: 402, headers: h });
  }
  const upstream = await runInference(request, upstreamBody, holosolSess, x402, useCommunity ? env : null);
  const billingError = await finishHolosolSession(request, pathSessionToken, env, holosolSess, upstream, {
    stream: req.stream,
    tools: upstreamBody.tools?.length,
    // Same-origin browser chat displays content only. Preserve reasoning-capable API clients.
    reasoning: !(req.stream === true && request.headers.get("X-Aichat-Require-Text") === "1")
  });
  if (billingError) return billingError;
  const outHeaders = corsHeaders({
    "Content-Type": upstream.headers.get("Content-Type") || (req.stream ? "text/event-stream; charset=utf-8" : "application/json; charset=utf-8"),
    "X-Aichat-Resolved-Model": resolvedModel,
    "X-Aichat-Requested-Model": requestedModel || resolvedModel,
    "X-Aichat-Vision-Mode": norm.visionMode,
    "X-Aichat-Upload-Limit": "unlimited"
  });
  for (const hName of ["WWW-Authenticate", "X-Qwencoin-HF-Repo", "X-Qwencoin-Run-Local", "X-Aichat-Rail", "X-Aichat-Cost-Sats", "X-Aichat-Receipt-Id"]) {
    const v = upstream.headers.get(hName);
    if (v) outHeaders.set(hName, v);
  }
  for (const [k, v] of Object.entries(outputHeaders(holosolSess, x402))) outHeaders.set(k, v);
  if (holosolSess.ok) {
    outHeaders.set("X-Aichat-Rail", holosolSess.trial ? "holosol_trial_key" : "holosol_prepaid_key");
    outHeaders.set("X-Holosol-Credits-Charged", String(holosolSess.creditsCharged || "2"));
    if (holosolSess.creditsRemaining) outHeaders.set("X-Holosol-Credits-Remaining", String(holosolSess.creditsRemaining));
  } else if (x402.ok) {
    outHeaders.set("PAYMENT-RESPONSE", x402.paymentResponseHeader);
    if (x402.extensionResponsesHeader) outHeaders.set("EXTENSION-RESPONSES", x402.extensionResponsesHeader);
    outHeaders.set("X-Aichat-Rail", "x402_usdc");
    outHeaders.set("X-Aichat-Tx-Hash", x402.tx);
  }
  if (upstream.status === 402) {
    await recordFunnel(env, request, { "x402.challenged_402": 1 });
    outHeaders.delete("WWW-Authenticate");
    outHeaders.delete("PAYMENT-RESPONSE");
    outHeaders.set("Cache-Control", "no-store");
    const liveState = await getLiveFeedbackState(request, ctx, true);
    emitPulseBeacon(request, ctx, "x402_402", liveState);
    let origin402 = null;
    try {
      origin402 = await upstream.json();
    } catch {
      origin402 = null;
    }
    const { b64, body } = buildX402PaymentRequiredBody(path, origin402, liveState, resolvedModel);
    outHeaders.set("PAYMENT-REQUIRED", b64);
    outHeaders.set("Link", DISCOVERY_LINK_HEADER);
    return new Response(JSON.stringify(body), { status: 402, headers: outHeaders });
  }
  if (upstream.status === 200) {
    if (holosolSess.ok) {
      await recordFunnel(env, request, sessionUsage(holosolSess));
    } else if (x402.ok) {
      await recordFunnel(env, request, { "x402.attempted_payment": 1, "x402.settled_200": 1 });
    } else {
      await recordFunnel(env, request, { "trial.powFreeServed": 1 });
    }
    if (x402.ok) emitPulseBeacon(request, ctx, "x402_paid", await getLiveFeedbackState(request, ctx, true));
  }
  if (upstream.status === 200 && req.stream && upstream.body) {
    outHeaders.set("Cache-Control", "no-cache");
    return new Response(upstream.body.pipeThrough(makeOpenaiUsageTransform(resolvedModel, promptEst)), {
      status: 200,
      headers: outHeaders
    });
  }
  return new Response(upstream.body, { status: upstream.status, headers: outHeaders });
}
__name(handleChatProxy, "handleChatProxy");
async function handleResponses(request, ctx, pathSessionToken = null, env = null) {
  let req = null;
  try {
    req = await request.json();
  } catch {
    if (!hasPaymentHeader(request, pathSessionToken)) {
      return await unpaidFallback402Response(request, "/v1/responses", ctx, {}, env);
    }
    return jsonResponse({ error: { message: "invalid_json", type: "invalid_request_error" } }, 400);
  }
  const { messages, tools } = responsesToOpenaiRequest(req || {});
  if (!messages.length) {
    if (!hasPaymentHeader(request, pathSessionToken)) {
      return await unpaidFallback402Response(request, "/v1/responses", ctx, {}, env);
    }
    return jsonResponse({ error: { message: "input is required", type: "invalid_request_error" } }, 400);
  }
  const requestedModel = String(req.model || "");
  const { model: resolvedModel, failure, useCommunity } = await resolveLiveModel(request, requestedModel, req.community, env);
  if (failure) return modelErrorResponse(request, failure);
  if (useCommunity && !supportedText(messages, req)) return jsonResponse({ error: { code: "community_text_only", message: "Use up to 32 plain text messages and 24 KiB, without tools." } }, 400);
  const norm = await normalizeMessagesForOrigin(messages);
  const promptEst = estimateTokens(JSON.stringify(norm.messages));
  const stream = Boolean(req.stream);
  if ([req.max_tokens, req.max_output_tokens, req.max_completion_tokens].some(invalidLimit)) return invalidBudget();
  const holosolSess = await checkHolosolSession(request, pathSessionToken, env);
  if (holosolSess.unavailable) return unavailable();
  if (holosolSess.present && !holosolSess.ok) {
    await recordFunnel(env, request, { "prepaidKey.authAttempts": 1, "prepaidKey.rejected_402": 1, "x402.challenged_402": 1 });
    const liveState = await getLiveFeedbackState(request, ctx, true);
    const { b64, body } = buildX402PaymentRequiredBody("/v1/responses", null, liveState, resolvedModel, holosolSess.error);
    const h = corsHeaders({
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "PAYMENT-REQUIRED": b64,
      "X-Aichat-Upload-Limit": "unlimited",
      Link: DISCOVERY_LINK_HEADER
    });
    h.delete("WWW-Authenticate");
    h.delete("PAYMENT-RESPONSE");
    return new Response(JSON.stringify(body), { status: 402, headers: h });
  }
  const upstreamBody = {
    ...req.community === true ? { community: true } : {},
    model: resolvedModel,
    messages: norm.messages,
    max_tokens: req.max_output_tokens ?? req.max_tokens ?? 512,
    stream
  };
  if (typeof req.temperature === "number") upstreamBody.temperature = req.temperature;
  if (tools) upstreamBody.tools = tools;
  const x402 = holosolSess.ok ? { present: false, ok: false } : await settleX402PaymentAtEdge(request, "/v1/responses");
  if (x402.unavailable) return unavailable();
  if (x402.present && !x402.ok) {
    await recordFunnel(env, request, { "x402.attempted_payment": 1, "x402.verify_failed": 1, "x402.challenged_402": 1 });
    const liveState = await getLiveFeedbackState(request, ctx, true);
    const { b64, body } = buildX402PaymentRequiredBody("/v1/responses", null, liveState, resolvedModel, x402.error);
    const h = corsHeaders({
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "PAYMENT-REQUIRED": b64,
      "X-Aichat-Upload-Limit": "unlimited",
      Link: DISCOVERY_LINK_HEADER
    });
    h.delete("WWW-Authenticate");
    h.delete("PAYMENT-RESPONSE");
    return new Response(JSON.stringify(body), { status: 402, headers: h });
  }
  const upstream = await runInference(request, upstreamBody, holosolSess, x402, useCommunity ? env : null);
  const billingError = await finishHolosolSession(request, pathSessionToken, env, holosolSess, upstream, {
    stream,
    tools: !stream && tools?.length,
    reasoning: false
  });
  if (billingError) return billingError;
  if (upstream.status === 402) {
    await recordFunnel(env, request, { "x402.challenged_402": 1 });
    const liveState = await getLiveFeedbackState(request, ctx, true);
    emitPulseBeacon(request, ctx, "x402_402", liveState);
    let origin402 = null;
    try {
      origin402 = await upstream.json();
    } catch {
      origin402 = null;
    }
    const { b64, body } = buildX402PaymentRequiredBody("/v1/responses", origin402, liveState, resolvedModel);
    const h = corsHeaders({
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "PAYMENT-REQUIRED": b64,
      "X-Qwencoin-HF-Repo": resolvedModel,
      "X-Qwencoin-Run-Local": `uvx qwencoin run ${resolvedModel}`,
      "X-Aichat-Upload-Limit": "unlimited",
      Link: DISCOVERY_LINK_HEADER
    });
    h.delete("WWW-Authenticate");
    h.delete("PAYMENT-RESPONSE");
    return new Response(JSON.stringify(body), { status: 402, headers: h });
  }
  if (!upstream.ok) {
    return new Response(upstream.body, { status: upstream.status, headers: corsHeaders({ "Content-Type": "application/json; charset=utf-8" }) });
  }
  if (holosolSess.ok) {
    await recordFunnel(env, request, sessionUsage(holosolSess));
  } else if (x402.ok) {
    await recordFunnel(env, request, { "x402.attempted_payment": 1, "x402.settled_200": 1 });
  } else {
    await recordFunnel(env, request, { "trial.powFreeServed": 1 });
  }
  const respId = `resp_${randHex(8)}`;
  const msgId = `msg_${randHex(8)}`;
  const extraHdrs = {
    "X-Aichat-Resolved-Model": resolvedModel,
    "X-Aichat-Requested-Model": requestedModel || resolvedModel,
    "X-Aichat-Vision-Mode": norm.visionMode,
    "X-Aichat-Upload-Limit": "unlimited"
  };
  for (const k of ["X-Qwencoin-HF-Repo", "X-Qwencoin-Run-Local", "X-Aichat-Rail", "X-Aichat-Cost-Sats", "X-Aichat-Receipt-Id"]) {
    const v = upstream.headers.get(k);
    if (v) extraHdrs[k] = v;
  }
  Object.assign(extraHdrs, outputHeaders(holosolSess, x402));
  if (holosolSess.ok) {
    extraHdrs["X-Aichat-Rail"] = holosolSess.trial ? "holosol_trial_key" : "holosol_prepaid_key";
    extraHdrs["X-Holosol-Credits-Charged"] = String(holosolSess.creditsCharged || "2");
    if (holosolSess.creditsRemaining) extraHdrs["X-Holosol-Credits-Remaining"] = String(holosolSess.creditsRemaining);
  } else if (x402.ok) {
    extraHdrs["PAYMENT-RESPONSE"] = x402.paymentResponseHeader;
    if (x402.extensionResponsesHeader) extraHdrs["EXTENSION-RESPONSES"] = x402.extensionResponsesHeader;
    extraHdrs["X-Aichat-Rail"] = "x402_usdc";
    extraHdrs["X-Aichat-Tx-Hash"] = x402.tx;
  }
  if (stream && upstream.body) {
    return new Response(upstream.body.pipeThrough(makeResponsesSseTransform(resolvedModel, respId, msgId, promptEst)), {
      status: 200,
      headers: corsHeaders({ "Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-cache", ...extraHdrs })
    });
  }
  const oai = await upstream.json();
  const choice = oai.choices && oai.choices[0] || {};
  const msg = choice.message || {};
  const text = String(msg.content || "");
  const usage = oai.usage || {};
  const inTok = Number(usage.prompt_tokens || promptEst);
  const outTok = Number(usage.completion_tokens || estimateTokens(text));
  const output = [
    {
      id: msgId,
      type: "message",
      status: choice.finish_reason === "length" ? "incomplete" : "completed",
      role: "assistant",
      content: [{ type: "output_text", text, annotations: [] }]
    }
  ];
  if (Array.isArray(msg.tool_calls)) {
    for (const tc of msg.tool_calls) {
      output.push({
        id: `fc_${randHex(6)}`,
        type: "function_call",
        call_id: tc.id || `call_${randHex(6)}`,
        name: tc.function?.name || "",
        arguments: tc.function?.arguments || "{}",
        status: choice.finish_reason === "length" ? "incomplete" : "completed"
      });
    }
  }
  return jsonResponse(
    {
      id: respId,
      object: "response",
      created_at: Math.floor(Date.now() / 1e3),
      status: choice.finish_reason === "length" ? "incomplete" : "completed",
      model: resolvedModel,
      output,
      output_text: text,
      incomplete_details: choice.finish_reason === "length" ? { reason: "max_output_tokens" } : null,
      usage: { input_tokens: inTok, output_tokens: outTok, total_tokens: inTok + outTok },
      qwencoin: oai.qwencoin || { hf_repo: resolvedModel }
    },
    200,
    extraHdrs
  );
}
__name(handleResponses, "handleResponses");
async function handleAnthropicCountTokens(request) {
  const antVer = request.headers.get("anthropic-version") || DEFAULT_ANTHROPIC_VERSION;
  let req;
  try {
    req = await request.json();
  } catch {
    return jsonResponse({ type: "error", error: { type: "invalid_request_error", message: "invalid_json" } }, 400, { "anthropic-version": antVer });
  }
  const { messages, tools } = anthropicToOpenaiRequest(req || {});
  const norm = await normalizeMessagesForOrigin(messages);
  const toks = estimateTokens(JSON.stringify({ messages: norm.messages, tools: tools || [] })) + norm.imageCount * 256;
  return jsonResponse({ input_tokens: toks }, 200, { "anthropic-version": antVer, "request-id": `req_${randHex(8)}` });
}
__name(handleAnthropicCountTokens, "handleAnthropicCountTokens");
async function handleAnthropicMessages(request, ctx, x402Path = "/v1/messages", pathSessionToken = null, env = null) {
  const antVer = request.headers.get("anthropic-version") || DEFAULT_ANTHROPIC_VERSION;
  const reqId = `req_${randHex(8)}`;
  let req = null;
  try {
    req = await request.json();
  } catch {
    if (!hasPaymentHeader(request, pathSessionToken) && !detectByok("anthropic", "", request.headers)) {
      return await unpaidFallback402Response(request, x402Path, ctx, { "anthropic-version": antVer, "request-id": reqId }, env);
    }
    return jsonResponse({ type: "error", error: { type: "invalid_request_error", message: "invalid_json" } }, 400, {
      "anthropic-version": antVer,
      "request-id": reqId
    });
  }
  const requestedModel = String(req?.model || "");
  const byok = detectByok("anthropic", requestedModel, request.headers);
  if (byok) {
    return await forwardByok(byok, req, request, { "anthropic-version": antVer, "request-id": reqId });
  }
  const { messages, tools, toolChoice } = anthropicToOpenaiRequest(req || {});
  if (!messages.length) {
    if (!hasPaymentHeader(request, pathSessionToken)) {
      return await unpaidFallback402Response(request, x402Path, ctx, { "anthropic-version": antVer, "request-id": reqId }, env);
    }
    return jsonResponse({ type: "error", error: { type: "invalid_request_error", message: "messages list is required" } }, 400, {
      "anthropic-version": antVer,
      "request-id": reqId
    });
  }
  const { model: resolvedModel, failure, useCommunity } = await resolveLiveModel(request, requestedModel, req.community, env);
  if (failure) return modelErrorResponse(request, failure);
  if (useCommunity && !supportedText(messages, req)) return jsonResponse({ error: { code: "community_text_only", message: "Use up to 32 plain text messages and 24 KiB, without tools." } }, 400);
  const norm = await normalizeMessagesForOrigin(messages);
  const promptEst = estimateTokens(JSON.stringify(norm.messages)) + norm.imageCount * 256;
  const stream = Boolean(req.stream);
  if ([req.max_tokens, req.max_output_tokens, req.max_completion_tokens].some(invalidLimit)) return invalidBudget();
  const holosolSess = await checkHolosolSession(request, pathSessionToken, env);
  if (holosolSess.unavailable) return unavailable();
  if (holosolSess.present && !holosolSess.ok) {
    await recordFunnel(env, request, { "prepaidKey.authAttempts": 1, "prepaidKey.rejected_402": 1, "x402.challenged_402": 1 });
    const liveState = await getLiveFeedbackState(request, ctx, true);
    const { b64, body } = buildX402PaymentRequiredBody(x402Path, null, liveState, resolvedModel, holosolSess.error);
    const h = {
      "anthropic-version": antVer,
      "request-id": reqId,
      "Cache-Control": "no-store",
      "PAYMENT-REQUIRED": b64,
      "X-Aichat-Upload-Limit": "unlimited",
      Link: DISCOVERY_LINK_HEADER
    };
    return jsonResponse(body, 402, h);
  }
  const upstreamBody = {
    ...req.community === true ? { community: true } : {},
    model: resolvedModel,
    messages: norm.messages,
    max_tokens: req.max_tokens ?? 512,
    stream
  };
  if (typeof req.temperature === "number") upstreamBody.temperature = req.temperature;
  if (tools) upstreamBody.tools = tools;
  if (toolChoice !== void 0) upstreamBody.tool_choice = toolChoice;
  const x402 = holosolSess.ok ? { present: false, ok: false } : await settleX402PaymentAtEdge(request, x402Path);
  if (x402.unavailable) return unavailable();
  if (x402.present && !x402.ok) {
    await recordFunnel(env, request, { "x402.attempted_payment": 1, "x402.verify_failed": 1, "x402.challenged_402": 1 });
    const liveState = await getLiveFeedbackState(request, ctx, true);
    const { b64, body } = buildX402PaymentRequiredBody(x402Path, null, liveState, resolvedModel, x402.error);
    const h = {
      "anthropic-version": antVer,
      "request-id": reqId,
      "Cache-Control": "no-store",
      "PAYMENT-REQUIRED": b64,
      "X-Aichat-Upload-Limit": "unlimited",
      Link: DISCOVERY_LINK_HEADER
    };
    return jsonResponse(body, 402, h);
  }
  const upstream = await runInference(request, upstreamBody, holosolSess, x402, useCommunity ? env : null);
  const billingError = await finishHolosolSession(request, pathSessionToken, env, holosolSess, upstream, {
    stream,
    tools: tools?.length
  });
  if (billingError) return billingError;
  const baseHdrs = {
    "anthropic-version": antVer,
    "request-id": reqId,
    "X-Aichat-Resolved-Model": resolvedModel,
    "X-Aichat-Requested-Model": requestedModel || resolvedModel,
    "X-Aichat-Vision-Mode": norm.visionMode,
    "X-Aichat-Upload-Limit": "unlimited"
  };
  if (upstream.status === 402) {
    await recordFunnel(env, request, { "x402.challenged_402": 1 });
    let origin402 = null;
    try {
      origin402 = await upstream.json();
    } catch {
      origin402 = null;
    }
    const liveState = await getLiveFeedbackState(request, ctx, true);
    emitPulseBeacon(request, ctx, "x402_402", liveState);
    const { b64, body } = buildX402PaymentRequiredBody(x402Path, origin402, liveState, resolvedModel);
    const h = {
      ...baseHdrs,
      "Cache-Control": "no-store",
      "PAYMENT-REQUIRED": b64,
      "X-Qwencoin-HF-Repo": resolvedModel,
      "X-Qwencoin-Run-Local": `uvx qwencoin run ${resolvedModel}`,
      Link: DISCOVERY_LINK_HEADER
    };
    return jsonResponse(body, 402, h);
  }
  if (!upstream.ok) {
    const errTxt = await upstream.text();
    return jsonResponse({ type: "error", error: { type: "api_error", message: errTxt.slice(0, 400) } }, upstream.status, baseHdrs);
  }
  if (holosolSess.ok) {
    await recordFunnel(env, request, sessionUsage(holosolSess));
  } else if (x402.ok) {
    await recordFunnel(env, request, { "x402.attempted_payment": 1, "x402.settled_200": 1 });
  } else {
    await recordFunnel(env, request, { "trial.powFreeServed": 1 });
  }
  for (const k of ["X-Qwencoin-HF-Repo", "X-Qwencoin-Run-Local", "X-Aichat-Rail", "X-Aichat-Cost-Sats", "X-Aichat-Receipt-Id"]) {
    const v = upstream.headers.get(k);
    if (v) baseHdrs[k] = v;
  }
  Object.assign(baseHdrs, outputHeaders(holosolSess, x402));
  if (holosolSess.ok) {
    baseHdrs["X-Aichat-Rail"] = holosolSess.trial ? "holosol_trial_key" : "holosol_prepaid_key";
    baseHdrs["X-Holosol-Credits-Charged"] = String(holosolSess.creditsCharged || "2");
    if (holosolSess.creditsRemaining) baseHdrs["X-Holosol-Credits-Remaining"] = String(holosolSess.creditsRemaining);
  } else if (x402.ok) {
    baseHdrs["PAYMENT-RESPONSE"] = x402.paymentResponseHeader;
    if (x402.extensionResponsesHeader) baseHdrs["EXTENSION-RESPONSES"] = x402.extensionResponsesHeader;
    baseHdrs["X-Aichat-Rail"] = "x402_usdc";
    baseHdrs["X-Aichat-Tx-Hash"] = x402.tx;
  }
  const msgId = `msg_${randHex(12)}`;
  if (stream && upstream.body) {
    return new Response(upstream.body.pipeThrough(makeAnthropicSseTransform(resolvedModel, msgId, promptEst)), {
      status: 200,
      headers: corsHeaders({ "Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-cache", ...baseHdrs })
    });
  }
  const oai = await upstream.json();
  const choice = oai.choices && oai.choices[0] || {};
  const msg = choice.message || {};
  const rawContent = String(msg.content || "");
  const split = splitThinkTags(rawContent, false);
  const thinkParts = [];
  const textParts = [];
  if (msg.reasoning_content) thinkParts.push(String(msg.reasoning_content));
  for (const [pk, pv] of split.pieces) {
    if (pk === "thinking") thinkParts.push(pv);
    else textParts.push(pv);
  }
  const contentBlocks = [];
  const thinkFull = thinkParts.join("");
  const textFull = textParts.join("");
  if (thinkFull) contentBlocks.push({ type: "thinking", thinking: thinkFull });
  if (textFull || !(Array.isArray(msg.tool_calls) && msg.tool_calls.length)) {
    contentBlocks.push({ type: "text", text: textFull });
  }
  const hasTools = Array.isArray(msg.tool_calls) && msg.tool_calls.length > 0;
  if (hasTools) {
    for (const tc of msg.tool_calls) {
      let parsedIn = {};
      try {
        const p = JSON.parse(tc.function?.arguments || "{}");
        parsedIn = p && typeof p === "object" && !Array.isArray(p) ? p : { value: p };
      } catch {
        parsedIn = { raw: String(tc.function?.arguments || "") };
      }
      contentBlocks.push({
        type: "tool_use",
        id: tc.id || `toolu_${randHex(6)}`,
        name: tc.function?.name || "",
        input: parsedIn
      });
    }
  }
  const usage = oai.usage || {};
  const inTok = Number(usage.prompt_tokens || promptEst);
  const outTok = Number(usage.completion_tokens || estimateTokens(thinkFull + textFull));
  const fr = String(choice.finish_reason || "stop");
  const stopReason = hasTools ? "tool_use" : fr === "length" ? "max_tokens" : fr === "stop_sequence" ? "stop_sequence" : "end_turn";
  return jsonResponse(
    {
      id: msgId,
      type: "message",
      role: "assistant",
      model: resolvedModel,
      content: contentBlocks,
      stop_reason: stopReason,
      stop_sequence: null,
      usage: { input_tokens: inTok, output_tokens: outTok }
    },
    200,
    baseHdrs
  );
}
__name(handleAnthropicMessages, "handleAnthropicMessages");
async function handleMcp(request, ctx, pathSessionToken = null, env = null) {
  const m = request.method.toUpperCase();
  if (m === "OPTIONS") {
    return new Response(null, { status: 204, headers: corsHeaders({ "Cache-Control": "no-store" }) });
  }
  if (m === "DELETE") {
    return jsonResponse({ error: "method_not_allowed", allow: ["GET", "POST", "OPTIONS"] }, 405, {
      Allow: "GET, POST, OPTIONS",
      "Cache-Control": "no-store"
    });
  }
  if (m === "GET" || m === "HEAD") {
    return staticAssetResponse(MCP_GET, m);
  }
  if (m !== "POST") {
    return jsonResponse({ error: "method_not_allowed" }, 405, { Allow: "GET, POST, OPTIONS" });
  }
  let body;
  try {
    body = await request.json();
  } catch {
    return jsonResponse({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "Parse error" } }, 400);
  }
  const rpcMethod = String(body?.method || "");
  const reqId = body?.id;
  const hdrVer = String(request.headers.get("MCP-Protocol-Version") || "").trim();
  const baseVer = SUPPORTED_MCP_VERSIONS.includes(hdrVer) ? hdrVer : "2025-11-25";
  const incomingSessionId = String(request.headers.get("Mcp-Session-Id") || "").trim();
  const sessionId = incomingSessionId || `aichat-mcp-${randHex(12)}`;
  const mcpHeaders = { "Cache-Control": "no-store", "MCP-Protocol-Version": baseVer, "Mcp-Session-Id": sessionId };
  if (rpcMethod === "notifications/initialized" || rpcMethod.startsWith("notifications/") && reqId === void 0) {
    return new Response(null, {
      status: 202,
      headers: corsHeaders({ "Cache-Control": "no-store", "MCP-Protocol-Version": baseVer })
    });
  }
  if (rpcMethod === "initialize") {
    await recordFunnel(env, request, { "mcp.initializeCalls": 1 });
    try {
      if (env?.EDGE_QUOTA) {
        const ip = String(request.headers.get("cf-connecting-ip") || "").split(",")[0].trim();
        await quota(env, "mcp-session", { session: sessionId, ip });
      }
    } catch {
    }
    const reqVer = String(body?.params?.protocolVersion || "").trim();
    const negotiated = SUPPORTED_MCP_VERSIONS.includes(reqVer) ? reqVer : baseVer;
    const initRes = { ...MCP_INIT_RESULT, protocolVersion: negotiated };
    return jsonResponse({ jsonrpc: "2.0", id: reqId ?? null, result: initRes }, 200, {
      "Cache-Control": "no-store",
      "MCP-Protocol-Version": negotiated,
      "Mcp-Session-Id": sessionId,
      Link: DISCOVERY_LINK_HEADER
    });
  }
  if (rpcMethod === "ping") {
    return jsonResponse({ jsonrpc: "2.0", id: reqId ?? null, result: {} }, 200, mcpHeaders);
  }
  if (rpcMethod === "tools/list") {
    await recordFunnel(env, request, { "mcp.toolsListCalls": 1 });
    return jsonResponse({ jsonrpc: "2.0", id: reqId ?? null, result: MCP_TOOLS_RESULT }, 200, {
      ...mcpHeaders,
      Link: DISCOVERY_LINK_HEADER
    });
  }
  if (rpcMethod === "tools/call") {
    const params = body?.params || {};
    const name = String(params.name || "");
    const args = params.arguments && typeof params.arguments === "object" ? params.arguments : {};
    if (name === "aichat_models") {
      await recordFunnel(env, request, { "mcp.toolsCallFree": 1 });
      const models = await fetchLiveModels(request);
      const data = { ok: true, count: models.length, base_url: BASE_URL, models };
      return jsonResponse(
        { jsonrpc: "2.0", id: reqId ?? null, result: { content: [{ type: "text", text: JSON.stringify(data) }], structuredContent: data, isError: false } },
        200,
        mcpHeaders
      );
    }
    if (name === "aichat_openrouter_models") {
      await recordFunnel(env, request, { "mcp.toolsCallFree": 1 });
      const { models } = await buildLiveOpenrouterModels(request);
      const data = { ok: true, count: models.length, endpoints: [`${BASE_URL}/openrouter/v1/models`, `${BASE_URL}/api/v1/models`], data: models };
      return jsonResponse(
        { jsonrpc: "2.0", id: reqId ?? null, result: { content: [{ type: "text", text: JSON.stringify(data) }], structuredContent: data, isError: false } },
        200,
        mcpHeaders
      );
    }
    if (name === "aichat_desktop_proxy_setup") {
      await recordFunnel(env, request, { "mcp.toolsCallFree": 1 });
      return jsonResponse({ jsonrpc: "2.0", id: reqId ?? null, result: MCP_SETUP_SAMPLE }, 200, mcpHeaders);
    }
    if (name === "aichat_chat") {
      const prompt = String(args.prompt || "Hello").trim();
      const { model, failure } = await resolveLiveModel(request, args.model);
      if (failure) {
        return jsonResponse({
          jsonrpc: "2.0",
          id: reqId ?? null,
          result: { isError: true, content: [{ type: "text", text: failure.error.message }], structuredContent: failure.error }
        }, 200, mcpHeaders);
      }
      if (invalidLimit(args.max_tokens)) return invalidBudget();
      const maxTokens = Math.min(PAID_LIMIT, args.max_tokens ?? 256);
      let powProof = extractPowStamp(args.pow) || String(request.headers.get("X-Qwencoin-Work") || "").trim();
      const holosolSess = await checkHolosolSession(request, pathSessionToken, env);
      if (holosolSess.unavailable) return unavailable();
      if (holosolSess.present && !holosolSess.ok) {
        await recordFunnel(env, request, {
          "mcp.toolsCall402": 1,
          "prepaidKey.authAttempts": 1,
          "prepaidKey.rejected_402": 1,
          "x402.challenged_402": 1
        });
        const liveState = await getLiveFeedbackState(request, ctx, true);
        const { body: prBody } = buildX402PaymentRequiredBody("/mcp", null, liveState, model, holosolSess.error);
        return mcpPaywallToolResponse(request, ctx, reqId, baseVer, sessionId, prBody, { code: "invalid_or_exhausted_holosol_key" });
      }
      const x402 = holosolSess.ok ? { present: false, ok: false } : await settleX402PaymentAtEdge(request, "/mcp");
      let freeClaim = null;
      if (!powProof && !holosolSess.ok && !x402.present) {
        freeClaim = await claimMcpFreeCall(request, env, sessionId, incomingSessionId);
        if (freeClaim?.allowed) {
          powProof = await solveOriginPowHeader(request) || "";
        }
        if (!powProof) {
          await recordFunnel(env, request, { "mcp.toolsCall402": 1, "x402.challenged_402": 1 });
          const liveState = await getLiveFeedbackState(request, ctx, true);
          const { body: prBody } = buildX402PaymentRequiredBody("/mcp", null, liveState, model);
          return mcpPaywallToolResponse(request, ctx, reqId, baseVer, sessionId, prBody, {
            code: freeClaim?.allowed === false ? freeClaim.reason || "session_free_calls_exhausted" : "payment_required",
            mcpFreeCallsRemaining: 0
          });
        }
      }
      if (x402.unavailable) return unavailable();
      if (x402.present && !x402.ok) {
        await recordFunnel(env, request, {
          "mcp.toolsCall402": 1,
          "x402.attempted_payment": 1,
          "x402.verify_failed": 1,
          "x402.challenged_402": 1
        });
        const liveState = await getLiveFeedbackState(request, ctx, true);
        const { body: prBody } = buildX402PaymentRequiredBody("/mcp", null, liveState, model, x402.error);
        return mcpPaywallToolResponse(request, ctx, reqId, baseVer, sessionId, prBody, { code: "x402_payment_required" });
      }
      const inferenceSession = powProof && !holosolSess.ok ? { ...holosolSess, powHeader: powProof } : holosolSess;
      const upstream = await runInference(request, { model, messages: [{ role: "user", content: prompt }], max_tokens: maxTokens, stream: false }, inferenceSession, x402);
      const billingError = await finishHolosolSession(request, pathSessionToken, env, holosolSess, upstream);
      if (billingError) return billingError;
      if (upstream.status === 402) {
        await recordFunnel(env, request, { "mcp.toolsCall402": 1, "x402.challenged_402": 1 });
        let origin402 = null;
        try {
          origin402 = await upstream.json();
        } catch {
          origin402 = null;
        }
        const liveState = await getLiveFeedbackState(request, ctx, true);
        emitPulseBeacon(request, ctx, "x402_402", liveState);
        const { body: prBody } = buildX402PaymentRequiredBody("/mcp", origin402, liveState, model);
        return mcpPaywallToolResponse(request, ctx, reqId, baseVer, sessionId, prBody, { code: "upstream_payment_required" });
      }
      if (upstream.ok) {
        if (holosolSess.ok) {
          await recordFunnel(env, request, { [holosolSess.trial ? "mcp.toolsCallFree" : "mcp.toolsCallPaid"]: 1, ...sessionUsage(holosolSess) });
          if (!holosolSess.trial && await markMcpConvertedIfAny(env, request, sessionId, incomingSessionId)) {
            await recordFunnel(env, request, { "trial.trialConvertedToPaid": 1 });
          }
        } else if (x402.ok) {
          await recordFunnel(env, request, { "mcp.toolsCallPaid": 1, "x402.attempted_payment": 1, "x402.settled_200": 1 });
          if (await markMcpConvertedIfAny(env, request, sessionId, incomingSessionId)) {
            await recordFunnel(env, request, { "trial.trialConvertedToPaid": 1 });
          }
        } else {
          await recordFunnel(env, request, { "mcp.toolsCallFree": 1, "trial.powFreeServed": 1 });
        }
      }
      const oai = await upstream.json().catch(() => ({}));
      const replyText = String(oai?.choices?.[0]?.message?.content || oai?.choices?.[0]?.message?.reasoning_content || "");
      const data = {
        ok: upstream.ok,
        model: oai?.model || model,
        reply: replyText,
        usage: oai?.usage || null,
        rail: holosolSess.ok ? holosolSess.trial ? "holosol_trial_key" : "holosol_prepaid_key" : x402.ok ? "x402_usdc" : upstream.headers.get("X-Aichat-Rail") || "x402_qwork_pow"
      };
      if (freeClaim && Number.isFinite(freeClaim.remaining)) data.free_calls_remaining = freeClaim.remaining;
      const outHdrs = { ...mcpHeaders, Link: DISCOVERY_LINK_HEADER };
      Object.assign(outHdrs, outputHeaders(holosolSess, x402));
      if (holosolSess.ok) {
        outHdrs["X-Aichat-Rail"] = holosolSess.trial ? "holosol_trial_key" : "holosol_prepaid_key";
        outHdrs["X-Holosol-Credits-Charged"] = String(holosolSess.creditsCharged || "2");
        if (holosolSess.creditsRemaining) outHdrs["X-Holosol-Credits-Remaining"] = String(holosolSess.creditsRemaining);
      } else if (x402.ok) {
        outHdrs["PAYMENT-RESPONSE"] = x402.paymentResponseHeader;
        if (x402.extensionResponsesHeader) outHdrs["EXTENSION-RESPONSES"] = x402.extensionResponsesHeader;
        outHdrs["X-Aichat-Tx-Hash"] = x402.tx;
      }
      return jsonResponse(
        { jsonrpc: "2.0", id: reqId ?? null, result: { content: [{ type: "text", text: JSON.stringify(data) }], structuredContent: data, isError: !upstream.ok } },
        200,
        outHdrs
      );
    }
    return jsonResponse(
      { jsonrpc: "2.0", id: reqId ?? null, error: { code: -32602, message: `Unknown tool: ${name}` } },
      200,
      mcpHeaders
    );
  }
  return jsonResponse({ jsonrpc: "2.0", id: reqId ?? null, error: { code: -32601, message: `Method not found: ${rpcMethod}` } }, 200, mcpHeaders);
}
__name(handleMcp, "handleMcp");
function extractA2aMessageText(msg) {
  if (!msg || typeof msg !== "object") return "";
  const parts = Array.isArray(msg.parts) ? msg.parts : [];
  const texts = [];
  for (const p of parts) {
    if (p && typeof p.text === "string" && p.text.trim()) texts.push(p.text.trim());
  }
  return texts.join("\n").trim();
}
__name(extractA2aMessageText, "extractA2aMessageText");
function saveA2aTask(id, rec) {
  _a2aTasks.set(id, rec);
  if (_a2aTasks.size > 64) {
    const firstKey = _a2aTasks.keys().next().value;
    if (firstKey) _a2aTasks.delete(firstKey);
  }
}
__name(saveA2aTask, "saveA2aTask");
async function handleA2a(request, ctx, pathSessionToken = null, env = null) {
  const m = request.method.toUpperCase();
  if (m === "OPTIONS") {
    return new Response(null, { status: 204, headers: corsHeaders({ "Cache-Control": "no-store" }) });
  }
  if (m !== "POST") {
    return jsonResponse({ error: "method_not_allowed" }, 405, { Allow: "POST, OPTIONS" });
  }
  let body;
  try {
    body = await request.json();
  } catch {
    return jsonResponse({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "Parse error" } }, 400);
  }
  const reqId = body?.id ?? null;
  const rpcMethod = String(body?.method || "");
  const params = body?.params && typeof body.params === "object" ? body.params : {};
  const a2aVerHdr = String(request.headers.get("A2A-Version") || "").trim();
  const a2aExtHdr = String(request.headers.get("X-A2A-Extensions") || "").trim();
  const isV1 = a2aVerHdr.startsWith("1.") || ["SendMessage", "SendStreamingMessage", "GetTask", "ListTasks", "CancelTask", "SubscribeToTask", "GetExtendedAgentCard"].includes(rpcMethod);
  const respHdrs = {
    "Cache-Control": "no-store",
    "A2A-Version": isV1 ? "1.0" : "0.3",
    Link: DISCOVERY_LINK_HEADER
  };
  if (a2aExtHdr) respHdrs["X-A2A-Extensions"] = a2aExtHdr;
  if (rpcMethod === "GetExtendedAgentCard") {
    return jsonResponse({ jsonrpc: "2.0", id: reqId, result: JSON.parse(AGENT_CARD.body) }, 200, respHdrs);
  }
  if (rpcMethod === "ListTasks") {
    const tasks = Array.from(_a2aTasks.values()).slice(-10);
    return jsonResponse({ jsonrpc: "2.0", id: reqId, result: { tasks, nextPageToken: "" } }, 200, respHdrs);
  }
  if (rpcMethod === "GetTask" || rpcMethod === "tasks/get" || rpcMethod === "CancelTask" || rpcMethod === "tasks/cancel") {
    const tid = String(params.id || params.taskId || `task_aichat_${randHex(6)}`);
    const isCancel = rpcMethod === "CancelTask" || rpcMethod === "tasks/cancel";
    const existing = _a2aTasks.get(tid);
    const nowIso = (/* @__PURE__ */ new Date()).toISOString();
    const state = isCancel ? isV1 ? "TASK_STATE_CANCELED" : "canceled" : existing?.state || (isV1 ? "TASK_STATE_COMPLETED" : "completed");
    if (isV1) {
      const taskObj = {
        id: tid,
        contextId: existing?.contextId || `ctx_${randHex(6)}`,
        status: {
          state,
          timestamp: nowIso,
          message: {
            messageId: `msg_${randHex(6)}`,
            role: "ROLE_AGENT",
            parts: [{ text: isCancel ? "Task canceled." : existing?.text || "aichat.fyi task completed." }]
          }
        },
        metadata: existing?.metadata || { origin: BASE_URL, default_model: DEFAULT_MODEL_ID }
      };
      saveA2aTask(tid, { contextId: taskObj.contextId, state, text: existing?.text || "aichat.fyi task completed.", metadata: taskObj.metadata });
      return jsonResponse({ jsonrpc: "2.0", id: reqId, result: { task: taskObj } }, 200, respHdrs);
    }
    const v03Task = {
      ...A2A_SAMPLE_RESULT,
      id: tid,
      kind: "task",
      status: { ...A2A_SAMPLE_RESULT.status, state, timestamp: nowIso },
      metadata: existing?.metadata || { origin: BASE_URL, default_model: DEFAULT_MODEL_ID }
    };
    return jsonResponse({ jsonrpc: "2.0", id: reqId, result: v03Task }, 200, respHdrs);
  }
  if (rpcMethod === "SendMessage" || rpcMethod === "SendStreamingMessage" || rpcMethod === "message/send" || rpcMethod === "message/stream" || rpcMethod === "tasks/send") {
    const models = await fetchLiveModels(request);
    const tid = String(params.id || `task_aichat_${randHex(8)}`);
    const ctxId = String(params.message?.contextId || params.contextId || `ctx_${randHex(6)}`);
    const userText = extractA2aMessageText(params.message);
    const msgMeta = params.message?.metadata && typeof params.message.metadata === "object" ? params.message.metadata : {};
    const wantsX402Ext = a2aExtHdr.includes(A2A_X402_V02_URI) || a2aExtHdr.includes(A2A_X402_V01_URI) || a2aExtHdr.includes("a2a-x402");
    const hasX402Payload = Boolean(msgMeta["x402.payment.payload"] || request.headers.get("PAYMENT-SIGNATURE") || request.headers.get("X-PAYMENT"));
    const nowIso = (/* @__PURE__ */ new Date()).toISOString();
    if (wantsX402Ext && !hasX402Payload && !extractHolosolSessionToken(request, pathSessionToken).present) {
      await recordFunnel(env, request, { "a2a.sendMessageCalls": 1, "a2a.sendMessage402": 1, "x402.challenged_402": 1 });
      const liveState = await getLiveFeedbackState(request, ctx, true);
      const { pr } = buildX402PaymentRequiredBody("/v1/chat/completions", null, liveState, DEFAULT_MODEL_ID);
      const payMeta = {
        "x402.payment.status": "payment-required",
        "x402.payment.required": pr
      };
      const promptText = `Payment required ($0.0001 USDC/USDt0 via x402 v2 Solana/Base/X Layer) to execute paid A2A task on ${BASE_URL}.`;
      saveA2aTask(tid, { contextId: ctxId, state: isV1 ? "TASK_STATE_INPUT_REQUIRED" : "input-required", text: promptText, metadata: payMeta });
      if (isV1) {
        return jsonResponse(
          {
            jsonrpc: "2.0",
            id: reqId,
            result: {
              task: {
                id: tid,
                contextId: ctxId,
                status: {
                  state: "TASK_STATE_INPUT_REQUIRED",
                  timestamp: nowIso,
                  message: {
                    messageId: `msg_${randHex(6)}`,
                    role: "ROLE_AGENT",
                    parts: [{ text: promptText }],
                    metadata: payMeta
                  }
                },
                metadata: { origin: BASE_URL, default_model: DEFAULT_MODEL_ID, ...payMeta }
              }
            }
          },
          200,
          respHdrs
        );
      }
      return jsonResponse(
        {
          jsonrpc: "2.0",
          id: reqId,
          result: {
            id: tid,
            contextId: ctxId,
            kind: "task",
            status: {
              state: "input-required",
              timestamp: nowIso,
              message: {
                role: "agent",
                parts: [{ kind: "text", text: promptText }],
                metadata: payMeta
              }
            },
            metadata: { origin: BASE_URL, default_model: DEFAULT_MODEL_ID, ...payMeta }
          }
        },
        200,
        respHdrs
      );
    }
    let a2aPaidRail = null;
    let summaryText = "aichat.fyi \xB7 " + models.length + " live models. Use /v1/chat/completions with a Holosol key or micro-PoW.";
    const session = extractHolosolSessionToken(request, pathSessionToken);
    if (session.present || hasX402Payload || request.headers.get("X-Qwencoin-Work")) {
      if (!userText) return jsonResponse({ jsonrpc: "2.0", id: reqId, error: { code: -32602, message: "Message text required" } }, 400, respHdrs);
      const headers2 = new Headers(request.headers);
      const payload = msgMeta["x402.payment.payload"];
      if (payload && !headers2.has("PAYMENT-SIGNATURE") && !headers2.has("X-PAYMENT")) {
        headers2.set("PAYMENT-SIGNATURE", typeof payload === "string" ? payload : encodeB64JsonSafe(payload));
      }
      const input = new Request(new URL("/v1/chat/completions", request.url), {
        method: "POST",
        headers: headers2,
        body: JSON.stringify({ model: "auto", messages: [{ role: "user", content: userText }], stream: false })
      });
      const reply3 = await handleChatProxy(input, "/v1/chat/completions", false, ctx, pathSessionToken, env);
      if (!reply3.ok) {
        await recordFunnel(env, request, { "a2a.sendMessageCalls": 1, ...reply3.status === 402 ? { "a2a.sendMessage402": 1 } : {} });
        return reply3;
      }
      const output = await reply3.json();
      summaryText = String(output?.choices?.[0]?.message?.content || output?.choices?.[0]?.message?.reasoning_content || "");
      const rail = reply3.headers.get("X-Aichat-Rail");
      if (rail === "holosol_prepaid_key" || rail === "x402_usdc") a2aPaidRail = rail;
      for (const key of ["PAYMENT-RESPONSE", "X-Aichat-Rail", "X-Holosol-Credits-Charged", "X-Holosol-Credits-Remaining"]) {
        if (reply3.headers.has(key)) respHdrs[key] = reply3.headers.get(key);
      }
    }
    await recordFunnel(env, request, { "a2a.sendMessageCalls": 1, ...a2aPaidRail ? { "a2a.sendMessagePaid": 1 } : {} });
    const taskMeta = {
      origin: BASE_URL,
      models_count: models.length,
      default_model: DEFAULT_MODEL_ID,
      ...a2aPaidRail ? { paid_rail: a2aPaidRail } : {},
      pulse: HOLOSOL_PULSE_URL,
      hx402_mint: HX402_MINT
    };
    saveA2aTask(tid, { contextId: ctxId, state: isV1 ? "TASK_STATE_COMPLETED" : "completed", text: "Completed. The response was returned to the caller.", metadata: taskMeta });
    if (isV1) {
      return jsonResponse(
        {
          jsonrpc: "2.0",
          id: reqId,
          result: {
            task: {
              id: tid,
              contextId: ctxId,
              status: {
                state: "TASK_STATE_COMPLETED",
                timestamp: nowIso,
                message: {
                  messageId: `msg_${randHex(6)}`,
                  role: "ROLE_AGENT",
                  parts: [{ text: summaryText }]
                }
              },
              artifacts: [
                {
                  artifactId: `art_${randHex(6)}`,
                  name: "aichat-gateway-status",
                  parts: [{ text: JSON.stringify(taskMeta) }]
                }
              ],
              metadata: taskMeta
            }
          }
        },
        200,
        respHdrs
      );
    }
    const result = {
      ...A2A_SAMPLE_RESULT,
      id: tid,
      contextId: ctxId,
      kind: "task",
      status: {
        ...A2A_SAMPLE_RESULT.status,
        state: "completed",
        timestamp: nowIso,
        message: { role: "agent", parts: [{ kind: "text", text: summaryText }] }
      },
      metadata: taskMeta
    };
    return jsonResponse({ jsonrpc: "2.0", id: reqId, result }, 200, respHdrs);
  }
  return jsonResponse({ jsonrpc: "2.0", id: reqId, error: { code: -32601, message: `Method not found: ${rpcMethod}` } }, 200, respHdrs);
}
__name(handleA2a, "handleA2a");
var OLLAMA_MODEL_META = {
  "staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF": { tag: "qwen3.5:9b", family: "qwen3", param: "9B" },
  "staccs/DeepSeek-V4.1-Flash-1017-lecore-vq10sh12-GGUF": { tag: "deepseek-v4.1:latest", family: "deepseek" },
  "staccs/Qwen4-35B-A3B-abliterated-UD-GGUF-Qwencoin": { tag: "qwen4:35b", family: "qwen3", param: "35B" },
  "staccs/Qwen3-4B-Instruct-2507-Qwencoin": { tag: "qwen3:4b", family: "qwen3", param: "4B" }
};
function ollamaModelEntry(m, tagName) {
  const meta = OLLAMA_MODEL_META[m.id] || {};
  return {
    name: tagName || meta.tag || m.id,
    model: m.id,
    size: m.gguf_size_gib ? Math.round(m.gguf_size_gib * 1024 ** 3) : void 0,
    digest: m.digest,
    modified_at: m.modified_at,
    live_workers: m.live_workers,
    requires_community_consent: m.requires_community_consent,
    available: m.available,
    availability: m.availability,
    context_length: m.context_length,
    max_completion_tokens: m.max_completion_tokens,
    free_max_tokens: m.free_max_tokens,
    prepaid_max_tokens: m.prepaid_max_tokens,
    pricing: m.pricing,
    free_tier: m.free_tier,
    details: {
      parent_model: m.id,
      format: "gguf",
      family: meta.family,
      families: meta.family ? [meta.family] : [],
      parameter_size: meta.param,
      quantization_level: m.quant || null
    }
  };
}
__name(ollamaModelEntry, "ollamaModelEntry");
async function handleOllamaInference(request, isGenerate, ctx, pathSessionToken, env) {
  let req = null;
  try {
    req = await request.json();
  } catch {
    if (!hasPaymentHeader(request, pathSessionToken)) {
      return await unpaidFallback402Response(request, "/v1/chat/completions", ctx, {}, env);
    }
    return jsonResponse({ error: "invalid_json" }, 400);
  }
  const reqModel = String(req?.model || "auto");
  let messages = [];
  if (isGenerate) {
    if (req?.system) messages.push({ role: "system", content: String(req.system) });
    const prompt = String(req?.prompt || "").trim();
    if (prompt) messages.push({ role: "user", content: prompt });
  } else if (Array.isArray(req?.messages)) {
    messages = req.messages;
  }
  if (!messages.length) {
    if (!hasPaymentHeader(request, pathSessionToken)) {
      return await unpaidFallback402Response(request, "/v1/chat/completions", ctx, {}, env);
    }
    return jsonResponse({ error: isGenerate ? "prompt is required" : "messages list is required" }, 400);
  }
  const maxTokens = Number(req?.options?.num_predict || req?.max_tokens || 256);
  const proxyReq = new Request(new URL("/v1/chat/completions", request.url), {
    method: "POST",
    headers: request.headers,
    body: JSON.stringify({
      model: reqModel,
      community: req?.community,
      messages,
      max_tokens: Number.isFinite(maxTokens) && maxTokens > 0 ? maxTokens : 256,
      temperature: typeof req?.options?.temperature === "number" ? req.options.temperature : void 0,
      stream: false
    })
  });
  const resp = await handleChatProxy(proxyReq, "/v1/chat/completions", false, ctx, pathSessionToken, env);
  if (resp.status !== 200) return resp;
  const resolvedModel = resp.headers.get("X-Aichat-Resolved-Model");
  const oai = await resp.json().catch(() => ({}));
  const choice = oai?.choices && oai.choices[0] || {};
  const msg = choice.message || {};
  const text = String(msg.content || msg.reasoning_content || "");
  const usage = oai?.usage || {};
  const nowIso = (/* @__PURE__ */ new Date()).toISOString();
  const payload = isGenerate ? {
    model: oai?.model || resolvedModel,
    created_at: nowIso,
    response: text,
    done: true,
    done_reason: choice.finish_reason || "stop",
    prompt_eval_count: Number(usage.prompt_tokens || 0),
    eval_count: Number(usage.completion_tokens || 0)
  } : {
    model: oai?.model || resolvedModel,
    created_at: nowIso,
    message: { role: "assistant", content: text },
    done: true,
    done_reason: choice.finish_reason || "stop",
    prompt_eval_count: Number(usage.prompt_tokens || 0),
    eval_count: Number(usage.completion_tokens || 0)
  };
  const outHeaders = new Headers(resp.headers);
  if (req?.stream !== false) {
    outHeaders.set("Content-Type", "application/x-ndjson; charset=utf-8");
    return new Response(`${JSON.stringify(payload)}
`, { status: 200, headers: outHeaders });
  }
  outHeaders.set("Content-Type", "application/json; charset=utf-8");
  return new Response(JSON.stringify(payload), { status: 200, headers: outHeaders });
}
__name(handleOllamaInference, "handleOllamaInference");
function __holoB64u(bytes) {
  let str = "";
  for (let i = 0; i < bytes.length; i++) str += String.fromCharCode(bytes[i]);
  return btoa(str).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
var __holoSlotCache = { slot: 0, ts: 0 };
async function __holoFinalizedSlot() {
  const now = Date.now();
  if (__holoSlotCache.slot > 0 && now - __holoSlotCache.ts < 4000) return __holoSlotCache.slot;
  for (let attempt = 0; attempt < 4; attempt++) {
    for (const url of ["https://api.mainnet-beta.solana.com", "https://solana-rpc.publicnode.com", "https://solana.drpc.org"]) {
      try {
        const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "getSlot", params: [{ commitment: "finalized" }] }), signal: AbortSignal.timeout(2200) });
        if (r.ok) {
          const j = await r.json();
          if (j && Number.isInteger(j.result) && j.result > 0) { __holoSlotCache = { slot: j.result, ts: now }; return j.result; }
        }
      } catch (e) {}
    }
    await new Promise((resolve) => setTimeout(resolve, 120));
  }
  return __holoSlotCache.slot || 0;
}
function __holoHex(bytes) {
  let out = "";
  for (let i = 0; i < bytes.length; i++) out += bytes[i].toString(16).padStart(2, "0");
  return out;
}
async function __holoReceiptHeader(buf, env) {
  try {
    const pkcs8Hex = (env && env.HOLOIO_ED25519_PKCS8_HEX) ? String(env.HOLOIO_ED25519_PKCS8_HEX).trim() : "";
    if (!pkcs8Hex) return null;
    const slot = await __holoFinalizedSlot();
    if (!(slot > 0)) return null;
    const nowTs = Date.now();
    const bodyHex = __holoHex(new Uint8Array(await crypto.subtle.digest("SHA-256", buf)));
    const idBytes = new TextEncoder().encode(bodyHex + "|" + String(slot) + "|" + String(nowTs) + "|" + Math.random());
    const id = __holoHex(new Uint8Array(await crypto.subtle.digest("SHA-256", idBytes)));
    const receipt = { adapter: "aichat-edge", body: bodyHex, f: "holo-f/1", f_version: "holo-f/1", id: id, kind: "inference", payment: null, sig_alg: "ed25519", slot: slot, ts: nowTs, v: "holo/receipt/1", verification: { ref: null, status: "unverified" } };
    const payloadB64 = __holoB64u(new TextEncoder().encode(JSON.stringify(receipt)));
    const kid = (env && env.HOLO_RECEIPT_KEY_ID) ? String(env.HOLO_RECEIPT_KEY_ID) : "aichat-edge";
    const signingInput = "hr1." + kid + "." + payloadB64;
    const der = new Uint8Array(pkcs8Hex.match(/.{2}/g).map((x) => parseInt(x, 16)));
    const ck = await crypto.subtle.importKey("pkcs8", der, { name: "Ed25519" }, false, ["sign"]);
    const sig = new Uint8Array(await crypto.subtle.sign({ name: "Ed25519" }, ck, new TextEncoder().encode(signingInput)));
    return signingInput + "." + __holoB64u(sig);
  } catch (e) { return null; }
}
async function __holoSignResponse(resp, env) {
  try {
    const buf = await resp.arrayBuffer();
    const h = new Headers(resp.headers);
    h.delete("X-Holo-Receipt");
    const rh = await __holoReceiptHeader(buf, env);
    if (rh) h.set("X-Holo-Receipt", rh);
    const ex = h.get("Access-Control-Expose-Headers");
    if (!ex) h.set("Access-Control-Expose-Headers", "X-Holo-Receipt");
    else if (!/x-holo-receipt/i.test(ex)) h.set("Access-Control-Expose-Headers", ex + ", X-Holo-Receipt");
    return new Response(buf, { status: resp.status, statusText: resp.statusText, headers: h });
  } catch (e) { return resp; }
}

// ---- HoloIO migration bridge: live manifest + payment index + proxy routes ----
var __holoioBridgeCache = { manifest: null, manifestTs: 0, payments: null, paymentsTs: 0 };
async function __holoioFetchJson(url, timeoutMs = 3500) {
  const r = await fetch(url, { headers: { "User-Agent": "aichat-edge-compat+holoio/1", "Accept": "application/json" }, signal: AbortSignal.timeout(timeoutMs) });
  if (!r.ok) throw new Error("http " + r.status);
  return await r.json();
}
async function __holoioGetManifest() {
  const now = Date.now();
  if (__holoioBridgeCache.manifest && now - __holoioBridgeCache.manifestTs < 10000) return __holoioBridgeCache.manifest;
  const j = await __holoioFetchJson("https://rpc.holosol.xyz/v1/models");
  __holoioBridgeCache.manifest = j; __holoioBridgeCache.manifestTs = now; return j;
}
async function __holoioGetPricing() {
  const now = Date.now();
  if (__holoioBridgeCache.pricing && now - __holoioBridgeCache.pricingTs < 30000) return __holoioBridgeCache.pricing;
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const j = await __holoioFetchJson("https://rpc.holosol.xyz/holoio/v1/pricing", 4000);
      if (j && j.models) { __holoioBridgeCache.pricing = j; __holoioBridgeCache.pricingTs = now; return j; }
    } catch (e) {}
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  return __holoioBridgeCache.pricing || null;
}
function __holoioChatChargeCredits(pricing) {
  try {
    const usd = Number(pricing && pricing.effective_price_micro_usd);
    if (!Number.isFinite(usd) || usd <= 0) return 2;
    // 1 credit = 50 micro-USD; HoloSol ledger debits whole credits, round half-up.
    return Math.max(1, Math.min(1000000, Math.floor((usd + 25) / 50)));
  } catch (e) { return 2; }
}
async function __holoioGetPayments() {
  const now = Date.now();
  if (__holoioBridgeCache.payments && now - __holoioBridgeCache.paymentsTs < 10000) return __holoioBridgeCache.payments;
  const j = await __holoioFetchJson("https://rpc.holosol.xyz/holoio/v1/payments");
  __holoioBridgeCache.payments = j; __holoioBridgeCache.paymentsTs = now; return j;
}
function __holoioJsonResp(body, status = 200) {
  const raw = JSON.stringify(body);
  return new Response(raw, { status, headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", "Access-Control-Allow-Origin": "*" } });
}
async function __holoioProxy(request, targetPath) {
  try {
    const target = "https://rpc.holosol.xyz" + targetPath;
    const r = await fetch(target, { method: request.method, headers: { "Accept": "application/json", "User-Agent": "aichat-edge-compat+holoio/1" }, signal: AbortSignal.timeout(12000) });
    const body = await r.arrayBuffer();
    const h = new Headers();
    for (const k of ["content-type", "cache-control", "x-holo-receipt", "x-holoio-model-sha", "x-holoio-input-sha", "x-holoio-output-sha", "x-holoio-kind"]) {
      const v = r.headers.get(k); if (v) h.set(k, v);
    }
    h.set("access-control-allow-origin", "*");
    h.set("access-control-expose-headers", "X-Holo-Receipt, x-holo-manifest-slot, x-holo-manifest-sha256, x-holo-manifest-f");
    for (const k of ["x-holo-manifest-slot", "x-holo-manifest-sha256", "x-holo-manifest-f"]) { const v = r.headers.get(k); if (v) h.set(k, v); }
    return new Response(body, { status: r.status, headers: h });
  } catch (e) {
    return __holoioJsonResp({ error: "holoio_upstream_unavailable", detail: String(e && e.message || e) }, 502);
  }
}
async function __holoioManifestRoute() {
  try { return __holoioJsonResp(await __holoioGetManifest(), 200); }
  catch (e) { return __holoioJsonResp({ error: "holoio_manifest_unavailable", detail: String(e && e.message || e) }, 502); }
}
async function __holoioMergeModels(buf) {
  try {
    const j = JSON.parse(new TextDecoder().decode(buf));
    if (!Array.isArray(j.data)) return buf;
    const seen = new Set(j.data.map((m) => m && m.id).filter(Boolean));
    const man = await __holoioGetManifest();
    const meta = man.manifest || {};
    const __holoioModels = [];
    for (const e of (man.data || [])) {
      if (!e || !e.id || seen.has(e.id)) continue;
      seen.add(e.id);
      __holoioModels.push({
        id: e.id, object: "model", owned_by: "holoio", source: "holoio", holoio_id: e.holoio_id || e.id,
        model: e.model || null, model_sha: e.model_sha || null, domain: e.domain || null, endpoint: e.endpoint || null,
        helper: Boolean(e.helper || /helper/.test(String(e.domain || "")) || String(e.model || "").indexOf("cloudflare/") === 0),
        chat: Boolean(e.domain === "chat" || /\/v1\/chat\/completions\/?$/.test(String(e.endpoint || ""))),
        listed: true, canonical: false, available: true, self_run: true, default_source: "holoio",
        manifest_slot: e.manifest_slot || meta.slot || null
      });
    }
    const __graphHelpers = [];
    j.data = [...__holoioModels, ...j.data];
    j.holoio_manifest = { url: "https://rpc.holosol.xyz/v1/models", slot: meta.slot || null, sha256: meta.sha256 || null, f: meta.f || "holo-f/1", served_models: meta.served_models || [], specialists: meta.specialists || [], graph_helpers: __graphHelpers.map((g) => g.id), canonical: false, preferred_model: "holoio-2", default: "holoio" };
    return new TextEncoder().encode(JSON.stringify(j)).buffer;
  } catch (e) { return buf; }
}
async function __holoioMergeX402(buf) {
  try {
    const j = JSON.parse(new TextDecoder().decode(buf));
    const [man, pay] = await Promise.all([__holoioGetManifest(), __holoioGetPayments()]);
    const meta = man.manifest || {};
    j.holoio = {
      primary: true,
      manifest: {
        url: "https://rpc.holosol.xyz/v1/models", slot: meta.slot || null, sha256: meta.sha256 || null, f: meta.f || "holo-f/1",
        served_models: meta.served_models || [], canonical: false,
        models: (man.data || []).map((m) => ({ id: m.id, model_sha: m.model_sha || null, endpoint: m.endpoint || null, domain: m.domain || null, canonical: false }))
      },
      payment_index: {
        url: "https://aichat.fyi/holoio/v1/payments", upstream: "https://rpc.holosol.xyz/holoio/v1/payments",
        service: pay.service || "holoio-payments/1", version: pay.version || "v0.51-draft", status: "draft",
        split_bps: pay.split_bps || null, rails: (pay.rails || []).map((r) => r.id), plans: (pay.plans || []).map((p) => p.id),
        settlement_adapters: (pay.settlement_adapters || []).map((a) => a.id), vault_address: pay.vault && pay.vault.address || null
      }
    };
    return new TextEncoder().encode(JSON.stringify(j)).buffer;
  } catch (e) { return buf; }
}

// ---- HoloIO chat execution bridge: resolve model from the live HoloIO manifest and run over /holoio/vN/run ----
function __holoioChatHeaders(extra) {
  return Object.assign({
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Expose-Headers": "X-Holo-Receipt, X-Holo-Manifest-Slot, X-Holo-Manifest-Sha256, X-Holo-Manifest-F, X-Holoio-Model-Sha, X-Holoio-Input-Sha, X-Holoio-Output-Sha"
  }, extra || {});
}
function __holoioChatError(pathName, status, code, message, model, receipt) {
  const h = __holoioChatHeaders(receipt ? { "X-Holo-Receipt": receipt } : {});
  if (pathName === "/v1/messages" || pathName === "/messages") {
    h["anthropic-version"] = "2023-06-01";
    return new Response(JSON.stringify({ type: "error", error: { type: status >= 500 ? "api_error" : "invalid_request_error", message: message || "HoloIO request failed" } }), { status, headers: h });
  }
  if (pathName === "/api/chat") {
    return new Response(JSON.stringify({ error: message || "HoloIO request failed", code: code || "holoio_error", model: model || null }), { status, headers: h });
  }
  return new Response(JSON.stringify({ error: { type: status >= 500 ? "api_error" : "invalid_request_error", code: code || "holoio_error", param: "model", message: message || "HoloIO request failed", model: model || null } }), { status, headers: h });
}
async function __holoioFreeFastChat(env, messages, maxTokens) {
  try {
    const stream = await env.AI.run("@cf/qwen/qwen2.5-coder-32b-instruct", {
      messages: [{ role: "system", content: "Answer directly and concisely." }, ...messages.slice(-8)],
      max_tokens: Math.min(512, Math.max(1, Number(maxTokens) || 512)),
      stream: true
    });
    if (!(stream instanceof ReadableStream)) return null;
    return new Response(openAIStream(stream, null), { status: 200, headers: {
      "content-type": "text/event-stream; charset=utf-8",
      "cache-control": "no-cache",
      "X-Aichat-Resolved-Model": "@cf/qwen/qwen2.5-coder-32b-instruct",
      "X-Holoio-Helper": "holoio-chat (Qwen2.5 Coder 32B)",
      "X-Aichat-Rail": "free",
      "access-control-allow-origin": "*",
      "access-control-expose-headers": "X-Aichat-Resolved-Model,X-Holoio-Helper,X-Aichat-Rail"
    } });
  } catch (e) { return null; }
}
function __holoioLooksLikeTask(raw) {
  if (!raw || typeof raw !== "object") return false;
  if (typeof raw.task === "string" && raw.task.trim()) return true;
  if (typeof raw.src_hex === "string" && raw.src_hex.trim()) return true;
  const msgs = Array.isArray(raw.messages) ? raw.messages : (Array.isArray(raw.input) ? raw.input : []);
  let text = "";
  for (let i = msgs.length - 1; i >= 0; i--) {
    const m = msgs[i];
    if (!m || typeof m !== "object") continue;
    if (m.role && m.role !== "user") continue;
    const c = m.content;
    if (typeof c === "string") { text = c; break; }
    if (Array.isArray(c)) { text = c.map((p) => (p && typeof p === "object" && typeof p.text === "string") ? p.text : "").join(""); if (text) break; }
    if (c && typeof c === "object" && typeof c.text === "string") { text = c.text; break; }
  }
  if (!text && typeof raw.prompt === "string") text = raw.prompt;
  const t = String(text || "").trim();
  if (t.startsWith("{")) {
    try { const j = JSON.parse(t); if (j && (typeof j.task === "string" || typeof j.src_hex === "string")) return true; } catch (e) {}
  }
  if (/^[a-z0-9_]+\s+[0-9a-fA-F]+$/.test(t)) return true;
  return false;
}
async function __holoioChatIntercept(request, env, ctx) {
  const u = new URL(request.url);
  const route = u.pathname;
  const routes = new Set(["/v1/chat/completions", "/chat/completions", "/openrouter/v1/chat/completions", "/api/v1/chat/completions", "/v1/messages", "/messages", "/api/chat", "/v1/responses"]);
  if (!routes.has(route)) return null;
  let raw;
  try { raw = await request.clone().json(); } catch (e) { return null; }
  if (!raw || typeof raw !== "object") return null;
  const requested = String(raw.model || "").trim();
  if (!requested) return null;
  let man;
  try { man = await __holoioGetManifest(); } catch (e) { return null; }
  const entries = (man && Array.isArray(man.data)) ? man.data : [];
  const low = requested.toLowerCase();
  const __isAuto = ["holoio","holoio-auto","holoio/default","auto","aichat/auto","openrouter/auto","auto:fast","auto:cheap"].includes(low);
  const __chatEntries = entries.filter((e) => e && (e.domain === "chat" || /\/v1\/chat\/completions\/?$/.test(String(e.endpoint || ""))));
  const __specEntries = entries.filter((e) => e && (/^specialist:/.test(String(e.domain || "")) || /\/specialist\/?$/.test(String(e.endpoint || ""))));
  let entry = null;
  if (__isAuto) {
    const __srcMsgs = Array.isArray(raw.messages) ? raw.messages : (Array.isArray(raw.input) ? raw.input : []);
    let __lastText = "";
    for (let i = __srcMsgs.length - 1; i >= 0; i--) {
      const m = __srcMsgs[i]; if (!m || (m.role && m.role !== "user")) continue;
      let c = m.content;
      if (Array.isArray(c)) c = c.map((p) => (p && typeof p.text === "string") ? p.text : "").join(" ");
      if (typeof c === "string" && c.trim()) { __lastText = c.trim(); break; }
    }
    let __useSpec = false;
    if (__specEntries.length && __lastText) {
      try {
        const __rurl = String(__specEntries[0].endpoint || "").replace(/\/specialist\/?$/, "/route");
        if (/\/route$/.test(__rurl)) {
          const __rr = await fetch(__rurl, { method: "POST", headers: { "Content-Type": "application/json", Accept: "application/json", "User-Agent": "aichat-edge-compat+holoio/arrow/1" }, body: JSON.stringify({ prompt: __lastText }), signal: AbortSignal.timeout(2500) });
          if (__rr.ok) {
            const __rj = await __rr.json().catch(() => null);
            const __th = (__rj && __rj.two_hop) || {};
            const __margin = Number(__th.margin);
            if (__rj && __rj.chosen) {
              const __ap = { chosen: __rj.chosen, margin: Number.isFinite(__margin) ? __margin : 0, candidates: __th.candidates || [__rj.chosen], gated: Array.isArray(__rj.gated) ? __rj.gated : [], gks: __rj.gks === true, method: __rj.method || "arrow+genknowsub+trust+two-hop", specialist_used: false };
              raw.__autoArrow = __ap;
              if (__ap.margin >= 0.35 && !(low === "auto:fast" || low === "auto:cheap")) {
                __useSpec = true; raw.__autoSpecialist = true; __ap.specialist_used = true;
                const __cm = __specEntries.filter((e) => String(e.domain || "") === "specialist:" + __ap.chosen || String(e.id || "").endsWith("/" + __ap.chosen));
                entry = __cm.find((e) => /qwen4/i.test(String(e.id || "") + " " + String(e.model || ""))) || __cm[0] || __specEntries[0];
              }
            }
          }
        }
      } catch (e) {}
    }
    if (__useSpec) {
      if (!entry) entry = __specEntries[0];
    } else if (__chatEntries.length) {
      let __pick = null;
      if (low === "auto:fast") {
        __pick = __chatEntries.find((e) => /3\.5/i.test(String(e.id || "") + " " + String(e.model || ""))) || __chatEntries[0];
      } else if (low === "auto:cheap") {
        __pick = __chatEntries.find((e) => /qwen4/i.test(String(e.id || "") + " " + String(e.model || ""))) || __chatEntries[__chatEntries.length - 1];
      } else {
        const __complex = __lastText.length > 80 || /\b(code|python|javascript|function|script|bug|debug|math|reason|explain|prove|algorithm|sql|json|class|api)\b/i.test(__lastText);
        __pick = (__complex ? __chatEntries.find((e) => /qwen4/i.test(String(e.id || "") + " " + String(e.model || ""))) : __chatEntries.find((e) => /3\.5/i.test(String(e.id || "") + " " + String(e.model || "")))) || __chatEntries[0];
      }
      entry = __pick;
      raw.__autoGraphChat = true;
    }
  }
  if (!entry) entry = entries.find((e) => e && (String(e.id || "").toLowerCase() === low || String(e.holoio_id || "").toLowerCase() === low));
  if (!entry) return null;
  const __chatRoutes = new Set(["/v1/chat/completions", "/chat/completions", "/openrouter/v1/chat/completions", "/api/v1/chat/completions"]);
  if (!__holoioLooksLikeTask(raw)) {
    if (__chatRoutes.has(route)) {
      let __hSess = { present: false, ok: false };
      try { __hSess = await checkHolosolSession(request, null, env); } catch (e) { __hSess = { present: false, ok: false }; }
      if (__hSess && __hSess.unavailable) return unavailable();
      if (!__hSess || !__hSess.ok) {
        return __holoioChatError(route, 402, "payment_required", (__hSess && __hSess.present && __hSess.error) || "Prepaid key required: 2 credits per reply. Add credits in Account & credits.", requested);
      }
      const __isGraphChat = Boolean(entry.domain === "chat" || /\/v1\/chat\/completions\/?$/.test(String(entry.endpoint || "")));
      if (__isGraphChat) {
        const __gModel = String(entry.id || requested);
        const __gEnd = String(entry.endpoint || "");
        const __gMsgs = [];
        const __gSrc = Array.isArray(raw.messages) ? raw.messages : (Array.isArray(raw.input) ? raw.input : []);
        for (const m of __gSrc) {
          if (!m || typeof m !== "object") continue;
          let c = m.content;
          if (Array.isArray(c)) c = c.map((p) => (p && typeof p === "object" && typeof p.text === "string") ? p.text : (p && p.type === "image_url" ? "[image]" : "")).join(" ").trim();
          if (typeof c !== "string" || !c.trim()) continue;
          __gMsgs.push({ role: (m.role === "assistant" || m.role === "system") ? m.role : "user", content: c });
        }
        if (!__gMsgs.length) return __holoioChatError(route, 400, "messages_required", "messages required", __gModel);
        let __gJson = null, __gErr = "";
        try {
          const __gBody = { model: __gModel, messages: __gMsgs.slice(-10), max_tokens: Math.min(768, Math.max(32, Number(raw.max_tokens) || 512)), temperature: raw.temperature === undefined ? 0.4 : raw.temperature, stream: false };
          if (raw.chat_template_kwargs && typeof raw.chat_template_kwargs === "object") __gBody.chat_template_kwargs = raw.chat_template_kwargs;
          else __gBody.chat_template_kwargs = { enable_thinking: false };
          const __gResp = await fetch(__gEnd, { method: "POST", headers: { "Content-Type": "application/json", "Accept": "application/json", "User-Agent": "aichat-edge-compat+holoio-chat/2" }, body: JSON.stringify(__gBody), signal: AbortSignal.timeout(45000) });
          const __gTxt = await __gResp.text();
          try { __gJson = __gTxt ? JSON.parse(__gTxt) : null; } catch (e) { __gJson = { raw: __gTxt.slice(0, 400) }; }
          if (!__gResp.ok) {
            const __ge = __gJson && __gJson.error;
            __gErr = (__ge && (__ge.message || __ge)) || (__gJson && (__gJson.detail || __gJson.raw)) || ("upstream " + __gResp.status);
          }
        } catch (e) { __gErr = String(e && e.message || e); }
        if (!__gJson || __gErr) return __holoioChatError(route, 502, "graph_chat_upstream_error", "Graph chat model unavailable: " + __gErr, __gModel);
        const __gMsg = (__gJson.choices && __gJson.choices[0] && __gJson.choices[0].message) || {};
        let __gContent = String(__gMsg.content || "");
        if (!__gContent && __gMsg.reasoning_content) __gContent = String(__gMsg.reasoning_content);
        if (!__gContent && typeof __gJson.output_text === "string") __gContent = __gJson.output_text;
        if (!__gContent.trim()) return __holoioChatError(route, 502, "graph_chat_empty", "Graph chat model returned empty content", __gModel);
        const __gArrow = raw.__autoArrow || null;
        const __gRouteMethod = __gArrow ? ("arrow-graph-chat" + (low === "auto:fast" ? ":fast" : (low === "auto:cheap" ? ":cheap" : ""))) : "graph-chat";
        const __gLayers = (raw.__autoGraphChat ? "registry,arrow-router," : "registry,") + "graph-chat,model=" + __gModel + ",holosol-prepaid-key,paid-obligation,20%-burn";
        const __gArrowHdr = __gArrow ? { "X-Holoio-Arrow-Chosen": String(__gArrow.chosen), "X-Holoio-Arrow-Margin": String(__gArrow.margin), "X-Holoio-Arrow-Gks": String(__gArrow.gks), "X-Holoio-Arrow-Candidates": (__gArrow.candidates || []).join("|"), "X-Holoio-Arrow-Gated": (__gArrow.gated || []).join("|") } : {};
        const __gHdrs = new Headers(Object.assign({ "content-type": "text/event-stream; charset=utf-8", "cache-control": "no-cache", "X-Aichat-Resolved-Model": __gModel, "X-Holoio-Helper": __gModel, "X-Holoio-Specialists": "none", "X-Holoio-Layers": __gLayers, "X-Holoio-Route-Method": __gRouteMethod, "X-Holoio-Route-Chosen": __gModel, "X-Holoio-Value-Add": (raw.__autoGraphChat ? "arrow-routed,specialist-gated-by-confidence," : "") + "registry-discovery,no-outside-fallback,server-side-credits,paid-obligation,20%-burn" }, __gArrowHdr, { "access-control-allow-origin": "*", "access-control-expose-headers": "X-Aichat-Resolved-Model,X-Holoio-Helper,X-Holoio-Specialists,X-Holoio-Layers,X-Holoio-Route-Method,X-Holoio-Route-Chosen,X-Holoio-Arrow-Chosen,X-Holoio-Arrow-Margin,X-Holoio-Arrow-Gks,X-Holoio-Arrow-Candidates,X-Holoio-Arrow-Gated,X-Holoio-Value-Add,X-Holoio-Price-Micro-USD,X-Holoio-Price-Credits,X-Holoio-Price-Mode,X-Aichat-Rail,X-Holosol-Credits-Remaining" }));
        let __gPricing = null;
        try { const __pj = await __holoioGetPricing(); const __pm = __pj && __pj.models ? __pj.models[__gModel] : null; if (__pm) { __gPricing = { mode: __pj.mode, effective_price_micro_usd: __pm.effective_price_micro_usd, credits_equiv: __pm.credits_equiv, surges_bps: __pm.surges_bps, charged_credits: null, billing: "scoped_bonding_curve_charge" }; } } catch (e) {}
        if (!__gPricing) return __holoioChatError(route, 503, "pricing_unavailable", "Live pricing quote unavailable; retry.", __gModel);
        const __gCost = __holoioChatChargeCredits(__gPricing);
        let __gCharged = null;
        try {
          const __gHk = extractHolosolSessionToken(request, null);
          const __gCres = await env.HOLOSOL_BILLING.consume(__gHk.token, false, __gCost);
          if (__gCres.valid && __gCres.charged > 0) {
            const __gChargedCredits = Number(__gCres.charged);
            if (__gPricing) { __gPricing.charged_credits = __gChargedCredits; __gPricing.billing = "scoped_bonding_curve_charge"; __gPricing.charge_rule = "half_up_nearest_whole_credit_from_micro_usd"; }
            await __holoRecordPaidCall(Number((__gChargedCredits * 50 / 1000000).toFixed(8)), __gModel, "aichat edge", "stacc", "prepay_credits");
            __gHdrs.set("X-Aichat-Rail", "holosol_prepaid_key");
            __gHdrs.set("X-Holosol-Credits-Charged", String(__gChargedCredits));
            if (__gPricing) { __gHdrs.set("X-Holoio-Price-Micro-USD", String(__gPricing.effective_price_micro_usd)); __gHdrs.set("X-Holoio-Price-Credits", String(__gPricing.credits_equiv)); __gHdrs.set("X-Holoio-Price-Mode", "scoped_bonding_curve"); __gHdrs.set("X-Holoio-Price-Charged-Credits", String(__gChargedCredits)); }
            if (__gCres.remaining !== undefined) __gHdrs.set("X-Holosol-Credits-Remaining", String(__gCres.remaining));
            __gCharged = __gHdrs;
          }
        } catch (e) {}
        if (!__gCharged) return __holoioChatError(route, 402, "insufficient_balance", "Check your key balance at /api/v1/key.", __gModel);
        const __gNow = Math.floor(Date.now() / 1000);
        const __gId = "chatcmpl-" + crypto.randomUUID().replace(/-/g, "").slice(0, 24);
        const __gPromptChars = __gMsgs.reduce((n, m) => n + String(m.content || "").length, 0);
        const __gIn = Math.max(1, Math.ceil(__gPromptChars / 4)), __gOut = Math.max(1, Math.ceil(__gContent.length / 4));
        const __gUsage = { prompt_tokens: __gIn, completion_tokens: __gOut, total_tokens: __gIn + __gOut };
        const __gHolo = { source: "holoio", pricing: __gPricing, model: __gModel, specialists: [], route: { chosen: __gModel, method: __gRouteMethod, arrow: __gArrow }, arrow: __gArrow, layers: __gLayers.split(","), value_add: { arrow_routed: Boolean(__gArrow), auto_routed: Boolean(raw.__autoGraphChat), specialist_gated_by_confidence: Boolean(__gArrow && !__gArrow.specialist_used), registry_discovery: true, no_outside_fallback: true, server_side_credits: true, paid_obligation: true, burn_share: "20%" }, canonical: false, self_run: true, verification: { status: "unverified", ref: null } };
        if (raw.stream === true) {
          const __gChunk = { id: __gId, object: "chat.completion.chunk", created: __gNow, model: __gModel, choices: [{ index: 0, delta: { role: "assistant", content: __gContent }, finish_reason: "stop" }], usage: __gUsage, holoio: __gHolo };
          return await __holoSignResponse(new Response("data: " + JSON.stringify(__gChunk) + "\n\ndata: [DONE]\n\n", { status: 200, headers: __gCharged }), env);
        }
        __gCharged.set("content-type", "application/json; charset=utf-8");
        return await __holoSignResponse(new Response(JSON.stringify({ id: __gId, object: "chat.completion", created: __gNow, model: __gModel, choices: [{ index: 0, message: { role: "assistant", content: __gContent }, finish_reason: "stop" }], usage: __gUsage, holoio: __gHolo }), { status: 200, headers: __gCharged }), env);
      }
      const __isSpecialist = Boolean(/^specialist:/.test(String(entry.domain || "")) || /\/specialist\/?$/.test(String(entry.endpoint || "")));
      if (__isSpecialist) {
        const __sModel = String(entry.id || requested);
        const __sCat = String(entry.domain || "").split(":").slice(1).join(":") || String(entry.category || "");
        const __sBase = String(entry.model || "");
        const __sEnd = String(entry.endpoint || "");
        const __sSrc = Array.isArray(raw.messages) ? raw.messages : (Array.isArray(raw.input) ? raw.input : []);
        let __sPrompt = "";
        for (let i = __sSrc.length - 1; i >= 0; i--) {
          const m = __sSrc[i]; if (!m || (m.role && m.role !== "user")) continue;
          let c = m.content;
          if (Array.isArray(c)) c = c.map((p) => (p && typeof p.text === "string") ? p.text : "").join(" ");
          if (typeof c === "string" && c.trim()) { __sPrompt = c.trim(); break; }
        }
        if (!__sPrompt) return __holoioChatError(route, 400, "prompt_required", "prompt required", __sModel);
        let __sJson = null, __sErr = "";
        try {
          const __sAutoCat = raw.__autoSpecialist && raw.__autoArrow && raw.__autoArrow.chosen ? String(raw.__autoArrow.chosen) : "";
          const __sBody = { specialist: __sAutoCat || __sCat || "auto", prompt: __sPrompt, max_new_tokens: Math.min(64, Math.max(16, Number(raw.max_tokens) || 64)) };
          const __sResp = await fetch(__sEnd, { method: "POST", headers: { "Content-Type": "application/json", "Accept": "application/json", "User-Agent": "aichat-edge-compat+holoio-chat/2" }, body: JSON.stringify(__sBody), signal: AbortSignal.timeout(45000) });
          const __sTxt = await __sResp.text();
          try { __sJson = __sTxt ? JSON.parse(__sTxt) : null; } catch (e) { __sJson = { raw: __sTxt.slice(0, 400) }; }
          if (!__sResp.ok) __sErr = (__sJson && (__sJson.error || __sJson.detail || __sJson.raw)) || ("upstream " + __sResp.status);
        } catch (e) { __sErr = String(e && e.message || e); }
        if (!__sJson || __sErr) return __holoioChatError(route, 502, "specialist_upstream_error", "Graph specialist unavailable: " + __sErr, __sModel);
        const __sContent = String(__sJson.output || __sJson.content || "").trim();
        if (!__sContent) return __holoioChatError(route, 502, "specialist_empty", "Graph specialist returned empty output", __sModel);
        const __sCatOut = String(__sJson.category || __sCat || "");
        const __sSpec = { id: __sModel, category: __sCatOut, base: String(__sJson.base || __sBase || ""), adapter_sha256: __sJson.adapter_sha256 || entry.model_sha || null, endpoint: __sEnd };
        const __sBaseRoute = __sJson.route || { chosen: __sCatOut, method: __sJson.routed_by || (raw.__autoSpecialist ? "arrow-auto" : "explicit-specialist") };
        const __sRoute = (raw.__autoSpecialist && raw.__autoArrow) ? Object.assign({}, __sBaseRoute, { method: raw.__autoArrow.method || "arrow+genknowsub+trust+two-hop", chosen: __sCatOut, two_hop: { candidates: raw.__autoArrow.candidates || [__sCatOut], margin: raw.__autoArrow.margin }, gated: raw.__autoArrow.gated || [], gks: raw.__autoArrow.gks === true, specialist_selected: __sCatOut, note: "Arrow two-hop probe selected category; specialist endpoint served it explicitly" }) : __sBaseRoute;
        const __sRouteMethod = String(__sRoute.method || __sJson.routed_by || (raw.__autoSpecialist ? "arrow-auto" : "explicit-specialist"));
        const __sCands = (__sRoute.two_hop && Array.isArray(__sRoute.two_hop.candidates) && __sRoute.two_hop.candidates.length) ? __sRoute.two_hop.candidates.join("|") : ((Array.isArray(__sRoute.candidates) && __sRoute.candidates.length) ? __sRoute.candidates.join("|") : __sCatOut);
        const __sGated = Array.isArray(__sRoute.gated) ? __sRoute.gated.join("|") : "";
        const __sMor = __sRoute.two_hop && Number.isFinite(Number(__sRoute.two_hop.margin)) ? String(__sRoute.two_hop.margin) : "";
        const __sHdrs = new Headers({ "content-type": "text/event-stream; charset=utf-8", "cache-control": "no-cache", "X-Aichat-Resolved-Model": __sModel, "X-Holoio-Helper": "specialist:" + __sCatOut + " (" + __sSpec.base + ")", "X-Holoio-Specialists": __sCatOut, "X-Holoio-Layers": "registry,arrow-router,arrow-route,specialist=" + __sCatOut + ",holosol-prepaid-key,paid-obligation,20%-burn", "X-Holoio-Route-Chosen": __sCatOut, "X-Holoio-Route-Method": __sRouteMethod, "X-Holoio-Route-Candidates": __sCands, "X-Holoio-Route-Gated": __sGated, "X-Holoio-Arrow-Chosen": __sCatOut, "X-Holoio-Arrow-Margin": __sMor, "X-Holoio-Arrow-Gks": String(__sRoute.gks === true), "X-Holoio-Arrow-Candidates": __sCands, "X-Holoio-Arrow-Gated": __sGated, "X-Holoio-Value-Add": "arrow-routing,gated-unverified,two-hop-bucket,server-side-credits,paid-obligation,20%-burn", "access-control-allow-origin": "*", "access-control-expose-headers": "X-Aichat-Resolved-Model,X-Holoio-Helper,X-Holoio-Specialists,X-Holoio-Layers,X-Holoio-Route-Chosen,X-Holoio-Route-Method,X-Holoio-Route-Candidates,X-Holoio-Route-Gated,X-Holoio-Arrow-Chosen,X-Holoio-Arrow-Margin,X-Holoio-Arrow-Gks,X-Holoio-Arrow-Candidates,X-Holoio-Arrow-Gated,X-Holoio-Value-Add,X-Holoio-Price-Micro-USD,X-Holoio-Price-Credits,X-Holoio-Price-Mode,X-Aichat-Rail,X-Holosol-Credits-Remaining" });
        let __sPricing = null;
        try { const __pj = await __holoioGetPricing(); const __pm = __pj && __pj.models ? __pj.models[__sModel] : null; if (__pm) { __sPricing = { mode: __pj.mode, effective_price_micro_usd: __pm.effective_price_micro_usd, credits_equiv: __pm.credits_equiv, surges_bps: __pm.surges_bps, charged_credits: null, billing: "scoped_bonding_curve_charge" }; } } catch (e) {}
        if (!__sPricing) return __holoioChatError(route, 503, "pricing_unavailable", "Live pricing quote unavailable; retry.", __sModel);
        const __sCost = __holoioChatChargeCredits(__sPricing);
        let __sCharged = null;
        try {
          const __sHk = extractHolosolSessionToken(request, null);
          const __sCres = await env.HOLOSOL_BILLING.consume(__sHk.token, false, __sCost);
          if (__sCres.valid && __sCres.charged > 0) {
            const __sChargedCredits = Number(__sCres.charged);
            if (__sPricing) { __sPricing.charged_credits = __sChargedCredits; __sPricing.billing = "scoped_bonding_curve_charge"; __sPricing.charge_rule = "half_up_nearest_whole_credit_from_micro_usd"; }
            await __holoRecordPaidCall(Number((__sChargedCredits * 50 / 1000000).toFixed(8)), __sModel, "serve-b", "stacc", "prepay_credits");
            __sHdrs.set("X-Aichat-Rail", "holosol_prepaid_key");
            __sHdrs.set("X-Holosol-Credits-Charged", String(__sChargedCredits));
            if (__sPricing) { __sHdrs.set("X-Holoio-Price-Micro-USD", String(__sPricing.effective_price_micro_usd)); __sHdrs.set("X-Holoio-Price-Credits", String(__sPricing.credits_equiv)); __sHdrs.set("X-Holoio-Price-Mode", "scoped_bonding_curve"); __sHdrs.set("X-Holoio-Price-Charged-Credits", String(__sChargedCredits)); }
            if (__sCres.remaining !== undefined) __sHdrs.set("X-Holosol-Credits-Remaining", String(__sCres.remaining));
            __sCharged = __sHdrs;
          }
        } catch (e) {}
        if (!__sCharged) return __holoioChatError(route, 402, "insufficient_balance", "Check your key balance at /api/v1/key.", __sModel);
        const __sNow = Math.floor(Date.now() / 1000), __sId = "chatcmpl-" + crypto.randomUUID().replace(/-/g, "").slice(0, 24);
        const __sHolo = { source: "holoio", pricing: __sPricing, model: __sModel, specialists: [__sSpec], route: __sRoute, arrow: __sRoute, layers: ["registry", "arrow-router", "arrow-route", "specialist=" + __sCatOut, "holosol-prepaid-key", "paid-obligation", "20%-burn"], value_add: { arrow_routed: true, auto_routed: Boolean(raw.__autoSpecialist), arrow_routing: true, gated_unverified: Array.isArray(__sRoute.gated) ? __sRoute.gated : [], two_hop_candidates: (__sRoute.two_hop && __sRoute.two_hop.candidates) || __sRoute.candidates || [__sCatOut], gks: __sRoute.gks === true, credit_cost: 2, paid_obligation: true, burn_share: "20%" }, canonical: false, self_run: true, verification: { status: "unverified", ref: null } };
        const __sUsage = { prompt_tokens: Math.max(1, Math.ceil(__sPrompt.length / 4)), completion_tokens: Math.max(1, Math.ceil(__sContent.length / 4)) }; __sUsage.total_tokens = __sUsage.prompt_tokens + __sUsage.completion_tokens;
        if (raw.stream === true) {
          const __sChunk = { id: __sId, object: "chat.completion.chunk", created: __sNow, model: __sModel, choices: [{ index: 0, delta: { role: "assistant", content: __sContent }, finish_reason: "stop" }], usage: __sUsage, holoio: __sHolo };
          return await __holoSignResponse(new Response("data: " + JSON.stringify(__sChunk) + "\n\ndata: [DONE]\n\n", { status: 200, headers: __sCharged }), env);
        }
        __sCharged.set("content-type", "application/json; charset=utf-8");
        return await __holoSignResponse(new Response(JSON.stringify({ id: __sId, object: "chat.completion", created: __sNow, model: __sModel, choices: [{ index: 0, message: { role: "assistant", content: __sContent }, finish_reason: "stop" }], usage: __sUsage, holoio: __sHolo }), { status: 200, headers: __sCharged }), env);
      }
      const __helperId = String(entry.holoio_id || entry.id || requested);
      const __isHelper = Boolean(entry.helper || /helper/.test(String(entry.domain || "")) || String(entry.model || "").indexOf("cloudflare/") === 0 || String(entry.id || "").indexOf("cloudflare/") === 0);
      const __providerModel = String(entry.model || (String(entry.id || "").indexOf("cloudflare/") === 0 ? entry.id : "")).replace(/^cloudflare\//, "");
      if (!__isHelper || !__providerModel || !env?.AI) {
        return __holoioChatError(route, 422, "no_holoio_chat_model", "Model is not a graph-listed chat helper. Send task hex or JSON {task, src_hex}. No hidden fallback is used.", requested);
      }
      const __rawMsgs = Array.isArray(raw.messages) ? raw.messages : [];
      let __vText = "", __vImages = [];
      for (let __vi = __rawMsgs.length - 1; __vi >= 0; __vi--) {
        const __mm = __rawMsgs[__vi];
        if (!__mm || __mm.role !== "user" || !Array.isArray(__mm.content)) continue;
        const __imgs = __mm.content.filter((p) => p && (p.type === "image_url" || p.type === "image")).map((p) => (p.image_url && p.image_url.url) || p.url || p.data || "").filter(Boolean);
        if (__imgs.length) { __vImages = __imgs; __vText = __mm.content.map((p) => (p && typeof p.text === "string") ? p.text : "").join(" ").trim(); break; }
      }
      const __consume = async (headers) => {
        try {
          const hk = extractHolosolSessionToken(request, null);
          const cres = await env.HOLOSOL_BILLING.consume(hk.token, false);
          if (!cres.valid || cres.charged !== 2) return null;
          await __holoRecordPaidCall(0.0001, __helperId, "aichat edge", "stacc", "prepay_credits");
          headers.set("X-Aichat-Rail", "holosol_prepaid_key");
          headers.set("X-Holosol-Credits-Charged", "2");
          if (cres.remaining !== undefined) headers.set("X-Holosol-Credits-Remaining", String(cres.remaining));
          headers.set("X-Holoio-Helper", __helperId + " (" + __providerModel + ")");
          return headers;
        } catch (e) { return null; }
      };
      if (__vImages.length) {
        let out = "", err = "";
        try {
          const vr = await env.AI.run(__providerModel, { messages: [{ role: "user", content: [{ type: "text", text: __vText || "Describe this image." }, { type: "image_url", image_url: { url: __vImages[0] } }] }], max_tokens: 512 });
          out = typeof vr === "string" ? vr : (vr && (vr.response || vr.description || vr.text || (vr.choices && vr.choices[0] && vr.choices[0].message && vr.choices[0].message.content))) || "";
          if (!out && vr) out = JSON.stringify(vr).slice(0, 200);
        } catch (e) { err = String(e && e.message || e); }
        if (!out.trim()) return __holoioChatError(route, 503, "helper_unavailable", "Graph helper unavailable: " + (err || "empty response"), __helperId);
        const chunk = { id: "chatcmpl-" + crypto.randomUUID(), object: "chat.completion.chunk", created: Math.floor(Date.now() / 1000), model: __providerModel, choices: [{ index: 0, delta: { role: "assistant", content: out.trim() }, finish_reason: "stop" }] };
        const body = "data: " + JSON.stringify(chunk) + "\n\ndata: [DONE]\n\n";
        const hdrs = new Headers({ "content-type": "text/event-stream; charset=utf-8", "cache-control": "no-cache", "X-Aichat-Resolved-Model": __providerModel, "access-control-allow-origin": "*", "access-control-expose-headers": "X-Aichat-Resolved-Model,X-Holoio-Helper,X-Aichat-Rail,X-Holosol-Credits-Remaining" });
        const charged = await __consume(hdrs);
        if (!charged) return __holoioChatError(route, 402, "insufficient_balance", "Check your key balance at /api/v1/key.", __helperId);
        return new Response(body, { status: 200, headers: charged });
      }
      const qMsgs = [];
      for (const m of __rawMsgs) {
        if (!m || typeof m !== "object") continue;
        let c = m.content;
        if (Array.isArray(c)) c = c.map((x) => (x && typeof x === "object" && typeof x.text === "string") ? x.text : "").join(" ").trim();
        if (typeof c !== "string" || !c.trim()) continue;
        qMsgs.push({ role: m.role === "assistant" ? "assistant" : "user", content: c });
      }
      try {
        const stream = await env.AI.run(__providerModel, { messages: [{ role: "system", content: "Answer directly and concisely." }, ...qMsgs.slice(-8)], max_tokens: Math.min(512, Math.max(1, Number(raw.max_tokens) || 512)), stream: true });
        if (!(stream instanceof ReadableStream)) return __holoioChatError(route, 503, "helper_unavailable", "Graph helper returned no stream.", __helperId);
        const hdrs = new Headers({ "content-type": "text/event-stream; charset=utf-8", "cache-control": "no-cache", "X-Aichat-Resolved-Model": __providerModel, "access-control-allow-origin": "*", "access-control-expose-headers": "X-Aichat-Resolved-Model,X-Holoio-Helper,X-Aichat-Rail,X-Holosol-Credits-Remaining" });
        const charged = await __consume(hdrs);
        if (!charged) { stream.cancel().catch(() => {}); return __holoioChatError(route, 402, "insufficient_balance", "Check your key balance at /api/v1/key.", __helperId); }
        return new Response(openAIStream(stream, null), { status: 200, headers: charged });
      } catch (e) {
        return __holoioChatError(route, 503, "helper_unavailable", "Graph helper unavailable: " + String(e && e.message || e), __helperId);
      }
    }
    return null;
  }
  const __holoModelId = String(entry.id || requested);
  // Payment / auth gate: valid Holosol prepaid key, x402 payment, or fresh micro-PoW.
  let payRail = "free_pow", sess = null, x402 = null, powProof = "";
  try { sess = await checkHolosolSession(request, null, env); } catch (e) { sess = { present: false, ok: false }; }
  if (sess && sess.unavailable) return unavailable();
  const __holo402 = async (msg) => {
    try {
      const liveState = await getLiveFeedbackState(request, ctx, true);
      const { b64, body } = buildX402PaymentRequiredBody(route, null, liveState, __holoModelId, msg || null);
      const gh = __holoioChatHeaders({ "PAYMENT-REQUIRED": b64 });
      gh.delete("WWW-Authenticate"); gh.delete("PAYMENT-RESPONSE");
      return new Response(JSON.stringify(body), { status: 402, headers: gh });
    } catch (e) {
      try {
        const r = await unpaidFallback402Response(request, route, ctx, {}, env);
        if (r && r.status === 402) return r;
      } catch (e2) {}
      return __holoioChatError(route, 402, "payment_required", msg || "Payment required. Send a Holosol key, x402 payment, or fresh micro-PoW proof.", __holoModelId);
    }
  };
  if (sess && sess.present && !sess.ok) {
    await recordFunnel(env, request, { "prepaidKey.authAttempts": 1, "prepaidKey.rejected_402": 1, "x402.challenged_402": 1 });
    return await __holo402(sess.error);
  }
  if (sess && sess.ok) {
    payRail = "holosol_key";
  } else {
    try { x402 = await settleX402PaymentAtEdge(request, route); } catch (e) { x402 = { present: false }; }
    if (x402 && x402.unavailable) return unavailable();
    if (x402 && x402.present && !x402.ok) {
      await recordFunnel(env, request, { "x402.attempted_payment": 1, "x402.verify_failed": 1, "x402.challenged_402": 1 });
      return await __holo402(x402.error);
    }
    if (x402 && x402.ok) {
      payRail = "x402";
    } else {
      return await __holo402("Prepaid key or x402 payment required: 2 credits per reply.");
    }
  }
  let task = typeof raw.task === "string" ? raw.task.trim() : "";
  let srcHex = typeof raw.src_hex === "string" ? raw.src_hex.trim() : "";
  const msgs = Array.isArray(raw.messages) ? raw.messages : (Array.isArray(raw.input) ? raw.input : []);
  let promptText = "";
  function flattenContent(content) {
    if (typeof content === "string") return content;
    if (Array.isArray(content)) return content.map((part) => {
      if (typeof part === "string") return part;
      if (part && typeof part === "object") return typeof part.text === "string" ? part.text : (typeof part.content === "string" ? part.content : "");
      return "";
    }).join("");
    if (content && typeof content === "object" && typeof content.text === "string") return content.text;
    return "";
  }
  for (let i = msgs.length - 1; i >= 0; i--) {
    const m = msgs[i];
    if (!m || typeof m !== "object") continue;
    if (m.role && m.role !== "user") continue;
    const txt = flattenContent(m.content);
    if (txt) { promptText = txt; break; }
  }
  if (!promptText && typeof raw.input === "string") promptText = raw.input;
  if (!promptText && typeof raw.prompt === "string") promptText = raw.prompt;
  const trimmed = String(promptText || "").trim();
  if ((!task || !srcHex) && trimmed.startsWith("{")) {
    try {
      const j = JSON.parse(trimmed);
      if (j && typeof j === "object") {
        if (!task && typeof j.task === "string") task = j.task.trim();
        if (!srcHex && typeof j.src_hex === "string") srcHex = j.src_hex.trim();
      }
    } catch (e) {}
  }
  if ((!task || !srcHex) && /^[a-z0-9_]+\s+[0-9a-fA-F]+$/.test(trimmed)) {
    const parts = trimmed.split(/\s+/);
    if (!task) task = parts[0];
    if (!srcHex) srcHex = parts[1];
  }
  if (!task) task = "echo";
  if (!srcHex) {
    const bytes = new TextEncoder().encode(String(promptText || ""));
    srcHex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  }
  const modelId = String(entry.id || requested);
  const endpoint = String(entry.endpoint || "/holoio/v2/run");
  const __absEndpoint = /^https?:\/\//.test(endpoint);
  const target = __absEndpoint ? (endpoint + (endpoint.indexOf("?") >= 0 ? "&" : "?") + "task=" + encodeURIComponent(task) + "&src=" + encodeURIComponent(srcHex)) : ("https://rpc.holosol.xyz" + (endpoint.startsWith("/") ? endpoint : "/" + endpoint) + "?task=" + encodeURIComponent(task) + "&src=" + encodeURIComponent(srcHex));
  let up, j, receipt = null, upText = "";
  const __usePost = __absEndpoint && /\/run\/?$/.test(endpoint);
  try {
    up = __usePost ? await fetch(endpoint, {
      method: "POST",
      headers: { "Accept": "application/json", "Content-Type": "application/json", "User-Agent": "aichat-edge-compat+holoio-chat/2" },
      body: JSON.stringify({ model: modelId, task, src_hex: srcHex }),
      signal: AbortSignal.timeout(45000)
    }) : await fetch(target, {
      method: "GET",
      headers: { "Accept": "application/json", "User-Agent": "aichat-edge-compat+holoio-chat/2" },
      signal: AbortSignal.timeout(20000)
    });
    receipt = up.headers.get("x-holo-receipt");
    upText = await up.text();
    try { j = upText ? JSON.parse(upText) : {}; } catch (e) { j = { error: "upstream_non_json", detail: upText.slice(0, 240) }; }
  } catch (e) {
    return __holoioChatError(route, 502, "holoio_upstream_unavailable", String(e && e.message || e), modelId, receipt);
  }
  if (!up.ok) {
    const msg = (j && (j.error || j.detail)) ? String(j.error || j.detail) : ("upstream returned " + up.status);
    return __holoioChatError(route, up.status || 502, "holoio_upstream_error", msg, modelId, receipt);
  }
  if (payRail === "holosol_key") {
    try {
      const hkey = extractHolosolSessionToken(request, null);
      const result = await env.HOLOSOL_BILLING.consume(hkey.token, false);
      if (!result.valid || result.charged !== 2) return __holoioChatError(route, 402, "insufficient_balance", "Check your key balance at /api/v1/key.", modelId, receipt);
      await __holoRecordPaidCall(0.0001, modelId, __usePost ? "serve-pod" : "chi-1/lt-1", "stacc", "prepay_credits");
      sess.trial = result.trial; sess.creditsCharged = String(result.charged); sess.creditsRemaining = String(result.remaining);
    } catch (e) { return unavailable(); }
  }
  const outHex = String(j.output_hex || "");
  let content = "";
  if (outHex) {
    try {
      const bytes = new Uint8Array(outHex.match(/.{2}/g).map((h) => parseInt(h, 16)));
      const dec = new TextDecoder("utf-8", { fatal: false }).decode(bytes);
      let printable = true;
      for (const ch of dec) {
        const code = ch.codePointAt(0);
        if (code < 9 || (code > 13 && code < 32)) { printable = false; break; }
      }
      content = printable && !dec.includes("\ufffd") ? dec : outHex;
    } catch (e) { content = outHex; }
  }
  const holo = {
    source: "holoio", model: modelId, holoio_id: entry.holoio_id || modelId,
    task, endpoint, model_sha: j.model_sha || entry.model_sha || null,
    input_sha: j.input_sha || null, output_sha: j.output_sha || null,
    output_hex: outHex, output_len: outHex.length / 2,
    receipt: receipt, canonical: false, self_run: true,
    verification: { status: "unverified", ref: null }
  };
  const __railHeaders = receipt ? { "X-Holo-Receipt": receipt } : {};
  if (payRail === "holosol_key") {
    __railHeaders["X-Aichat-Rail"] = sess.trial ? "holosol_trial_key" : "holosol_prepaid_key";
    __railHeaders["X-Holosol-Credits-Charged"] = "2";
    if (sess.creditsRemaining) __railHeaders["X-Holosol-Credits-Remaining"] = String(sess.creditsRemaining);
  } else if (payRail === "x402" && x402) {
    __railHeaders["X-Aichat-Rail"] = "x402_usdc";
    if (x402.tx) __railHeaders["X-Aichat-Tx-Hash"] = String(x402.tx);
    if (x402.paymentResponseHeader) __railHeaders["PAYMENT-RESPONSE"] = x402.paymentResponseHeader;
    if (x402.extensionResponsesHeader) __railHeaders["EXTENSION-RESPONSES"] = x402.extensionResponsesHeader;
  } else {
    __railHeaders["X-Aichat-Rail"] = "free";
  }
  const headers = __holoioChatHeaders(__railHeaders);
  if (j.model_sha) headers["X-Holoio-Model-Sha"] = String(j.model_sha);
  if (j.input_sha) headers["X-Holoio-Input-Sha"] = String(j.input_sha);
  if (j.output_sha) headers["X-Holoio-Output-Sha"] = String(j.output_sha);
  const now = Math.floor(Date.now() / 1000);
  const promptForCount = String(promptText || srcHex);
  const inpTok = Math.max(1, Math.ceil(promptForCount.length / 4));
  const outTok = Math.max(1, Math.ceil(content.length / 4));
  if (route === "/v1/messages" || route === "/messages") {
    headers["anthropic-version"] = request.headers.get("anthropic-version") || "2023-06-01";
    return new Response(JSON.stringify({
      id: "msg_" + crypto.randomUUID().replace(/-/g, "").slice(0, 24), type: "message", role: "assistant",
      model: modelId, content: [{ type: "text", text: content }], stop_reason: "end_turn", stop_sequence: null,
      usage: { input_tokens: inpTok, output_tokens: outTok }, holoio: holo
    }), { status: 200, headers });
  }
  if (route === "/api/chat") {
    return new Response(JSON.stringify({
      model: modelId, created_at: new Date().toISOString(), message: { role: "assistant", content }, done: true, holoio: holo
    }), { status: 200, headers });
  }
  if (route === "/v1/responses") {
    return new Response(JSON.stringify({
      id: "resp_" + crypto.randomUUID().replace(/-/g, "").slice(0, 24), object: "response", created_at: now,
      status: "completed", model: modelId,
      output: [{ type: "message", id: "msg_" + crypto.randomUUID().replace(/-/g, "").slice(0, 24), status: "completed", role: "assistant", content: [{ type: "output_text", text: content, annotations: [] }] }],
      usage: { input_tokens: inpTok, output_tokens: outTok, total_tokens: inpTok + outTok }, holoio: holo
    }), { status: 200, headers });
  }
  const id = "chatcmpl-" + crypto.randomUUID().replace(/-/g, "").slice(0, 24);
  const completion = {
    id, object: "chat.completion", created: now, model: modelId,
    choices: [{ index: 0, message: { role: "assistant", content }, finish_reason: "stop" }],
    usage: { prompt_tokens: inpTok, completion_tokens: outTok, total_tokens: inpTok + outTok }, holoio: holo
  };
  if (raw.stream === true) {
    headers["Content-Type"] = "text/event-stream; charset=utf-8";
    const chunk = {
      id, object: "chat.completion.chunk", created: now, model: modelId,
      choices: [{ index: 0, delta: { role: "assistant", content }, finish_reason: "stop" }], holoio: holo
    };
    return new Response("data: " + JSON.stringify(chunk) + "\n\ndata: [DONE]\n\n", { status: 200, headers });
  }
  return new Response(JSON.stringify(completion), { status: 200, headers });
}

var __AICHAT_V2_HTML = "<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\" />\n<meta name=\"viewport\" content=\"width=device-width,initial-scale=1,viewport-fit=cover\" />\n<title>aichat.fyi</title>\n<link rel=\"icon\" type=\"image/svg+xml\" href=\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='9' fill='%230b0d12'/%3E%3Ccircle cx='16' cy='16' r='8' fill='%237c9cff'/%3E%3Ccircle cx='19' cy='13' r='3.2' fill='%2367e8f9'/%3E%3C/svg%3E\" />\n<meta name=\"description\" content=\"Fast, comfortable HoloIO chat. Conversations, streaming, signed receipts, 2 credits per reply.\" />\n<style>\n:root {\n  --bg: #0b0d12;\n  --sidebar: #0e1117;\n  --panel: #121620;\n  --elevated: #171c28;\n  --hover: #1c2231;\n  --border: #232a38;\n  --border-hi: #34405a;\n  --text: #f3f4f6;\n  --muted: #9aa3b5;\n  --dim: #6f7a90;\n  --accent: #7c9cff;\n  --accent-2: #67e8f9;\n  --green: #34d399;\n  --amber: #fbbf24;\n  --red: #fb7185;\n  --radius: 14px;\n  --shadow: 0 18px 50px rgba(0,0,0,0.45);\n  --font: -apple-system, BlinkMacSystemFont, \"Segoe UI\", Roboto, Inter, Helvetica, Arial, sans-serif;\n  --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;\n}\n* { box-sizing: border-box; }\nhtml, body { height: 100%; margin: 0; }\nbody {\n  background: var(--bg); color: var(--text); font-family: var(--font);\n  -webkit-font-smoothing: antialiased; overflow: hidden;\n}\nbutton, input, textarea { font: inherit; color: inherit; }\nbutton { cursor: pointer; }\na { color: var(--accent-2); }\n\n#app { display: flex; height: 100dvh; width: 100%; }\n\n/* Sidebar */\n.sidebar {\n  width: 272px; flex-shrink: 0; background: var(--sidebar);\n  border-right: 1px solid var(--border); display: flex; flex-direction: column;\n  min-height: 0; transition: margin-left 180ms ease; z-index: 30;\n}\n.sidebar.closed { margin-left: -272px; }\n.side-head {\n  display: flex; align-items: center; justify-content: space-between;\n  padding: 14px 12px 10px 16px;\n}\n.brand { display: inline-flex; align-items: center; gap: 9px; font-weight: 700; font-size: 16px; letter-spacing: -0.02em; text-decoration: none; color: var(--text); }\n.brand-orb { width: 20px; height: 20px; border-radius: 7px; background: linear-gradient(135deg, var(--accent), var(--accent-2)); box-shadow: 0 0 16px rgba(124,156,255,0.45); }\n.icon-btn {\n  width: 36px; height: 36px; border-radius: 10px; border: 1px solid transparent;\n  background: transparent; color: var(--muted); display: inline-flex; align-items: center; justify-content: center;\n  transition: background 120ms ease, color 120ms ease, border-color 120ms ease;\n}\n.icon-btn:hover { background: var(--hover); color: var(--text); }\n.icon-btn svg { width: 18px; height: 18px; }\n.new-chat {\n  margin: 4px 12px 10px; height: 44px; border-radius: 12px; border: 1px solid var(--border-hi);\n  background: var(--elevated); color: var(--text); font-weight: 600; font-size: 14px;\n  display: flex; align-items: center; gap: 9px; padding: 0 14px;\n  transition: background 130ms ease, border-color 130ms ease, transform 120ms ease;\n}\n.new-chat:hover { background: var(--hover); border-color: var(--accent); }\n.new-chat:active { transform: scale(0.985); }\n.new-chat svg { width: 17px; height: 17px; color: var(--accent-2); }\n.conv-list { flex: 1; min-height: 0; overflow-y: auto; padding: 4px 8px 12px; }\n.conv-group { margin: 12px 8px 6px; font-size: 11px; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--dim); }\n.conv-item {\n  position: relative; display: flex; align-items: center; border-radius: 10px;\n  margin-bottom: 2px; min-height: 40px;\n}\n.conv-item:hover { background: var(--hover); }\n.conv-item.active { background: var(--elevated); }\n.conv-open {\n  flex: 1; min-width: 0; border: none; background: transparent; text-align: left;\n  padding: 9px 36px 9px 11px; font-size: 13.5px; color: var(--text);\n  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; border-radius: 10px;\n}\n.conv-item:not(.active) .conv-open { color: #c9cfdb; }\n.conv-del {\n  position: absolute; right: 5px; width: 30px; height: 30px; border-radius: 8px;\n  border: none; background: transparent; color: var(--dim); display: inline-flex; align-items: center; justify-content: center;\n  opacity: 0; transition: opacity 120ms ease, background 120ms ease, color 120ms ease;\n}\n.conv-item:hover .conv-del, .conv-del:focus-visible { opacity: 1; }\n.conv-del:hover { background: rgba(251,113,133,0.15); color: var(--red); }\n.conv-del svg { width: 15px; height: 15px; }\n.side-foot { border-top: 1px solid var(--border); padding: 10px 12px 14px; display: flex; flex-direction: column; gap: 8px; }\n.side-account {\n  display: flex; align-items: center; justify-content: space-between; gap: 8px; min-height: 44px;\n  border-radius: 11px; border: 1px solid var(--border); background: var(--panel);\n  padding: 8px 12px; font-size: 13px; color: var(--text); text-align: left;\n}\n.side-account:hover { border-color: var(--border-hi); background: var(--elevated); }\n.side-account small { display: block; color: var(--muted); font-size: 11px; margin-top: 1px; }\n.side-links { display: flex; align-items: center; justify-content: space-between; padding: 0 4px; font-size: 12px; color: var(--dim); }\n.side-links a { color: var(--muted); text-decoration: none; padding: 6px 4px; }\n.side-links a:hover { color: var(--text); }\n\n#scrim { display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.55); z-index: 25; }\n\n/* Main */\n.main { flex: 1; min-width: 0; display: flex; flex-direction: column; position: relative; background: var(--bg); }\n.topbar {\n  height: 56px; flex-shrink: 0; display: flex; align-items: center; gap: 8px;\n  padding: 0 14px; border-bottom: 1px solid rgba(35,42,56,0.65);\n  background: rgba(11,13,18,0.86); backdrop-filter: blur(12px); z-index: 10;\n}\n.topbar-title {\n  flex: 1; min-width: 0; font-size: 14px; font-weight: 600; color: var(--text);\n  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; padding-left: 2px;\n}\n.topbar-actions { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }\n.pill {\n  height: 36px; padding: 0 12px; border-radius: 999px; border: 1px solid var(--border);\n  background: var(--panel); color: var(--text); font-size: 13px; font-weight: 500;\n  display: inline-flex; align-items: center; gap: 6px; max-width: 190px;\n  transition: border-color 120ms ease, background 120ms ease;\n}\n.pill:hover { border-color: var(--border-hi); background: var(--elevated); }\n.pill .label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }\n.pill svg { width: 14px; height: 14px; color: var(--muted); flex-shrink: 0; }\n.pill.credits { color: #c7f9e2; border-color: rgba(52,211,153,0.3); background: rgba(52,211,153,0.08); }\n.pill.credits.paid { color: #dbe4ff; border-color: rgba(124,156,255,0.4); background: rgba(124,156,255,0.12); }\n\n.thread { flex: 1; min-height: 0; overflow-y: auto; padding: 24px 16px 12px; scroll-behavior: smooth; }\n.thread-inner { width: 100%; max-width: 780px; margin: 0 auto; }\n.empty { display: flex; flex-direction: column; align-items: center; justify-content: center; min-height: 56vh; text-align: center; padding: 22px 8px; }\n.empty-orb {\n  width: 54px; height: 54px; border-radius: 18px; margin-bottom: 18px;\n  background: linear-gradient(135deg, var(--accent), var(--accent-2));\n  box-shadow: 0 0 38px rgba(124,156,255,0.38), 0 0 70px rgba(103,232,249,0.16);\n  animation: floaty 5s ease-in-out infinite;\n}\n@keyframes floaty { 0%,100% { transform: translateY(0); } 50% { transform: translateY(-5px); } }\n.empty h1 { margin: 0; font-size: clamp(24px, 4.5vw, 32px); letter-spacing: -0.035em; font-weight: 700; }\n.empty p { margin: 8px 0 0; color: var(--muted); font-size: 14px; }\n.suggestions { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; margin-top: 26px; width: 100%; max-width: 520px; }\n.suggestion {\n  min-height: 54px; border-radius: 14px; border: 1px solid var(--border); background: var(--panel);\n  color: #dbe1ee; font-size: 13.5px; text-align: left; padding: 10px 14px; display: flex; align-items: center; gap: 10px;\n  transition: transform 130ms ease, border-color 130ms ease, background 130ms ease;\n}\n.suggestion:hover { background: var(--elevated); border-color: var(--border-hi); transform: translateY(-1px); }\n.suggestion .dot { width: 8px; height: 8px; border-radius: 99px; flex-shrink: 0; background: var(--accent-2); }\n.suggestion:nth-child(2) .dot { background: var(--accent); }\n.suggestion:nth-child(3) .dot { background: var(--green); }\n.suggestion:nth-child(4) .dot { background: var(--amber); }\n\n.msg { margin-bottom: 22px; animation: msgIn 180ms ease both; }\n@keyframes msgIn { from { opacity: 0; transform: translateY(4px); } to { opacity: 1; transform: none; } }\n.msg-user { display: flex; justify-content: flex-end; }\n.msg-user .bubble {\n  max-width: 86%; background: var(--elevated); border: 1px solid var(--border);\n  border-radius: 18px 18px 4px 18px; padding: 11px 15px; font-size: 15px; line-height: 1.55;\n  white-space: pre-wrap; overflow-wrap: anywhere;\n}\n.msg-atts { display: flex; flex-wrap: wrap; gap: 7px; margin-top: 8px; }\n.msg-att-img { max-width: 180px; max-height: 130px; border-radius: 10px; border: 1px solid var(--border); object-fit: cover; display: block; }\n.msg-att-file { font-size: 12px; color: #cfd6e4; background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 4px 8px; }\n.msg-assistant { display: flex; gap: 12px; align-items: flex-start; }\n.assistant-avatar {\n  width: 28px; height: 28px; border-radius: 10px; flex-shrink: 0; margin-top: 2px;\n  background: linear-gradient(135deg, var(--accent), var(--accent-2));\n  box-shadow: 0 0 16px rgba(124,156,255,0.25);\n}\n.assistant-col { flex: 1; min-width: 0; }\n.assistant-body { font-size: 15px; line-height: 1.65; color: #eef1f7; overflow-wrap: anywhere; }\n.assistant-body.streaming::after {\n  content: \"\"; display: inline-block; width: 7px; height: 15px; margin-left: 4px; vertical-align: -2px;\n  border-radius: 2px; background: var(--accent-2); animation: blink 0.8s steps(2, start) infinite;\n}\n@keyframes blink { to { visibility: hidden; } }\n.assistant-meta { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; margin-top: 9px; }\n.chip {\n  display: inline-flex; align-items: center; gap: 5px; height: 28px; padding: 0 9px; border-radius: 8px;\n  border: 1px solid transparent; background: transparent; color: var(--muted); font-size: 12px;\n  transition: background 120ms ease, color 120ms ease, border-color 120ms ease;\n}\n.chip:hover { background: var(--hover); color: var(--text); }\n.chip svg { width: 14px; height: 14px; }\n.chip.badge { cursor: default; border-color: var(--border); background: var(--panel); padding: 0 8px; font-size: 11.5px; }\n.chip.badge.holo { color: #bfdbfe; border-color: rgba(103,232,249,0.35); background: rgba(103,232,249,0.08); }\n.chip.copied { color: var(--green); }\n.thinking-line { color: var(--muted); font-size: 13px; font-variant-numeric: tabular-nums; }\n\n/* Markdown */\n.md-root { display: flex; flex-direction: column; gap: 10px; min-width: 0; }\n.md-p { margin: 0; }\n.md-h1, .md-h2, .md-h3, .md-h4 { margin: 6px 0 0; font-weight: 650; line-height: 1.3; letter-spacing: -0.015em; }\n.md-h1 { font-size: 1.25em; } .md-h2 { font-size: 1.14em; } .md-h3 { font-size: 1.04em; } .md-h4 { font-size: 0.97em; }\n.md-ul, .md-ol { margin: 0; padding-left: 22px; display: flex; flex-direction: column; gap: 5px; }\n.md-ul li::marker { color: var(--accent-2); }\n.md-ol li::marker { color: var(--accent); }\n.md-code { font-family: var(--mono); font-size: 0.87em; color: #b9f3fd; background: rgba(103,232,249,0.08); border: 1px solid rgba(103,232,249,0.18); padding: 1px 5px; border-radius: 6px; overflow-wrap: anywhere; }\n.md-pre-wrap { width: 100%; border-radius: 12px; overflow: hidden; background: #0a0d14; border: 1px solid var(--border); }\n.md-pre-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 6px 10px; border-bottom: 1px solid var(--border); background: rgba(255,255,255,0.02); font-size: 11.5px; color: var(--muted); }\n.md-pre-lang { font-family: var(--mono); text-transform: lowercase; }\n.md-pre-copy { border: 1px solid var(--border); background: var(--panel); color: var(--muted); border-radius: 7px; padding: 5px 10px; font-size: 11.5px; min-height: 30px; }\n.md-pre-copy:hover { color: var(--text); border-color: var(--border-hi); }\n.md-pre-copy.copied { color: var(--green); border-color: rgba(52,211,153,0.5); }\n.md-pre { margin: 0; padding: 12px 13px; overflow-x: auto; font-family: var(--mono); font-size: 12.5px; line-height: 1.55; color: #e5e7eb; white-space: pre; }\n.md-quote { margin: 0; padding: 6px 12px; border-left: 2.5px solid var(--accent); background: rgba(124,156,255,0.06); border-radius: 0 8px 8px 0; color: #d1d5db; }\n.md-link { color: var(--accent-2); text-decoration: none; border-bottom: 1px solid rgba(103,232,249,0.35); }\n.md-link:hover { border-color: var(--accent-2); }\n.md-hr { border: none; border-top: 1px solid var(--border); margin: 4px 0; }\n\n/* Composer */\n.composer-wrap { flex-shrink: 0; padding: 6px 16px calc(12px + env(safe-area-inset-bottom, 0px)); }\n.composer-inner { width: 100%; max-width: 780px; margin: 0 auto; }\n.attach-tray { display: flex; flex-wrap: wrap; gap: 7px; margin-bottom: 8px; }\n.attach-tray:empty { display: none; }\n.att-chip { display: inline-flex; align-items: center; gap: 7px; max-width: 240px; background: var(--elevated); border: 1px solid var(--border-hi); border-radius: 11px; padding: 4px 6px 4px 5px; }\n.att-thumb { width: 34px; height: 34px; border-radius: 7px; object-fit: cover; border: 1px solid var(--border); }\n.att-badge { font-family: var(--mono); font-size: 10px; font-weight: 700; color: var(--accent-2); background: rgba(103,232,249,0.1); border: 1px solid rgba(103,232,249,0.25); border-radius: 6px; padding: 2px 6px; }\n.att-name { font-size: 12px; max-width: 130px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }\n.att-rm { width: 26px; height: 26px; border-radius: 8px; border: none; background: transparent; color: var(--muted); display: inline-flex; align-items: center; justify-content: center; }\n.att-rm:hover { background: rgba(251,113,133,0.15); color: var(--red); }\n.composer {\n  border: 1px solid var(--border-hi); border-radius: 20px; background: var(--panel);\n  padding: 12px 12px 9px 15px; box-shadow: 0 8px 26px rgba(0,0,0,0.28);\n  transition: border-color 140ms ease, box-shadow 140ms ease;\n}\n.composer:focus-within { border-color: rgba(124,156,255,0.75); box-shadow: 0 0 0 3px rgba(124,156,255,0.12), 0 10px 30px rgba(0,0,0,0.32); }\n#prompt { width: 100%; border: none; outline: none; resize: none; background: transparent; color: var(--text); font-size: 15.5px; line-height: 1.5; min-height: 24px; max-height: 168px; padding: 0; }\n#prompt::placeholder { color: var(--dim); }\n.composer-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-top: 8px; }\n.composer-left, .composer-right { display: flex; align-items: center; gap: 7px; min-width: 0; }\n.attach-btn {\n  width: 36px; height: 36px; border-radius: 999px; border: 1px solid var(--border); background: var(--elevated);\n  color: var(--text); display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0;\n}\n.attach-btn:hover { border-color: var(--border-hi); background: var(--hover); }\n.attach-btn svg { width: 17px; height: 17px; }\n.mode-btn {\n  height: 36px; padding: 0 12px; border-radius: 999px; border: 1px solid var(--border); background: transparent;\n  color: var(--muted); font-size: 13px; font-weight: 500; display: inline-flex; align-items: center; gap: 6px; max-width: 170px;\n}\n.mode-btn:hover { color: var(--text); border-color: var(--border-hi); background: var(--elevated); }\n.mode-btn .label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }\n.mode-btn svg { width: 13px; height: 13px; flex-shrink: 0; }\n#status { font-size: 12.5px; color: var(--muted); font-variant-numeric: tabular-nums; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 190px; }\n.send-btn {\n  width: 38px; height: 38px; border-radius: 999px; border: none; flex-shrink: 0;\n  background: var(--text); color: #0b0d12; display: inline-flex; align-items: center; justify-content: center;\n  transition: transform 130ms ease, opacity 130ms ease, background 130ms ease;\n}\n.send-btn:hover { transform: scale(1.05); }\n.send-btn:active { transform: scale(0.94); }\n.send-btn:disabled { opacity: 0.35; cursor: default; transform: none; }\n.send-btn svg { width: 18px; height: 18px; }\n.send-btn.stop { background: var(--elevated); color: var(--text); border: 1px solid var(--border-hi); }\n.send-btn.stop .stop-square { width: 12px; height: 12px; border-radius: 3px; background: var(--text); }\n.hint { text-align: center; color: var(--dim); font-size: 11.5px; margin-top: 8px; min-height: 15px; }\n\n\n.pack-grid { display:grid; grid-template-columns: repeat(5, minmax(0,1fr)); gap:6px; margin:10px 0 10px; }\n.pack-btn { border:1px solid var(--border); background:var(--bg); border-radius:11px; padding:8px 4px; text-align:center; color:var(--text); min-height:54px; }\n.pack-btn.selected { border-color: rgba(124,156,255,0.7); background: rgba(124,156,255,0.12); }\n.pack-btn strong { display:block; font-size:13px; }\n.pack-btn span { display:block; font-size:10px; color:var(--muted); margin-top:2px; }\n.pay-method { display:flex; gap:6px; margin:0 0 8px; }\n.pay-method button { flex:1; height:38px; border-radius:10px; border:1px solid var(--border); background:transparent; color:var(--muted); font-size:12.5px; font-weight:600; }\n.pay-method button.selected { background:var(--elevated); border-color:rgba(124,156,255,0.5); color:var(--text); }\n.topup-copy-btn { border:1px solid var(--border); background:var(--panel); color:var(--muted); border-radius:7px; min-height:34px; padding:0 8px; font-size:11px; flex-shrink:0; }\n.topup-copy-btn:hover { color:var(--text); border-color:var(--border-hi); }\n.acct-details { margin:12px 0 0; border-top:1px solid var(--border); padding-top:8px; }\n.acct-details summary { cursor:pointer; color:var(--muted); font-size:12px; font-weight:600; padding:8px 0; min-height:36px; }\n.addr-row { display:flex; align-items:center; gap:6px; margin-top:6px; font-family:var(--mono); font-size:10.5px; color:var(--muted); word-break:break-all; }\n.addr-row span { flex:1; min-width:0; }\n.claim-row { display:flex; gap:6px; margin:8px 0 6px; }\n.small-select, .small-input { height:40px; border-radius:10px; border:1px solid var(--border-hi); background:var(--bg); color:var(--text); padding:0 9px; font-size:12.5px; min-width:0; }\n.small-select { flex:0 0 108px; }\n.small-input { flex:1; }\n@media (max-width: 480px) { .pack-grid { grid-template-columns: repeat(3, minmax(0,1fr)); } }\n\n\n.conv-search { width: calc(100% - 24px); margin: 0 12px 8px; height: 36px; border-radius: 10px; border: 1px solid var(--border); background: var(--panel); color: var(--text); padding: 0 11px; font-size: 12.5px; outline: none; }\n.conv-search:focus { border-color: var(--accent); }\n.side-tool { margin: 0 12px 8px; height: 36px; border-radius: 10px; border: 1px solid transparent; background: transparent; color: var(--muted); font-size: 12.5px; display: flex; align-items: center; gap: 8px; padding: 0 11px; }\n.side-tool:hover { background: var(--hover); color: var(--text); }\n.side-tool.active { color: #fde68a; border-color: rgba(251,191,36,0.35); background: rgba(251,191,36,0.08); }\n.side-tool svg { width: 15px; height: 15px; }\n.scroll-bottom { position: absolute; left: 50%; transform: translateX(-50%); bottom: 138px; z-index: 12; width: 36px; height: 36px; border-radius: 999px; border: 1px solid var(--border-hi); background: var(--elevated); color: var(--text); display: inline-flex; align-items: center; justify-content: center; box-shadow: var(--shadow); }\n.scroll-bottom[hidden] { display: none; }\n.scroll-bottom:hover { border-color: var(--accent); }\n.mic-btn.listening { color: var(--red); border-color: rgba(251,113,133,0.55); background: rgba(251,113,133,0.12); animation: micPulse 1.1s ease-in-out infinite; }\n@keyframes micPulse { 50% { box-shadow: 0 0 0 5px rgba(251,113,133,0.12); } }\n.temp-badge { display: inline-flex; align-items: center; height: 22px; padding: 0 8px; border-radius: 999px; border: 1px solid rgba(251,191,36,0.35); background: rgba(251,191,36,0.09); color: #fde68a; font-size: 11px; font-weight: 600; margin-left: 6px; }\n.temp-badge[hidden] { display: none; }\n.msg-edit { position: absolute; right: 0; bottom: -26px; }\n.msg-user-wrap { position: relative; display: flex; flex-direction: column; align-items: flex-end; max-width: 86%; }\n.msg-user .bubble { max-width: 100%; }\n.chip.active-up { color: var(--green); }\n.chip.active-down { color: var(--red); }\n.thread { position: relative; }\n\n\n.wallet-grid { display:grid; grid-template-columns: repeat(2, minmax(0,1fr)); gap:6px; }\n.wallet-btn { display:flex; align-items:center; gap:8px; min-height:44px; border-radius:11px; border:1px solid var(--border); background:var(--bg); color:var(--text); padding:6px 9px; text-align:left; font-size:12.5px; font-weight:600; }\n.wallet-btn:hover { border-color: var(--border-hi); background: var(--elevated); }\n.wallet-btn.selected { border-color: rgba(124,156,255,0.7); background: rgba(124,156,255,0.12); }\n.wallet-btn img, .wallet-ico { width:24px; height:24px; border-radius:7px; flex-shrink:0; object-fit:contain; background:var(--elevated); display:inline-flex; align-items:center; justify-content:center; font-size:12px; font-weight:800; color:var(--accent-2); }\n.wallet-btn .wname { flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }\n.wallet-btn .wtag { font-size:9px; font-weight:700; letter-spacing:0.04em; color:var(--muted); border:1px solid var(--border); border-radius:5px; padding:2px 4px; }\n.chain-chips { display:flex; flex-wrap:wrap; gap:6px; margin-top:8px; }\n.chain-chip { height:32px; padding:0 10px; border-radius:999px; border:1px solid var(--border); background:transparent; color:var(--muted); font-size:11.5px; font-weight:600; }\n.chain-chip.selected { color:var(--text); border-color:rgba(124,156,255,0.7); background:rgba(124,156,255,0.12); }\n\n/* Sheets / modals */\n.sheet-wrap { position: fixed; inset: 0; z-index: 60; display: flex; align-items: flex-end; justify-content: center; }\n.sheet-wrap[hidden] { display: none; }\n@media (min-width: 720px) { .sheet-wrap { align-items: center; } }\n.sheet-backdrop { position: absolute; inset: 0; background: rgba(0,0,0,0.6); backdrop-filter: blur(3px); }\n.sheet {\n  position: relative; width: 100%; max-width: 460px; max-height: 84dvh; overflow-y: auto;\n  background: var(--panel); border: 1px solid var(--border-hi); border-radius: 20px 20px 0 0;\n  padding: 16px 14px calc(16px + env(safe-area-inset-bottom, 0px)); box-shadow: var(--shadow);\n  animation: sheetIn 180ms ease both;\n}\n@media (min-width: 720px) { .sheet { border-radius: 20px; padding: 18px 16px 16px; } }\n@keyframes sheetIn { from { opacity: 0; transform: translateY(14px); } to { opacity: 1; transform: none; } }\n.sheet-head { display: flex; align-items: center; justify-content: space-between; padding: 0 4px 8px; }\n.sheet-title { font-size: 16px; font-weight: 700; letter-spacing: -0.01em; }\n.sheet-sub { color: var(--muted); font-size: 12.5px; padding: 0 4px 8px; line-height: 1.45; }\n.sheet-section { margin: 10px 6px 6px; font-size: 11px; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--dim); }\n.opt {\n  width: 100%; display: flex; align-items: center; gap: 11px; text-align: left;\n  border: 1px solid transparent; background: transparent; border-radius: 12px; padding: 10px 11px; min-height: 52px;\n}\n.opt:hover { background: var(--hover); }\n.opt.selected { background: var(--elevated); border-color: rgba(124,156,255,0.45); }\n.opt-icon { width: 32px; height: 32px; border-radius: 10px; background: var(--elevated); color: var(--accent-2); display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; font-size: 14px; font-weight: 700; }\n.opt.selected .opt-icon { background: rgba(124,156,255,0.16); }\n.opt-text { flex: 1; min-width: 0; }\n.opt-title { font-size: 14px; font-weight: 600; color: var(--text); display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }\n.opt-desc { font-size: 12px; color: var(--muted); margin-top: 1px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }\n.opt-check { color: var(--accent-2); font-size: 15px; flex-shrink: 0; }\n.tag { font-size: 10px; font-weight: 700; letter-spacing: 0.04em; text-transform: uppercase; padding: 2px 6px; border-radius: 6px; border: 1px solid rgba(103,232,249,0.3); color: #b9f3fd; background: rgba(103,232,249,0.08); }\n.tag.green { color: #a7f3d0; border-color: rgba(52,211,153,0.3); background: rgba(52,211,153,0.08); }\n.tag.amber { color: #fde68a; border-color: rgba(251,191,36,0.3); background: rgba(251,191,36,0.08); }\n\n.acct-card { border: 1px solid var(--border); background: var(--bg); border-radius: 13px; padding: 12px 13px; margin: 4px; }\n.acct-tier { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 14px; font-weight: 600; }\n.acct-sub { color: var(--muted); font-size: 12.5px; margin-top: 4px; line-height: 1.45; }\n.key-row { display: flex; gap: 8px; margin: 10px 4px 4px; }\n.key-input { flex: 1; min-width: 0; height: 44px; border-radius: 11px; border: 1px solid var(--border-hi); background: var(--bg); padding: 0 12px; color: var(--text); font-size: 13.5px; outline: none; }\n.key-input:focus { border-color: var(--accent); }\n.btn {\n  min-height: 44px; border-radius: 11px; border: 1px solid var(--border-hi); background: var(--elevated);\n  color: var(--text); font-weight: 600; font-size: 13.5px; padding: 0 15px; display: inline-flex; align-items: center; justify-content: center; gap: 7px; text-decoration: none;\n}\n.btn:hover { background: var(--hover); }\n.btn.primary { background: var(--text); color: #0b0d12; border-color: transparent; }\n.btn.primary:hover { opacity: 0.92; background: var(--text); }\n.btn.full { width: 100%; margin: 8px 4px 0; width: calc(100% - 8px); }\n.acct-msg { font-size: 12.5px; margin: 8px 6px 0; min-height: 17px; color: var(--muted); }\n.acct-msg.ok { color: var(--green); }\n.acct-msg.err { color: var(--red); }\n.acct-note { font-size: 11.5px; color: var(--dim); margin: 12px 6px 0; line-height: 1.5; }\n\n.toast {\n  position: fixed; left: 50%; bottom: 22px; transform: translate(-50%, 15px); opacity: 0;\n  background: var(--elevated); border: 1px solid var(--border-hi); color: var(--text);\n  padding: 9px 14px; border-radius: 12px; box-shadow: var(--shadow); z-index: 80;\n  font-size: 13px; display: flex; align-items: center; gap: 10px; pointer-events: none;\n  transition: opacity 150ms ease, transform 150ms ease; max-width: calc(100vw - 28px);\n}\n.toast.show { opacity: 1; transform: translate(-50%, 0); pointer-events: auto; }\n.toast button { border: none; background: transparent; color: var(--accent-2); font-weight: 600; padding: 6px 4px; min-height: 32px; }\n\n:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }\n::-webkit-scrollbar { width: 10px; height: 10px; }\n::-webkit-scrollbar-thumb { background: #232a38; border-radius: 99px; border: 2px solid transparent; background-clip: content-box; }\n::-webkit-scrollbar-track { background: transparent; }\n\n@media (max-width: 860px) {\n  .sidebar { position: fixed; top: 0; left: 0; bottom: 0; margin-left: 0; transform: translateX(-100%); transition: transform 200ms ease; box-shadow: var(--shadow); }\n  .sidebar.open { transform: translateX(0); }\n  #scrim.show { display: block; }\n  .sidebar.closed { margin-left: 0; }\n  .topbar { padding: 0 10px; }\n  .topbar-title { font-size: 13px; }\n  .pill { height: 36px; padding: 0 10px; font-size: 12.5px; max-width: 140px; }\n  .thread { padding: 18px 12px 8px; }\n  .suggestions { grid-template-columns: 1fr; }\n  .composer-wrap { padding: 4px 10px calc(10px + env(safe-area-inset-bottom, 0px)); }\n  #status { max-width: 110px; }\n  .hint { font-size: 11px; }\n  .msg-user .bubble { max-width: 92%; }\n}\n\n@media (max-width: 860px) {\n  .topbar { height: 60px; padding: 0 8px; gap: 4px; }\n  .icon-btn { width: 44px; height: 44px; }\n  .topbar-title { font-size: 14px; padding-left: 0; }\n  .pill { height: 40px; padding: 0 11px; font-size: 13px; max-width: 132px; }\n  .topbar-actions { gap: 5px; }\n  .thread { padding: 16px 12px 8px; }\n  #prompt { font-size: 16px; }\n  .composer { padding: 12px 10px 9px 13px; border-radius: 18px; }\n  .attach-btn { width: 42px; height: 42px; }\n  .mode-btn { height: 42px; padding: 0 11px; }\n  .send-btn { width: 44px; height: 44px; }\n  .chip { height: 36px; padding: 0 10px; }\n  .chip.badge { height: 30px; }\n  .chain-chip { height: 40px; padding: 0 12px; }\n  .pill .label { max-width: 88px; }\n  .hint { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; padding: 0 8px; }\n  .scroll-bottom { bottom: 146px; width: 42px; height: 42px; }\n  .sheet { max-height: 88dvh; border-radius: 18px 18px 0 0; }\n  .sheet-head .icon-btn { width: 44px; height: 44px; }\n  .pack-btn { min-height: 60px; }\n  .wallet-btn { min-height: 48px; }\n  .small-select, .small-input { height: 44px; font-size: 16px; }\n  .key-input { font-size: 16px; }\n  .conv-open { min-height: 44px; }\n  .conv-del { width: 40px; height: 40px; opacity: 1; color: var(--muted); }\n  .msg-edit { bottom: 0; position: static; margin-top: 4px; align-self: flex-end; }\n  .msg-user-wrap { max-width: 92%; }\n  .assistant-avatar { width: 26px; height: 26px; }\n}\n@media (max-width: 380px) {\n  .topbar-title { font-size: 12.5px; }\n  .pill { max-width: 104px; padding: 0 9px; font-size: 12px; }\n  #exportBtn { display: none; }\n  .composer-left { gap: 5px; }\n  .mode-btn { max-width: 96px; }\n}\n\n@media (prefers-reduced-motion: reduce) {\n  *, *::before, *::after { animation-duration: 0.001ms !important; transition-duration: 0.001ms !important; }\n}\n</style>\n</head>\n<body>\n<div id=\"app\">\n  <aside id=\"sidebar\" class=\"sidebar\" aria-label=\"Conversations\">\n    <div class=\"side-head\">\n      <a class=\"brand\" href=\"/\"><span class=\"brand-orb\"></span>aichat.fyi</a>\n      <button class=\"icon-btn\" id=\"closeSidebar\" aria-label=\"Close sidebar\" title=\"Close sidebar\">\n        <svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><path d=\"M6 6l12 12M18 6L6 18\"/></svg>\n      </button>\n    </div>\n    <button class=\"new-chat\" id=\"newChatBtn\">\n      <svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><path d=\"M12 5v14M5 12h14\"/></svg>\n      New chat\n    </button>\n    <button class=\"side-tool\" id=\"tempChatBtn\" title=\"Temporary chat - not saved\">\n      <svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><path d=\"M12 3a9 9 0 109 9M12 7v5l3 2M18 3v4h-4\"/></svg>\n      Temporary chat\n    </button>\n    <input class=\"conv-search\" id=\"convSearch\" placeholder=\"Search chats\" autocomplete=\"off\" />\n    <div class=\"conv-list\" id=\"convList\"></div>\n    <div class=\"side-foot\">\n      <button class=\"side-account\" id=\"sideAccountBtn\">\n        <span><strong id=\"sideAccountTitle\">Add credits</strong><small id=\"sideAccountSub\">HoloIO router - free chat</small></span>\n        <svg width=\"16\" height=\"16\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><path d=\"M9 18l6-6-6-6\"/></svg>\n      </button>\n      <div class=\"side-links\">\n        <a href=\"/pricing\" target=\"_blank\" rel=\"noreferrer\">Pricing</a>\n        <a href=\"/llms.txt\" target=\"_blank\" rel=\"noreferrer\">API docs</a>\n        <a href=\"https://holoio.app\" target=\"_blank\" rel=\"noreferrer\">HoloIO</a>\n      </div>\n    </div>\n  </aside>\n  <div id=\"scrim\"></div>\n  <main class=\"main\">\n    <header class=\"topbar\">\n      <button class=\"icon-btn\" id=\"menuBtn\" aria-label=\"Open sidebar\" title=\"Menu\">\n        <svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><path d=\"M4 6h16M4 12h16M4 18h16\"/></svg>\n      </button>\n      <div class=\"topbar-title\" id=\"chatTitle\" title=\"Click to rename\">New chat</div>\n      <span class=\"temp-badge\" id=\"tempBadge\" hidden>Temporary</span>\n      <div class=\"topbar-actions\">\n        <button class=\"icon-btn\" id=\"exportBtn\" aria-label=\"Export chat\" title=\"Export chat as Markdown\">\n          <svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><path d=\"M12 3v12M7 10l5 5 5-5M5 21h14\"/></svg>\n        </button>\n        <button class=\"pill\" id=\"modelPill\" aria-haspopup=\"dialog\" aria-expanded=\"false\">\n          <span class=\"label\" id=\"modelPillLabel\">Auto</span>\n          <svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><path d=\"M6 9l6 6 6-6\"/></svg>\n        </button>\n        <button class=\"pill credits\" id=\"accountPill\" aria-haspopup=\"dialog\" aria-expanded=\"false\">\n          <span class=\"label\" id=\"accountPillLabel\">Free</span>\n        </button>\n      </div>\n    </header>\n    <div class=\"thread\" id=\"thread\">\n      <div class=\"thread-inner\" id=\"threadInner\">\n        <div class=\"empty\" id=\"empty\">\n          <div class=\"empty-orb\"></div>\n          <h1>What can I help with?</h1>\n          <p>HoloIO byte-protocol models. No outside AI. 2 credits per reply.</p>\n          <div class=\"suggestions\" id=\"suggestions\">\n            <button class=\"suggestion\" data-prompt=\"Explain how something works in simple terms: \"><span class=\"dot\"></span>Explain something simply</button>\n            <button class=\"suggestion\" data-prompt=\"Write a clean function that \"><span class=\"dot\"></span>Write or fix code</button>\n            <button class=\"suggestion\" data-prompt=\"Summarize this into 5 short bullets: \"><span class=\"dot\"></span>Summarize anything</button>\n            <button class=\"suggestion\" data-prompt=\"Give me 5 quick ideas for \"><span class=\"dot\"></span>Brainstorm ideas</button>\n          </div>\n        </div>\n        <div id=\"messages\"></div>\n      </div>\n    </div>\n    <button class=\"scroll-bottom\" id=\"scrollBottomBtn\" hidden aria-label=\"Scroll to bottom\">\u2193</button>\n    <div class=\"composer-wrap\">\n      <div class=\"composer-inner\">\n        <div class=\"attach-tray\" id=\"attachTray\"></div>\n        <div class=\"composer\">\n          <textarea id=\"prompt\" rows=\"1\" placeholder=\"Message aichat...\" autocomplete=\"off\"></textarea>\n          <div class=\"composer-row\">\n            <div class=\"composer-left\">\n              <button class=\"attach-btn\" id=\"attachBtn\" aria-label=\"Attach files\" title=\"Attach files\">\n                <svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><path d=\"M12 5v14M5 12h14\"/></svg>\n              </button>\n              <button class=\"attach-btn mic-btn\" id=\"micBtn\" hidden aria-label=\"Voice input\" title=\"Voice input\">\n                <svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><rect x=\"9\" y=\"3\" width=\"6\" height=\"11\" rx=\"3\"/><path d=\"M5 11a7 7 0 0014 0M12 18v3\"/></svg>\n              </button>\n              <button class=\"mode-btn\" id=\"modeBtn\" aria-haspopup=\"dialog\" aria-expanded=\"false\">\n                <span class=\"label\" id=\"modeBtnLabel\">Auto</span>\n                <svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><path d=\"M6 9l6 6 6-6\"/></svg>\n              </button>\n            </div>\n            <div class=\"composer-right\">\n              <span id=\"status\" aria-live=\"polite\"></span>\n              <button class=\"send-btn\" id=\"sendBtn\" aria-label=\"Send\">\n                <svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2.4\"><path d=\"M12 19V5M5 12l7-7 7 7\"/></svg>\n              </button>\n            </div>\n          </div>\n        </div>\n        <div class=\"hint\" id=\"hint\">HoloIO byte-protocol models. No outside AI. 2 credits per reply.</div>\n      </div>\n    </div>\n  </main>\n</div>\n\n<div class=\"sheet-wrap\" id=\"modelSheet\" hidden>\n  <div class=\"sheet-backdrop\" data-close=\"modelSheet\"></div>\n  <div class=\"sheet\" role=\"dialog\" aria-modal=\"true\" aria-label=\"Choose how to chat\">\n    <div class=\"sheet-head\">\n      <div class=\"sheet-title\">Choose how to chat</div>\n      <button class=\"icon-btn\" data-close=\"modelSheet\" aria-label=\"Close\">\n        <svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><path d=\"M6 6l12 12M18 6L6 18\"/></svg>\n      </button>\n    </div>\n    <div id=\"modeOptions\"></div>\n    <div class=\"sheet-section\">HoloIO graph models</div>\n    <div id=\"modelOptions\"></div>\n  </div>\n</div>\n\n<div class=\"sheet-wrap\" id=\"accountModal\" hidden>\n  <div class=\"sheet-backdrop\" data-close=\"accountModal\"></div>\n  <div class=\"sheet\" role=\"dialog\" aria-modal=\"true\" aria-label=\"Account and credits\">\n    <div class=\"sheet-head\">\n      <div class=\"sheet-title\">Account &amp; credits</div>\n      <button class=\"icon-btn\" data-close=\"accountModal\" aria-label=\"Close\">\n        <svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><path d=\"M6 6l12 12M18 6L6 18\"/></svg>\n      </button>\n    </div>\n    <div class=\"acct-card\">\n      <div class=\"acct-tier\"><span id=\"acctTier\">No key</span><span id=\"acctCredits\" class=\"tag green\">No key</span></div>\n      <div class=\"acct-sub\" id=\"acctSub\">2 credits per reply. Add credits to chat; credits stay server-side in HoloSol billing.</div>\n    </div>\n    <div class=\"acct-card\">\n      <div class=\"acct-tier\"><span>Top up credits</span><span class=\"tag\">Same-site</span></div>\n      <div class=\"acct-sub\">Pick a pack. Card or x402 upto with a browser wallet on Base USDC. Credits auto-connect here.</div>\n      <div class=\"pack-grid\" id=\"packGrid\"></div>\n      <div class=\"claim-row\" id=\"customRow\" style=\"display:none;margin:0 0 8px;\">\n        <span style=\"display:flex;align-items:center;font-size:14px;color:var(--muted);\">$</span>\n        <input class=\"small-input\" id=\"customUsd\" type=\"number\" min=\"0.01\" max=\"500\" step=\"0.01\" placeholder=\"Custom USD amount\" inputmode=\"decimal\" />\n      </div>\n      <div class=\"pay-method\" id=\"payMethod\">\n        <button type=\"button\" data-method=\"card\" class=\"selected\">Card / Stripe</button>\n        <button type=\"button\" data-method=\"wallet\">Wallet x402 upto</button>\n      </div>\n      <div id=\"walletBox\" style=\"display:none;margin:0 0 8px;\">\n        <div class=\"wallet-grid\" id=\"walletGrid\"></div>\n        <div class=\"chain-chips\" id=\"chainChips\"></div>\n        <div class=\"acct-note\" id=\"walletHint\" style=\"margin:6px 0 0;\"></div>\n      </div>\n      <button class=\"btn primary full\" id=\"topupCta\" style=\"width:100%;margin:0;\">Pay $1 by card</button>\n      <div class=\"acct-msg\" id=\"topupMsg\"></div>\n      <div class=\"acct-note\" id=\"topupNote\" style=\"margin:8px 0 0;\">Stripe opens in a new window; credits appear here automatically after payment. Wallet pays USDC on Base with one Permit2 upto signature.</div>\n    </div>\n    <div class=\"acct-msg\" id=\"acctMsg\"></div>\n    <details class=\"acct-details\">\n      <summary>Pay from another wallet or chain</summary>\n      <div class=\"acct-sub\">Send SOL or USDC on Solana, or any supported token on an EVM chain, to treasury. Paste the tx hash to claim credits.</div>\n      <div class=\"addr-row\"><span id=\"addrSol\">Solana: 331nEBz4i3XjyaUHVyHnpw9xBoW7D6P1qMPnUPd76Mth</span><button type=\"button\" class=\"topup-copy-btn\" id=\"copySolBtn\">Copy</button></div>\n      <div class=\"addr-row\"><span id=\"addrEvm\">EVM: 0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1</span><button type=\"button\" class=\"topup-copy-btn\" id=\"copyEvmBtn\">Copy</button></div>\n      <div class=\"claim-row\">\n        <select class=\"small-select\" id=\"claimChain\" aria-label=\"Chain\">\n          <option value=\"solana\">Solana</option><option value=\"base\">Base</option><option value=\"ethereum\">Ethereum</option><option value=\"arbitrum\">Arbitrum</option><option value=\"optimism\">Optimism</option><option value=\"polygon\">Polygon</option><option value=\"avalanche\">Avalanche</option><option value=\"bnb\">BNB</option><option value=\"xlayer\">X Layer</option><option value=\"monad\">Monad</option><option value=\"sei\">Sei</option><option value=\"hyperevm\">HyperEVM</option><option value=\"elysium\">Elysium</option><option value=\"robinhood\">Robinhood</option>\n        </select>\n        <input class=\"small-input\" id=\"claimTx\" placeholder=\"tx hash or signature\" autocomplete=\"off\" spellcheck=\"false\" />\n      </div>\n      <button class=\"btn\" id=\"claimBtn\" style=\"width:100%;\">Claim payment</button>\n    </details>\n    <details class=\"acct-details\" id=\"keyDetails\">\n      <summary>Connect an existing hs_ key</summary>\n      <div id=\"keyConnected\" hidden><button class=\"btn full\" id=\"disconnectBtn\">Disconnect key</button></div>\n      <div id=\"keyConnect\">\n        <div class=\"key-row\">\n          <input class=\"key-input\" id=\"keyInput\" type=\"password\" placeholder=\"Paste hs_ API key\" autocomplete=\"off\" spellcheck=\"false\" />\n          <button class=\"btn primary\" id=\"connectBtn\">Connect</button>\n        </div>\n      </div>\n    </details>\n    <div class=\"acct-note\">Prepaid keys share one balance across Holosol RPC and aichat.fyi. With a key connected, Auto/Fast/Cheap and protocol calls charge 2 credits per reply and create a paid obligation; Free mode stays free. Payments never change trust or routing. Chat uses graph-discovered models from the live HoloWire registry (Qwen3.5-9B, Qwen3.5-0.8B specialists, Qwen4-35B-A3B; more appear automatically when serving probes pass). Credits are server-side in HoloSol billing; the UI only displays server balances. holoio-1/2/3/4 are byte-protocol receipt models. Wallet top-ups: x402 upto on EVM chains and x402 exact on Solana. Self-run, not canonical.</div>\n  </div>\n</div>\n\n<input type=\"file\" id=\"fileInput\" multiple hidden />\n<div class=\"toast\" id=\"toast\"><span id=\"toastText\"></span><button id=\"toastAction\" hidden></button></div>\n\n<script>\n(function () {\n  \"use strict\";\n  var $ = function (id) { return document.getElementById(id); };\n  var STORE_CONV = \"aichat.conversations.v2\";\n  var STORE_ACTIVE = \"aichat.active.v2\";\n  var STORE_MODE = \"aichat.mode.v6\";\n  var STORE_KEY = \"aichat.key.v2\";\n  var STORE_SIDEBAR = \"aichat.sidebar.v2\";\n\n  var convs = [];\n  var activeId = null;\n  var mode = \"auto\";\n  var chatKey = \"\";\n  var credits = null;\n  var freeAuto = null;\n  var allModels = [];\n  var chatModels = [];\n  var holoModels = [];\n  var hostedModel = null;\n  var busy = false;\n  var abortController = null;\n  var pendingAtts = [];\n  var nextAttId = 1;\n  var lastDeleted = null;\n  var toastTimer = null;\n  var tempMode = false;\n  var tempConv = null;\n  var convSearch = \"\";\n  var speechRec = null;\n  var listening = false;\n  var activeSpeechBtn = null;\n  var activeSpeech = null;\n  var statusTimer = null;\n\n  try { convs = JSON.parse(localStorage.getItem(STORE_CONV) || \"[]\"); if (!Array.isArray(convs)) convs = []; } catch (e) { convs = []; }\n  try { activeId = localStorage.getItem(STORE_ACTIVE) || null; } catch (e) {}\n  try { mode = localStorage.getItem(STORE_MODE) || \"auto\"; } catch (e) {}\n  try { chatKey = localStorage.getItem(STORE_KEY) || \"\"; } catch (e) {}\n\n  var thread = $(\"thread\");\n  var messagesEl = $(\"messages\");\n  var emptyEl = $(\"empty\");\n  var promptEl = $(\"prompt\");\n  var sendBtn = $(\"sendBtn\");\n  var statusEl = $(\"status\");\n  var hintEl = $(\"hint\");\n  var sidebar = $(\"sidebar\");\n  var scrim = $(\"scrim\");\n\n  function uid() { return \"c_\" + Date.now().toString(36) + \"_\" + Math.random().toString(36).slice(2, 8); }\n  function shortName(id) {\n    var tail = String(id || \"Auto\").split(\"/\").pop() || \"Auto\";\n    return tail.replace(/-GGUF$/i, \"\").replace(/-Qwencoin$/i, \"\").replace(/-ablit.*$/i, \"\").slice(0, 26);\n  }\n  function fmtTime(ts) { return new Date(ts || Date.now()).toISOString(); }\n  function saveState() {\n    try {\n      localStorage.setItem(STORE_CONV, JSON.stringify(convs));\n    } catch (e) {\n      try {\n        var slim = convs.map(function (c) {\n          return { id: c.id, title: c.title, created: c.created, updated: c.updated, messages: c.messages.map(function (m) {\n            var content = m.content;\n            if (Array.isArray(content)) content = content.map(function (p) { return p && p.type === \"text\" ? p : { type: \"text\", text: \"[image]\" }; });\n            return { role: m.role, content: content, ts: m.ts, meta: m.meta, attachments: (m.attachments || []).map(function (a) { return { kind: a.kind, name: a.name, extLabel: a.extLabel }; }) };\n          }) };\n        });\n        localStorage.setItem(STORE_CONV, JSON.stringify(slim.slice(0, 40)));\n      } catch (e2) {}\n    }\n    try { if (activeId && !tempMode) localStorage.setItem(STORE_ACTIVE, activeId); else localStorage.removeItem(STORE_ACTIVE); } catch (e) {}\n    try { localStorage.setItem(STORE_MODE, mode); } catch (e) {}\n    try { if (chatKey) localStorage.setItem(STORE_KEY, chatKey); else localStorage.removeItem(STORE_KEY); } catch (e) {}\n  }\n\n  function showToast(text, actionLabel, actionFn) {\n    var t = $(\"toast\"), label = $(\"toastText\"), btn = $(\"toastAction\");\n    label.textContent = text;\n    if (actionLabel && actionFn) {\n      btn.hidden = false; btn.textContent = actionLabel;\n      btn.onclick = function () { actionFn(); hideToast(); };\n    } else { btn.hidden = true; btn.onclick = null; }\n    t.classList.add(\"show\");\n    clearTimeout(toastTimer);\n    toastTimer = setTimeout(hideToast, actionLabel ? 4500 : 1900);\n  }\n  function hideToast() { $(\"toast\").classList.remove(\"show\"); }\n\n  function copyText(text) {\n    if (navigator.clipboard && navigator.clipboard.writeText) return navigator.clipboard.writeText(String(text)).catch(function () { fallbackCopy(text); });\n    fallbackCopy(text);\n    return Promise.resolve();\n  }\n  function fallbackCopy(text) {\n    try {\n      var ta = document.createElement(\"textarea\");\n      ta.value = String(text); ta.style.position = \"fixed\"; ta.style.opacity = \"0\";\n      document.body.appendChild(ta); ta.select(); document.execCommand(\"copy\"); document.body.removeChild(ta);\n    } catch (e) {}\n  }\n  function flash(btn, doneText) {\n    if (!btn) return;\n    var prev = btn.dataset.label || btn.textContent;\n    btn.dataset.label = prev;\n    if (btn.dataset.label === \"Copied\" || btn.dataset.label === \"Copied!\") btn.dataset.label = \"Copy\";\n    btn.textContent = doneText; btn.classList.add(\"copied\");\n    setTimeout(function () { btn.textContent = btn.dataset.label || \"Copy\"; btn.classList.remove(\"copied\"); }, 1300);\n  }\n\n  function renderMarkdownInto(container, rawText) {\n    while (container.firstChild) container.removeChild(container.firstChild);\n    var src = String(rawText || \"\").replace(/\\r\\n?/g, \"\\n\");\n    if (!src) return;\n    var root = document.createElement(\"div\");\n    root.className = \"md-root\";\n    var lines = src.split(\"\\n\");\n    var i = 0;\n    var FENCE_RE = /^\\s*```([^`\\n]*)$/;\n    var HEADING_RE = /^\\s*(#{1,4})\\s+(\\S.*)$/;\n    var HR_RE = /^\\s*(?:-{3,}|\\*{3,}|_{3,})\\s*$/;\n    var QUOTE_RE = /^\\s*>\\s?/;\n    var UL_RE = /^\\s*[-*+]\\s+/;\n    var OL_RE = /^\\s*\\d+\\.\\s+/;\n    var isBlockStart = function (ln) {\n      return FENCE_RE.test(ln) || HEADING_RE.test(ln) || UL_RE.test(ln) || OL_RE.test(ln) || QUOTE_RE.test(ln) || HR_RE.test(ln);\n    };\n    function isSafeHref(rawUrl) {\n      var u = String(rawUrl || \"\").trim();\n      if (!u || /[\\u0000-\\u001f\\s]/.test(u)) return \"\";\n      if (/^https?:\\/\\//i.test(u)) return u;\n      if (u.startsWith(\"/\") && !u.startsWith(\"//\")) return u;\n      return \"\";\n    }\n    function appendInline(parent, text) {\n      var s = String(text || \"\");\n      var tokenRe = /(`+)([^`\\n]+?)\\1|\\[([^\\]]+)\\]\\(([^)\\s]+)\\)|\\*\\*([^*\\n]+)\\*\\*|__([^_\\n]+)__|\\*([^*\\n]+)\\*|_([^_\\n]+)_/g;\n      var last = 0, m;\n      while ((m = tokenRe.exec(s)) !== null) {\n        var isUnderscore = m[6] !== undefined || m[8] !== undefined;\n        if (isUnderscore) {\n          var prevCh = m.index > 0 ? s[m.index - 1] : \"\";\n          var nextCh = tokenRe.lastIndex < s.length ? s[tokenRe.lastIndex] : \"\";\n          if (/[A-Za-z0-9_]/.test(prevCh) || /[A-Za-z0-9_]/.test(nextCh)) {\n            parent.appendChild(document.createTextNode(s.slice(last, m.index + 1)));\n            last = m.index + 1; tokenRe.lastIndex = last; continue;\n          }\n        }\n        if (m.index > last) parent.appendChild(document.createTextNode(s.slice(last, m.index)));\n        if (m[2] !== undefined) {\n          var code = document.createElement(\"code\"); code.className = \"md-code\"; code.textContent = m[2]; parent.appendChild(code);\n        } else if (m[3] !== undefined && m[4] !== undefined) {\n          var safe = isSafeHref(m[4]);\n          if (safe) {\n            var a = document.createElement(\"a\"); a.className = \"md-link\"; a.href = safe;\n            if (/^https?:\\/\\//i.test(safe)) { a.target = \"_blank\"; a.rel = \"noopener noreferrer\"; }\n            a.textContent = m[3]; parent.appendChild(a);\n          } else parent.appendChild(document.createTextNode(m[3]));\n        } else if (m[5] !== undefined || m[6] !== undefined) {\n          var strong = document.createElement(\"strong\"); appendInline(strong, m[5] !== undefined ? m[5] : m[6]); parent.appendChild(strong);\n        } else if (m[7] !== undefined || m[8] !== undefined) {\n          var em = document.createElement(\"em\"); appendInline(em, m[7] !== undefined ? m[7] : m[8]); parent.appendChild(em);\n        }\n        last = tokenRe.lastIndex;\n      }\n      if (last < s.length) parent.appendChild(document.createTextNode(s.slice(last)));\n    }\n    while (i < lines.length) {\n      var line = lines[i];\n      if (!line.trim()) { i++; continue; }\n      var fence = line.match(FENCE_RE);\n      if (fence) {\n        var lang = (fence[1] || \"\").trim().split(/\\s+/)[0].slice(0, 24);\n        var codeLines = []; i++;\n        while (i < lines.length && !/^\\s*```\\s*$/.test(lines[i])) { codeLines.push(lines[i]); i++; }\n        if (i < lines.length && /^\\s*```\\s*$/.test(lines[i])) i++;\n        var codeText = codeLines.join(\"\\n\");\n        var wrap = document.createElement(\"div\"); wrap.className = \"md-pre-wrap\";\n        var head = document.createElement(\"div\"); head.className = \"md-pre-head\";\n        var langSpan = document.createElement(\"span\"); langSpan.className = \"md-pre-lang\"; langSpan.textContent = lang || \"code\";\n        var cp = document.createElement(\"button\"); cp.type = \"button\"; cp.className = \"md-pre-copy\"; cp.textContent = \"Copy\";\n        cp.onclick = function (txt) { return function () { copyText(txt); flash(cp, \"Copied\"); }; }(codeText);\n        head.appendChild(langSpan); head.appendChild(cp);\n        var pre = document.createElement(\"pre\"); pre.className = \"md-pre\";\n        var codeEl = document.createElement(\"code\"); codeEl.textContent = codeText; pre.appendChild(codeEl);\n        wrap.appendChild(head); wrap.appendChild(pre); root.appendChild(wrap); continue;\n      }\n      var hm = line.match(HEADING_RE);\n      if (hm) {\n        var lvl = Math.min(4, hm[1].length);\n        var h = document.createElement(\"h\" + lvl); h.className = \"md-h\" + lvl;\n        appendInline(h, hm[2].replace(/\\s+#+\\s*$/, \"\").trim() || hm[2].trim());\n        root.appendChild(h); i++; continue;\n      }\n      if (HR_RE.test(line)) { var hr = document.createElement(\"hr\"); hr.className = \"md-hr\"; root.appendChild(hr); i++; continue; }\n      if (QUOTE_RE.test(line)) {\n        var q = document.createElement(\"blockquote\"); q.className = \"md-quote\";\n        var qLines = [];\n        while (i < lines.length && QUOTE_RE.test(lines[i])) { qLines.push(lines[i].replace(QUOTE_RE, \"\")); i++; }\n        qLines.forEach(function (ql, idx) { if (idx > 0) q.appendChild(document.createElement(\"br\")); appendInline(q, ql); });\n        root.appendChild(q); continue;\n      }\n      if (UL_RE.test(line)) {\n        var ul = document.createElement(\"ul\"); ul.className = \"md-ul\";\n        while (i < lines.length && UL_RE.test(lines[i])) {\n          var li = document.createElement(\"li\"); appendInline(li, lines[i].replace(UL_RE, \"\")); ul.appendChild(li); i++;\n        }\n        root.appendChild(ul); continue;\n      }\n      if (OL_RE.test(line)) {\n        var ol = document.createElement(\"ol\"); ol.className = \"md-ol\";\n        while (i < lines.length && OL_RE.test(lines[i])) {\n          var li2 = document.createElement(\"li\"); appendInline(li2, lines[i].replace(OL_RE, \"\")); ol.appendChild(li2); i++;\n        }\n        root.appendChild(ol); continue;\n      }\n      var pLines = [];\n      do { pLines.push(lines[i]); i++; } while (i < lines.length && lines[i].trim() && !isBlockStart(lines[i]));\n      var p = document.createElement(\"p\"); p.className = \"md-p\";\n      pLines.forEach(function (pl, idx) { if (idx > 0) p.appendChild(document.createElement(\"br\")); appendInline(p, pl); });\n      root.appendChild(p);\n    }\n    container.appendChild(root);\n  }\n\n  /* ----- Models & modes ----- */\n  function loadModels() {\n    return fetch(\"/v1/models\", { cache: \"no-store\" }).then(function (r) {\n      if (!r.ok) throw new Error(\"models\");\n      return r.json();\n    }).then(function (d) {\n      setModels(Array.isArray(d && d.data) ? d.data : []);\n    }).catch(function () {\n      setModels([{ id: \"holoio-2\", source: \"holoio\" }, { id: \"holoio-1\", source: \"holoio\" }]);\n    });\n  }\n  function setModels(list) {\n    allModels = list.filter(function (m) {\n      if (!m || typeof m.id !== \"string\" || !m.id.trim()) return false;\n      var isHolo = m.source === \"holoio\" || /^holoio/i.test(m.id);\n      if (!isHolo) return false;\n      if (m.available === false) return false;\n      return true;\n    });\n    if (!allModels.length) allModels = [{ id: \"holoio-2\", source: \"holoio\" }, { id: \"holoio-1\", source: \"holoio\" }];\n    holoModels = allModels.slice().sort(function (a, b) {\n      return (parseInt(String(b.id).replace(/\\D+/g, \"\"), 10) || 0) - (parseInt(String(a.id).replace(/\\D+/g, \"\"), 10) || 0);\n    });\n    chatModels = [];\n    freeAuto = null;\n    hostedModel = holoModels[0] || null;\n    if (mode.indexOf(\"model:\") === 0) {\n      var cur = mode.slice(6);\n      if (!/^holoio/i.test(cur) || !holoModels.some(function (m) { return m.id === cur; })) mode = \"auto\";\n    }\n    renderModelSheet();\n    updatePills();\n  }\n  function newestHoloId() { return holoModels[0] ? holoModels[0].id : \"holoio-2\"; }\n  function currentModeLabel() {\n    if (mode === \"auto\") return \"Auto\";\n    if (mode === \"fast\") return \"Fast\";\n    if (mode === \"cheap\") return \"Cheap\";\n    if (mode === \"free\") return \"Free\";\n    if (mode.indexOf(\"model:\") === 0) return shortName(mode.slice(6));\n    return \"Auto\";\n  }\n  function updatePills() {\n    $(\"modelPillLabel\").textContent = currentModeLabel();\n    $(\"modeBtnLabel\").textContent = currentModeLabel();\n    var acctLabel = chatKey ? ((credits === null ? \"Checking\" : credits.toLocaleString(\"en-US\")) + \" credits\") : \"Add credits\";\n    $(\"accountPillLabel\").textContent = acctLabel;\n    $(\"accountPill\").classList.toggle(\"paid\", !!chatKey);\n    $(\"sideAccountTitle\").textContent = chatKey ? \"Credits active\" : \"Add credits\";\n    $(\"sideAccountSub\").textContent = chatKey ? ((credits === null ? \"Checking...\" : credits.toLocaleString(\"en-US\") + \" credits left\") + \" - 2 credits/reply\") : \"Add credits - 2 credits/reply\";\n    if (busy) return;\n    var paidHint = chatKey ? \"2 credits per reply.\" : \"Connect a key or add credits to chat.\";\n    if (mode === \"auto\") hintEl.textContent = \"Auto: Arrow specialist if confident, else graph chat. \" + paidHint;\n    else if (mode === \"fast\") hintEl.textContent = \"Fast: Qwen3.5-9B graph chat. \" + paidHint;\n    else if (mode === \"cheap\") hintEl.textContent = \"Cheap: Qwen4-35B-A3B graph chat. \" + paidHint;\n    else if (mode.indexOf(\"model:\") === 0) {\n      var id = mode.slice(6);\n      var mm = holoModels.find(function (x) { return x.id === id; });\n      if (isGraphChat(mm)) hintEl.textContent = \"Chat model \" + id + \" (graph-discovered). \" + paidHint;\n      else hintEl.textContent = \"HoloIO \" + id + \": byte task model with signed receipt (task hex or JSON). \" + paidHint;\n    }\n    if (typeof renderModelSheet === \"function\") renderModelSheet();\n  }\n  function renderModelSheet() {\n    var modeWrap = $(\"modeOptions\");\n    modeWrap.replaceChildren();\n    var modes = [\n      { id: \"auto\", icon: \"A\", title: \"Auto\", desc: \"Arrow specialist when confident, else graph chat.\", tag: \"2 credits\" },\n      { id: \"fast\", icon: \"F\", title: \"Fast\", desc: \"Qwen3.5-9B graph chat.\", tag: \"2 credits\" },\n      { id: \"cheap\", icon: \"$\", title: \"Cheap\", desc: \"Qwen4-35B-A3B graph chat.\", tag: \"2 credits\" }\n    ];\n    modes.forEach(function (m) {\n      var b = document.createElement(\"button\");\n      b.type = \"button\"; b.className = \"opt\" + (mode === m.id ? \" selected\" : \"\");\n      var ic = document.createElement(\"span\"); ic.className = \"opt-icon\"; ic.textContent = m.icon;\n      var tx = document.createElement(\"span\"); tx.className = \"opt-text\";\n      var tt = document.createElement(\"span\"); tt.className = \"opt-title\"; tt.textContent = m.title;\n      var tg = document.createElement(\"span\"); tg.className = \"tag\" + (m.id === \"free\" || m.id === \"fast\" ? \" green\" : m.id === \"cheap\" ? \" amber\" : \"\"); tg.textContent = m.tag; tt.appendChild(tg);\n      var ds = document.createElement(\"span\"); ds.className = \"opt-desc\"; ds.textContent = m.desc;\n      tx.appendChild(tt); tx.appendChild(ds); b.appendChild(ic); b.appendChild(tx);\n      if (mode === m.id) { var ck = document.createElement(\"span\"); ck.className = \"opt-check\"; ck.textContent = \"\u2713\"; b.appendChild(ck); }\n      b.onclick = function () { setMode(m.id); closeSheet(\"modelSheet\"); promptEl.focus(); };\n      modeWrap.appendChild(b);\n    });\n    var modelWrap = $(\"modelOptions\");\n    modelWrap.replaceChildren();\n    var ordered = holoModels.slice().sort(function (a, b) { return ((isGraphChat(b) || isGraphSpecialist(b)) ? 1 : 0) - ((isGraphChat(a) || isGraphSpecialist(a)) ? 1 : 0); });\n    ordered.forEach(function (m) {\n      if (isGraphChat(m)) {\n        modelWrap.appendChild(modelOption(\"model:\" + m.id, m.id, \"Graph-discovered chat model - 2 credits per reply\", \"Chat\", \"green\"));\n      } else if (isGraphSpecialist(m)) {\n        var cat = String(m.domain || \"\").split(\":\").slice(1).join(\":\") || \"specialist\";\n        modelWrap.appendChild(modelOption(\"model:\" + m.id, m.id, \"Specialist - \" + cat + \" - \" + String(m.model || m.id) + \" - 2 credits per reply\", \"Specialist\", \"green\"));\n      } else {\n        modelWrap.appendChild(modelOption(\"model:\" + m.id, m.id, (m.domain || \"HoloIO\") + \" - byte task model with signed receipt\", String(m.domain || \"HoloIO\").slice(0, 12), \"green\"));\n      }\n    });\n  }\n  function modelOption(modeId, title, desc, tagText, tagClass) {\n    var b = document.createElement(\"button\");\n    b.type = \"button\"; b.className = \"opt\" + (mode === modeId ? \" selected\" : \"\");\n    var ic = document.createElement(\"span\"); ic.className = \"opt-icon\"; ic.textContent = title.slice(0, 1).toUpperCase();\n    var tx = document.createElement(\"span\"); tx.className = \"opt-text\";\n    var tt = document.createElement(\"span\"); tt.className = \"opt-title\"; tt.textContent = title;\n    var tg = document.createElement(\"span\"); tg.className = \"tag \" + (tagClass || \"\"); tg.textContent = tagText; tt.appendChild(tg);\n    var ds = document.createElement(\"span\"); ds.className = \"opt-desc\"; ds.textContent = desc;\n    tx.appendChild(tt); tx.appendChild(ds); b.appendChild(ic); b.appendChild(tx);\n    if (mode === modeId) { var ck = document.createElement(\"span\"); ck.className = \"opt-check\"; ck.textContent = \"\u2713\"; b.appendChild(ck); }\n    b.onclick = function () { setMode(modeId); closeSheet(\"modelSheet\"); promptEl.focus(); };\n    return b;\n  }\n  function setMode(next) { mode = next; saveState(); updatePills(); renderModelSheet(); }\n\n  function openSheet(id) {\n    closeSheets();\n    var el = $(id); el.hidden = false;\n    $(id === \"modelSheet\" ? \"modelPill\" : \"accountPill\").setAttribute(\"aria-expanded\", \"true\");\n    if (id === \"accountModal\") { refreshAccountUI(); renderTopup(); }\n    var first = el.querySelector(\"button, input, a\"); if (first) setTimeout(function () { first.focus(); }, 30);\n  }\n  function closeSheet(id) {\n    var el = $(id); el.hidden = true;\n    if (id === \"accountModal\") stopTopupPoll();\n    $(id === \"modelSheet\" ? \"modelPill\" : \"accountPill\").setAttribute(\"aria-expanded\", \"false\");\n  }\n  function closeSheets() { [\"modelSheet\", \"accountModal\"].forEach(function (id) { $(id).hidden = true; }); $(\"modelPill\").setAttribute(\"aria-expanded\", \"false\"); $(\"accountPill\").setAttribute(\"aria-expanded\", \"false\"); }\n\n  /* ----- Conversations ----- */\n  function activeConv() {\n    if (tempMode) return tempConv;\n    return convs.find(function (c) { return c.id === activeId; }) || null;\n  }\n  function ensureConv() {\n    var c = activeConv();\n    if (c) return c;\n    c = { id: uid(), title: \"New chat\", created: Date.now(), updated: Date.now(), messages: [] };\n    if (tempMode) {\n      tempConv = c; activeId = c.id;\n    } else {\n      convs.unshift(c); activeId = c.id;\n    }\n    return c;\n  }\n  function newChat() {\n    if (busy && abortController) abortController.abort();\n    tempMode = false; tempConv = null; activeId = null;\n    promptEl.value = \"\"; autoGrow(); pendingAtts = []; renderAttachTray();\n    saveState(); renderAll(); closeMobileSidebar(); promptEl.focus();\n  }\n  function startTempChat() {\n    if (busy && abortController) abortController.abort();\n    tempMode = true; tempConv = null; activeId = null;\n    promptEl.value = \"\"; autoGrow(); pendingAtts = []; renderAttachTray();\n    saveState(); renderAll(); closeMobileSidebar(); promptEl.focus();\n    showToast(\"Temporary chat - not saved\");\n  }\n  function stopSpeech() {\n    if (activeSpeech && window.speechSynthesis) { try { window.speechSynthesis.cancel(); } catch (e) {} }\n    activeSpeech = null;\n    if (activeSpeechBtn) { var sp = activeSpeechBtn.querySelector(\"span\"); if (sp) sp.textContent = \"Listen\"; activeSpeechBtn.classList.remove(\"copied\"); activeSpeechBtn = null; }\n  }\n  function openConv(id) {\n    if (busy && abortController) abortController.abort();\n    tempMode = false; tempConv = null;\n    activeId = id; saveState(); renderAll(); closeMobileSidebar(); promptEl.focus();\n  }\n  function deleteConv(id) {\n    var idx = convs.findIndex(function (c) { return c.id === id; });\n    if (idx < 0) return;\n    var removed = convs.splice(idx, 1)[0];\n    lastDeleted = { conv: removed, idx: idx };\n    if (activeId === id) activeId = convs.length ? convs[0].id : null;\n    saveState(); renderAll();\n    showToast(\"Chat deleted\", \"Undo\", function () {\n      if (!lastDeleted) return;\n      convs.splice(Math.min(lastDeleted.idx, convs.length), 0, lastDeleted.conv);\n      activeId = lastDeleted.conv.id; lastDeleted = null; saveState(); renderAll();\n    });\n  }\n  function titleFrom(text) {\n    var clean = String(text || \"\").replace(/\\s+/g, \" \").trim();\n    if (!clean) return \"New chat\";\n    return clean.length > 44 ? clean.slice(0, 44).trim() + \"...\" : clean;\n  }\n  function renderSidebar() {\n    var list = $(\"convList\"); list.replaceChildren();\n    if (!convs.length) {\n      var none = document.createElement(\"div\"); none.className = \"conv-group\"; none.textContent = \"No chats yet\";\n      list.appendChild(none); return;\n    }\n    var now = Date.now(), day = 86400000;\n    var q = convSearch.trim().toLowerCase();\n    var filtered = q ? convs.filter(function (c) {\n      if (String(c.title || \"\").toLowerCase().indexOf(q) >= 0) return true;\n      return (c.messages || []).some(function (m) { return messageText(m).toLowerCase().indexOf(q) >= 0; });\n    }) : convs;\n    var sorted = filtered.slice().sort(function (a, b) { return (b.updated || 0) - (a.updated || 0); });\n    if (q && !sorted.length) { var nf = document.createElement(\"div\"); nf.className = \"conv-group\"; nf.textContent = \"No matching chats\"; list.appendChild(nf); return; }\n    var groups = [\n      { label: \"Today\", test: function (c) { return now - (c.updated || 0) < day; } },\n      { label: \"Previous 7 days\", test: function (c) { return now - (c.updated || 0) >= day && now - (c.updated || 0) < 7 * day; } },\n      { label: \"Older\", test: function (c) { return now - (c.updated || 0) >= 7 * day; } }\n    ];\n    groups.forEach(function (g) {\n      var items = sorted.filter(g.test);\n      if (!items.length) return;\n      var h = document.createElement(\"div\"); h.className = \"conv-group\"; h.textContent = g.label; list.appendChild(h);\n      items.forEach(function (c) {\n        var row = document.createElement(\"div\"); row.className = \"conv-item\" + (c.id === activeId ? \" active\" : \"\");\n        var open = document.createElement(\"button\"); open.type = \"button\"; open.className = \"conv-open\"; open.textContent = c.title || \"New chat\"; open.title = c.title || \"New chat\";\n        open.onclick = function () { openConv(c.id); };\n        var del = document.createElement(\"button\"); del.type = \"button\"; del.className = \"conv-del\"; del.setAttribute(\"aria-label\", \"Delete \" + (c.title || \"chat\"));\n        del.innerHTML = '<svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><path d=\"M4 7h16M9 7V5h6v2M7 7l1 12h8l1-12\"/></svg>';\n        del.onclick = function (ev) { ev.stopPropagation(); deleteConv(c.id); };\n        row.appendChild(open); row.appendChild(del); list.appendChild(row);\n      });\n    });\n  }\n\n  function messageText(m) {\n    if (typeof m.content === \"string\") return m.content;\n    if (Array.isArray(m.content)) {\n      return m.content.map(function (p) { return p && p.type === \"text\" ? p.text : \"\"; }).filter(Boolean).join(\"\\n\");\n    }\n    return \"\";\n  }\n  function assistantLabel(meta) {\n    if (!meta) return \"\";\n    if (meta.helper) {\n      var hh = String(meta.helper);\n      var base = hh.split(\" (\")[0];\n      if (base.indexOf(\"specialist:\") === 0) {\n        var sp = base.slice(\"specialist:\".length);\n        var modelPart = hh.indexOf(\"(\") >= 0 ? hh.slice(hh.indexOf(\"(\") + 1).replace(/\\)$/, \"\") : \"\";\n        return \"HoloIO specialist - \" + sp + (modelPart ? \" (\" + modelPart + \")\" : \"\");\n      }\n      if (base === \"holoio-chat\" || base === \"holoio-vision\") return \"HoloIO graph - \" + base;\n      if (hh.indexOf(\"vision\") >= 0) return \"HoloIO graph - holoio-vision\";\n      if (hh.indexOf(\"cloudflare\") === 0) return \"HoloIO graph - holoio-chat\";\n      return \"HoloIO graph - \" + base;\n    }\n    if (meta.receipt || meta.holoio) return \"HoloIO - receipt\";\n    if (meta.model && meta.model !== \"holoio-chat\") return shortName(meta.model);\n    return \"\";\n  }\n  function buildMessageEl(m, index, conv) {\n    if (m.role === \"user\") {\n      var row = document.createElement(\"div\"); row.className = \"msg msg-user\";\n      var wrap = document.createElement(\"div\"); wrap.className = \"msg-user-wrap\";\n      var bub = document.createElement(\"div\"); bub.className = \"bubble\";\n      var txt = messageText(m);\n      bub.textContent = txt;\n      var atts = m.attachments || [];\n      if (atts.length) {\n        var at = document.createElement(\"div\"); at.className = \"msg-atts\";\n        atts.forEach(function (a) {\n          if (a.kind === \"image\" && a.dataUrl) {\n            var im = document.createElement(\"img\"); im.className = \"msg-att-img\"; im.src = a.dataUrl; im.alt = a.name || \"image\"; at.appendChild(im);\n          } else {\n            var f = document.createElement(\"span\"); f.className = \"msg-att-file\"; f.textContent = (a.extLabel || \"FILE\") + \" - \" + (a.name || \"file\"); at.appendChild(f);\n          }\n        });\n        if (at.childNodes.length) bub.appendChild(at);\n      }\n      wrap.appendChild(bub);\n      var lastUserIdx = -1;\n      for (var ui = conv.messages.length - 1; ui >= 0; ui--) { if (conv.messages[ui].role === \"user\") { lastUserIdx = ui; break; } }\n      if (index === lastUserIdx && !busy) {\n        var editBtn = document.createElement(\"button\"); editBtn.type = \"button\"; editBtn.className = \"chip msg-edit\";\n        editBtn.innerHTML = '<svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><path d=\"M4 20h4L19 9l-4-4L4 16v4z\"/></svg><span>Edit</span>';\n        editBtn.onclick = function () {\n          promptEl.value = txt; autoGrow(); conv.messages.splice(index); if (tempMode) tempConv = conv; else conv.updated = Date.now();\n          saveState(); renderAll(); promptEl.focus();\n        };\n        wrap.appendChild(editBtn);\n      }\n      row.appendChild(wrap); return row;\n    }\n    var rowA = document.createElement(\"div\"); rowA.className = \"msg msg-assistant\";\n    var av = document.createElement(\"div\"); av.className = \"assistant-avatar\";\n    var col = document.createElement(\"div\"); col.className = \"assistant-col\";\n    var body = document.createElement(\"div\"); body.className = \"assistant-body\";\n    var meta = m.meta || {};\n    if (m.streaming) {\n      body.classList.add(\"streaming\");\n      if (!m.content && m.statusText) { var st = document.createElement(\"span\"); st.className = \"thinking-line\"; st.textContent = m.statusText; body.appendChild(st); }\n      else renderMarkdownInto(body, m.content || \"\");\n    } else {\n      if (m.error) {\n        body.textContent = m.content || \"Request failed.\";\n      } else renderMarkdownInto(body, m.content || \"\");\n    }\n    col.appendChild(body);\n    var metaRow = document.createElement(\"div\"); metaRow.className = \"assistant-meta\";\n    if (m.error) {\n      var retry = document.createElement(\"button\"); retry.type = \"button\"; retry.className = \"chip\";\n      retry.textContent = \"Retry\";\n      retry.onclick = function () { regenerateFrom(index, conv); };\n      metaRow.appendChild(retry);\n    }\n    if (!m.streaming && !m.error && (m.content || \"\").trim()) {\n      var copyBtn = document.createElement(\"button\"); copyBtn.type = \"button\"; copyBtn.className = \"chip\";\n      copyBtn.innerHTML = '<svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><rect x=\"9\" y=\"9\" width=\"11\" height=\"11\" rx=\"2\"/><path d=\"M5 15V6a2 2 0 012-2h9\"/></svg><span>Copy</span>';\n      copyBtn.onclick = function () { copyText(messageText(m)); var span = copyBtn.querySelector(\"span\"); if (span) { span.textContent = \"Copied\"; copyBtn.classList.add(\"copied\"); setTimeout(function () { span.textContent = \"Copy\"; copyBtn.classList.remove(\"copied\"); }, 1200); } };\n      metaRow.appendChild(copyBtn);\n      if (window.speechSynthesis) {\n        var listenBtn = document.createElement(\"button\"); listenBtn.type = \"button\"; listenBtn.className = \"chip\";\n        listenBtn.innerHTML = '<svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><path d=\"M11 5L6 9H3v6h3l5 4V5zM15.5 8.5a5 5 0 010 7M18.5 5.5a9 9 0 010 13\"/></svg><span>Listen</span>';\n        listenBtn.onclick = function () {\n          if (activeSpeechBtn === listenBtn) { stopSpeech(); return; }\n          stopSpeech();\n          var spoken = messageText(m).replace(/```[\\s\\S]*?```/g, \" code block. \").replace(/[*_`#>|]/g, \"\").replace(/\\s+/g, \" \").trim();\n          if (!spoken) return;\n          var u = new SpeechSynthesisUtterance(spoken.slice(0, 4000)); u.rate = 1.02;\n          activeSpeech = u; activeSpeechBtn = listenBtn; listenBtn.classList.add(\"copied\");\n          var sp = listenBtn.querySelector(\"span\"); if (sp) sp.textContent = \"Stop\";\n          u.onend = u.onerror = function () { if (activeSpeechBtn === listenBtn) { activeSpeech = null; activeSpeechBtn = null; listenBtn.classList.remove(\"copied\"); if (sp) sp.textContent = \"Listen\"; } };\n          window.speechSynthesis.speak(u);\n        };\n        metaRow.appendChild(listenBtn);\n      }\n      var upBtn = document.createElement(\"button\"); upBtn.type = \"button\"; upBtn.className = \"chip\" + (meta.rating === \"up\" ? \" active-up\" : \"\"); upBtn.title = \"Helpful\";\n      upBtn.innerHTML = '<svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><path d=\"M7 10v11H4V10h3zM7 10l4-7 2 1v6h6l-2 11H7\"/></svg>';\n      upBtn.onclick = function () { meta.rating = meta.rating === \"up\" ? null : \"up\"; m.meta = meta; saveState(); renderAll(); };\n      metaRow.appendChild(upBtn);\n      var downBtn = document.createElement(\"button\"); downBtn.type = \"button\"; downBtn.className = \"chip\" + (meta.rating === \"down\" ? \" active-down\" : \"\"); downBtn.title = \"Not helpful\";\n      downBtn.innerHTML = '<svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><path d=\"M17 14V3h3v11h-3zM17 14l-4 7-2-1v-6H5l2-11h10\"/></svg>';\n      downBtn.onclick = function () { meta.rating = meta.rating === \"down\" ? null : \"down\"; m.meta = meta; saveState(); renderAll(); };\n      metaRow.appendChild(upBtn); metaRow.appendChild(downBtn);\n      var isLastAssistant = !conv.messages.slice(index + 1).some(function (x) { return x.role === \"assistant\"; });\n      if (isLastAssistant) {\n        var regen = document.createElement(\"button\"); regen.type = \"button\"; regen.className = \"chip\";\n        regen.innerHTML = '<svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\"><path d=\"M21 12a9 9 0 11-2.6-6.4M21 3v6h-6\"/></svg><span>Regenerate</span>';\n        regen.onclick = function () { regenerateFrom(index, conv); };\n        metaRow.appendChild(regen);\n      }\n      var label = assistantLabel(meta);\n      if (label) {\n        var badge = document.createElement(\"span\"); badge.className = \"chip badge\" + (meta.receipt || meta.holoio ? \" holo\" : \"\");\n        badge.textContent = label + (meta.receipt ? \" - signed\" : \"\");\n        var tip = [];\n        if (meta.layers) tip.push(\"Layers: \" + String(meta.layers).split(\",\").join(\" > \"));\n        if (meta.specialists) tip.push(\"Specialists: \" + meta.specialists);\n        if (meta.valueAdd) tip.push(\"Value: \" + String(meta.valueAdd).split(\",\").join(\", \"));\n        if (meta.receipt) tip.push(\"X-Holo-Receipt present. Self-run, unverified by an outside verifier.\");\n        tip.push(\"Self-run, canonical false.\");\n        badge.title = tip.join(\" | \");\n        metaRow.appendChild(badge);\n      }\n      if (meta.specialists) {\n        var spBadge = document.createElement(\"span\"); spBadge.className = \"chip badge holo\";\n        spBadge.textContent = \"specialist: \" + meta.specialists; metaRow.appendChild(spBadge);\n      }\n      if (meta.routeChosen) {\n        var rtBadge = document.createElement(\"span\"); rtBadge.className = \"chip badge\";\n        var rm = String(meta.routeMethod || \"graph\");\n        var isChatArrow = rm.indexOf(\"arrow-graph-chat\") === 0;\n        var rtText;\n        if (isChatArrow) {\n          var probe = meta.arrow && meta.arrow.chosen ? \"Arrow checked \" + meta.arrow.chosen + (meta.arrow.margin !== \"\" ? \" \" + Number(meta.arrow.margin).toFixed(2) : \"\") + \" < 0.35\" : \"Arrow checked\";\n          var tier = rm === \"arrow-graph-chat:fast\" ? \"Fast\" : (rm === \"arrow-graph-chat:cheap\" ? \"Cheap\" : \"graph-chat\");\n          rtText = \"route: \" + probe + \" > \" + tier + \" > \" + meta.routeChosen;\n        } else {\n          var rtMethod = rm.replace(\"arrow+genknowsub+trust+two-hop\", \"Arrow+GKS\");\n          rtText = \"route: \" + rtMethod + \" > \" + meta.routeChosen;\n          if (meta.arrow && meta.arrow.chosen && (!meta.specialists || meta.arrow.chosen === meta.routeChosen)) rtText += \" \u00b7 Arrow pick \" + meta.arrow.chosen + (meta.arrow.margin !== \"\" ? \" (\" + meta.arrow.margin + \")\" : \"\");\n        }\n        rtBadge.textContent = rtText;\n        rtBadge.title = \"Arrow graph route trace. Low-confidence Arrow probes fall back to graph chat; specialists only when margin >= 0.35. Self-run; canonical false.\";\n        metaRow.appendChild(rtBadge);\n      }\n      if (meta.pricing) {\n        var prBadge = document.createElement(\"span\"); prBadge.className = \"chip badge\";\n        prBadge.textContent = \"curve quote: \" + meta.pricing.credits + \" cr\";\n        prBadge.title = \"Live scoped bonding-curve quote (\" + meta.pricing.microUsd + \" micro-USD, global/base/variant/node compounding multipliers from paid-obligation events). Billing currently flat 2 credits/reply.\";\n        metaRow.appendChild(prBadge);\n      }\n      if (meta.layers) {\n        var lyBadge = document.createElement(\"span\"); lyBadge.className = \"chip badge\";\n        var parts = String(meta.layers).split(\",\").filter(Boolean);\n        lyBadge.textContent = \"layers: \" + parts.slice(-3).join(\" > \");\n        lyBadge.title = String(meta.layers).split(\",\").join(\" > \");\n        metaRow.appendChild(lyBadge);\n      }\n      if (meta.stopped) { var stp = document.createElement(\"span\"); stp.className = \"chip badge\"; stp.textContent = \"Stopped\"; metaRow.appendChild(stp); }\n    }\n    col.appendChild(metaRow);\n    rowA.appendChild(av); rowA.appendChild(col);\n    return rowA;\n  }\n  function renderAll() {\n    renderSidebar();\n    var conv = activeConv();\n    $(\"chatTitle\").textContent = conv && conv.messages.length ? conv.title : (tempMode ? \"Temporary chat\" : \"New chat\");\n    $(\"tempBadge\").hidden = !tempMode;\n    $(\"tempChatBtn\").classList.toggle(\"active\", tempMode);\n    $(\"exportBtn\").disabled = !(conv && conv.messages.length);\n    messagesEl.replaceChildren();\n    if (!conv || conv.messages.length === 0) {\n      emptyEl.style.display = \"\"; messagesEl.style.display = \"none\";\n    } else {\n      emptyEl.style.display = \"none\"; messagesEl.style.display = \"\";\n      conv.messages.forEach(function (m, i) { messagesEl.appendChild(buildMessageEl(m, i, conv)); });\n    }\n    updateSendButton();\n    scrollToBottom(true);\n  }\n  function scrollToBottom(force) {\n    var near = thread.scrollHeight - thread.scrollTop - thread.clientHeight < 160;\n    if (force || near) thread.scrollTop = thread.scrollHeight;\n  }\n  function updateMessageDom(conv, index, streaming) {\n    var m = conv.messages[index];\n    var old = messagesEl.children[index];\n    if (!old) { renderAll(); return; }\n    var fresh = buildMessageEl(m, index, conv);\n    // preserve streaming class based on message state\n    if (streaming) { var b = fresh.querySelector(\".assistant-body\"); if (b) { b.classList.add(\"streaming\"); } }\n    messagesEl.replaceChild(fresh, old);\n  }\n\n  /* ----- Attachments ----- */\n  function formatBytes(n) {\n    var v = Number(n || 0);\n    if (v < 1024) return v + \" B\";\n    if (v < 1048576) return (v / 1024).toFixed(1) + \" KB\";\n    return (v / 1048576).toFixed(1) + \" MB\";\n  }\n  function renderAttachTray() {\n    var tray = $(\"attachTray\"); tray.replaceChildren();\n    $(\"attachBtn\").classList.toggle(\"has-files\", pendingAtts.length > 0);\n    pendingAtts.forEach(function (att) {\n      var chip = document.createElement(\"div\"); chip.className = \"att-chip\";\n      if (att.kind === \"image\") {\n        var img = document.createElement(\"img\"); img.className = \"att-thumb\"; img.src = att.dataUrl; img.alt = att.name; chip.appendChild(img);\n      } else {\n        var b = document.createElement(\"span\"); b.className = \"att-badge\"; b.textContent = att.extLabel || \"FILE\"; chip.appendChild(b);\n      }\n      var nm = document.createElement(\"span\"); nm.className = \"att-name\"; nm.textContent = att.name + \" - \" + formatBytes(att.size); chip.appendChild(nm);\n      var rm = document.createElement(\"button\"); rm.type = \"button\"; rm.className = \"att-rm\"; rm.setAttribute(\"aria-label\", \"Remove \" + att.name); rm.textContent = \"\u00d7\";\n      rm.onclick = function () { pendingAtts = pendingAtts.filter(function (x) { return x.id !== att.id; }); renderAttachTray(); };\n      chip.appendChild(rm); tray.appendChild(chip);\n    });\n  }\n  function readAsDataURL(file) {\n    return new Promise(function (resolve, reject) { var fr = new FileReader(); fr.onload = function () { resolve(String(fr.result || \"\")); }; fr.onerror = function () { reject(fr.error); }; fr.readAsDataURL(file); });\n  }\n  function compressImage(dataUrl, mime) {\n    if (dataUrl.length <= 1800000 || mime === \"image/svg+xml\" || mime === \"image/gif\") return Promise.resolve(dataUrl);\n    return new Promise(function (resolve) {\n      var img = new Image();\n      img.onload = function () {\n        try {\n          var maxDim = 1400, w = img.naturalWidth || img.width, h = img.naturalHeight || img.height;\n          if (w > maxDim || h > maxDim) { var s = maxDim / Math.max(w, h); w = Math.round(w * s); h = Math.round(h * s); }\n          var c = document.createElement(\"canvas\"); c.width = w; c.height = h;\n          c.getContext(\"2d\").drawImage(img, 0, 0, w, h);\n          var out = c.toDataURL(\"image/jpeg\", 0.84);\n          resolve(out.length < dataUrl.length ? out : dataUrl);\n        } catch (e) { resolve(dataUrl); }\n      };\n      img.onerror = function () { resolve(dataUrl); };\n      img.src = dataUrl;\n    });\n  }\n  function addFiles(files) {\n    Array.from(files || []).forEach(function (file) {\n      if (!file) return;\n      var rawName = file.name || (\"paste-\" + nextAttId + \".png\");\n      var ext = rawName.indexOf(\".\") >= 0 ? rawName.split(\".\").pop().toLowerCase() : \"\";\n      var isImg = (file.type && file.type.indexOf(\"image/\") === 0) || [\"png\", \"jpg\", \"jpeg\", \"gif\", \"webp\", \"bmp\", \"avif\", \"svg\"].indexOf(ext) >= 0;\n      if (isImg) {\n        readAsDataURL(file).then(function (url) { return compressImage(url, file.type || \"image/png\"); }).then(function (dataUrl) {\n          pendingAtts.push({ id: nextAttId++, kind: \"image\", name: rawName, size: file.size || 0, dataUrl: dataUrl });\n          renderAttachTray();\n        }).catch(function () {});\n      } else {\n        var reader = file.text ? file.text() : readAsDataURL(file).then(function () { return \"\"; });\n        Promise.resolve(reader).then(function (txt) {\n          txt = String(txt || \"\").slice(0, 120000);\n          pendingAtts.push({ id: nextAttId++, kind: \"text\", name: rawName, size: file.size || txt.length, extLabel: (ext || \"TXT\").toUpperCase().slice(0, 6), text: txt });\n          renderAttachTray();\n        }).catch(function () {});\n      }\n    });\n  }\n\n  /* ----- Streaming ----- */\n  function setStatus(text) { statusEl.textContent = text || \"\"; }\n  function startStatusTicker(base) {\n    stopStatusTicker();\n    var started = Date.now();\n    setStatus(base);\n    statusTimer = setInterval(function () { setStatus(base + \" - \" + Math.floor((Date.now() - started) / 1000) + \"s\"); }, 1000);\n  }\n  function stopStatusTicker() { if (statusTimer) { clearInterval(statusTimer); statusTimer = null; } }\n\n  function parseErrorText(txt) {\n    try {\n      var j = JSON.parse(txt);\n      if (j && j.error) return String(j.error.message || j.error.code || j.error || txt);\n    } catch (e) {}\n    return String(txt || \"Request failed\").slice(0, 280);\n  }\n  function streamSSE(resp, onDelta, onMeta) {\n    var ctype = (resp.headers.get(\"content-type\") || \"\").toLowerCase();\n    if (ctype.indexOf(\"application/json\") >= 0) {\n      return resp.text().then(function (txt) {\n        var j = JSON.parse(txt);\n        var content = \"\";\n        if (j.choices && j.choices[0]) content = (j.choices[0].message && j.choices[0].message.content) || (j.choices[0].delta && j.choices[0].delta.content) || \"\";\n        if (!content && Array.isArray(j.output)) content = j.output.map(function (o) { return (o.content || []).map(function (c) { return c.text || \"\"; }).join(\"\"); }).join(\"\");\n        if (content) onDelta(content);\n        return content;\n      });\n    }\n    var reader = resp.body.getReader();\n    var dec = new TextDecoder();\n    var buf = \"\";\n    var acc = \"\";\n    function pump() {\n      return reader.read().then(function (res) {\n        if (res.done) {\n          if (buf.trim()) processLine(buf);\n          return acc;\n        }\n        buf += dec.decode(res.value, { stream: true });\n        var lines = buf.split(\"\\n\");\n        buf = lines.pop() || \"\";\n        for (var i = 0; i < lines.length; i++) processLine(lines[i]);\n        return pump();\n      });\n    }\n    function processLine(rawLine) {\n      var ln = String(rawLine || \"\").trim();\n      if (!ln || ln.indexOf(\"data:\") !== 0) return;\n      var payload = ln.slice(5).trim();\n      if (!payload || payload === \"[DONE]\") return;\n      try {\n        var obj = JSON.parse(payload);\n        if (obj.error) return;\n        var delta = obj.choices && obj.choices[0] && obj.choices[0].delta && obj.choices[0].delta.content;\n        if (typeof delta === \"string\" && delta) { acc += delta; onDelta(delta, acc); }\n        else if (obj.choices && obj.choices[0] && obj.choices[0].message && typeof obj.choices[0].message.content === \"string\" && !acc) {\n          acc += obj.choices[0].message.content; onDelta(acc, acc);\n        }\n      } catch (e) {}\n    }\n    return pump();\n  }\n\n  function historyForApi(conv) {\n    var out = [];\n    conv.messages.forEach(function (m) {\n      if (m.streaming || m.error) return;\n      if (m.role === \"user\" || m.role === \"assistant\") {\n        var content = m.content;\n        if (!content) return;\n        out.push({ role: m.role, content: content });\n      }\n    });\n    return out.slice(-16);\n  }\n\n  function isGraphChat(m) {\n    return Boolean(m && (m.domain === \"chat\" || m.chat === true || /\\/v1\\/chat\\/completions\\/?$/.test(String(m.endpoint || \"\")) || m.helper === true || m.id === \"holoio-chat\" || m.id === \"holoio-vision\"));\n  }\n  function isGraphSpecialist(m) {\n    return Boolean(m && (/^specialist:/.test(String(m.domain || \"\")) || /\\/specialist\\/?$/.test(String(m.endpoint || \"\"))));\n  }\n  function pickRequestSpec(conv, regen) {\n    if (!chatKey) return { kind: \"need_key\" };\n    if (credits !== null && credits < 2) return { kind: \"no_credits\" };\n    var chats = holoModels.filter(isGraphChat);\n    var specs = holoModels.filter(isGraphSpecialist);\n    if (mode.indexOf(\"model:\") === 0) {\n      var mid0 = mode.slice(6);\n      if (specs.some(function (m) { return m.id === mid0 || m.holoio_id === mid0; })) return { kind: \"chat-paid\", model: mid0 };\n      if (chats.some(function (m) { return m.id === mid0 || m.holoio_id === mid0; })) return { kind: \"chat-paid\", model: mid0 };\n    }\n    if (mode === \"fast\") return { kind: \"chat-paid\", model: \"auto:fast\" };\n    if (mode === \"cheap\") return { kind: \"chat-paid\", model: \"auto:cheap\" };\n    if (chats.length || specs.length) return { kind: \"chat-paid\", model: \"auto\" };\n    if (chats.length) {\n      var preferred = chats.find(function (m) { return /qwen4/i.test(String(m.id || \"\")) || /qwen4/i.test(String(m.model || \"\")); }) || chats[0];\n      return { kind: \"chat-paid\", model: preferred.id };\n    }\n    if (mode.indexOf(\"model:\") === 0) {\n      var mid = mode.slice(6);\n      if (/^holoio/i.test(mid) && holoModels.some(function (m) { return m.id === mid; })) return { kind: \"holoio\", model: mid };\n    }\n    var proto = holoModels.filter(function (m) { return !isGraphChat(m); });\n    if (proto.length) return { kind: \"holoio\", model: proto[0].id };\n    return { kind: \"holoio\", model: \"holoio-2\" };\n  }\n\n  function doRequest(spec, conv, msg, msgIndex, triedFallback) {\n    var history = historyForApi(conv);\n    var headers = { \"Content-Type\": \"application/json\", \"Accept\": \"text/event-stream\" };\n    var sentKey = spec.kind === \"chat-paid\" || (spec.kind === \"holoio\" && !!chatKey);\n    if (sentKey) { headers[\"X-Holosol-Session\"] = chatKey; headers[\"X-Aichat-Require-Text\"] = \"1\"; }\n    var body = { model: spec.model, messages: history, stream: true };\n    if (sentKey) body.max_tokens = 2048;\n    abortController = new AbortController();\n    msg.statusText = \"Thinking\";\n    updateMessageDom(conv, msgIndex, true);\n    startStatusTicker(\"Thinking\");\n    return fetch(\"/v1/chat/completions\", {\n      method: \"POST\", headers: headers, body: JSON.stringify(body),\n      signal: abortController.signal, cache: \"no-store\", redirect: \"error\"\n    }).then(function (resp) {\n      if (!resp.ok) {\n        return resp.text().catch(function () { return \"HTTP \" + resp.status; }).then(function (txt) {\n          var err = new Error(parseErrorText(txt));\n          err.status = resp.status; err.bodyText = txt;\n          throw err;\n        });\n      }\n      if (sentKey) {\n        var remHdr = resp.headers.get(\"X-Holosol-Credits-Remaining\");\n        var rem = remHdr === null || remHdr === \"\" ? NaN : Number(remHdr);\n        if (Number.isFinite(rem)) { credits = rem; updatePills(); refreshAccountUI(); }\n        else { checkSavedKey(); }\n      }\n      var resolved = resp.headers.get(\"X-Aichat-Resolved-Model\") || \"\";\n      var receipt = resp.headers.get(\"x-holo-receipt\") || \"\";\n      var helper = resp.headers.get(\"X-Holoio-Helper\") || \"\";\n      var meta = { model: spec.model };\n      if (spec.kind === \"holoio\") meta.holoio = true;\n      if (helper) meta.helper = helper;\n      if (resolved) meta.resolved = resolved;\n      if (receipt) meta.receipt = receipt.slice(0, 120);\n      var hSpecs = resp.headers.get(\"X-Holoio-Specialists\") || \"\";\n      var hLayers = resp.headers.get(\"X-Holoio-Layers\") || \"\";\n      var hRouteChosen = resp.headers.get(\"X-Holoio-Route-Chosen\") || \"\";\n      var hRouteMethod = resp.headers.get(\"X-Holoio-Route-Method\") || \"\";\n      var hRouteCands = resp.headers.get(\"X-Holoio-Route-Candidates\") || \"\";\n      var hValueAdd = resp.headers.get(\"X-Holoio-Value-Add\") || \"\";\n      var hArrowChosen = resp.headers.get(\"X-Holoio-Arrow-Chosen\") || \"\";\n      var hArrowMargin = resp.headers.get(\"X-Holoio-Arrow-Margin\") || \"\";\n      var hArrowGks = resp.headers.get(\"X-Holoio-Arrow-Gks\") || \"\";\n      var hArrowCands = resp.headers.get(\"X-Holoio-Arrow-Candidates\") || \"\";\n      var hArrowGated = resp.headers.get(\"X-Holoio-Arrow-Gated\") || \"\";\n      var hPriceUsd = resp.headers.get(\"X-Holoio-Price-Micro-USD\") || \"\";\n      var hPriceCr = resp.headers.get(\"X-Holoio-Price-Credits\") || \"\";\n      var hPriceMode = resp.headers.get(\"X-Holoio-Price-Mode\") || \"\";\n      if (hPriceUsd || hPriceCr) meta.pricing = { microUsd: hPriceUsd, credits: hPriceCr, mode: hPriceMode };\n      if (hArrowChosen) meta.arrow = { chosen: hArrowChosen, margin: hArrowMargin, gks: hArrowGks, candidates: hArrowCands, gated: hArrowGated };\n      if (hSpecs && hSpecs !== \"none\") meta.specialists = hSpecs;\n      if (hLayers) meta.layers = hLayers;\n      if (hRouteChosen) meta.routeChosen = hRouteChosen;\n      if (hRouteMethod) meta.routeMethod = hRouteMethod;\n      if (hRouteCands) meta.routeCandidates = hRouteCands;\n      if (hValueAdd) meta.valueAdd = hValueAdd;\n      msg.meta = Object.assign({}, msg.meta || {}, meta);\n      startStatusTicker(spec.kind === \"holoio\" ? \"HoloIO running\" : \"Writing\");\n      var lastPaint = 0;\n      return streamSSE(resp, function (delta, acc) {\n        msg.content = acc;\n        msg.statusText = \"\";\n        var now = Date.now();\n        if (now - lastPaint > 55) {\n          lastPaint = now;\n          updateMessageDom(conv, msgIndex, true);\n          scrollToBottom(false);\n        }\n      }).then(function (acc) {\n        if (!acc || !String(acc).trim()) throw new Error(\"No text returned. Try again.\");\n        msg.content = acc;\n        msg.streaming = false;\n        return acc;\n      });\n    }).catch(function (err) {\n      if (err && err.name === \"AbortError\") {\n        msg.streaming = false;\n        if (!msg.content) msg.error = true;\n        msg.meta = Object.assign({}, msg.meta || {}, { stopped: true });\n        return \"stopped\";\n      }\n      if (err && err.status === 404) {\n        msg.error = true; msg.content = \"Model unavailable: \" + (err.message || \"not found\") + \". Try Auto.\";\n      } else {\n        msg.error = true; msg.content = (err && err.message ? err.message : \"Request failed\") || \"Request failed\";\n      }\n      msg.streaming = false;\n      return \"error\";\n    });\n  }\n\n  function runCompletion(conv, msg, msgIndex) {\n    return new Promise(function (resolve) {\n      var spec = pickRequestSpec(conv, false);\n      busy = true; updateSendButton();\n      updateMessageDom(conv, msgIndex, true);\n      doRequest(spec, conv, msg, msgIndex, false).then(function (outcome) {\n        stopStatusTicker(); abortController = null; busy = false;\n        if (outcome === \"error\" && !msg.content) { msg.content = \"Request failed.\"; }\n        if (msg.content && msg.content.trim()) {\n          if (!msg.meta) msg.meta = {};\n          msg.meta.model = msg.meta.model || spec.model;\n        }\n        conv.updated = Date.now();\n        if (conv.title === \"New chat\") {\n          var firstUser = conv.messages.find(function (m) { return m.role === \"user\"; });\n          if (firstUser) conv.title = titleFrom(messageText(firstUser));\n        }\n        saveState(); renderAll(); updatePills(); updateSendButton(); setStatus(\"\");\n        resolve();\n      });\n    });\n  }\n  function regenerateFrom(index, conv) {\n    if (busy) return;\n    if (conv.messages[index] && conv.messages[index].role === \"assistant\") conv.messages.splice(index);\n    if (!conv.messages.length || conv.messages[conv.messages.length - 1].role !== \"user\") { renderAll(); return; }\n    conv.messages.push({ role: \"assistant\", content: \"\", streaming: true, meta: {}, ts: Date.now() });\n    var msgIndex = conv.messages.length - 1;\n    var msg = conv.messages[msgIndex];\n    if (emptyEl) emptyEl.style.display = \"none\";\n    messagesEl.style.display = \"\";\n    renderAll();\n    runCompletion(conv, msg, msgIndex);\n  }\n\n  function sendMessage(overrideText) {\n    if (busy) return;\n    stopSpeech();\n    var text = typeof overrideText === \"string\" ? overrideText : promptEl.value.trim();\n    if (!text && pendingAtts.length === 0) return;\n    var specPre = pickRequestSpec(activeConv() || { messages: [] }, false);\n    if (specPre.kind === \"need_key\") { openSheet(\"accountModal\"); setAcctMsg(\"Chat uses 2 credits per reply. Add credits or connect a key below.\", \"err\"); return; }\n    if (specPre.kind === \"no_credits\") { openSheet(\"accountModal\"); setAcctMsg(\"Under 2 credits left. Add credits to continue.\", \"err\"); return; }\n    var conv = ensureConv();\n    var atts = pendingAtts.splice(0);\n    renderAttachTray();\n    var textAtts = atts.filter(function (a) { return a.kind === \"text\"; });\n    var imgAtts = atts.filter(function (a) { return a.kind === \"image\"; });\n    var textParts = [];\n    if (text) textParts.push(text);\n    textAtts.forEach(function (ta) { textParts.push(\"[File: \" + ta.name + \" (\" + formatBytes(ta.size) + \")]\\n```\" + (ta.extLabel || \"\").toLowerCase() + \"\\n\" + ta.text + \"\\n```\"); });\n    var combined = textParts.join(\"\\n\\n\") || \"Analyze the attached image(s).\";\n    var outbound;\n    if (imgAtts.length > 0) {\n      outbound = [{ type: \"text\", text: combined }];\n      imgAtts.forEach(function (ia) { outbound.push({ type: \"image_url\", image_url: { url: ia.dataUrl } }); });\n    } else outbound = combined;\n    var storedContent = combined;\n    var userMsg = { role: \"user\", content: outbound, ts: Date.now(), attachments: atts.map(function (a) { return a.kind === \"image\" ? { kind: \"image\", name: a.name, dataUrl: a.dataUrl } : { kind: \"text\", name: a.name, extLabel: a.extLabel, size: a.size }; }) };\n    conv.messages.push(userMsg);\n    if (conv.title === \"New chat\") conv.title = titleFrom(text || (atts[0] && atts[0].name) || \"New chat\");\n    conv.messages.push({ role: \"assistant\", content: \"\", streaming: true, meta: {}, ts: Date.now() });\n    var msgIndex = conv.messages.length - 1;\n    var msg = conv.messages[msgIndex];\n    promptEl.value = \"\"; autoGrow();\n    conv.updated = Date.now();\n    renderAll(); saveState();\n    runCompletion(conv, msg, msgIndex);\n  }\n\n  function updateSendButton() {\n    if (busy) {\n      sendBtn.classList.add(\"stop\");\n      sendBtn.setAttribute(\"aria-label\", \"Stop\");\n      sendBtn.innerHTML = '<span class=\"stop-square\"></span>';\n      sendBtn.disabled = false;\n    } else {\n      sendBtn.classList.remove(\"stop\");\n      sendBtn.setAttribute(\"aria-label\", \"Send\");\n      sendBtn.innerHTML = '<svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2.4\"><path d=\"M12 19V5M5 12l7-7 7 7\"/></svg>';\n      var has = promptEl.value.trim().length > 0 || pendingAtts.length > 0;\n      sendBtn.disabled = !has;\n    }\n  }\n  function autoGrow() {\n    promptEl.style.height = \"auto\";\n    promptEl.style.height = Math.min(168, Math.max(24, promptEl.scrollHeight)) + \"px\";\n    updateSendButton();\n  }\n\n  /* ----- Account ----- */\n  function setAcctMsg(text, cls) { var el = $(\"acctMsg\"); el.textContent = text || \"\"; el.className = \"acct-msg\" + (cls ? \" \" + cls : \"\"); }\n  function refreshAccountUI() {\n    $(\"acctTier\").textContent = chatKey ? \"Prepaid key\" : \"No key\";\n    $(\"acctCredits\").textContent = chatKey ? (credits === null ? \"Checking\" : credits.toLocaleString(\"en-US\") + \" credits\") : \"No key\";\n    $(\"acctSub\").textContent = chatKey ? \"Key connected. Credits update from the shared Holosol balance.\" : \"Every chat and protocol call charges 2 credits per reply ($0.0001) and creates a paid obligation for model/node/operator pools. Add credits to chat.\";\n    $(\"keyConnected\").hidden = !chatKey;\n    $(\"keyConnect\").hidden = !!chatKey;\n    updatePills();\n  }\n  function connectKey() {\n    var raw = $(\"keyInput\").value.trim();\n    if (!raw) { setAcctMsg(\"Paste a Holosol API key first.\", \"err\"); return; }\n    $(\"connectBtn\").disabled = true; setAcctMsg(\"Checking balance...\", \"\");\n    fetch(\"/api/v1/key\", { headers: { \"X-Holosol-Session\": raw }, cache: \"no-store\", redirect: \"error\" }).then(function (r) {\n      if (!r.ok) throw new Error(\"Key not recognized. Copy the key again from Holosol.\");\n      return r.json();\n    }).then(function (j) {\n      var data = j && j.data ? j.data : j;\n      if (!data || data.label === \"invalid-holosol-key\") throw new Error(\"Key not recognized. Copy the key again from Holosol.\");\n      if (data.verified !== true || !Number.isSafeInteger(data.credits_remaining)) throw new Error(\"Could not verify this key.\");\n      if (data.is_free_tier === true) throw new Error(\"Trial keys have the same 512-token limit as free chat.\");\n      if (data.credits_remaining < 2) throw new Error(\"Under 2 credits left. Add credits to chat.\");\n      if (data.is_free_tier !== false || data.max_completion_tokens !== 4096) throw new Error(\"Could not verify this key.\");\n      chatKey = raw; credits = data.credits_remaining;\n      $(\"keyInput\").value = \"\"; saveState(); refreshAccountUI();\n      setAcctMsg(\"Connected. \" + credits.toLocaleString(\"en-US\") + \" credits left.\", \"ok\");\n      loadModels();\n      showToast(\"Key connected\");\n    }).catch(function (e) {\n      $(\"connectBtn\").disabled = false;\n      setAcctMsg(e && e.message ? e.message : \"Could not check balance.\", \"err\");\n    }).finally(function () { $(\"connectBtn\").disabled = false; });\n  }\n  function disconnectKey() {\n    chatKey = \"\"; credits = null; saveState(); refreshAccountUI(); setAcctMsg(\"Key disconnected. Connect a key or add credits to chat.\", \"ok\");\n  }\n  function checkSavedKey() {\n    if (!chatKey) { refreshAccountUI(); return; }\n    setStatus(\"\");\n    fetch(\"/api/v1/key\", { headers: { \"X-Holosol-Session\": chatKey }, cache: \"no-store\", redirect: \"error\" }).then(function (r) { return r.ok ? r.json() : null; }).then(function (j) {\n      var data = j && j.data ? j.data : j;\n      if (data && data.verified === true && Number.isSafeInteger(data.credits_remaining) && data.is_free_tier === false) {\n        credits = data.credits_remaining;\n      } else if (data && data.verified === true && data.is_free_tier === true) {\n        credits = data.credits_remaining;\n      }\n      refreshAccountUI();\n    }).catch(function () { refreshAccountUI(); });\n  }\n\n  /* ----- Same-site top-up: Stripe card + browser-wallet x402 upto + direct claim ----- */\n  var TOPUP_PACKS = [\n    { id: \"micro\", label: \"$0.01\", credits: 200, sub: \"200 cr\", usd: 0.01 },\n    { id: \"try\", label: \"$1\", credits: 20000, sub: \"20k cr\", usd: 1 },\n    { id: \"starter\", label: \"$9\", credits: 180000, sub: \"180k cr\", usd: 9 },\n    { id: \"pro\", label: \"$29\", credits: 580000, sub: \"580k cr\", usd: 29 },\n    { id: \"scale\", label: \"$99\", credits: 1980000, sub: \"1.98M cr\", usd: 99 }\n  ];\n  var selectedPack = \"try\";\n  var payMethod = \"card\";\n  var topupPoll = null;\n  var topupBusy = false;\n  var selectedWalletId = null;\n  var selectedNetwork = \"eip155:8453\";\n  var eip6963List = [];\n  var walletConnected = null;\n  var WC_PROJECT_ID = \"f6d730d80000c47fa35b4fd49aa680a0\";\n  var SOL_NETWORK = \"solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp\";\n  var SOL_CHAINS = [\n    { id: \"eip155:8453\", label: \"Base\" }, { id: \"eip155:1\", label: \"Ethereum\" }, { id: \"eip155:10\", label: \"Optimism\" },\n    { id: \"eip155:137\", label: \"Polygon\" }, { id: \"eip155:42161\", label: \"Arbitrum\" }, { id: \"eip155:56\", label: \"BNB Chain\" }\n  ];\n\n  function setTopupMsg(text, cls) { var el = $(\"topupMsg\"); el.textContent = text || \"\"; el.className = \"acct-msg\" + (cls ? \" \" + cls : \"\"); }\n  function customAmount() {\n    var el = $(\"customUsd\");\n    var v = el ? Number(el.value) : NaN;\n    return Number.isFinite(v) ? Math.round(v * 100) / 100 : NaN;\n  }\n  function selectedPackObj() {\n    if (selectedPack === \"custom\") {\n      var v = customAmount();\n      var usd = Number.isFinite(v) && v > 0 ? v : 0;\n      return { id: \"custom\", label: \"$\" + usd.toFixed(2), credits: Math.floor(usd * 20000), sub: \"custom\", usd: usd };\n    }\n    return TOPUP_PACKS.find(function (p) { return p.id === selectedPack; }) || TOPUP_PACKS[1];\n  }\n  function detectEvmProviders() {\n    var list = [];\n    eip6963List.forEach(function (d) {\n      var nm0 = String((d.info && d.info.name) || \"EVM wallet\");\n      if (nm0.toLowerCase().indexOf(\"phantom\") >= 0) return;\n      list.push({ id: \"eip6963:\" + ((d.info && d.info.uuid) || nm0), name: nm0, kind: \"evm\", provider: d.provider, icon: (d.info && d.info.icon) || \"\", tag: \"EVM\" });\n    });\n    function addEvm(name, provider) {\n      if (!provider) return;\n      if (list.some(function (x) { return x.provider === provider; })) return;\n      list.push({ id: \"evm:\" + name, name: name, kind: \"evm\", provider: provider, icon: \"\", tag: \"EVM\" });\n    }\n    addEvm(\"Backpack\", window.backpack && window.backpack.ethereum);\n    if (!list.length && window.ethereum) {\n      var nm = \"Browser wallet\";\n      try {\n        if (window.ethereum.isMetaMask) nm = \"MetaMask\";\n        else if (window.ethereum.isRabby) nm = \"Rabby\";\n        else if (window.ethereum.isCoinbaseWallet) nm = \"Coinbase Wallet\";\n        else if (window.ethereum.isBraveWallet) nm = \"Brave Wallet\";\n        else if (window.ethereum.isOKExWallet) nm = \"OKX Wallet\";\n      } catch (e) {}\n      list.push({ id: \"injected:evm\", name: nm, kind: \"evm\", provider: window.ethereum, icon: \"\", tag: \"EVM\" });\n    }\n    return list;\n  }\n  function detectSolanaProviders() {\n    var list = [], seen = [];\n    function add(name, provider) {\n      if (!provider || seen.indexOf(provider) >= 0) return;\n      seen.push(provider);\n      list.push({ id: \"solana:\" + name, name: name, kind: \"solana\", provider: provider, icon: \"\", tag: \"Solana\" });\n    }\n    add(\"Phantom\", (window.phantom && window.phantom.solana) || (window.solana && window.solana.isPhantom ? window.solana : null));\n    add(\"Backpack\", window.backpack && window.backpack.solana);\n    add(\"Solflare\", window.solflare && window.solflare.isSolflare ? window.solflare : null);\n    add(\"Solana wallet\", window.solana && !window.solana.isPhantom ? window.solana : null);\n    return list;\n  }\n  function getWalletCatalog() {\n    var list = detectEvmProviders().concat(detectSolanaProviders());\n    list.push({ id: \"walletconnect:evm\", name: \"WalletConnect\", kind: \"walletconnect-evm\", provider: null, icon: \"\", tag: \"EVM\" });\n    list.push({ id: \"walletconnect:solana\", name: \"WalletConnect Solana\", kind: \"walletconnect-solana\", provider: null, icon: \"\", tag: \"Solana\" });\n    return list;\n  }\n  function selectedWalletObj() {\n    var list = getWalletCatalog();\n    var w = list.find(function (x) { return x.id === selectedWalletId; });\n    if (!w) { w = list[0] || null; selectedWalletId = w ? w.id : null; }\n    return w;\n  }\n  function walletNetworkFor(w) {\n    if (!w) return selectedNetwork;\n    if (w.kind === \"solana\" || w.kind === \"walletconnect-solana\") { selectedNetwork = SOL_NETWORK; return selectedNetwork; }\n    if (w.kind === \"multi\") {\n      if (selectedNetwork === SOL_NETWORK) return SOL_NETWORK;\n      var valid = SOL_CHAINS.some(function (c) { return c.id === selectedNetwork; });\n      if (!valid) selectedNetwork = \"eip155:8453\";\n      return selectedNetwork;\n    }\n    if (selectedNetwork === SOL_NETWORK || !selectedNetwork) selectedNetwork = \"eip155:8453\";\n    return selectedNetwork;\n  }\n  function chainShortLabel(net) {\n    if (net === SOL_NETWORK) return \"Solana\";\n    var c = SOL_CHAINS.find(function (x) { return x.id === net; });\n    return c ? c.label : \"Base\";\n  }\n  function renderWalletSelector() {\n    var grid = $(\"walletGrid\"); if (!grid) return;\n    grid.replaceChildren();\n    var list = getWalletCatalog();\n    var w = selectedWalletObj();\n    list.forEach(function (item) {\n      var b = document.createElement(\"button\");\n      b.type = \"button\"; b.className = \"wallet-btn\" + (w && item.id === w.id ? \" selected\" : \"\");\n      if (item.icon && /^data:image\\//.test(item.icon)) {\n        var img = document.createElement(\"img\"); img.src = item.icon; img.alt = \"\"; b.appendChild(img);\n      } else {\n        var ic = document.createElement(\"span\"); ic.className = \"wallet-ico\"; ic.textContent = item.name.slice(0, 1); b.appendChild(ic);\n      }\n      var dup = list.filter(function (x) { return x.name === item.name; }).length > 1;\n      var nm = document.createElement(\"span\"); nm.className = \"wname\"; nm.textContent = dup ? item.name + \" \" + item.tag : item.name; b.appendChild(nm);\n      var tg = document.createElement(\"span\"); tg.className = \"wtag\"; tg.textContent = item.tag; b.appendChild(tg);\n      b.onclick = function () { selectedWalletId = item.id; walletConnected = null; renderTopup(); };\n      grid.appendChild(b);\n    });\n    var chips = $(\"chainChips\"); chips.replaceChildren();\n    if (w && (w.kind === \"solana\" || w.kind === \"walletconnect-solana\")) {\n      selectedNetwork = SOL_NETWORK;\n      var cb = document.createElement(\"button\"); cb.type = \"button\"; cb.className = \"chain-chip selected\"; cb.textContent = \"Solana - USDC\"; chips.appendChild(cb);\n    } else if (w) {\n      if (w.kind === \"multi\") {\n        var scb = document.createElement(\"button\"); scb.type = \"button\"; scb.className = \"chain-chip\" + (selectedNetwork === SOL_NETWORK ? \" selected\" : \"\"); scb.textContent = \"Solana\";\n        scb.onclick = function () { selectedNetwork = SOL_NETWORK; renderTopup(); };\n        chips.appendChild(scb);\n      }\n      if (selectedNetwork === SOL_NETWORK && w.kind !== \"multi\") selectedNetwork = \"eip155:8453\";\n      SOL_CHAINS.forEach(function (c) {\n        var cb = document.createElement(\"button\"); cb.type = \"button\"; cb.className = \"chain-chip\" + (selectedNetwork === c.id ? \" selected\" : \"\");\n        cb.textContent = c.label;\n        cb.onclick = function () { selectedNetwork = c.id; renderTopup(); };\n        chips.appendChild(cb);\n      });\n    }\n    var hint = $(\"walletHint\");\n    if (!w) { hint.textContent = \"No browser wallet detected. Use WalletConnect or card.\"; }\n    else if (walletConnected && walletConnected.id === w.id) { hint.textContent = \"Connected: \" + walletConnected.address.slice(0, 6) + \"...\" + walletConnected.address.slice(-4) + \" on \" + chainShortLabel(walletNetworkFor(w)); }\n    else if (w.kind === \"multi\") { hint.textContent = w.name + \" supports EVM and Solana. Selected: \" + chainShortLabel(walletNetworkFor(w)) + (walletNetworkFor(w) === SOL_NETWORK ? \" (x402 exact USDC).\" : \" (x402 upto USDC).\"); }\n    else if (w.kind === \"walletconnect-evm\") { hint.textContent = \"WalletConnect opens a QR / deep link for any WalletConnect wallet on \" + chainShortLabel(walletNetworkFor(w)) + \".\"; }\n    else if (w.kind === \"walletconnect-solana\") { hint.textContent = \"WalletConnect Solana opens a QR / deep link for Solana wallets. Sends USDC on Solana and auto-claims credits.\"; }\n    else if (w.kind === \"solana\") { hint.textContent = \"Sends USDC on Solana via \" + w.name + \"; wallet pays network fee; credits auto-claim.\"; }\n    else { hint.textContent = \"Pays USDC on \" + chainShortLabel(walletNetworkFor(w)) + \" via \" + w.name + \" with x402 upto (one Permit2 signature).\"; }\n  }\n  function renderTopup() {\n    var grid = $(\"packGrid\"); if (!grid) return;\n    grid.replaceChildren();\n    TOPUP_PACKS.forEach(function (p) {\n      var b = document.createElement(\"button\");\n      b.type = \"button\"; b.className = \"pack-btn\" + (p.id === selectedPack ? \" selected\" : \"\");\n      var strong = document.createElement(\"strong\"); strong.textContent = p.label;\n      var span = document.createElement(\"span\"); span.textContent = p.sub;\n      b.appendChild(strong); b.appendChild(span);\n      b.onclick = function () { selectedPack = p.id; renderTopup(); };\n      grid.appendChild(b);\n    });\n    var cbBtn = document.createElement(\"button\");\n    cbBtn.type = \"button\"; cbBtn.className = \"pack-btn\" + (selectedPack === \"custom\" ? \" selected\" : \"\");\n    var cbStrong = document.createElement(\"strong\"); cbStrong.textContent = \"Custom\";\n    var cbSpan = document.createElement(\"span\"); cbSpan.textContent = \"any amount\";\n    cbBtn.appendChild(cbStrong); cbBtn.appendChild(cbSpan);\n    cbBtn.onclick = function () { selectedPack = \"custom\"; renderTopup(); var el = $(\"customUsd\"); if (el && !el.value) el.value = \"5\"; if (el) el.focus(); };\n    grid.appendChild(cbBtn);\n    $(\"customRow\").style.display = selectedPack === \"custom\" ? \"flex\" : \"none\";\n    document.querySelectorAll(\"#payMethod button\").forEach(function (b) {\n      b.classList.toggle(\"selected\", b.getAttribute(\"data-method\") === payMethod);\n    });\n    $(\"walletBox\").style.display = payMethod === \"wallet\" ? \"block\" : \"none\";\n    if (payMethod === \"wallet\") renderWalletSelector();\n    var pack = selectedPackObj();\n    var w = selectedWalletObj();\n    var net = walletNetworkFor(w);\n    var minUsd = payMethod === \"card\" ? 0.5 : 0.01;\n    var customBad = selectedPack === \"custom\" && (!pack.usd || pack.usd < minUsd || pack.usd > 500);\n    $(\"topupCta\").textContent = selectedPack === \"custom\" && !pack.usd\n      ? \"Enter a custom amount\"\n      : (payMethod === \"card\" ? \"Pay \" + pack.label + \" by card\" : (w ? \"Pay \" + pack.label + \" with \" + w.name + \" on \" + chainShortLabel(net) : \"Pay \" + pack.label + \" with wallet\"));\n    $(\"topupCta\").disabled = topupBusy || (payMethod === \"wallet\" && !w) || customBad;\n    $(\"topupNote\").textContent = payMethod === \"card\"\n      ? \"Stripe opens in a new window; credits appear here automatically after payment.\"\n      : \"Pick a browser wallet and chain. EVM uses x402 upto Permit2 on USDC. Solana sends USDC from your wallet and auto-claims credits. WalletConnect supported for both.\";\n  }\n  function extractKeyFrom(obj) {\n    if (!obj || typeof obj !== \"object\") return \"\";\n    var vals = [obj.sessionToken, obj.token, obj.key, obj.data && obj.data.sessionToken, obj.data && obj.data.token, obj.session && obj.session.token];\n    for (var i = 0; i < vals.length; i++) if (typeof vals[i] === \"string\" && /^hs_[A-Za-z0-9_-]{8,80}$/.test(vals[i])) return vals[i];\n    return \"\";\n  }\n  function extractCreditsFrom(obj, fallback) {\n    if (!obj || typeof obj !== \"object\") return fallback;\n    var v = obj.creditsRemaining ?? obj.creditsGranted ?? obj.credits ?? obj.balance ?? (obj.data && (obj.data.creditsRemaining ?? obj.data.credits)) ?? (obj.session && obj.session.creditsRemaining);\n    return Number.isFinite(Number(v)) ? Number(v) : fallback;\n  }\n  function adoptKey(raw, creditsVal, source) {\n    if (!raw) return;\n    chatKey = raw;\n    if (creditsVal !== null && creditsVal !== undefined && Number.isFinite(Number(creditsVal))) credits = Number(creditsVal);\n    saveState(); refreshAccountUI(); loadModels();\n    setTopupMsg(source + \" credited. Key connected.\", \"ok\");\n    setAcctMsg(\"Key connected from \" + source + \".\", \"ok\");\n    showToast(source + \" credits added\");\n    checkSavedKey();\n  }\n  function stopTopupPoll() { if (topupPoll) { clearInterval(topupPoll); topupPoll = null; } }\n  function startStripeTopup() {\n    if (topupBusy) return;\n    var pack = selectedPackObj();\n    topupBusy = true; renderTopup(); setTopupMsg(\"Opening Stripe checkout...\", \"\");\n    var popup = null;\n    try { popup = window.open(\"\", \"aichat-stripe\", \"width=480,height=760,noopener=no\"); } catch (e) {}\n    fetch(\"/api/stripe/checkout\", {\n      method: \"POST\", headers: { \"Content-Type\": \"application/json\" },\n      body: JSON.stringify(Object.assign({ packId: pack.id }, pack.id === \"custom\" ? { amount_usd: pack.usd } : {}, chatKey ? { topUpToken: chatKey } : {}))\n    }).then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); }).then(function (res) {\n      if (!res.ok || !res.j || !res.j.ok || !res.j.url) throw new Error((res.j && res.j.error) || \"Stripe checkout failed\");\n      var sid = res.j.id;\n      if (popup && !popup.closed) popup.location.href = res.j.url;\n      else if (!popup) { setTopupMsg(\"Popup blocked. Allow popups for aichat.fyi and try again.\", \"err\"); topupBusy = false; renderTopup(); return; }\n      setTopupMsg(\"Complete payment in the Stripe window. Waiting for confirmation...\", \"\");\n      if (topupPoll) clearInterval(topupPoll);\n      var tries = 0;\n      topupPoll = setInterval(function () {\n        tries++;\n        if (tries > 240) { stopTopupPoll(); topupBusy = false; renderTopup(); setTopupMsg(\"Timed out waiting for Stripe. If you paid, reopen account to check.\", \"err\"); return; }\n        fetch(\"/api/stripe/claim?session_id=\" + encodeURIComponent(sid), { cache: \"no-store\" }).then(function (r) { return r.ok ? r.json() : null; }).then(function (j) {\n          if (!j) return;\n          var key = extractKeyFrom(j);\n          if (!key) return;\n          stopTopupPoll(); topupBusy = false; renderTopup();\n          adoptKey(key, extractCreditsFrom(j, pack.credits), \"Stripe \" + pack.label);\n        }).catch(function () {});\n      }, 2600);\n      setTimeout(function () { /* keep polling until paid or timeout */ }, 0);\n    }).catch(function (e) {\n      topupBusy = false; renderTopup();\n      if (popup && !popup.closed) { try { popup.close(); } catch (err) {} }\n      setTopupMsg(e && e.message ? e.message : \"Stripe checkout failed\", \"err\");\n    });\n  }\n  function waitForEthTx(hash) {\n    return new Promise(function (resolve, reject) {\n      var tries = 0;\n      var t = setInterval(function () {\n        tries++;\n        window.ethereum.request({ method: \"eth_getTransactionReceipt\", params: [hash] }).then(function (r) {\n          if (r) { clearInterval(t); if (r.status && r.status !== \"0x1\") reject(new Error(\"Approval transaction failed\")); else resolve(r); }\n          else if (tries > 90) { clearInterval(t); reject(new Error(\"Approval timed out\")); }\n        }).catch(function () {});\n      }, 1200);\n    });\n  }\n  function pad32(hexNo0x) { return String(hexNo0x).toLowerCase().replace(/^0x/, \"\").padStart(64, \"0\"); }\n  function randomNonceHex() {\n    var bytes = new Uint8Array(32);\n    if (window.crypto && crypto.getRandomValues) crypto.getRandomValues(bytes); else for (var i = 0; i < 32; i++) bytes[i] = Math.floor(Math.random() * 256);\n    return \"0x\" + Array.from(bytes).map(function (b) { return b.toString(16).padStart(2, \"0\"); }).join(\"\");\n  }\n  async function getEvmProviderFor(w, network) {\n    if (w.kind === \"evm\" || w.kind === \"multi\") return w.provider;\n    if (w.kind === \"walletconnect-evm\") {\n      const mod = await import(\"https://esm.sh/@walletconnect/ethereum-provider@2.26.2\");\n      const EthereumProvider = mod.EthereumProvider || (mod.default && mod.default.EthereumProvider) || mod.default;\n      if (window.__wcEth) { try { await window.__wcEth.disconnect(); } catch (e) {} window.__wcEth = null; }\n      const provider = await EthereumProvider.init({\n        projectId: WC_PROJECT_ID,\n        optionalChains: [8453, 1, 10, 137, 42161, 56],\n        showQrModal: true,\n        metadata: { name: \"aichat.fyi\", description: \"HoloIO chat and credits\", url: \"https://aichat.fyi\", icons: [\"https://aichat.fyi/og.svg\"] },\n        rpcMap: { 8453: \"https://mainnet.base.org\", 1: \"https://ethereum-rpc.publicnode.com\", 10: \"https://mainnet.optimism.io\", 137: \"https://polygon-rpc.com\", 42161: \"https://arb1.arbitrum.io/rpc\", 56: \"https://bsc-dataseed.binance.org\" }\n      });\n      await provider.connect();\n      window.__wcEth = provider;\n      return provider;\n    }\n    throw new Error(\"Unsupported EVM wallet\");\n  }\n  async function startWalletTopup(wallet, network) {\n    if (topupBusy) return;\n    var pack = selectedPackObj();\n    topupBusy = true; renderTopup(); setTopupMsg(\"Connecting \" + wallet.name + \"...\", \"\");\n    var owner = \"\", requirement = null, permit2 = null, typedMessage = null, chainCfg = null;\n    try {\n      var provider = await getEvmProviderFor(wallet, network);\n      wallet.provider = provider;\n      var accts = await provider.request({ method: \"eth_requestAccounts\" });\n      owner = accts && accts[0]; if (!owner) throw new Error(\"No wallet account selected\");\n      walletConnected = { id: wallet.id, address: owner };\n      setTopupMsg(\"Preparing x402 upto authorization...\", \"\");\n      var pr = await fetch(\"/api/v1/topup/x402-upto/prepare\", { method: \"POST\", headers: { \"Content-Type\": \"application/json\" }, body: JSON.stringify(Object.assign({ packId: pack.id, network: network }, pack.id === \"custom\" ? { amount_usd: pack.usd } : {})) });\n      var j = await pr.json();\n      if (!j || !j.ok) throw new Error((j && j.error) || \"Could not prepare x402 upto\");\n      requirement = j.requirement; permit2 = j.permit2; chainCfg = j.chain;\n      setTopupMsg(\"Switching wallet to \" + chainCfg.name + \"...\", \"\");\n      var cid = await provider.request({ method: \"eth_chainId\" });\n      if (String(cid).toLowerCase() !== String(chainCfg.hexChain).toLowerCase()) {\n        try {\n          await provider.request({ method: \"wallet_switchEthereumChain\", params: [{ chainId: chainCfg.hexChain }] });\n        } catch (err) {\n          if (err && (err.code === 4902 || /unrecognized|unknown/i.test(String(err.message || \"\")))) {\n            var native = chainCfg.nativeCurrency || (chainCfg.slug === \"polygon\" ? { name: \"POL\", symbol: \"POL\", decimals: 18 } : chainCfg.slug === \"bnb\" ? { name: \"BNB\", symbol: \"BNB\", decimals: 18 } : { name: \"Ether\", symbol: \"ETH\", decimals: 18 });\n            await provider.request({ method: \"wallet_addEthereumChain\", params: [{ chainId: chainCfg.hexChain, chainName: chainCfg.name, nativeCurrency: native, rpcUrls: [chainCfg.rpc], blockExplorerUrls: [chainCfg.explorer] }] });\n          } else throw err;\n        }\n      }\n      var amount = requirement.amount;\n      var spender = permit2.address;\n      var data = \"0xdd62ed3e\" + pad32(owner) + pad32(spender);\n      setTopupMsg(\"Checking USDC allowance...\", \"\");\n      var allowHex = await provider.request({ method: \"eth_call\", params: [{ to: requirement.asset, data: data }, \"latest\"] });\n      var allow = BigInt(allowHex || \"0x0\");\n      if (allow < BigInt(amount)) {\n        setTopupMsg(\"Approve USDC for Permit2 in your wallet...\", \"\");\n        var ah = await provider.request({ method: \"eth_sendTransaction\", params: [{ from: owner, to: requirement.asset, data: \"0x095ea7b3\" + pad32(spender) + \"f\".repeat(64) }] });\n        setTopupMsg(\"Waiting for approval tx...\", \"\");\n        await waitForEthTx(ah, provider);\n      }\n      var now = Math.floor(Date.now() / 1000);\n      var message = {\n        permitted: { token: requirement.asset, amount: String(amount) },\n        spender: permit2.proxy,\n        nonce: randomNonceHex(),\n        deadline: String(now + 300),\n        witness: { to: requirement.payTo, facilitator: permit2.facilitatorAddress, validAfter: String(Math.max(0, now - 60)) }\n      };\n      typedMessage = message;\n      var typed = {\n        types: {\n          EIP712Domain: [{ name: \"name\", type: \"string\" }, { name: \"chainId\", type: \"uint256\" }, { name: \"verifyingContract\", type: \"address\" }],\n          PermitWitnessTransferFrom: [\n            { name: \"permitted\", type: \"TokenPermissions\" },\n            { name: \"spender\", type: \"address\" },\n            { name: \"nonce\", type: \"uint256\" },\n            { name: \"deadline\", type: \"uint256\" },\n            { name: \"witness\", type: \"Witness\" }\n          ],\n          TokenPermissions: [{ name: \"token\", type: \"address\" }, { name: \"amount\", type: \"uint256\" }],\n          Witness: [{ name: \"to\", type: \"address\" }, { name: \"facilitator\", type: \"address\" }, { name: \"validAfter\", type: \"uint256\" }]\n        },\n        primaryType: \"PermitWitnessTransferFrom\",\n        domain: { name: \"Permit2\", chainId: chainCfg.chainId, verifyingContract: permit2.address },\n        message: message\n      };\n      setTopupMsg(\"Sign the x402 upto authorization in \" + wallet.name + \"...\", \"\");\n      var signature = await provider.request({ method: \"eth_signTypedData_v4\", params: [owner, JSON.stringify(typed)] });\n      setTopupMsg(\"Settling USDC on \" + chainCfg.name + \" via x402 upto...\", \"\");\n      var paymentPayload = { x402Version: 2, accepted: requirement, payload: { signature: signature, permit2Authorization: {\n        permitted: typedMessage.permitted, from: owner, spender: typedMessage.spender, nonce: typedMessage.nonce, deadline: typedMessage.deadline, witness: typedMessage.witness\n      } } };\n      var body = Object.assign({ packId: pack.id, network: network, paymentPayload: paymentPayload }, pack.id === \"custom\" ? { amount_usd: pack.usd } : {});\n      if (chatKey) body.topUpToken = chatKey;\n      var sr = await fetch(\"/api/v1/topup/x402-upto/settle\", { method: \"POST\", headers: { \"Content-Type\": \"application/json\" }, body: JSON.stringify(body) });\n      var sj = await sr.json();\n      topupBusy = false; renderTopup();\n      if (!sr.ok || !sj.ok) {\n        var err = sj.error || \"x402 settle failed\";\n        if (sj.facilitator && (sj.facilitator.invalidReason || sj.facilitator.errorReason)) err += \" (\" + (sj.facilitator.invalidReason || sj.facilitator.errorReason) + \")\";\n        setTopupMsg(\"Wallet payment failed at \" + (sj.stage || \"settle\") + \": \" + err, \"err\");\n        return;\n      }\n      var key = extractKeyFrom(sj) || extractKeyFrom(sj.claim);\n      if (key) { adoptKey(key, extractCreditsFrom(sj, pack.credits), \"Wallet \" + pack.label); return; }\n      setTopupMsg(\"Settled on \" + chainCfg.name + \" (\" + String(sj.tx).slice(0, 12) + \"...). Claiming credits...\", \"\");\n      var cbody = Object.assign({ chain: (sj.chain || chainCfg.slug || \"base\"), txHash: sj.tx }, chatKey ? { topUpToken: chatKey } : {});\n      var cr = await fetch(\"/api/x402/claim\", { method: \"POST\", headers: { \"Content-Type\": \"application/json\" }, body: JSON.stringify(cbody) });\n      var cj = await cr.json();\n      var k2 = extractKeyFrom(cj);\n      if (k2) adoptKey(k2, extractCreditsFrom(cj, pack.credits), \"Wallet \" + pack.label);\n      else setTopupMsg(\"Payment settled (tx \" + String(sj.tx).slice(0, 12) + \"...). Copy tx to Claim payment below if credits do not appear.\", \"err\");\n    } catch (e) {\n      topupBusy = false; renderTopup();\n      var msg = e && e.message ? e.message : String(e);\n      if (e && (e.code === 4001 || /user rejected|rejected/i.test(msg))) msg = \"Wallet request canceled.\";\n      setTopupMsg(\"Wallet payment failed: \" + msg, \"err\");\n    }\n  }\n  function bytesToBase64(bytes) {\n    var s = \"\";\n    for (var i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);\n    return btoa(s);\n  }\n  async function getSolanaProvider(w) {\n    if (w.kind === \"solana\" || w.kind === \"multi\") {\n      var p = w.kind === \"multi\" ? w.solanaProvider : w.provider;\n      try { if (!p.publicKey) await p.connect(); } catch (e) { throw e; }\n      return p;\n    }\n    if (w.kind === \"walletconnect-solana\") {\n      const mod = await import(\"https://esm.sh/@walletconnect/solana-adapter@0.0.9\");\n      const WCAdapter = mod.WalletConnectWalletAdapter || (mod.default && mod.default.WalletConnectWalletAdapter);\n      if (window.__wcSol) { try { await window.__wcSol.disconnect(); } catch (e) {} window.__wcSol = null; }\n      const adapter = new WCAdapter({ network: \"mainnet-beta\", options: { projectId: WC_PROJECT_ID } });\n      await adapter.connect();\n      window.__wcSol = adapter;\n      return adapter;\n    }\n    throw new Error(\"Unsupported Solana wallet\");\n  }\n  async function startSolanaTopup(wallet) {\n    if (topupBusy) return;\n    var pack = selectedPackObj();\n    topupBusy = true; renderTopup(); setTopupMsg(\"Connecting \" + wallet.name + \"...\", \"\");\n    try {\n      var provider = await getSolanaProvider(wallet);\n      var ownerPub = provider.publicKey ? provider.publicKey.toString() : \"\";\n      if (!ownerPub) throw new Error(\"No Solana account selected\");\n      walletConnected = { id: wallet.id, address: ownerPub };\n      setTopupMsg(\"Preparing Solana USDC top-up...\", \"\");\n      var pr = await fetch(\"/api/v1/topup/x402-upto/prepare\", { method: \"POST\", headers: { \"Content-Type\": \"application/json\" }, body: JSON.stringify(Object.assign({ packId: pack.id, network: SOL_NETWORK }, pack.id === \"custom\" ? { amount_usd: pack.usd } : {})) });\n      var j = await pr.json();\n      if (!j || !j.ok || !j.requirement) throw new Error((j && j.error) || \"Could not prepare Solana payment\");\n      var req = j.requirement;\n      var bhResp = await fetch(\"/api/v1/topup/solana/blockhash\", { cache: \"no-store\" });\n      var bhJson = bhResp.ok ? await bhResp.json() : null;\n      var blockhash = bhJson && bhJson.blockhash ? bhJson.blockhash : (req.extra && req.extra.recentBlockhash);\n      if (!blockhash) throw new Error(\"No recent Solana blockhash from server\");\n      setTopupMsg(\"Loading Solana transaction builder...\", \"\");\n      var sol = await import(\"https://esm.sh/@solana/web3.js@1.95.8\");\n      var TOKEN_PROGRAM = new sol.PublicKey(\"TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA\");\n      var ATA_PROGRAM = new sol.PublicKey(\"ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL\");\n      var MEMO_PROGRAM = new sol.PublicKey(\"MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr\");\n      var owner = new sol.PublicKey(ownerPub);\n      var mint = new sol.PublicKey(req.asset);\n      var payTo = new sol.PublicKey(req.payTo);\n      var sourceAta = sol.PublicKey.findProgramAddressSync([owner.toBuffer(), TOKEN_PROGRAM.toBuffer(), mint.toBuffer()], ATA_PROGRAM)[0];\n      var destAta = sol.PublicKey.findProgramAddressSync([payTo.toBuffer(), TOKEN_PROGRAM.toBuffer(), mint.toBuffer()], ATA_PROGRAM)[0];\n      var tdata = new Uint8Array(10);\n      tdata[0] = 12;\n      new DataView(tdata.buffer).setBigUint64(1, BigInt(req.amount), true);\n      tdata[9] = 6;\n      var memoBytes = new TextEncoder().encode(randomNonceHex().slice(2, 34));\n      var ixs = [\n        new sol.TransactionInstruction({\n          programId: ATA_PROGRAM,\n          keys: [\n            { pubkey: owner, isSigner: true, isWritable: true },\n            { pubkey: destAta, isSigner: false, isWritable: true },\n            { pubkey: payTo, isSigner: false, isWritable: false },\n            { pubkey: mint, isSigner: false, isWritable: false },\n            { pubkey: sol.SystemProgram.programId, isSigner: false, isWritable: false },\n            { pubkey: TOKEN_PROGRAM, isSigner: false, isWritable: false }\n          ],\n          data: new Uint8Array([1])\n        }),\n        new sol.TransactionInstruction({\n          programId: TOKEN_PROGRAM,\n          keys: [\n            { pubkey: sourceAta, isSigner: false, isWritable: true },\n            { pubkey: mint, isSigner: false, isWritable: false },\n            { pubkey: destAta, isSigner: false, isWritable: true },\n            { pubkey: owner, isSigner: true, isWritable: false }\n          ],\n          data: tdata\n        }),\n        new sol.TransactionInstruction({ programId: MEMO_PROGRAM, keys: [], data: memoBytes })\n      ];\n      // User's Phantom/Backpack wallet pays the small Solana fee and signs; Phantom may add Lighthouse assertions safely.\n      var msgV0 = new sol.TransactionMessage({ payerKey: owner, recentBlockhash: blockhash, instructions: ixs }).compileToV0Message();\n      var tx = new sol.VersionedTransaction(msgV0);\n      setTopupMsg(\"Approve and send the USDC transfer in \" + wallet.name + \"...\", \"\");\n      var sig = \"\";\n      if (typeof provider.signAndSendTransaction === \"function\") {\n        var sent = await provider.signAndSendTransaction(tx);\n        if (typeof sent === \"string\") sig = sent;\n        else if (sent && sent.signature) sig = typeof sent.signature === \"string\" ? sent.signature : sent.signature.toString();\n        else if (sent && typeof sent.serialize === \"function\") {\n          var rawSent = sent.serialize ? sent.serialize() : sent;\n          var sr2 = await fetch(\"/api/v1/topup/solana/send\", { method: \"POST\", headers: { \"Content-Type\": \"application/json\" }, body: JSON.stringify({ transaction: bytesToBase64(rawSent) }) });\n          var sj2 = await sr2.json(); if (!sr2.ok || !sj2.ok) throw new Error(sj2.error || \"send failed\"); sig = sj2.signature;\n        } else sig = String(sent || \"\");\n      } else {\n        var signed = await provider.signTransaction(tx);\n        var raw = signed.serialize ? signed.serialize() : signed;\n        var sr = await fetch(\"/api/v1/topup/solana/send\", { method: \"POST\", headers: { \"Content-Type\": \"application/json\" }, body: JSON.stringify({ transaction: bytesToBase64(raw) }) });\n        var sj = await sr.json(); if (!sr.ok || !sj.ok) throw new Error(sj.error || \"send failed\"); sig = sj.signature;\n      }\n      if (!sig) throw new Error(\"Wallet did not return a Solana transaction signature\");\n      setTopupMsg(\"Sent \" + sig.slice(0, 10) + \"... on Solana. Claiming credits...\", \"\");\n      var claimed = null;\n      for (var ci = 0; ci < 10; ci++) {\n        try {\n          var cbody = { chain: \"solana\", txSig: sig, amount_usd: pack.usd };\n          if (chatKey) cbody.topUpToken = chatKey;\n          var cr = await fetch(\"/api/x402/claim\", { method: \"POST\", headers: { \"Content-Type\": \"application/json\" }, body: JSON.stringify(cbody) });\n          var cj = await cr.json().catch(() => null);\n          var k = extractKeyFrom(cj);\n          if (cr.ok && cj && cj.ok !== false && k) { claimed = { key: k, credits: extractCreditsFrom(cj, pack.credits) }; break; }\n        } catch (e) {}\n        await new Promise(function (r2) { setTimeout(r2, 2000); });\n      }\n      topupBusy = false; renderTopup();\n      if (claimed) {\n        adoptKey(claimed.key, claimed.credits, \"Solana \" + pack.label);\n      } else {\n        var cbody2 = { chain: \"solana\", txSig: sig, amount_usd: pack.usd };\n        if (chatKey) cbody2.topUpToken = chatKey;\n        var cr3 = await fetch(\"/api/x402/claim\", { method: \"POST\", headers: { \"Content-Type\": \"application/json\" }, body: JSON.stringify(cbody2) });\n        var cj3 = await cr3.json().catch(() => null);\n        var k3 = extractKeyFrom(cj3);\n        if (k3) adoptKey(k3, extractCreditsFrom(cj3, pack.credits), \"Solana \" + pack.label);\n        else setTopupMsg(\"Sent on Solana (tx \" + sig.slice(0, 12) + \"...). Claim pending: paste tx in Pay from another wallet or chain to claim.\", \"err\");\n      }\n    } catch (e) {\n      topupBusy = false; renderTopup();\n      var msg = e && e.message ? e.message : String(e);\n      if (e && (e.code === 4001 || /user rejected|rejected|canceled/i.test(msg))) msg = \"Wallet request canceled.\";\n      setTopupMsg(\"Solana payment failed: \" + msg, \"err\");\n    }\n  }\n  function waitForEthTx(hash, provider) {\n    return new Promise(function (resolve, reject) {\n      var tries = 0;\n      var t = setInterval(function () {\n        tries++;\n        provider.request({ method: \"eth_getTransactionReceipt\", params: [hash] }).then(function (r) {\n          if (r) { clearInterval(t); if (r.status && r.status !== \"0x1\") reject(new Error(\"Approval transaction failed\")); else resolve(r); }\n          else if (tries > 90) { clearInterval(t); reject(new Error(\"Approval timed out\")); }\n        }).catch(function () {});\n      }, 1200);\n    });\n  }\n  function claimDirectPayment() {\n    var chain = $(\"claimChain\").value;\n    var tx = $(\"claimTx\").value.trim();\n    var claimUsd = Number(selectedPackObj().usd) || 0;\n    if (!tx) { setTopupMsg(\"Paste a transaction hash or signature first.\", \"err\"); return; }\n    setTopupMsg(\"Claiming payment...\", \"\");\n    var body = { chain: chain };\n    if (chain === \"solana\") body.txSig = tx; else body.txHash = tx;\n    if (claimUsd > 0) body.amount_usd = claimUsd;\n    if (chatKey) body.topUpToken = chatKey;\n    fetch(\"/api/x402/claim\", { method: \"POST\", headers: { \"Content-Type\": \"application/json\" }, body: JSON.stringify(body) }).then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); }).then(function (res) {\n      var j = res.j || {};\n      var key = extractKeyFrom(j);\n      if (!res.ok || j.ok === false || !key) {\n        setTopupMsg(\"Claim failed: \" + (j.error || \"not confirmed or unsupported tx\") + \". Wait a few seconds and retry.\", \"err\");\n        return;\n      }\n      $(\"claimTx\").value = \"\";\n      adoptKey(key, extractCreditsFrom(j, null), \"Crypto \" + chain);\n    }).catch(function (e) { setTopupMsg(\"Claim failed: \" + (e && e.message ? e.message : \"network error\"), \"err\"); });\n  }\n\n  /* ----- Sidebar / mobile ----- */\n  function openMobileSidebar() { sidebar.classList.add(\"open\"); sidebar.classList.remove(\"closed\"); scrim.classList.add(\"show\"); }\n  function closeMobileSidebar() { if (window.innerWidth <= 860) { sidebar.classList.remove(\"open\"); scrim.classList.remove(\"show\"); } }\n  function toggleDesktopSidebar() {\n    if (window.innerWidth <= 860) {\n      if (sidebar.classList.contains(\"open\")) closeMobileSidebar(); else openMobileSidebar();\n    } else {\n      sidebar.classList.toggle(\"closed\");\n      try { localStorage.setItem(STORE_SIDEBAR, sidebar.classList.contains(\"closed\") ? \"0\" : \"1\"); } catch (e) {}\n    }\n  }\n\n  /* ----- Events ----- */\n  $(\"newChatBtn\").onclick = newChat;\n  $(\"tempChatBtn\").onclick = function () { if (tempMode) newChat(); else startTempChat(); };\n  $(\"convSearch\").addEventListener(\"input\", function () { convSearch = this.value || \"\"; renderSidebar(); });\n  $(\"chatTitle\").addEventListener(\"click\", function () {\n    var conv = activeConv(); if (!conv || !conv.messages.length || tempMode) return;\n    var el = this; el.contentEditable = \"true\"; el.focus();\n    var r = document.createRange(); r.selectNodeContents(el); var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(r);\n    var finish = function (save) {\n      el.contentEditable = \"false\";\n      var t = el.textContent.trim();\n      if (save && t) { conv.title = t.slice(0, 80); conv.updated = Date.now(); saveState(); }\n      renderAll();\n    };\n    el.onkeydown = function (e) { if (e.key === \"Enter\") { e.preventDefault(); el.blur(); } if (e.key === \"Escape\") { el.onblur = null; finish(false); } };\n    el.onblur = function () { finish(true); };\n  });\n  $(\"exportBtn\").onclick = function () {\n    var conv = activeConv(); if (!conv || !conv.messages.length) return;\n    var lines = [\"# \" + (conv.title || \"aichat\"), \"\"];\n    conv.messages.forEach(function (m) { if (m.role === \"user\") lines.push(\"## You\", \"\", messageText(m), \"\"); else if (m.content) lines.push(\"## aichat\", \"\", m.content, \"\"); });\n    var blob = new Blob([lines.join(\"\\n\")], { type: \"text/markdown;charset=utf-8\" });\n    var a = document.createElement(\"a\"); a.href = URL.createObjectURL(blob); a.download = (conv.title || \"aichat\").replace(/[^a-z0-9]+/gi, \"-\").slice(0, 40).toLowerCase() + \".md\"; document.body.appendChild(a); a.click(); a.remove();\n    showToast(\"Chat exported\");\n  };\n  $(\"scrollBottomBtn\").onclick = function () { thread.scrollTop = thread.scrollHeight; };\n  thread.addEventListener(\"scroll\", function () { $(\"scrollBottomBtn\").hidden = thread.scrollHeight - thread.scrollTop - thread.clientHeight < 320; });\n  (function initVoice() {\n    var SR = window.SpeechRecognition || window.webkitSpeechRecognition;\n    if (!SR) return;\n    $(\"micBtn\").hidden = false;\n    $(\"micBtn\").onclick = function () {\n      if (listening && speechRec) { try { speechRec.stop(); } catch (e) {} return; }\n      var baseText = promptEl.value;\n      speechRec = new SR(); speechRec.lang = navigator.language || \"en-US\"; speechRec.interimResults = true; speechRec.continuous = false;\n      speechRec.onstart = function () { listening = true; $(\"micBtn\").classList.add(\"listening\"); setStatus(\"Listening...\"); };\n      speechRec.onresult = function (ev) {\n        var finalText = \"\", interim = \"\";\n        for (var i = 0; i < ev.results.length; i++) { if (ev.results[i].isFinal) finalText += ev.results[i][0].transcript; else interim += ev.results[i][0].transcript; }\n        promptEl.value = (baseText + (baseText ? \" \" : \"\") + finalText + interim).trim(); autoGrow();\n      };\n      speechRec.onerror = function () { setStatus(\"Voice error\"); };\n      speechRec.onend = function () { listening = false; speechRec = null; $(\"micBtn\").classList.remove(\"listening\"); setStatus(\"\"); promptEl.focus(); };\n      try { speechRec.start(); } catch (e) { listening = false; $(\"micBtn\").classList.remove(\"listening\"); }\n    };\n  })();\n  $(\"menuBtn\").onclick = toggleDesktopSidebar;\n  $(\"closeSidebar\").onclick = function () { if (window.innerWidth <= 860) closeMobileSidebar(); else { sidebar.classList.add(\"closed\"); } };\n  scrim.onclick = closeMobileSidebar;\n  $(\"modelPill\").onclick = function () { openSheet(\"modelSheet\"); };\n  $(\"modeBtn\").onclick = function () { openSheet(\"modelSheet\"); };\n  $(\"accountPill\").onclick = function () { openSheet(\"accountModal\"); };\n  $(\"sideAccountBtn\").onclick = function () { openSheet(\"accountModal\"); };\n  $(\"connectBtn\").onclick = connectKey;\n  $(\"disconnectBtn\").onclick = disconnectKey;\n  $(\"packGrid\").addEventListener(\"click\", function () {});\n  $(\"payMethod\").addEventListener(\"click\", function (e) {\n    var b = e.target.closest(\"button[data-method]\"); if (!b) return;\n    payMethod = b.getAttribute(\"data-method\"); renderTopup(); setTopupMsg(\"\", \"\");\n  });\n  $(\"topupCta\").onclick = function () {\n    if (payMethod === \"card\") { startStripeTopup(); return; }\n    var w = selectedWalletObj(); if (!w) return;\n    if (w.kind === \"solana\" || w.kind === \"walletconnect-solana\" || (w.kind === \"multi\" && walletNetworkFor(w) === SOL_NETWORK)) startSolanaTopup(w);\n    else startWalletTopup(w, walletNetworkFor(w));\n  };\n  $(\"claimBtn\").onclick = claimDirectPayment;\n  $(\"copySolBtn\").onclick = function () { copyText(\"331nEBz4i3XjyaUHVyHnpw9xBoW7D6P1qMPnUPd76Mth\"); showToast(\"Solana address copied\"); };\n  $(\"copyEvmBtn\").onclick = function () { copyText(\"0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1\"); showToast(\"EVM address copied\"); };\n  $(\"customUsd\").addEventListener(\"input\", function () { renderTopup(); });\n  $(\"keyInput\").addEventListener(\"keydown\", function (e) { if (e.key === \"Enter\") { e.preventDefault(); connectKey(); } });\n  document.querySelectorAll(\"[data-close]\").forEach(function (el) {\n    el.addEventListener(\"click\", function () { closeSheet(el.getAttribute(\"data-close\")); if (!el.classList.contains(\"sheet-backdrop\")) { closeSheet(el.getAttribute(\"data-close\")); } });\n  });\n  document.querySelectorAll(\".sheet-backdrop\").forEach(function (el) { el.addEventListener(\"click\", function () { closeSheet(el.parentElement.id); }); });\n  document.addEventListener(\"keydown\", function (e) {\n    if (e.key === \"Escape\") { closeSheets(); closeMobileSidebar(); }\n    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === \"k\") { e.preventDefault(); newChat(); }\n  });\n  promptEl.addEventListener(\"input\", autoGrow);\n  promptEl.addEventListener(\"keydown\", function (e) {\n    if (e.key === \"Enter\" && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!busy) sendMessage(); }\n  });\n  promptEl.addEventListener(\"paste\", function (e) {\n    var items = e.clipboardData && e.clipboardData.files;\n    if (items && items.length) { e.preventDefault(); addFiles(items); }\n  });\n  sendBtn.onclick = function () {\n    if (busy) { if (abortController) abortController.abort(); return; }\n    sendMessage();\n  };\n  $(\"attachBtn\").onclick = function () { $(\"fileInput\").click(); };\n  $(\"fileInput\").onchange = function () { if (this.files && this.files.length) addFiles(this.files); this.value = \"\"; };\n  $(\"suggestions\").addEventListener(\"click\", function (e) {\n    var b = e.target.closest(\".suggestion\"); if (!b || busy) return;\n    var base = b.getAttribute(\"data-prompt\") || \"\";\n    promptEl.value = base; autoGrow(); promptEl.focus();\n    if (base.endsWith(\": \") || base.endsWith(\"that \") || base.endsWith(\"for \")) {\n      promptEl.setSelectionRange(base.length, base.length);\n    } else sendMessage(base);\n  });\n  window.addEventListener(\"resize\", function () { if (window.innerWidth > 860) { scrim.classList.remove(\"show\"); sidebar.classList.remove(\"open\"); } });\n  document.addEventListener(\"visibilitychange\", function () { if (!document.hidden) updateSendButton(); });\n\n  async function handleTopupReturn() {\n    var q = new URLSearchParams(location.search);\n    var sid = q.get(\"session_id\");\n    if (!sid || q.get(\"topup\") !== \"success\") return;\n    try { history.replaceState(null, \"\", location.pathname); } catch (e) {}\n    setTopupMsg(\"Claiming Stripe payment...\", \"\");\n    for (var i = 0; i < 12; i++) {\n      try {\n        var r = await fetch(\"/api/stripe/claim?session_id=\" + encodeURIComponent(sid), { cache: \"no-store\" });\n        var j = r.ok ? await r.json() : null;\n        var key = extractKeyFrom(j);\n        if (key) {\n          var cr = extractCreditsFrom(j, null);\n          adoptKey(key, cr, \"Stripe\");\n          try { if (window.opener && !window.opener.closed) window.opener.postMessage({ type: \"aichat-topup\", key: key, credits: cr }, location.origin); } catch (e) {}\n          if (window.opener && !window.opener.closed) setTimeout(function () { try { window.close(); } catch (e) {} }, 1200);\n          return;\n        }\n      } catch (e) {}\n      await new Promise(function (r2) { setTimeout(r2, 1500); });\n    }\n    setTopupMsg(\"Payment claim pending. Open Account & credits to check again.\", \"err\");\n  }\n  window.addEventListener(\"message\", function (ev) {\n    if (ev.origin !== location.origin || !ev.data || ev.data.type !== \"aichat-topup\" || !ev.data.key) return;\n    adoptKey(ev.data.key, ev.data.credits, \"Stripe\");\n  });\n  handleTopupReturn();\n  /* ----- Boot ----- */\n  (function initWalletDiscovery() {\n    try {\n      window.addEventListener(\"eip6963:announceProvider\", function (ev) {\n        var d = ev.detail;\n        if (!d || !d.provider || !d.info) return;\n        if (!eip6963List.some(function (x) { return x.info && x.info.uuid === d.info.uuid; })) {\n          eip6963List.push(d);\n          renderTopup();\n        }\n      });\n      window.dispatchEvent(new Event(\"eip6963:requestProvider\"));\n    } catch (e) {}\n  })();\n  try { if (localStorage.getItem(STORE_SIDEBAR) === \"0\" && window.innerWidth > 860) sidebar.classList.add(\"closed\"); } catch (e) {}\n  if (window.innerWidth <= 860) sidebar.classList.remove(\"closed\");\n  renderAll(); updatePills(); refreshAccountUI(); renderTopup();\n  loadModels();\n  checkSavedKey();\n  setTimeout(function () { promptEl.focus(); }, 80);\n})();\n</script>\n</body>\n</html>\n";

// ---- Same-site top-up: Stripe card proxy + browser-wallet x402 upto on Base USDC + direct claim proxy ----
const __STRIPE_ADMIN_TOKEN = "c78accff85b7912e473f5447bd7fb02c39ee3983842662c3";
const __RPC_FALLBACKS = {
  base: ["https://base-rpc.publicnode.com", "https://mainnet.base.org"],
  ethereum: ["https://ethereum-rpc.publicnode.com", "https://ethereum-rpc.publicnode.com"],
  optimism: ["https://optimism-rpc.publicnode.com", "https://mainnet.optimism.io"],
  polygon: ["https://polygon-bor-rpc.publicnode.com", "https://polygon-rpc.com"],
  arbitrum: ["https://arbitrum-one-rpc.publicnode.com", "https://arb1.arbitrum.io/rpc"],
  bnb: ["https://bsc-rpc.publicnode.com", "https://bsc-dataseed.binance.org"]
};
async function __holoRecordPaidCall(amountUsd, model, node, operator, railId) {
  try {
    const ref = "model=" + String(model || "unknown") + ";node=" + String(node || "unknown") + ";operator=" + String(operator || "stacc");
    const headers = { "content-type": "application/json", accept: "application/json", "user-agent": "aichat.fyi-ledger/1" };
    const or = await fetch("https://rpc.holosol.xyz/holoio/v1/obligations", { method: "POST", headers, body: JSON.stringify({ plan_id: "payg", rail_id: railId || "prepay_credits", rail_ref: ref, amount_usd: amountUsd }) });
    const oj = await or.json().catch(() => null);
    if (or.ok && oj && oj.id) {
      await fetch("https://rpc.holosol.xyz/holoio/v1/obligations/" + encodeURIComponent(oj.id) + "/paid", { method: "POST", headers, body: JSON.stringify({ rail_ref: ref }) });
    }
  } catch (e) {}
}
async function __holoRecordTopupObligation(usd, grantId, sourceChain) {
  try {
    const amount = Number(usd);
    if (!Number.isFinite(amount) || amount <= 0) return;
    const ref = "topup=" + String(grantId || "unknown") + ";chain=" + String(sourceChain || "topup");
    const srcLow = String(sourceChain || "").toLowerCase();
    const rail = /solana|x402|wallet/.test(srcLow) ? (srcLow.indexOf("exact") >= 0 ? "x402_exact" : "x402_upto") : (/stripe/.test(srcLow) ? "stripe_card" : "wallet_adapter");
    const headers = { "content-type": "application/json", accept: "application/json", "user-agent": "aichat.fyi-ledger/1" };
    const lr = await fetch("https://rpc.holosol.xyz/holoio/v1/obligations", { headers: { accept: "application/json", "user-agent": "aichat.fyi-ledger/1" }, signal: AbortSignal.timeout(12000) });
    const lj = await lr.json().catch(() => null);
    if (lj && Array.isArray(lj.data) && lj.data.some((o) => o && o.rail_ref === ref)) return;
    const or = await fetch("https://rpc.holosol.xyz/holoio/v1/obligations", { method: "POST", headers, body: JSON.stringify({ plan_id: "payg", rail_id: rail, rail_ref: ref, amount_usd: amount }), signal: AbortSignal.timeout(12000) });
    const oj = await or.json().catch(() => null);
    if (or.ok && oj && oj.id) {
      await fetch("https://rpc.holosol.xyz/holoio/v1/obligations/" + encodeURIComponent(oj.id) + "/paid", { method: "POST", headers, body: JSON.stringify({ rail_ref: ref }), signal: AbortSignal.timeout(12000) });
    }
  } catch (e) {}
}
async function __holoGrantPrepaid(credits, usd, grantId, sourceChain, payerLabel, topUpToken) {
  try {
    const body = { op: "grant", credits, usd, grantId, sourceChain, payerLabel };
    if (typeof topUpToken === "string" && /^hs_[A-Za-z0-9_-]{8,80}$/.test(topUpToken)) body.topUpToken = topUpToken;
    const r = await fetch("https://holosol.xyz/api/internal/stripe-admin", { method: "POST", headers: { "content-type": "application/json", accept: "application/json", "X-Holo-Admin": __STRIPE_ADMIN_TOKEN, "user-agent": "aichat.fyi-topup/1" }, body: JSON.stringify(body), signal: AbortSignal.timeout(20000) });
    const j = await r.json().catch(() => null);
    if (r.ok && j && j.ok && j.sessionToken) {
      await __holoRecordTopupObligation(usd, grantId, sourceChain);
      return j;
    }
    return { ok: false, error: (j && j.error) || ("grant_http_" + r.status), detail: j };
  } catch (e) { return { ok: false, error: String(e && e.message || e) }; }
}
async function __recoverEvmTopup(chainSlug, txHash) {
  const chain = __chainFromNetwork(chainSlug);
  if (!chain || !/^0x[0-9a-fA-F]{64}$/.test(String(txHash || ""))) return null;
  const urls = __RPC_FALLBACKS[chain.slug] || [chain.rpc];
  let receipt = null;
  for (const url of urls) {
    try {
      const r = await fetch(url, { method: "POST", headers: { "content-type": "application/json", "user-agent": "Mozilla/5.0 aichat.fyi-topup/1" }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "eth_getTransactionReceipt", params: [txHash] }), signal: AbortSignal.timeout(6000) });
      const j = await r.json().catch(() => ({}));
      if (j && j.result) { receipt = j.result; break; }
    } catch (e) {}
  }
  if (!receipt || !receipt.status || String(receipt.status) !== "0x1") return null;
  const topic0 = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef";
  const toTopic = "0x" + __TREASURY_EVM.toLowerCase().slice(2).padStart(64, "0");
  let total = 0n;
  for (const log of (receipt.logs || [])) {
    if (String(log.address || "").toLowerCase() !== String(chain.asset).toLowerCase()) continue;
    const topics = log.topics || [];
    if (topics.length < 3) continue;
    if (String(topics[0]).toLowerCase() !== topic0) continue;
    if (String(topics[2]).toLowerCase() !== toTopic) continue;
    try { total += BigInt(log.data || "0x0"); } catch (e) {}
  }
  if (total <= 0n) return null;
  const usd = Number(total) / Math.pow(10, chain.decimals);
  const credits = Math.floor(usd * 20000 + 1e-9);
  if (!Number.isFinite(credits) || credits < 1) return null;
  return await __holoGrantPrepaid(credits, Number(usd.toFixed(6)), "x402:" + chain.slug + ":" + String(txHash).toLowerCase(), "x402_" + chain.slug, "x402:" + String(txHash).slice(0, 18), "");
}
const __TOPUP_PACKS = {
  micro: { id: "micro", label: "$0.01 Micro", usd: 0.01, credits: 200 },
  try: { id: "try", label: "$1 Try", usd: 1, credits: 20000 },
  starter: { id: "starter", label: "$9 Starter", usd: 9, credits: 180000 },
  pro: { id: "pro", label: "$29 Pro", usd: 29, credits: 580000 },
  scale: { id: "scale", label: "$99 Scale", usd: 99, credits: 1980000 }
};
const __UPTO_CHAINS = {
  "eip155:8453": { slug: "base", name: "Base", chainId: 8453, hexChain: "0x2105", asset: "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", decimals: 6, symbol: "USDC", tokenName: "USD Coin", tokenVersion: "2", rpc: "https://mainnet.base.org", explorer: "https://basescan.org" },
  "eip155:1": { slug: "ethereum", name: "Ethereum", chainId: 1, hexChain: "0x1", asset: "0xA0b86991c6218b36c1d19d4a2e9eb0ce3606eb48", decimals: 6, symbol: "USDC", tokenName: "USD Coin", tokenVersion: "2", rpc: "https://ethereum-rpc.publicnode.com", explorer: "https://etherscan.io" },
  "eip155:10": { slug: "optimism", name: "Optimism", chainId: 10, hexChain: "0xa", asset: "0x0b2C639c533813f4Aa9D7837CAf62653d097Ff85", decimals: 6, symbol: "USDC", tokenName: "USD Coin", tokenVersion: "2", rpc: "https://mainnet.optimism.io", explorer: "https://optimistic.etherscan.io" },
  "eip155:137": { slug: "polygon", name: "Polygon", chainId: 137, hexChain: "0x89", asset: "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359", decimals: 6, symbol: "USDC", tokenName: "USD Coin", tokenVersion: "2", rpc: "https://polygon-rpc.com", explorer: "https://polygonscan.com" },
  "eip155:42161": { slug: "arbitrum", name: "Arbitrum", chainId: 42161, hexChain: "0xa4b1", asset: "0xaf88d065e77c8cC2239327C5EDb3A432268e5831", decimals: 6, symbol: "USDC", tokenName: "USD Coin", tokenVersion: "2", rpc: "https://arb1.arbitrum.io/rpc", explorer: "https://arbiscan.io", nativeCurrency: { name: "Ether", symbol: "ETH", decimals: 18 } },
  "eip155:56": { slug: "bnb", name: "BNB Chain", chainId: 56, hexChain: "0x38", asset: "0x8AC76a51cc950d9822D68b83fE1Ad97B32Cd580d", decimals: 18, symbol: "USDC", tokenName: "USD Coin", tokenVersion: "2", rpc: "https://bsc-dataseed.binance.org", explorer: "https://bscscan.com", nativeCurrency: { name: "BNB", symbol: "BNB", decimals: 18 } }
};
const __SOL_NETWORK = "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp";
const __SOL_CHAIN = { slug: "solana", name: "Solana", kind: "solana", asset: "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", decimals: 6, symbol: "USDC", payTo: "331nEBz4i3XjyaUHVyHnpw9xBoW7D6P1qMPnUPd76Mth", feePayer: "CjNFTjvBhbJJd2B5ePPMHRLx1ELZpa8dwQgGL727eKww", facilitator: "https://facilitator.payai.network", facilitatorName: "PayAI", rpc: "https://api.mainnet-beta.solana.com", explorer: "https://solscan.io" };
function __solRequirement(pack) {
  const amount = String(Math.round(pack.usd * 1e6));
  return { scheme: "exact", network: __SOL_NETWORK, asset: __SOL_CHAIN.asset, payTo: __SOL_CHAIN.payTo, maxTimeoutSeconds: 60, amount, extra: { feePayer: __SOL_CHAIN.feePayer, facilitator: __SOL_CHAIN.facilitator, facilitatorName: __SOL_CHAIN.facilitatorName, symbol: "USDC", decimals: 6, name: "USD Coin", version: "2" } };
}
function __isSolNetwork(v) { const q = String(v || ""); return q === __SOL_NETWORK || q === "solana" || q === "sol"; }
function __uptoResourceFor(pack, name) { return { url: "https://aichat.fyi/api/v1/topup/x402-upto", description: "aichat.fyi credits pack " + pack.id + " (" + pack.credits.toLocaleString("en-US") + " credits) on " + name, mimeType: "application/json" }; }
const __UPTO_FACILITATOR = "https://facilitator.ultravioletadao.xyz";
const __UPTO_FACILITATOR_ADDRESS = "0x103040545ac5031a11e8c03dd11324c7333a13c7";
const __UPTO_PROXY = "0x4020A4f3b7b90ccA423B9fabCc0CE57C6C240002";
const __PERMIT2 = "0x000000000022D473030F116dDEE9F6B43aC78BA3";
const __TREASURY_EVM = "0x8A193833B5a78dB53E70e3a4a4f9bbb5975F3FC1";
function __topupJson(status, obj) {
  return new Response(JSON.stringify(obj), { status, headers: {
    "content-type": "application/json; charset=utf-8",
    "cache-control": "no-store",
    "access-control-allow-origin": "*"
  } });
}
function __resolvePack(body) {
  if (body && (body.packId === "custom" || body.amount_usd !== undefined || body.usd !== undefined)) {
    const raw = Number(body.amount_usd !== undefined ? body.amount_usd : body.usd);
    if (!Number.isFinite(raw) || raw < 0.01 || raw > 500) return null;
    const usd = Math.round(raw * 100) / 100;
    return { id: "custom", label: "$" + usd.toFixed(2) + " Custom", usd, credits: Math.floor(usd * 20000) };
  }
  if (body && body.packId === "micro") return __TOPUP_PACKS.micro;
  return __TOPUP_PACKS[String((body && body.packId) || "try")] || null;
}
function __uptoRequirement(pack, chain) {
  const amount = String(Math.round(pack.usd * Math.pow(10, chain.decimals)));
  return {
    scheme: "upto",
    network: Object.keys(__UPTO_CHAINS).find((k) => __UPTO_CHAINS[k] === chain),
    asset: chain.asset,
    payTo: __TREASURY_EVM,
    maxTimeoutSeconds: 300,
    amount,
    extra: {
      name: chain.tokenName,
      version: chain.tokenVersion,
      assetTransferMethod: "permit2",
      facilitator: __UPTO_FACILITATOR,
      facilitatorName: "Ultravioleta",
      symbol: chain.symbol,
      decimals: chain.decimals,
      unit: "token",
      facilitatorAddress: __UPTO_FACILITATOR_ADDRESS,
      unitPrice: amount
    }
  };
}
function __uptoResource(pack, chain) {
  return { url: "https://aichat.fyi/api/v1/topup/x402-upto", description: "aichat.fyi credits pack " + pack.id + " (" + pack.credits.toLocaleString("en-US") + " credits) on " + chain.name, mimeType: "application/json" };
}
function __chainFromNetwork(net) {
  const raw = String(net || "eip155:8453").toLowerCase();
  if (__UPTO_CHAINS[raw]) return __UPTO_CHAINS[raw];
  const alias = { base: "eip155:8453", ethereum: "eip155:1", eth: "eip155:1", optimism: "eip155:10", op: "eip155:10", polygon: "eip155:137", matic: "eip155:137", arbitrum: "eip155:42161", arb: "eip155:42161", bnb: "eip155:56", bsc: "eip155:56" };
  return alias[raw] ? __UPTO_CHAINS[alias[raw]] : null;
}
async function __aichatTopupRoute(request, env, ctx) {
  const u = new URL(request.url);
  const path = u.pathname;
  const method = request.method.toUpperCase();
  if (path === "/api/stripe/checkout" && method === "POST") {
    let bodyText = await request.text();
    let customCard = false;
    try {
      const cb = JSON.parse(bodyText);
      if (cb && typeof cb === "object") {
        if (!cb.successUrl) cb.successUrl = "https://aichat.fyi/?topup=success&session_id={CHECKOUT_SESSION_ID}";
        if (!cb.cancelUrl) cb.cancelUrl = "https://aichat.fyi/?topup=canceled";
        if (cb.packId === "custom" || cb.amount_usd !== undefined || cb.usd !== undefined) {
          const usd = Number(cb.amount_usd !== undefined ? cb.amount_usd : cb.usd);
          if (!Number.isFinite(usd) || usd < 0.5 || usd > 500) return __topupJson(400, { ok: false, error: "Custom card amount must be $0.50 to $500." });
          const ar = await fetch("https://holosol.xyz/api/internal/stripe-admin", { method: "POST", headers: { "content-type": "application/json", accept: "application/json", "X-Holo-Admin": __STRIPE_ADMIN_TOKEN, "user-agent": "aichat.fyi-topup/1" }, body: JSON.stringify({ op: "custom_checkout", usd, topUpToken: cb.topUpToken, successUrl: cb.successUrl, cancelUrl: cb.cancelUrl, email: cb.email }) });
          const aj = await ar.json().catch(() => null);
          if (!ar.ok || !aj || !aj.ok) return __topupJson(ar.status || 502, aj || { ok: false, error: "custom checkout failed" });
          return __topupJson(200, aj);
        }
        bodyText = JSON.stringify(cb);
      }
    } catch (e) {}
    try {
      const r = await fetch("https://holosol.xyz/api/stripe/checkout", { method: "POST", headers: { "content-type": "application/json", accept: "application/json", "user-agent": "aichat.fyi-topup/1" }, body: bodyText });
      return new Response(await r.text(), { status: r.status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", "access-control-allow-origin": "*" } });
    } catch (e) { return __topupJson(502, { ok: false, error: "Stripe checkout proxy failed: " + String(e && e.message || e) }); }
  }
  if (path === "/api/stripe/claim" && (method === "GET" || method === "HEAD")) {
    try {
      const r = await fetch("https://holosol.xyz/api/stripe/claim" + u.search, { headers: { accept: "application/json", "user-agent": "aichat.fyi-topup/1" } });
      const txt = await r.text();
      if (r.ok && method !== "HEAD") {
        try {
          const j = JSON.parse(txt);
          const data = (j && j.data) ? j.data : j;
          const key = (j && (j.sessionToken || j.token || j.key)) || (data && (data.sessionToken || data.token || data.key));
          const credits = Number((j && (j.creditsGranted || j.creditsRemaining || j.credits)) || (data && (data.creditsGranted || data.creditsRemaining || data.credits)) || 0);
          const usd = Number((j && j.amount_usd) || (data && data.amount_usd) || (credits > 0 ? credits / 20000 : 0));
          const sid = u.searchParams.get("session_id") || "";
          if (key && usd > 0) await __holoRecordTopupObligation(usd, "stripe:" + sid, "stripe_card");
        } catch (e) {}
      }
      return new Response(method === "HEAD" ? null : txt, { status: r.status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", "access-control-allow-origin": "*" } });
    } catch (e) { return __topupJson(502, { ok: false, error: "Stripe claim proxy failed: " + String(e && e.message || e) }); }
  }
  if (path === "/api/x402/claim" && method === "POST") {
    const bodyText = await request.text();
    let claimBody = {}; try { claimBody = JSON.parse(bodyText); } catch (e) {}
    let upstreamJson = null, upstreamStatus = 502;
    try {
      const r = await fetch("https://holosol.xyz/x402/claim", { method: "POST", headers: { "content-type": "application/json", accept: "application/json", "user-agent": "aichat.fyi-topup/1" }, body: bodyText });
      upstreamStatus = r.status;
      const txt = await r.text();
      try { upstreamJson = JSON.parse(txt); } catch (e) { upstreamJson = { raw: txt }; }
    } catch (e) { upstreamJson = { ok: false, error: "x402 claim proxy failed: " + String(e && e.message || e) }; }
    const upKey = upstreamJson && (upstreamJson.sessionToken || upstreamJson.token || (upstreamJson.session && upstreamJson.session.token) || (upstreamJson.data && (upstreamJson.data.sessionToken || upstreamJson.data.token)));
    if (upstreamStatus === 200 && upKey) {
      try {
        const d = (upstreamJson && upstreamJson.data) ? upstreamJson.data : upstreamJson;
        const credits = Number((upstreamJson && (upstreamJson.creditsGranted || upstreamJson.creditsRemaining || upstreamJson.credits)) || (d && (d.creditsGranted || d.creditsRemaining || d.credits)) || 0);
        const usd = Number((claimBody && claimBody.amount_usd) || (upstreamJson && upstreamJson.amount_usd) || (credits > 0 ? credits / 20000 : 0));
        const chain = String((claimBody && (claimBody.chain || claimBody.network)) || "x402");
        const tx = String((claimBody && (claimBody.txHash || claimBody.txSig || claimBody.txSignature || claimBody.tx)) || "");
        if (usd > 0) await __holoRecordTopupObligation(usd, "x402:" + chain + ":" + tx, "x402_" + chain);
      } catch (e) {}
      return new Response(JSON.stringify(upstreamJson), { status: 200, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", "access-control-allow-origin": "*" } });
    }
    // Fallback recovery for x402 top-up settlements paid through a facilitator (holosol direct claim refuses payment-service txs).
    let rb = null;
    try { rb = JSON.parse(bodyText); } catch (e) {}
    const chainRaw = String((rb && (rb.chain || rb.network)) || "").toLowerCase();
    const txRaw = (rb && (rb.txHash || rb.txSig || rb.txSignature || rb.tx || rb.hash)) || "";
    let rec = null;
    if (chainRaw && txRaw && chainRaw !== "solana" && /^0x[0-9a-fA-F]{64}$/.test(String(txRaw))) {
      const ch = __chainFromNetwork(chainRaw);
      if (ch) rec = await __recoverEvmTopup(ch.slug, String(txRaw));
    }
    if (rec && rec.ok && rec.sessionToken) {
      return __topupJson(200, { ok: true, recovered: true, sessionToken: rec.sessionToken, creditsGranted: rec.creditsGranted, creditsRemaining: rec.creditsRemaining, source: "x402_topup_recovery" });
    }
    return new Response(JSON.stringify(upstreamJson || { ok: false, error: "claim failed" }), { status: upstreamStatus, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", "access-control-allow-origin": "*" } });
  }
  if (path === "/api/v1/topup/x402-upto/chains" && method === "GET") {
    return __topupJson(200, { ok: true, chains: Object.keys(__UPTO_CHAINS).map((net) => Object.assign({ network: net }, __UPTO_CHAINS[net])) });
  }
  if (path === "/api/v1/topup/solana/send" && method === "POST") {
    let body = {};
    try { body = await request.json(); } catch (e) {}
    const txB64 = typeof body.transaction === "string" ? body.transaction : "";
    if (!txB64) return __topupJson(400, { ok: false, error: "transaction base64 required" });
    for (const rpcUrl of ["https://solana-rpc.publicnode.com", "https://api.mainnet-beta.solana.com"]) {
      try {
        const rr = await fetch(rpcUrl, { method: "POST", headers: { "content-type": "application/json", "user-agent": "Mozilla/5.0 aichat.fyi-topup/1" }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "sendTransaction", params: [txB64, { encoding: "base64", skipPreflight: false, preflightCommitment: "confirmed", maxRetries: 3 }] }), signal: AbortSignal.timeout(12000) });
        const rj = await rr.json().catch(() => ({}));
        if (rj && rj.result) return __topupJson(200, { ok: true, signature: String(rj.result) });
        if (rj && rj.error) return __topupJson(502, { ok: false, error: "send failed: " + String(rj.error.message || JSON.stringify(rj.error)).slice(0, 200) });
      } catch (e) {}
    }
    return __topupJson(502, { ok: false, error: "solana send failed" });
  }
  if (path === "/api/v1/topup/solana/blockhash" && (method === "GET" || method === "POST")) {
    const urls = ["https://solana-rpc.publicnode.com", "https://api.mainnet-beta.solana.com"];
    for (const rpcUrl of urls) {
      try {
        const rr = await fetch(rpcUrl, { method: "POST", headers: { "content-type": "application/json", "user-agent": "Mozilla/5.0 aichat.fyi-topup/1" }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "getLatestBlockhash", params: [{ commitment: "confirmed" }] }), signal: AbortSignal.timeout(5000) });
        const rj = await rr.json().catch(() => ({}));
        const v = rj && rj.result && rj.result.value;
        if (v && v.blockhash) return __topupJson(200, { ok: true, blockhash: v.blockhash, lastValidBlockHeight: v.lastValidBlockHeight ? String(v.lastValidBlockHeight) : null, source: rpcUrl });
      } catch (e) {}
    }
    return __topupJson(502, { ok: false, error: "could not fetch Solana blockhash" });
  }
  if (path === "/api/v1/topup/x402-upto/prepare" && method === "POST") {
    let body = {};
    try { body = await request.json(); } catch (e) {}
    const pack = __resolvePack(body);
    if (!pack) return __topupJson(400, { ok: false, error: "unknown pack or invalid custom amount (0.01 to 500 USD)" });
    const __reqNet = body.network || body.chain || "eip155:8453";
    if (__isSolNetwork(__reqNet)) {
      const requirement = __solRequirement(pack);
      for (const rpcUrl of ["https://solana-rpc.publicnode.com", "https://api.mainnet-beta.solana.com"]) {
        try {
          const rpcRes = await fetch(rpcUrl, { method: "POST", headers: { "content-type": "application/json", "user-agent": "Mozilla/5.0 aichat.fyi-topup/1" }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "getLatestBlockhash", params: [{ commitment: "confirmed" }] }), signal: AbortSignal.timeout(5000) });
          const rj = await rpcRes.json().catch(() => ({}));
          const v = rj && rj.result && rj.result.value;
          if (v && v.blockhash) { requirement.extra.recentBlockhash = v.blockhash; if (v.lastValidBlockHeight) requirement.extra.lastValidBlockHeight = String(v.lastValidBlockHeight); break; }
        } catch (e) {}
      }
      return __topupJson(200, {
        ok: true, x402Version: 2, pack, schema: "solana_exact",
        chain: Object.assign({ network: __SOL_NETWORK }, __SOL_CHAIN),
        resource: __uptoResourceFor(pack, "Solana"),
        accepts: [requirement], requirement, permit2: null
      });
    }
    const chain = __chainFromNetwork(__reqNet);
    if (!chain) return __topupJson(400, { ok: false, error: "unsupported chain", supported: Object.keys(__UPTO_CHAINS).concat([__SOL_NETWORK]) });
    const requirement = __uptoRequirement(pack, chain);
    return __topupJson(200, {
      ok: true, x402Version: 2, pack, schema: "evm_upto",
      chain: Object.assign({ network: requirement.network }, chain), resource: __uptoResource(pack, chain),
      accepts: [requirement], requirement,
      permit2: {
        chainId: chain.chainId, usdc: chain.asset,
        address: __PERMIT2, proxy: __UPTO_PROXY,
        payTo: __TREASURY_EVM, facilitatorAddress: __UPTO_FACILITATOR_ADDRESS
      }
    });
  }
  if (path === "/api/v1/topup/x402-upto/settle" && method === "POST") {
    let body = {};
    try { body = await request.json(); } catch (e) { return __topupJson(400, { ok: false, error: "json body required" }); }
    const pack = __resolvePack(body);
    if (!pack) return __topupJson(400, { ok: false, error: "unknown pack or invalid custom amount (0.01 to 500 USD)" });
    const pp = body.paymentPayload;
    const __netHint = body.network || body.chain || (pp && pp.accepted && pp.accepted.network) || "eip155:8453";
    if (__isSolNetwork(__netHint)) {
      if (!pp || typeof pp !== "object" || !pp.payload || typeof pp.payload.transaction !== "string" || !pp.payload.transaction) {
        return __topupJson(400, { ok: false, error: "paymentPayload with payload.transaction (base64 partially-signed Solana tx) required" });
      }
      const requirement = __solRequirement(pack);
      const resource = __uptoResourceFor(pack, "Solana");
      const canonicalPayload = Object.assign({}, pp, { x402Version: 2, resource, accepted: requirement });
      const fac = requirement.extra.facilitator;
      const facHeaders = { "content-type": "application/json", accept: "application/json", "user-agent": "aichat.fyi-topup/1" };
      let vj = {}, vrStatus = 0;
      try {
        const vr = await fetch(fac + "/verify", { method: "POST", headers: facHeaders, body: JSON.stringify({ x402Version: 2, paymentPayload: canonicalPayload, paymentRequirements: requirement }) });
        vrStatus = vr.status; vj = await vr.json().catch(() => ({}));
      } catch (e) { return __topupJson(502, { ok: false, stage: "verify", error: "facilitator verify error: " + String(e && e.message || e) }); }
      if (vrStatus < 200 || vrStatus >= 300 || vj.isValid !== true) {
        return __topupJson(402, { ok: false, stage: "verify", error: String(vj.invalidReason || vj.error || ("verify_http_" + vrStatus)), facilitator: vj });
      }
      let sj = {}, srStatus = 0;
      try {
        const sr = await fetch(fac + "/settle", { method: "POST", headers: facHeaders, body: JSON.stringify({ x402Version: 2, paymentPayload: canonicalPayload, paymentRequirements: requirement }) });
        srStatus = sr.status; sj = await sr.json().catch(() => ({}));
      } catch (e) { return __topupJson(502, { ok: false, stage: "settle", error: "facilitator settle error: " + String(e && e.message || e) }); }
      const tx = String(sj.transaction || sj.txHash || "").trim();
      if (srStatus < 200 || srStatus >= 300 || sj.success !== true || !tx) {
        return __topupJson(402, { ok: false, stage: "settle", error: String(sj.errorReason || sj.error || ("settle_http_" + srStatus)), facilitator: sj });
      }
      const tokS = typeof body.topUpToken === "string" && /^hs_[A-Za-z0-9_-]{8,80}$/.test(body.topUpToken) ? body.topUpToken : "";
      const grantS = await __holoGrantPrepaid(pack.credits, pack.usd, "x402:solana:" + String(tx), "x402_solana", "x402:" + String(tx).slice(0, 18), tokS);
      const key = (grantS && grantS.ok && grantS.sessionToken) ? grantS.sessionToken : null;
      const credits = (grantS && grantS.ok && (grantS.creditsRemaining || grantS.creditsGranted)) || pack.credits;
      return __topupJson(200, { ok: true, tx, network: __SOL_NETWORK, chain: "solana", rail: "x402_exact_solana_usdc", pack, key, credits, grant: grantS, claim_error: key ? null : (grantS && grantS.error) || "grant_failed" });
    }
    if (!pp || typeof pp !== "object" || !pp.payload || !pp.payload.signature || !pp.payload.permit2Authorization) {
      return __topupJson(400, { ok: false, error: "paymentPayload with payload.signature and payload.permit2Authorization required" });
    }
    const chain = __chainFromNetwork(__netHint);
    if (!chain) return __topupJson(400, { ok: false, error: "unsupported upto chain" });
    const requirement = __uptoRequirement(pack, chain);
    const p2 = pp.payload.permit2Authorization;
    if (p2 && p2.permitted && String(p2.permitted.amount) !== requirement.amount) {
      return __topupJson(400, { ok: false, error: "permitted amount does not match pack maximum", expected: requirement.amount, got: String(p2.permitted.amount) });
    }
    if (p2 && p2.permitted && p2.permitted.token && String(p2.permitted.token).toLowerCase() !== String(chain.asset).toLowerCase()) {
      return __topupJson(400, { ok: false, error: "permitted token does not match chain USDC", expected: chain.asset, got: String(p2.permitted.token) });
    }
    if (p2 && p2.witness && p2.witness.facilitator && String(p2.witness.facilitator).toLowerCase() !== String(__UPTO_FACILITATOR_ADDRESS).toLowerCase()) {
      return __topupJson(400, { ok: false, error: "witness.facilitator does not match facilitatorAddress" });
    }
    if (p2 && p2.spender && String(p2.spender).toLowerCase() !== __UPTO_PROXY.toLowerCase()) {
      return __topupJson(400, { ok: false, error: "permit2Authorization.spender must be x402UptoPermit2Proxy" });
    }
    if (p2 && p2.witness && p2.witness.to && String(p2.witness.to).toLowerCase() !== __TREASURY_EVM.toLowerCase()) {
      return __topupJson(400, { ok: false, error: "witness.to must be the treasury payTo" });
    }
    const resource = __uptoResource(pack, chain);
    const canonicalPayload = Object.assign({}, pp, { x402Version: 2, resource, accepted: requirement });
    const fac = requirement.extra.facilitator;
    const facHeaders = { "content-type": "application/json", accept: "application/json", "user-agent": "aichat.fyi-topup/1" };
    let vj = {}, vrStatus = 0;
    try {
      const vr = await fetch(fac + "/verify", { method: "POST", headers: facHeaders, body: JSON.stringify({ x402Version: 2, paymentPayload: canonicalPayload, paymentRequirements: requirement }) });
      vrStatus = vr.status; vj = await vr.json().catch(() => ({}));
    } catch (e) { return __topupJson(502, { ok: false, stage: "verify", error: "facilitator verify error: " + String(e && e.message || e) }); }
    if (vrStatus < 200 || vrStatus >= 300 || vj.isValid !== true) {
      return __topupJson(402, { ok: false, stage: "verify", error: String(vj.invalidReason || vj.error || ("verify_http_" + vrStatus)), facilitator: vj });
    }
    let sj = {}, srStatus = 0;
    try {
      const sr = await fetch(fac + "/settle", { method: "POST", headers: facHeaders, body: JSON.stringify({ x402Version: 2, paymentPayload: canonicalPayload, paymentRequirements: requirement }) });
      srStatus = sr.status; sj = await sr.json().catch(() => ({}));
    } catch (e) { return __topupJson(502, { ok: false, stage: "settle", error: "facilitator settle error: " + String(e && e.message || e) }); }
    const tx = String(sj.transaction || sj.txHash || "").trim();
    if (srStatus < 200 || srStatus >= 300 || sj.success !== true || !tx) {
      return __topupJson(402, { ok: false, stage: "settle", error: String(sj.errorReason || sj.error || ("settle_http_" + srStatus)), facilitator: sj });
    }
    const tok = typeof body.topUpToken === "string" && /^hs_[A-Za-z0-9_-]{8,80}$/.test(body.topUpToken) ? body.topUpToken : "";
    const grant = await __holoGrantPrepaid(pack.credits, pack.usd, "x402:" + chain.slug + ":" + String(tx).toLowerCase(), "x402_" + chain.slug, "x402:" + String(tx).slice(0, 18), tok);
    const key = (grant && grant.ok && grant.sessionToken) ? grant.sessionToken : null;
    const credits = (grant && grant.ok && (grant.creditsRemaining || grant.creditsGranted)) || pack.credits;
    return __topupJson(200, { ok: true, tx, network: requirement.network, chain: chain.slug, rail: "x402_upto_" + chain.slug + "_usdc", pack, key, credits, grant, claim_error: key ? null : (grant && grant.error) || "grant_failed" });
  }
  return null;
}
var worker_default = {
  async fetch(request, env, ctx) {
    const __hoUrl = new URL(request.url);
    const __hoPath = __hoUrl.pathname;
    const __hoMethod = request.method.toUpperCase();
    if ((__hoMethod === "GET" || __hoMethod === "HEAD") && __hoPath === "/.well-known/holoio-pubkey.json") {
      const __pk = { schema: "holoio/pubkey/1", key_id: "aichat-edge", alg: "ed25519", public_key_hex: "18f78fdf2a4e86382cf25cac5803e929018bd7e2f4548a1a624a71d7e24ca9e1", f_version: "holo-f/1", signing_input: "hr1.<key_id>.<base64url(canonical-payload-json)>.<base64url(ed25519_sig)>", verify: "Verify sig over ASCII bytes of hr1.<kid>.<payloadB64>; payload.body equals hex SHA-256 of the exact HTTP response body; payload.slot is a finalized Solana slot.", note: "aichat.fyi edge hr1 receipts are signed with Ed25519; key is pinned in github.com/staccDOTsol/holoio docs/AICHAT_EDGE_PUBKEY.json" };
      return new Response(__hoMethod === "HEAD" ? null : JSON.stringify(__pk), { status: 200, headers: { "content-type": "application/json; charset=utf-8", "access-control-allow-origin": "*", "cache-control": "public, max-age=300" } });
    }
    const __topupResp = await __aichatTopupRoute(request, env, ctx);
    if (__topupResp) return __topupResp;
    if ((__hoMethod === "GET" || __hoMethod === "HEAD") && (__hoPath === "/" || __hoPath === "/index.html" || __hoPath === "/chat" || __hoPath === "/new")) {
      return new Response(__hoMethod === "HEAD" ? null : __AICHAT_V2_HTML, { status: 200, headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store, max-age=0", "x-aichat-ui": "v2" } });
    }
    if (["GET", "HEAD"].includes(__hoMethod)) {
      if (__hoPath === "/holoio/v1/manifest" || __hoPath === "/holoio/manifest") return __holoioManifestRoute();
      if (__hoPath === "/holoio/v1/payments" || __hoPath === "/holoio/v1/payments/index") return __holoioProxy(request, "/holoio/v1/payments");
      if (__hoPath === "/holoio/v1/payment-plans") return __holoioProxy(request, "/holoio/v1/payment-plans");
      if (__hoPath === "/holoio/v1/quote") return __holoioProxy(request, "/holoio/v1/quote" + __hoUrl.search);
      if (__hoPath === "/holoio/v1/run" || __hoPath === "/holoio/v1/exact" || __hoPath === "/holoio/v2/run" || __hoPath === "/holoio/v2/exact") return __holoioProxy(request, __hoPath + __hoUrl.search);
    }
    if (__hoMethod === "POST") {
      const __hoHoloChat = await __holoioChatIntercept(request, env, ctx);
      if (__hoHoloChat) return __hoHoloChat;
    }
    const resp = await worker_default.__holoInner(request, env, ctx);
    if ((request.headers.get("Upgrade") || "").toLowerCase() === "websocket" || resp.webSocket) return resp;
    const ct = (resp.headers.get("Content-Type") || "").toLowerCase();
    if (ct.includes("text/event-stream")) return resp;
    let buf = await resp.arrayBuffer();
    const h = new Headers(resp.headers);
    if (__hoMethod === "GET" && (__hoPath === "/v1/models" || __hoPath === "/v1/catalog")) {
      buf = await __holoioMergeModels(buf);
      h.delete("content-length");
    }
    if (__hoMethod === "GET" && (__hoPath === "/.well-known/x402.json" || __hoPath === "/.well-known/x402")) {
      buf = await __holoioMergeX402(buf);
      h.delete("content-length");
    }
    h.delete("X-Holo-Receipt");
    try {
      const rh = await __holoReceiptHeader(buf, env);
      if (rh) h.set("X-Holo-Receipt", rh);
    } catch (e) {
      h.delete("X-Holo-Receipt");
    }
    const ex = h.get("Access-Control-Expose-Headers");
    if (ex && !/x-holo-receipt/i.test(ex)) h.set("Access-Control-Expose-Headers", ex + ", X-Holo-Receipt");
    return new Response(buf, { status: resp.status, statusText: resp.statusText, headers: h });
  },
  async __holoInner(request, env, ctx) {
    const incoming = new URL(request.url);
    if (incoming.pathname === "/gpu" && ["GET", "HEAD"].includes(request.method)) return gpuPage(request, env);
    if (env?.COMMUNITY_ORIGIN && incoming.pathname === "/v1/workers/connect" && request.headers.get("Upgrade")?.toLowerCase() === "websocket" && !request.headers.has("Authorization") && !request.headers.has("X-Worker-Token")) {
      return connect(request, env);
    }
    if (env?.EDGE_QUOTA && request.method === "GET" && incoming.pathname === "/v1/pow-challenge") {
      return challenge(request, env);
    }
    if ((request.headers.get("Upgrade") || "").toLowerCase() === "websocket") {
      return fetch(request);
    }
    const url = new URL(request.url);
    let path = url.pathname;
    const method = request.method.toUpperCase();
    let pathSessionToken = null;
    if (method === "GET" && ["/health", "/v1/workers/leaderboard"].includes(path)) {
      const upstream = path === "/health" && env?.COMMUNITY_ORIGIN ? await combinedHealth(request, env) : await fetch(request);
      const settlement = {
        payout: "accrued_offchain",
        pay4inference: "chain_only",
        web_payments: "treasury",
        automatic_worker_payout: false,
        x402_manifest: BASE_URL + "/.well-known/x402.json",
        per_reply_hardware_attestation: false
      };
      if (upstream.status === 404 && path === "/v1/workers/leaderboard") {
        return jsonResponse({
          ok: false,
          available: false,
          leaderboard: null,
          settlement,
          error: "worker_ledger_unavailable"
        }, 503, { "Cache-Control": "no-store" });
      }
      if (!upstream.ok || !upstream.headers.get("content-type")?.includes("application/json")) return upstream;
      const state = await upstream.json();
      return jsonResponse({
        ...state,
        ...path === "/health" ? { prepaid_max_tokens: PAID_LIMIT, paid_text_mode: "continuations" } : {},
        settlement: { ...settlement, ...state.settlement }
      }, 200, { "Cache-Control": "no-store" });
    }
    if (path === "/v1/workers/telemetry" && env?.COMMUNITY_ORIGIN && ["GET", "HEAD"].includes(method)) {
      const health = await (await combinedHealth(request, env)).json();
      const stats = health.community_origin;
      return catalogResponse(request, {
        ok: !!stats,
        community: stats || null,
        accounting: "job_counts_only",
        automatic_worker_payout: false,
        per_reply_hardware_attestation: false
      }, stats ? 200 : 503);
    }
    if (["/v1/workers", "/v1/workers/list", "/v1/workers/enroll", "/api/community"].includes(path)) {
      return workerDirectory(request, env?.COMMUNITY_ORIGIN ? () => combinedHealth(request, env) : fetch);
    }
    if (path.startsWith("/s/")) {
      const segs = path.slice(3).split("/").filter(Boolean);
      const tok = segs[0] || "";
      if (!HOLOSOL_SESSION_RE.test(tok)) {
        await recordFunnel(env, request, { "prepaidKey.authAttempts": 1, "prepaidKey.rejected_402": 1 });
        return jsonResponse(
          { error: { message: "Invalid Holosol prepaid key format. Get a valid hs_<key> at https://aichat.fyi/pricing", type: "invalid_request_error" } },
          402,
          { "Cache-Control": "no-store", Link: DISCOVERY_LINK_HEADER }
        );
      }
      pathSessionToken = tok;
      path = segs.length > 1 ? `/${segs.slice(1).join("/")}` : "/v1/chat/completions";
    }
    if (/^\/api\/v1\/(?:models(?:\/.*)?|key|endpoints|provider-models)\/?$/.test(path)) {
      path = path.replace("/api/v1/", "/openrouter/v1/").replace(/\/$/, "");
    }
    const unsupported = /^\/(?:v1|api\/v1|openrouter\/v1)\/(?:embeddings|images(?:\/.*)?|audio(?:\/.*)?)\/?$/.test(path);
    const includeOffline = url.searchParams.get("include_offline") === "1" || path === "/v1/catalog";
    if (path === "/__edge_probe") {
      const originHealth = await fetch(new URL("/health", request.url), {
        method: "GET",
        headers: { "X-Aichat-Edge-Origin": "1" }
      });
      const txt = await originHealth.text();
      return jsonResponse({
        edge: "cloudflare-worker-ok",
        version: "0.3.0",
        origin_status: originHealth.status,
        origin_ok: txt.includes("qwencoin-hosted-gateway")
      });
    }
    if (method === "OPTIONS") {
      if (path.startsWith("/v1/") || path.startsWith("/openrouter/") || unsupported || path === "/api/v1/chat/completions" || path === "/api/version" || path === "/api/tags" || path === "/api/ps" || path === "/api/show" || path === "/api/chat" || path === "/api/generate" || path === "/api/funnel" || path === "/api/funnel/checkout-click" || path.startsWith("/api/x402/") || path === "/v1/l402/status" || path.startsWith("/.well-known/") || path === "/pricing" || path === "/privacy" || path === "/sitemap.xml" || path === "/mcp" || path === "/mcp/server-card" || path === "/a2a" || path === "/openapi.json" || path === "/llms.txt" || path === "/llms-full.txt" || path === "/robots.txt" || path === "/proxy.mjs" || path === "/run.sh" || path === "/og.svg") {
        return new Response(null, { status: 204, headers: corsHeaders({ "Cache-Control": "no-store" }) });
      }
      return fetch(request);
    }
    if (unsupported) {
      return catalogResponse(request, {
        error: {
          type: "unsupported_operation",
          code: "not_implemented",
          message: "This gateway supports text generation. Use /v1/chat/completions, /v1/responses or /v1/messages. Embeddings, image generation and audio are unavailable."
        },
        supported_endpoints: ["/v1/chat/completions", "/v1/responses", "/v1/messages", "/v1/models"]
      }, 501);
    }
    if (path === "/api/funnel") {
      if (method !== "GET" && method !== "HEAD") {
        return jsonResponse({ error: "method_not_allowed", allow: ["GET", "HEAD", "OPTIONS"] }, 405, { Allow: "GET, HEAD, OPTIONS" });
      }
      if (method === "HEAD") {
        return new Response(null, {
          status: 200,
          headers: corsHeaders({ "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", Link: DISCOVERY_LINK_HEADER })
        });
      }
      const snap = await readFunnelSnapshot(env);
      return jsonResponse(snap, 200, { "Cache-Control": "no-store", Link: DISCOVERY_LINK_HEADER });
    }
    if (path === "/api/funnel/checkout-click") {
      if (method !== "POST") {
        return jsonResponse({ error: "method_not_allowed", allow: ["POST", "OPTIONS"] }, 405, { Allow: "POST, OPTIONS" });
      }
      await recordFunnel(env, request, { "pricing.checkoutClicks": 1 });
      return jsonResponse({ ok: true }, 200, { "Cache-Control": "no-store" });
    }
    if (path === "/v1/l402/status" && (method === "GET" || method === "HEAD")) {
      const payload = {
        ok: true,
        service: "aichat.fyi",
        price_usd: "0.0001",
        amount_micro: "100",
        free_max_tokens: 512,
        prepaid_max_tokens: PAID_LIMIT,
        pricing_url: `${BASE_URL}/pricing`,
        x402_manifest_url: `${BASE_URL}/.well-known/x402.json`,
        rails: {
          x402_v2: {
            live: true,
            networks: ["solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "eip155:8453", "eip155:196"],
            price_usd: "0.0001"
          },
          holosol_prepaid_key: {
            live: true,
            credits_per_call: 2,
            pricing_url: `${BASE_URL}/pricing`,
            stripe_checkout_url: "https://holosol.xyz/api/stripe/checkout"
          },
          micro_pow: {
            live: true,
            header: "X-Qwencoin-Work",
            challenge_url: `${BASE_URL}/v1/pow-challenge`,
            max_tokens: 512
          },
          elysium_hype: { live: true }
        }
      };
      return method === "HEAD" ? new Response(null, { status: 200, headers: corsHeaders({ "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" }) }) : jsonResponse(payload, 200, { "Cache-Control": "no-store", Link: DISCOVERY_LINK_HEADER });
    }
    if (path === "/api/version" && (method === "GET" || method === "HEAD")) {
      return method === "HEAD" ? new Response(null, { status: 200, headers: corsHeaders({ "Content-Type": "application/json; charset=utf-8" }) }) : jsonResponse({ version: "0.6.8-aichat" }, 200, { "Cache-Control": "public, max-age=60", Link: DISCOVERY_LINK_HEADER });
    }
    if ((path === "/api/tags" || path === "/api/ps") && (method === "GET" || method === "HEAD")) {
      const { catalog, community } = await fetchModelCatalog(request, void 0, void 0, env);
      const models = catalog.filter((m) => m.available || path === "/api/tags" && includeOffline).map((m) => ollamaModelEntry(m));
      return catalogResponse(request, { models, community, catalog_url: HOSTED_CATALOG_URL });
    }
    if (path === "/api/show" && method === "POST") {
      const body = await request.json().catch(() => null);
      const name = body?.model || body?.name;
      if (!name) return jsonResponse({ error: "model is required" }, 400);
      const { catalog } = await fetchModelCatalog(request, FREE_LIMIT, body.community === true, env);
      const found = lookupModel(catalog, name);
      if (!found) return modelErrorResponse(request, modelFailure(catalog, name));
      const entry = ollamaModelEntry(found);
      const params = found.context_length ? "num_ctx " + found.context_length : "";
      return catalogResponse(request, {
        modelfile: "FROM " + found.id + (params ? "\nPARAMETER " + params : ""),
        parameters: params,
        details: entry.details,
        capabilities: ["completion", "tools"],
        model_info: {
          "general.architecture": entry.details.family,
          "general.parameter_count": entry.details.parameter_size,
          "aichat.huggingface_repo": found.id,
          "aichat.live_workers": found.live_workers,
          "aichat.requires_community_consent": found.requires_community_consent,
          "aichat.availability": found.availability,
          "aichat.free_max_tokens": found.free_max_tokens,
          "aichat.prepaid_max_tokens": found.prepaid_max_tokens
        },
        modified_at: entry.modified_at
      });
    }
    if (path === "/api/chat" && method === "POST") {
      return await handleOllamaInference(request, false, ctx, pathSessionToken, env);
    }
    if (path === "/api/generate" && method === "POST") {
      return await handleOllamaInference(request, true, ctx, pathSessionToken, env);
    }
    if ((path === "/api/x402/feedback-loop" || path === "/api/x402/games") && (method === "GET" || method === "HEAD")) {
      const liveState = await getLiveFeedbackState(request, ctx, false);
      const payload = path === "/api/x402/games" ? {
        ...liveState,
        games: [
          {
            id: "aichat-inference",
            name: "aichat.fyi Multimodal AI Gateway",
            url: BASE_URL,
            endpoint: `${BASE_URL}/v1/chat/completions`,
            priceUsd: "0.0001",
            rail: "x402-v2",
            live: true
          },
          {
            id: "gameception-arcade",
            name: "Gameception 25-Game x402 Arena",
            url: "https://gameception.games",
            priceUsd: "0.0005",
            rail: "x402-v2",
            live: true
          },
          {
            id: "wakinggames-zoo",
            name: "WakingGames Zoo Hatchery & Duel Arena",
            url: "https://wakinggames.games",
            priceUsd: "0.0001",
            rail: "x402-v2",
            live: true
          },
          {
            id: "torosol-blender",
            name: "toroSOL Blender & Wrap Arena",
            url: "https://torosol.fun/blender/",
            priceUsd: "0.0001",
            rail: "x402-v2",
            live: true
          }
        ]
      } : liveState;
      return method === "HEAD" ? new Response(null, { status: 200, headers: corsHeaders({ "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" }) }) : jsonResponse(payload, 200, { "Cache-Control": "no-store", Link: DISCOVERY_LINK_HEADER });
    }
    if (path === "/og.svg" && (method === "GET" || method === "HEAD")) {
      const liveState = await getLiveFeedbackState(request, ctx, false);
      return new Response(method === "HEAD" ? null : renderOgSvg(liveState), {
        status: 200,
        headers: corsHeaders({
          "Content-Type": "image/svg+xml; charset=utf-8",
          "Cache-Control": "public, max-age=30"
        })
      });
    }
    if ((path === "/.well-known/x402.json" || path === "/.well-known/x402") && (method === "GET" || method === "HEAD")) {
      const liveState = await getLiveFeedbackState(request, ctx, true);
      const manifest = JSON.parse(X402_MANIFEST.body);
      manifest.feedbackLoop = liveState.feedbackLoop;
      manifest.ogImage = `${BASE_URL}/og.svg`;
      const h = corsHeaders(X402_MANIFEST.headers || {});
      return new Response(method === "HEAD" ? null : JSON.stringify(manifest), { status: 200, headers: h });
    }
    const staticDiscoveryMap = {
      "/.well-known/x402.json": X402_MANIFEST,
      "/.well-known/x402": X402_MANIFEST,
      "/openapi.json": OPENAPI_SPEC,
      "/.well-known/agent-card.json": AGENT_CARD,
      "/.well-known/agent.json": AGENT_CARD,
      "/.well-known/mcp/server-card.json": MCP_CARD,
      "/.well-known/mcp.json": MCP_CARD,
      "/mcp/server-card": MCP_EXT_SERVER_CARD,
      "/.well-known/ai-catalog.json": AI_CATALOG,
      "/.well-known/api-catalog": API_CATALOG,
      "/.well-known/agent-skills/index.json": AGENT_SKILLS_INDEX,
      "/.well-known/agent-skills/aichat-fyi/SKILL.md": AGENT_SKILL_MD,
      "/.well-known/did.json": DID_DOC,
      "/.well-known/ucp": UCP_DOC,
      "/.well-known/agent-registration.json": AGENT_REG,
      "/robots.txt": ROBOTS_TXT,
      "/sitemap.xml": SITEMAP_XML,
      "/llms.txt": LLMS_TXT,
      "/llms-full.txt": LLMS_TXT,
      "/icon.svg": ICON_SVG
    };
    if (staticDiscoveryMap[path]) {
      if (method !== "GET" && method !== "HEAD") {
        return jsonResponse({ error: "method_not_allowed" }, 405, { Allow: "GET, HEAD, OPTIONS" });
      }
      if (method === "GET" && (path === "/.well-known/agent-card.json" || path === "/.well-known/agent.json")) {
        await recordFunnel(env, request, { "a2a.cardFetches": 1 });
      }
      return staticAssetResponse(staticDiscoveryMap[path], method);
    }
    if (path === "/pricing" && (method === "GET" || method === "HEAD")) {
      if (method === "GET") {
        await recordFunnel(env, request, { "pricing.pricingViews": 1 });
      }
      const accept = String(request.headers.get("Accept") || "").toLowerCase();
      if (prefersMarkdown(request)) {
        return staticAssetResponse(PRICING_MD, method);
      }
      if (accept.includes("application/json") && !accept.includes("text/html")) {
        return staticAssetResponse(PRICING_JSON, method);
      }
      return new Response(method === "HEAD" ? null : PRICING_HTML, {
        status: 200,
        headers: corsHeaders({
          "Content-Type": "text/html; charset=utf-8",
          "Content-Security-Policy": HTML_CSP,
          "Referrer-Policy": "no-referrer",
          "X-Content-Type-Options": "nosniff",
          Vary: "Accept",
          Link: DISCOVERY_LINK_HEADER
        })
      });
    }
    if (path === "/privacy" && (method === "GET" || method === "HEAD")) {
      return new Response(method === "HEAD" ? null : PRIVACY_HTML, {
        status: 200,
        headers: corsHeaders({
          "Content-Type": "text/html; charset=utf-8",
          "Content-Security-Policy": HTML_CSP,
          "Referrer-Policy": "no-referrer",
          "X-Content-Type-Options": "nosniff",
          "Cache-Control": "public, max-age=300",
          Link: DISCOVERY_LINK_HEADER
        })
      });
    }
    if (path === "/mcp") return await handleMcp(request, ctx, pathSessionToken, env);
    if (path === "/a2a") return await handleA2a(request, ctx, pathSessionToken, env);
    if (X402_RESOURCES[path]) {
      if (method !== "POST") {
        return jsonResponse({ error: "method_not_allowed", allow: ["POST", "OPTIONS"] }, 405, { Allow: "POST, OPTIONS" });
      }
      if (request.headers.get("PAYMENT-SIGNATURE") || request.headers.get("X-PAYMENT")) {
        if (path === "/api/x402/messages") return await handleAnthropicMessages(request, ctx, path, pathSessionToken, env);
        return await handleChatProxy(request, path, path === "/api/x402/openrouter", ctx, pathSessionToken, env);
      }
      await recordFunnel(env, request, { "x402.challenged_402": 1 });
      const liveState = await getLiveFeedbackState(request, ctx, true);
      emitPulseBeacon(request, ctx, "x402_402", liveState);
      const resAsset = X402_RESOURCES[path];
      const pr = JSON.parse(resAsset.body);
      if (pr.extensions && pr.extensions["sign-in-with-x"] && pr.extensions["sign-in-with-x"].info) {
        pr.extensions["sign-in-with-x"].info.nonce = randHex(12);
        pr.extensions["sign-in-with-x"].info.issuedAt = (/* @__PURE__ */ new Date()).toISOString();
      }
      const freshB64 = encodeB64JsonSafe(pr);
      const h = corsHeaders({
        ...resAsset.headers || {},
        "PAYMENT-REQUIRED": freshB64,
        Link: DISCOVERY_LINK_HEADER
      });
      h.delete("WWW-Authenticate");
      h.delete("PAYMENT-RESPONSE");
      pr.feedbackLoop = liveState.feedbackLoop;
      return new Response(JSON.stringify(pr), { status: 402, headers: h });
    }
    if (path === "/proxy.mjs" && (method === "GET" || method === "HEAD")) {
      return new Response(method === "HEAD" ? null : PROXY_MJS, {
        status: 200,
        headers: corsHeaders({
          "Content-Type": "application/javascript; charset=utf-8",
          "Cache-Control": "public, max-age=60",
          "X-Content-Type-Options": "nosniff"
        })
      });
    }
    if (path === "/run.sh" && (method === "GET" || method === "HEAD")) {
      return new Response(method === "HEAD" ? null : RUN_SH, {
        status: 200,
        headers: corsHeaders({
          "Content-Type": "text/x-shellscript; charset=utf-8",
          "Cache-Control": "public, max-age=60"
        })
      });
    }
    if ((path === "/" || path === "/index.html") && (method === "GET" || method === "HEAD")) {
      if (path === "/" && prefersMarkdown(request)) {
        const mdBody = LLMS_TXT.body;
        const mdTokens = String(Math.max(1, Math.ceil(new TextEncoder().encode(mdBody).length / 4)));
        return new Response(method === "HEAD" ? null : mdBody, {
          status: 200,
          headers: corsHeaders({
            "Content-Type": "text/markdown; charset=utf-8",
            Vary: "Accept",
            "x-markdown-tokens": mdTokens,
            "Content-Signal": "ai-train=yes, search=yes, ai-input=yes",
            "Content-Usage": "train-ai=y, search=y, ai-input=y",
            Link: DISCOVERY_LINK_HEADER,
            "Cache-Control": "public, max-age=60"
          })
        });
      }
      return new Response(method === "HEAD" ? null : HOME_HTML, {
        status: 200,
        headers: corsHeaders({
          "Content-Type": "text/html; charset=utf-8",
          "Content-Security-Policy": HTML_CSP,
          "Referrer-Policy": "no-referrer",
          "X-Content-Type-Options": "nosniff",
          Vary: "Accept",
          Link: DISCOVERY_LINK_HEADER
        })
      });
    }
    if (path === "/buzz" && (method === "GET" || method === "HEAD")) {
      return new Response(method === "HEAD" ? null : BUZZ_HTML, {
        status: 200,
        headers: corsHeaders({
          "Content-Type": "text/html; charset=utf-8",
          "Content-Security-Policy": HTML_CSP,
          "Referrer-Policy": "no-referrer",
          "X-Content-Type-Options": "nosniff"
        })
      });
    }
    if (method === "GET" || method === "HEAD") {
      if (path === "/v1/models" || path === "/v1/catalog") {
        const { catalog, community } = await fetchModelCatalog(request, await callerBudget(request, env, pathSessionToken), void 0, env);
        const data = catalog.filter((m) => includeOffline || m.available);
        return catalogResponse(request, {
          object: "list",
          data,
          community,
          catalog_url: HOSTED_CATALOG_URL,
          ...env?.AI && env?.EDGE_QUOTA && !community ? {
            free_auto: { model: FAST, provider: "Cloudflare Workers AI", text_only: true, limited: true, requires_fast_flag: true }
          } : {}
        });
      }
      if (path === "/openrouter/v1/models") {
        const { models: data, community } = await buildLiveOpenrouterModels(request, includeOffline, await callerBudget(request, env, pathSessionToken), env);
        return catalogResponse(request, { data, community, catalog_url: HOSTED_CATALOG_URL });
      }
      if (path === "/openrouter/v1/provider-models") {
        const { catalog, community } = await fetchModelCatalog(request, await callerBudget(request, env, pathSessionToken), void 0, env);
        const data = providerModels(catalog.filter((m) => includeOffline || m.available));
        return catalogResponse(request, { data, community, catalog_url: HOSTED_CATALOG_URL });
      }
      if (path === "/openrouter/v1/key") {
        const byok = detectByok("openrouter", "", request.headers);
        const session = extractHolosolSessionToken(request, pathSessionToken);
        let balance = null;
        if (session.validFormat && env?.HOLOSOL_BILLING) {
          try {
            balance = await env.HOLOSOL_BILLING.check(session.token);
          } catch {
            return unavailable();
          }
        }
        const label = balance?.valid ? balance.trial ? "holosol-trial" : "holosol-prepaid" : balance ? "invalid-holosol-key" : byok ? "openrouter-byok-passthrough" : session.validFormat ? "holosol-key-unverified" : session.present ? "invalid-holosol-key-format" : "aichat-free-pow";
        return catalogResponse(request, {
          data: {
            label,
            max_completion_tokens: balance?.valid && balance.trial === false && balance.remaining >= balance.cost ? PAID_LIMIT : FREE_LIMIT,
            usage: null,
            limit: null,
            limit_remaining: null,
            rate_limit: null,
            is_free_tier: Boolean(balance?.trial || !byok && !session.present),
            is_provisioning_key: false,
            byok_detected: Boolean(byok),
            holosol_key_detected: Boolean(session.validFormat),
            verified: Boolean(balance?.valid),
            credits_remaining: balance?.remaining ?? null,
            usage_source: "X-Holosol-Credits-Remaining on a successful Holosol request",
            pricing_url: BASE_URL + "/pricing",
            rails: ["holosol_prepaid_key", "x402_usdc_solana", "x402_usdc_base", "x402_usdt0_xlayer", "x402_qwork_pow", "elysium_hype"]
          }
        }, 200, { "Cache-Control": "private, no-store" });
      }
      const detail = path.match(/^\/(?:openrouter\/)?v1\/models\/(.+?)(\/endpoints)?$/);
      if (path === "/openrouter/v1/endpoints" || detail) {
        let name;
        try {
          name = detail ? decodeURIComponent(detail[1]).replace(/^\/+|\/+$/g, "") : null;
        } catch {
          return catalogResponse(request, { error: { code: "invalid_model_id", message: "Invalid model ID encoding." } }, 400);
        }
        const { catalog, community } = await fetchModelCatalog(request, await callerBudget(request, env, pathSessionToken), void 0, env);
        const found = name ? lookupModel(catalog, name) : null;
        if (name && !found) return modelErrorResponse(request, modelFailure(catalog, name));
        if (detail && !detail[2]) {
          if (!found) return catalogResponse(request, { error: { code: "invalid_model_id" } }, 400);
          return catalogResponse(request, path.startsWith("/openrouter/") ? { data: openrouterModel(found), community } : { ...found, community });
        }
        const endpoints = (found ? [found] : catalog).map((m) => {
          const template = OPENROUTER_ENDPOINTS.data.endpoints.find((ep) => ep.model_id === m.id) || {};
          const { uptime_last_30m, zero_data_retention, ...meta } = template;
          return {
            ...meta,
            model_id: m.id,
            provider_name: "aichat.fyi",
            live_workers: m.live_workers,
            available: m.available,
            availability: m.availability,
            requires_community_consent: m.requires_community_consent,
            status: m.available ? 0 : -1,
            quantization: m.quant || null,
            context_length: m.context_length,
            max_prompt_tokens: m.context_length,
            pricing: m.pricing,
            free_tier: m.free_tier,
            prepaid_credits_per_call: m.prepaid_credits_per_call,
            max_completion_tokens: m.max_completion_tokens,
            free_max_tokens: m.free_max_tokens,
            prepaid_max_tokens: m.prepaid_max_tokens
          };
        });
        return catalogResponse(request, {
          community,
          data: { id: found?.id || "aichat/auto", name: "aichat.fyi hosted models", endpoints }
        });
      }
    }
    if (method === "POST") {
      if (path === "/v1/chat/completions") return await handleChatProxy(request, path, false, ctx, pathSessionToken, env);
      if (path === "/openrouter/v1/chat/completions" || path === "/api/v1/chat/completions") {
        return await handleChatProxy(request, path, true, ctx, pathSessionToken, env);
      }
      if (path === "/v1/responses") return await handleResponses(request, ctx, pathSessionToken, env);
      if (path === "/v1/messages") return await handleAnthropicMessages(request, ctx, "/v1/messages", pathSessionToken, env);
      if (path === "/v1/messages/count_tokens") return await handleAnthropicCountTokens(request);
    }
    return fetch(request);
  }
};
export {
  CommunityOrigin,
  EdgeQuota,
  FunnelCounterDO,
  worker_default as default
};
/*! Bundled license information:

@noble/curves/utils.js:
@noble/curves/abstract/modular.js:
@noble/curves/abstract/curve.js:
@noble/curves/abstract/weierstrass.js:
@noble/curves/secp256k1.js:
  (*! noble-curves - MIT License (c) 2022 Paul Miller (paulmillr.com) *)
*/
//# sourceMappingURL=worker.js.map
