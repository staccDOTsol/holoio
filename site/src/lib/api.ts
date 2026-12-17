import {
  normalizeBenchCycle,
  normalizeCycleSummaries,
  normalizeCyclesIndex,
  normalizeDiff,
  normalizeItems,
  normalizeSeries,
  type BenchCycle,
  type BenchItem,
  type CycleSummary,
  type DiffData,
  type SeriesRow,
} from "./bench";

export type ProxyState<T> = { state: "ok"; data: T } | { state: "absent" } | { state: "invalid" };

async function fetchJson(path: string): Promise<ProxyState<unknown>> {
  try {
    const response = await fetch(path, { headers: { accept: "application/json" } });
    if (response.status === 404 || !response.ok) return { state: "absent" };
    let data: unknown;
    try {
      data = await response.json();
    } catch {
      return { state: "invalid" };
    }
    if (
      typeof data === "object" &&
      data !== null &&
      !Array.isArray(data) &&
      (data as Record<string, unknown>).error === "not found" &&
      Object.keys(data as Record<string, unknown>).length === 1
    ) {
      return { state: "absent" };
    }
    return { state: "ok", data };
  } catch {
    return { state: "absent" };
  }
}

export async function fetchBenchCycle(url = "/api/bench"): Promise<ProxyState<BenchCycle>> {
  const result = await fetchJson(url);
  if (result.state !== "ok") return result;
  const cycle = normalizeBenchCycle(result.data);
  return cycle ? { state: "ok", data: cycle } : { state: "invalid" };
}

export async function fetchModelsPayload(): Promise<unknown> {
  const result = await fetchJson("/api/models");
  return result.state === "ok" ? result.data : null;
}

export type ModelsStatusInfo = {
  ids: string[];
  slot: number | null;
  canonicalFalse: boolean;
};

export function normalizeModelsStatus(payload: unknown): ModelsStatusInfo | null {
  if (typeof payload !== "object" || payload === null || Array.isArray(payload)) return null;
  const record = payload as Record<string, unknown>;
  const data = record.data;
  if (!Array.isArray(data)) return null;
  const entries = data.filter((item): item is Record<string, unknown> => typeof item === "object" && item !== null && !Array.isArray(item));
  const listed = entries.filter((model) => model.listed !== false);
  const ids: string[] = [];
  for (const model of listed) {
    const id = typeof model.id === "string" ? model.id : typeof model.holoio_id === "string" ? model.holoio_id : "";
    if (id && !ids.includes(id)) ids.push(id);
  }
  if (ids.length === 0) return null;
  const manifest = typeof record.manifest === "object" && record.manifest !== null && !Array.isArray(record.manifest)
    ? (record.manifest as Record<string, unknown>)
    : null;
  const manifestSlot = manifest && typeof manifest.slot === "number" && Number.isFinite(manifest.slot) ? manifest.slot : null;
  const modelSlot = listed.find((model) => typeof model.manifest_slot === "number" && Number.isFinite(model.manifest_slot))?.manifest_slot;
  const slot = manifestSlot ?? (typeof modelSlot === "number" ? modelSlot : null);
  const canonicalFalse = listed.length > 0 && listed.every((model) => model.canonical === false);
  return { ids, slot, canonicalFalse };
}

export async function fetchCyclesIndex(): Promise<ProxyState<string[]>> {
  const result = await fetchJson("/api/bench/cycles");
  if (result.state !== "ok") return result;
  const ids = normalizeCyclesIndex(result.data);
  return ids ? { state: "ok", data: ids } : { state: "invalid" };
}

export async function fetchCycleSummaries(): Promise<ProxyState<CycleSummary[]>> {
  const result = await fetchJson("/api/bench/cycles");
  if (result.state !== "ok") return result;
  const summaries = normalizeCycleSummaries(result.data);
  return summaries ? { state: "ok", data: summaries } : { state: "invalid" };
}

