export type BenchRow = {
  suite: string;
  passed: string;
  usdPerItem: string;
  tokens: string;
  time: string;
  otherSide: string;
  otherSideUnmatched: boolean;
  harnessLine: string | null;
  partial: boolean;
};

export type BenchCycle = {
  cycleId: string;
  model: string;
  seed: string;
  summary: string;
  rows: BenchRow[];
};

type Dict = Record<string, unknown>;

const isDict = (value: unknown): value is Dict => typeof value === "object" && value !== null && !Array.isArray(value);
const isNum = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);
const asStr = (value: unknown): string | null => (typeof value === "string" && value.trim() ? value.trim() : null);

const firstStr = (...values: unknown[]): string | null => {
  for (const value of values) {
    const text = asStr(value);
    if (text) return text;
  }
  return null;
};

const firstNum = (...values: unknown[]): number | null => {
  for (const value of values) if (isNum(value)) return value;
  return null;
};

function numOrNull(value: unknown): number | null {
  if (isNum(value)) return value;
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

function readOtherSide(raw: unknown): { text: string; unmatched: boolean } {
  const unmatched = { text: "Unmatched", unmatched: true };
  if (raw === null || raw === undefined || raw === "") return unmatched;
  if (isNum(raw)) return { text: String(raw), unmatched: false };
  if (typeof raw === "string") {
    const text = raw.trim();
    if (!text || /^unmatched$/i.test(text)) return unmatched;
    return { text, unmatched: false };
  }
  if (!isDict(raw)) return unmatched;
  const status = asStr(raw.status);
  if (raw.unmatched === true || (status && /unmatched/i.test(status))) return unmatched;
  const citedNum = firstNum(raw.score, raw.value, raw.number, raw.published, raw.frontier_score, raw.accuracy, raw.result);
  const citedStr = firstStr(raw.citation, raw.cited, raw.value, raw.number, raw.score, raw.result, raw.text, raw.display);
  const date = firstStr(raw.date, raw.as_of, raw.asOf, raw.published_date);
  const model = firstStr(raw.model, raw.name);
  if (citedNum !== null) {
    const extras = [model, date].filter(Boolean).join(", ");
    return { text: extras ? `${citedNum} (${extras})` : String(citedNum), unmatched: false };
  }
  if (citedStr) {
    if (/^unmatched$/i.test(citedStr)) return unmatched;
    return { text: date && !citedStr.includes(date) ? `${citedStr} (${date})` : citedStr, unmatched: false };
  }
  return unmatched;
}

function readHarness(row: Dict): { name: string | null; commit: string | null } {
  let name: string | null = null;
  let commit: string | null = null;
  const harness = row.harness;
  if (isDict(harness)) {
    name = firstStr(harness.name, harness.harness, harness.id);
    commit = firstStr(harness.commit, harness.revision, harness.rev, harness.sha, harness.version);
  } else {
    name = asStr(harness);
  }
  name = name ?? firstStr(row.harness_name, row.harnessName);
  commit = commit ?? firstStr(row.harness_commit, row.harnessCommit, row.harness_rev, row.harness_revision);
  if (commit && !/^[0-9a-f]{7,40}$/i.test(commit)) commit = null;
  return { name, commit };
}

function timeIsEndToEnd(row: Dict): boolean {
  const parts: string[] = [];
  for (const [key, value] of Object.entries(row)) {
    if (/^time_p(?:50|95)/i.test(key)) continue;
    if (typeof value === "string" && /time|clock|timing|basis|scope|source|mode|path|window|caller|end.?to.?end|public/i.test(key)) {
      parts.push(value);
    } else if (value === true && /end.?to.?end|caller|public/i.test(key)) {
      parts.push(key.replace(/[_-]+/g, " "));
    }
  }
  const text = parts.join(" ").toLowerCase();
  const caller = /caller/.test(text);
  const publicUrl = /public/.test(text) && /(url|uri|endpoint|http)/.test(text);
  const endToEnd = /end[-\s_]*to[-\s_]*end|\be2e\b/.test(text);
  return caller && publicUrl && endToEnd;
}

function readTime(row: Dict): string {
  if (!timeIsEndToEnd(row)) return "";
  const p50 = firstNum(row.time_p50_ms, row.time_p50, row.p50_ms, row.p50_s, row.p50);
  const p95 = firstNum(row.time_p95_ms, row.time_p95, row.p95_ms, row.p95_s, row.p95);
  if (p50 === null || p95 === null) return "";
  return `${p50}, ${p95}`;
}

function readOverlap(row: Dict): number | null {
  const direct = firstNum(
    row.overlap_13gram,
    row.overlap_13gram_count,
    row.overlap_13_gram,
    row.overlap_13_gram_count,
    row.overlap_13g,
    row.overlap_13g_count,
    row.overlap_count,
    row.overlap,
    row.train_overlap_13gram,
    row.contamination_overlap_13gram,
  );
  if (direct !== null) return direct;
  for (const key of ["overlap_13gram", "overlap_13_gram", "overlap", "train_overlap_13gram", "contamination_overlap_13gram"]) {
    const value = row[key];
    if (!isDict(value)) continue;
    const nested = firstNum(value.count, value.n, value.items, value.overlap);
    if (nested !== null) return nested;
  }
  return null;
}

function readUsd(row: Dict): string {
  const value = numOrNull(row.usd_per_item ?? row.usdPerItem);
  if (value === null || value === 0) return "";
  return String(value);
}

function normalizeRow(row: Dict, fallbackSuite: string): BenchRow {
  const suite = firstStr(row.suite, fallbackSuite) ?? fallbackSuite;
  const passedNum = firstNum(row.passed);
  const itemsNum = firstNum(row.items);
  const passedBase = passedNum !== null && itemsNum !== null ? `${passedNum}/${itemsNum}` : "";
  const overlap = readOverlap(row);
  const overlapText = overlap !== null ? `13-gram overlap ${overlap}` : "";
  const passed = passedBase && overlapText ? `${passedBase} (${overlapText})` : passedBase || overlapText;

  const tokensIn = firstNum(row.tokens_in_per_item, row.tokens_in, row.tokensIn, row.input_tokens);
  const tokensOut = firstNum(row.tokens_out_per_item, row.tokens_out, row.tokensOut, row.output_tokens);
  const tokens = tokensIn !== null && tokensOut !== null ? `${tokensIn}, ${tokensOut}` : "";

  const harness = readHarness(row);
  const rawOther = readOtherSide(row.other_side ?? row.otherSide);
  const otherSideUnmatched = rawOther.unmatched || !harness.name;
  const otherSide = otherSideUnmatched ? "Unmatched" : rawOther.text;
  const harnessLine = harness.name ? (harness.commit ? `${harness.name} @ ${harness.commit}` : harness.name) : null;

  return {
    suite,
    passed,
    usdPerItem: readUsd(row),
    tokens,
    time: readTime(row),
    otherSide,
    otherSideUnmatched,
    harnessLine,
    partial: row.partial === true,
  };
}

export function normalizeBenchCycle(payload: unknown): BenchCycle | null {
  if (!isDict(payload) || payload.schema !== "holoio/bench_cycle/1" || !isDict(payload.rows)) return null;

  const cycleId = firstStr(payload.cycle_id, payload.cycleId) ?? "";
  const model = firstStr(payload.model) ?? "";
  const seedRaw = payload.seed;
  const seed = isNum(seedRaw) ? String(seedRaw) : firstStr(seedRaw) ?? "";
  const summary = isDict(payload.summary) ? payload.summary : {};
  const ok = firstNum(summary.protocol_ok, payload.protocol_ok);
  const total = firstNum(summary.protocol_n, payload.protocol_n);
  const summaryText = ok !== null && total !== null ? `${ok}/${total}` : "";

  const rows: BenchRow[] = [];
  for (const [key, rawRow] of Object.entries(payload.rows)) {
    if (!isDict(rawRow)) continue;
    rows.push(normalizeRow(rawRow, key));
  }

  return { cycleId, model, seed, summary: summaryText, rows };
}
