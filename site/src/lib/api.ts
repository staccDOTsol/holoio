import { normalizeBenchCycle, type BenchCycle } from "./bench";

export async function fetchBenchCycle(): Promise<BenchCycle | null> {
  try {
    const response = await fetch("/api/bench", { headers: { accept: "application/json" } });
    if (!response.ok) return null;
    return normalizeBenchCycle(await response.json());
  } catch {
    return null;
  }
}

export async function fetchModelsPayload(): Promise<unknown> {
  try {
    const response = await fetch("/api/models", { headers: { accept: "application/json" } });
    if (!response.ok) return null;
    return await response.json();
  } catch {
    return null;
  }
}

export function modelsListsHoloio1(payload: unknown): boolean {
  if (typeof payload !== "object" || payload === null || Array.isArray(payload)) return false;
  const data = (payload as { data?: unknown }).data;
  if (!Array.isArray(data)) return false;
  return data.some((item) => {
    if (typeof item !== "object" || item === null || Array.isArray(item)) return false;
    const model = item as Record<string, unknown>;
    return (model.id === "holoio-1" || model.holoio_id === "holoio-1") && model.canonical === false && model.listed !== false;
  });
}
