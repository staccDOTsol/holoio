import {
  normalizeBenchCycle,
  normalizeCyclesIndex,
  normalizeDiff,
  normalizeItems,
  normalizeSeries,
  type BenchCycle,
  type BenchItem,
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