export async function fetchDiff(): Promise<ProxyState<DiffData>> {
  const result = await fetchJson("/api/bench/diff");
  if (result.state !== "ok") return result;
  const diff = normalizeDiff(result.data);
  return diff ? { state: "ok", data: diff } : { state: "invalid" };
}

export async function fetchSeries(suite?: string): Promise<ProxyState<SeriesRow[]>> {
  const url = suite ? `/api/bench/series?suite=${encodeURIComponent(suite)}` : "/api/bench/series";
  const result = await fetchJson(url);
  if (result.state !== "ok") return result;
  const rows = normalizeSeries(result.data);
  return rows ? { state: "ok", data: rows } : { state: "invalid" };
}

export async function fetchItems(cycleId: string, suite?: string): Promise<ProxyState<BenchItem[]>> {
  const suffix = suite ? `?suite=${encodeURIComponent(suite)}` : "";
  const result = await fetchJson(`/api/bench/cycles/${encodeURIComponent(cycleId)}/items${suffix}`);
  if (result.state !== "ok") return result;
  const items = normalizeItems(result.data);
  return items ? { state: "ok", data: items } : { state: "invalid" };
}

export type MoneyInfo = {
  token: { mint: string; name: string; symbol: string; pump_url?: string } | null;
  live_status: string | null;
  market: {
    price_usd: number | null;
    market_cap_usd: number | null;
    liquidity_usd: number | null;
    volume_24h_usd: number | null;
    change_24h_pct: number | null;
    dex: string | null;
    pair: string | null;
  } | null;
  supply: { wire: number; initial_wire: number; burned_from_initial_wire: number } | null;
  vault: { address: string; sol: number | null; usd: number | null } | null;
  ledger: {
    obligations: number;
    pending_burn_usd: number;
    burned_verified_usd: number;
    recent_burns?: Array<{ id: string; burn_tx: string; buy_tx?: string | null; burn_usd: number; burned_raw?: number | null; burn_verified: boolean; burned_unix?: number | null }>;
  } | null;
  checkout: { stripe_endpoint?: string; stripe_claim_endpoint?: string; stripe_packs?: string[]; note?: string } | null;
  burn_crank: { status?: string; venue?: string; route?: string } | null;
  sol_price_usd?: number | null;
  partial?: boolean;
  updated_unix?: number | null;
};

export async function fetchMoney(): Promise<MoneyInfo | null> {
  const result = await fetchJson("/api/holoio/token");
  if (result.state !== "ok") return null;
  const data = result.data;
  if (typeof data !== "object" || data === null || Array.isArray(data)) return null;
  return data as MoneyInfo;
}

export type EarningsInfo = {
  ledger: { obligations: number; paid_obligations: number; paid_usd: number; pending_burn_usd: number; burned_verified_usd: number; split_bps?: Record<string, number> | null; live_status?: string | null } | null;
  bench: { cycle_id: string | null; model: string | null; items_scored: number | null; suites_done: number | null; total_suites: number | null; protocol_ok: number | null; protocol_n: number | null; usd_so_far: number | null; counts?: Record<string, number> | null; runners?: Array<{ box: string; last_heartbeat_unix: number | null }> } | null;
  listed_models: string[];
  nodes: Array<{ operator: string; node: string; region: string; role: string; models: string[]; status: string; paid_calls: number; paid_usd?: number; earned_verified_usd: number; experts_usd?: number; pending_burn_usd: number }>;
  models: Array<{ id: string; domain: string; nodes: string[]; status: string; operator: string; paid_calls: number; paid_usd?: number; earned_verified_usd: number; experts_usd?: number; pending_burn_usd: number; work: string }>;
  note: string | null;
  updated_unix?: number | null;
};

export async function fetchEarnings(): Promise<EarningsInfo | null> {
  const result = await fetchJson("/api/holoio/earnings");
  if (result.state !== "ok") return null;
  const data = result.data;
  if (typeof data !== "object" || data === null || Array.isArray(data)) return null;
  return data as EarningsInfo;
}
