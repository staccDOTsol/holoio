export type Runner = {
  box: string;
  lastItem: string;
  heartbeatSeconds: number | null;
  heartbeatUnix: number | null;
  lastRestart: string | null;
};

export type OtherSideKind = "outside" | "holoio_only" | "harness_pending" | "not_matched_yet";

export type BenchRow = {
  suite: string;
  passed: string;
  usdPerItem: string;
  tokens: string;
  time: string;
  otherSide: string;
  otherSideKind: OtherSideKind;
  description: string;
  harnessLine: string | null;
  shotsLabel: string;
  overlapLabel: string;
  partial: boolean;
  settingDiffers: boolean;
  replayMismatches: number;
  passedNum: number | null;
  itemsNum: number | null;
  scoreNum: number | null;
  rowCostUsd: number | null;
  runner: string;
  baseModel: string;
  variant: string;
};

export type BenchCounts = {
  outside: number;
  holoioOnly: number;
  harnessPending: number;
  notMatchedYet: number;
};

export type BenchCycle = {
  cycleId: string;
  status: string;
  running: boolean;
  model: string;
  modelSha: string;
  seed: string;
  box: string;
  usdTotal: string;
  indexSuites: number;
  suitesDone: number;
  itemsTotal: number | null;
  itemsDone: number;
  protocolOk: number | null;
  protocolN: number | null;
  counts: BenchCounts;
  rows: BenchRow[];
  runners: Runner[];
};

export type CycleSummary = {
  cycleId: string;
  status: string;
  finishedUnix: number | null;
  items: number | null;
  suites: number | null;
  protocolOk: number | null;
  protocolN: number | null;
  holoioOnly: number | null;
  harnessPending: number | null;
  notMatched: number | null;
  outside: number | null;
};

export type DiffRow = { label: string; left: string; right: string };
export type DiffData = { sentence: string | null; leftLabel: string; rightLabel: string; rows: DiffRow[] };
export type SeriesRow = { cycle: string; seed: string; passed: string; usdPerItem: string; timeP50: string; overlap: string };
export type BenchItem = {
  i: string;
  suite: string;
  tUnix: number | null;
  t: string;
  pass: boolean | null;
  ms: string;
  usd: string;
  runner: string;
  sig: string;
  replay: string;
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

export function cycleStatusLabel(status: string): string {
  const text = status.trim();
  if (!text) return "Finished";
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function runnerAgeSeconds(runner: Runner, nowSec: number): number | null {
  if (runner.heartbeatSeconds !== null) return Math.max(0, Math.round(runner.heartbeatSeconds));
  if (runner.heartbeatUnix === null) return null;
  return Math.max(0, Math.round(nowSec - runner.heartbeatUnix));
}

function readTimeStamp(value: unknown): number | null {
  if (isNum(value)) {
    if (value > 1e12) return value / 1000;
    if (value > 1e9) return value;
    return value;
  }
  if (typeof value === "string" && value.trim()) {
    const text = value.trim();
    const parsed = Date.parse(text);
    if (Number.isFinite(parsed)) return parsed / 1000;
    const num = Number(text);
    if (Number.isFinite(num)) return num > 1e12 ? num / 1000 : num;
  }
  return null;
}

function formatEpochSeconds(value: number | null): string | null {
  if (value === null) return null;
  if (value > 1e9) return new Date(value * 1000).toISOString().replace(/\.000Z$/, "Z");
  return null;
}

export function normalizeRunners(raw: unknown): Runner[] {
  let entries: Array<[string, unknown]> = [];
  if (Array.isArray(raw)) entries = raw.map((item, index) => [String(index), item]);
  else if (isDict(raw)) entries = Object.entries(raw);

  const runners: Runner[] = [];
  for (const [key, value] of entries) {
    if (!isDict(value)) continue;
    const box = firstStr(value.box, value.runner, value.name, value.box_name, value.id, value.runner_box) ?? key;
    const lastRaw = value.last_item ?? value.lastItem ?? value.item ?? value.last_item_id ?? value.last ?? value.current_item;
    const lastItem = isDict(lastRaw)
      ? firstStr(lastRaw.id, lastRaw.item, lastRaw.suite, lastRaw.name) ?? ""
      : lastRaw === null || lastRaw === undefined
        ? ""
        : typeof lastRaw === "string" || typeof lastRaw === "number"
          ? String(lastRaw)
          : "";

    const explicitSeconds = firstNum(value.heartbeat_age_s, value.seconds_since_heartbeat, value.heartbeatAgeSeconds, value.heartbeat_age, value.age_s);
    let heartbeatUnix: number | null = null;
    for (const candidate of [
      value.heartbeat_unix,
      value.last_heartbeat_unix,
      value.heartbeat_ts,
      value.last_heartbeat_ts,
      value.heartbeat_at,
      value.last_heartbeat,
      value.heartbeat,
      value.last_seen_unix,
      value.last_seen,
      value.ts,
      value.timestamp,
    ]) {
      const stamp = readTimeStamp(candidate);
      if (stamp !== null) {
        heartbeatUnix = stamp;
        break;
      }
    }
    let heartbeatSeconds: number | null = explicitSeconds;
    if (heartbeatSeconds === null && heartbeatUnix !== null && heartbeatUnix < 1e9) {
      heartbeatSeconds = heartbeatUnix;
      heartbeatUnix = null;
    }

    const restartRaw =
      value.last_restart ??
      value.last_restart_at ??
      value.restart_at ??
      value.restarted_at ??
      value.restarted_unix ??
      value.last_restart_ts ??
      value.last_restart_unix ??
      value.restart;
    let lastRestart: string | null = null;
    if (typeof restartRaw === "string" && restartRaw.trim()) lastRestart = restartRaw.trim();
    else if (isNum(restartRaw)) lastRestart = formatEpochSeconds(readTimeStamp(restartRaw)) ?? String(restartRaw);
    else if (isDict(restartRaw)) lastRestart = firstStr(restartRaw.at, restartRaw.iso, restartRaw.time) ?? formatEpochSeconds(readTimeStamp(restartRaw.t_unix ?? restartRaw.unix));

    runners.push({ box, lastItem, heartbeatSeconds, heartbeatUnix, lastRestart });
  }
  return runners;
}

function formatPercent(passedNum: number | null, itemsNum: number | null, scoreNum: number | null): string {
  let pct: number | null = null;
  if (scoreNum !== null) pct = scoreNum * 100;
  else if (passedNum !== null && itemsNum) pct = (passedNum / itemsNum) * 100;
  if (pct === null) return "";
  const rounded = Math.round(pct * 100) / 100;
  return `${rounded}%`;
}

function buildPassed(passedNum: number | null, itemsNum: number | null, scoreNum: number | null): string {
  if (passedNum === null || itemsNum === null) return "";
  const base = `${passedNum}/${itemsNum}`;
  const pct = formatPercent(passedNum, itemsNum, scoreNum);
  return pct ? `${base} (${pct})` : base;
}

function readTimeStampField(row: Dict): { p50: number | null; p95: number | null } {
  const p50 = firstNum(row.time_p50_ms, row.time_p50, row.p50_ms, row.p50_s, row.p50);
  const p95 = firstNum(row.time_p95_ms, row.time_p95, row.p95_ms, row.p95_s, row.p95);
  return { p50, p95 };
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
  const publicUrl = /public/.test(text) || /https?:\/\//.test(text) || /\burl\b/.test(text) || /rpc\.holosol\.xyz/.test(text);
  const endToEnd = /end[-\s_]*to[-\s_]*end|\be2e\b/i.test(text);
  return caller && publicUrl && endToEnd;
}

function readTime(row: Dict): string {
  if (!timeIsEndToEnd(row)) return "";
  const { p50, p95 } = readTimeStampField(row);
  if (p50 === null || p95 === null) return "";
  return `${p50}, ${p95}`;
}

function readUsdValue(row: Dict): number | null {
  return numOrNull(row.usd_per_item ?? row.usdPerItem ?? row.cost_usd_per_item ?? row.cost_per_item);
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

function readShots(row: Dict): string {
  const raw = row.shots ?? row.num_fewshot ?? row.n_shot ?? row.nshot ?? row.fewshot ?? row.shots_count ?? row.harness_shots ?? row.shot_count;
  if (isNum(raw)) return `shots ${raw}`;
  if (typeof raw === "string" && raw.trim()) {
    const text = raw.trim();
    return /shot/i.test(text) ? text : `shots ${text}`;
  }
  return "";
}

function readOverlap(row: Dict): number | null {
  const direct = firstNum(
    row.overlap_13gram,
    row.overlap_13gram_count,
    row.overlap_13_gram,
    row.overlap_13_gram_count,
    row.overlap_13g,
    row.overlap_count,
    row.overlap,
    row.train_overlap_13gram,
    row.contamination_overlap_13gram,
  );
  if (direct !== null) return direct;
  for (const key of ["overlap_13gram", "overlap_13_gram", "overlap", "train_overlap_13gram"]) {
    const value = row[key];
    if (isDict(value)) {
      const nested = firstNum(value.count, value.n, value.overlap);
      if (nested !== null) return nested;
    }
  }
  return null;
}

function readReplayMismatches(row: Dict): number {
  return (
    firstNum(
      row.replay_mismatches,
      row.replay_mismatch_count,
      row.replay_mismatch,
      row.mismatches,
      row.replay_failures,
      row.replay_diff_count,
    ) ?? 0
  );
}

function readSettingDiffers(row: Dict): boolean {
  const values = [
    row.setting_differs,
    row.setting_differs_from_source,
    row.settings_differ,
    row.differs_from_source,
    row.setting_diff,
    row.harness_differs,
  ];
  return values.some((value) => value === true || (typeof value === "string" && /^(true|yes|1)$/i.test(value.trim())));
}

function readOtherSide(row: Dict, harnessName: string | null): { text: string; kind: OtherSideKind } {
  const category = (firstStr(row.category, row.suite_category, row.kind) ?? "").toLowerCase();
  const protocolRow = /holoio protocol/i.test(category) || row.holoio_only === true;
  const pending =
    row.harness_pending === true ||
    row.harnessPending === true ||
    /pending/i.test(firstStr(row.harness_status, row.harness_state) ?? "");

  const raw = row.other_side ?? row.otherSide;
  const rawStr = typeof raw === "string" ? raw.trim() : "";
  const lower = rawStr.toLowerCase();
  const label = (firstStr(row.label, row.other_side_label, row.other_label, row.other_status, row.outside_status) ?? "").toLowerCase();

  if (protocolRow || /holoio only|holoio_only/.test(label)) {
    return { text: "HoloIO only", kind: "holoio_only" };
  }
  if (pending || /harness pending|harness_pending/.test(label)) {
    return { text: "Harness pending", kind: "harness_pending" };
  }
  if (/not matched|not_matched/.test(label) || lower === "unmatched" || lower === "unmatched." || lower === "not matched yet" || lower === "not_matched_yet") {
    return harnessName ? { text: "Not matched yet", kind: "not_matched_yet" } : { text: "Harness pending", kind: "harness_pending" };
  }
  if (label === "outside" || label === "matched" || label === "cited") {
    // fall through to the cited other-side value below
  }

  const source = firstStr(row.other_side_source, row.other_source, row.source);
  const date = firstStr(row.other_side_date, row.other_date, row.date);
  const appendExtras = (base: string, extras: Array<string | null>) => {
    const unique = extras.filter((value): value is string => Boolean(value) && !base.includes(value as string));
    return unique.length ? `${base} (${unique.join(", ")})` : base;
  };

  if (isNum(raw)) return { text: appendExtras(String(raw), [source, date]), kind: "outside" };
  if (rawStr && !/^unmatched$/i.test(rawStr)) return { text: rawStr, kind: "outside" };
  if (isDict(raw)) {
    const status = firstStr(raw.status, raw.label);
    if (raw.unmatched === true || (status && /unmatched|not matched/i.test(status))) {
      return harnessName ? { text: "Not matched yet", kind: "not_matched_yet" } : { text: "Harness pending", kind: "harness_pending" };
    }
    const citedNum = firstNum(raw.score, raw.value, raw.number, raw.published, raw.frontier_score, raw.accuracy, raw.result);
    const citedStr = firstStr(raw.citation, raw.cited, raw.value, raw.number, raw.score, raw.result, raw.text);
    const objSource = firstStr(raw.source, raw.source_name, raw.citation_source, raw.model);
    const objDate = firstStr(raw.date, raw.as_of, raw.published_date);
    if (citedNum !== null) return { text: appendExtras(String(citedNum), [objSource ?? source, objDate ?? date]), kind: "outside" };
    if (citedStr) return { text: appendExtras(citedStr, [objDate ?? date]), kind: "outside" };
  }

  if (!harnessName) return { text: "Harness pending", kind: "harness_pending" };
  return { text: "Not matched yet", kind: "not_matched_yet" };
}

function normalizeRow(row: Dict, fallbackSuite: string): BenchRow {
  const suite = firstStr(row.suite, fallbackSuite) ?? fallbackSuite;
  const harness = readHarness(row);
  const passedNum = firstNum(row.passed);
  const itemsNum = firstNum(row.items);
  const scoreNum = firstNum(row.score);
  const other = readOtherSide(row, harness.name);
  const passed = buildPassed(passedNum, itemsNum, scoreNum) || (other.kind === "harness_pending" ? "harness pending" : other.kind === "not_matched_yet" ? "not scored" : "");
  const tokensIn = firstNum(row.tokens_in_per_item, row.tokens_in, row.tokensIn, row.input_tokens);
  const tokensOut = firstNum(row.tokens_out_per_item, row.tokens_out, row.tokensOut, row.output_tokens);
  const tokens = tokensIn !== null && tokensOut !== null ? `${tokensIn}, ${tokensOut}` : "";
  const overlap = readOverlap(row);
  const overlapLabel = overlap !== null ? `overlap ${overlap}` : "overlap unchecked";
  const rowCostUsd = firstNum(row.row_cost_usd, row.rowCostUsd) ?? (readUsdValue(row) !== null && itemsNum !== null ? (readUsdValue(row) as number) * itemsNum : null);

  const rawDescription = firstStr(row.description, row.desc, row.description_text, row.what_it_tests, row.suite_description) ?? "";
  const description = /\b(?:beat|beats|win|wins|winner|frontier|best|proves?|proved)\b/i.test(rawDescription)
    ? ""
    : rawDescription;
  const harnessLine = harness.name ? (harness.commit ? `${harness.name} @ ${harness.commit}` : harness.name) : null;
  const usdNum = readUsdValue(row);

  return {
    suite,
    passed,
    usdPerItem: usdNum === null || usdNum === 0 ? "" : String(usdNum),
    tokens,
    time: readTime(row),
    otherSide: other.text,
    otherSideKind: other.kind,
    description,
    harnessLine,
    shotsLabel: readShots(row),
    overlapLabel,
    partial: row.partial === true,
    settingDiffers: readSettingDiffers(row),
    replayMismatches: readReplayMismatches(row),
    passedNum,
    itemsNum,
    scoreNum,
    rowCostUsd,
    runner: firstStr(row.runner, row.node, row.host, row.machine, row.box) ?? "",
    baseModel: firstStr(row.base_model, row.baseModel, row.base) ?? "",
    variant: firstStr(row.variant, row.model_variant, row.variant_id) ?? "",
  };
}

function readCounts(payload: Dict, rows: BenchRow[]): BenchCounts {
  const derived: BenchCounts = { outside: 0, holoioOnly: 0, harnessPending: 0, notMatchedYet: 0 };
  for (const row of rows) {
    if (row.otherSideKind === "outside") derived.outside += 1;
    else if (row.otherSideKind === "holoio_only") derived.holoioOnly += 1;
    else if (row.otherSideKind === "harness_pending") derived.harnessPending += 1;
    else derived.notMatchedYet += 1;
  }
  const sources: Dict[] = [payload];
  for (const key of ["counts", "digest_counts", "digestCounts", "digest", "totals"]) {
    if (isDict(payload[key])) sources.push(payload[key] as Dict);
  }
  const pick = (keys: string[], fallback: number) => {
    for (const source of sources) {
      const value = firstNum(...keys.map((key) => source[key]));
      if (value !== null) return value;
    }
    return fallback;
  };
  return {
    outside: pick(["outside", "outside_count", "outside_suites"], derived.outside),
    holoioOnly: pick(["holoio_only", "holoioOnly", "holoio_only_count", "holoio_only_suites"], derived.holoioOnly),
    harnessPending: pick(["harness_pending", "harnessPending", "harness_pending_count", "harness_pending_suites"], derived.harnessPending),
    notMatchedYet: pick(["not_matched_yet", "notMatchedYet", "not_matched", "not_matched_count", "not_matched_suites"], derived.notMatchedYet),
  };
}

function formatTotalUsd(value: number): string {
  const fixed = value.toFixed(8).replace(/0+$/, "").replace(/\.$/, "");
  return fixed === "" || fixed === "-0" ? "0" : fixed;
}

function readUsdTotal(payload: Dict, rows: BenchRow[]): string {
  if ("usd_so_far" in payload) {
    const soFar = numOrNull(payload.usd_so_far);
    if (soFar === null || soFar <= 0) return "";
    return formatTotalUsd(soFar);
  }
  const summary = isDict(payload.summary) ? payload.summary : {};
  const totals = isDict(payload.totals) ? payload.totals : {};
  const direct = numOrNull(
    payload.usd_total ??
      payload.total_usd ??
      payload.cost_usd ??
      payload.usd_spent ??
      summary.usd_total ??
      summary.total_usd ??
      summary.cost_usd ??
      totals.usd ??
      totals.usd_total,
  );
  if (direct !== null) return formatTotalUsd(direct);
  let sum = 0;
  let any = false;
  for (const row of rows) {
    if (row.rowCostUsd !== null) {
      sum += row.rowCostUsd;
      any = true;
    }
  }
  return any ? formatTotalUsd(sum) : "";
}

export function normalizeBenchCycle(payload: unknown): BenchCycle | null {
  if (!isDict(payload) || payload.schema !== "holoio/bench_cycle/1" || !isDict(payload.rows)) return null;

  const rows: BenchRow[] = [];
  for (const [key, rawRow] of Object.entries(payload.rows)) {
    if (!isDict(rawRow)) continue;
    rows.push(normalizeRow(rawRow, key));
  }
  // Put the richest (scored, highest-cost) suite rows on top; unscored rows keep payload order below.
  const rowHasData = (row: BenchRow) =>
    row.itemsNum !== null || row.passedNum !== null || row.usdPerItem !== "" || row.time !== "" || (row.rowCostUsd !== null && row.rowCostUsd > 0);
  rows.sort((a, b) => {
    const aData = rowHasData(a);
    const bData = rowHasData(b);
    if (aData !== bData) return aData ? -1 : 1;
    if (!aData) return 0;
    const aCost = a.rowCostUsd ?? -1;
    const bCost = b.rowCostUsd ?? -1;
    if (aCost !== bCost) return bCost - aCost;
    const aItems = a.itemsNum ?? -1;
    const bItems = b.itemsNum ?? -1;
    if (aItems !== bItems) return bItems - aItems;
    return (b.passedNum ?? -1) - (a.passedNum ?? -1);
  });

  const rawStatus = firstStr(payload.status, payload.cycle_status, payload.state);
  const running = payload.running === true || (rawStatus !== null && /^(running|in_progress|active)$/i.test(rawStatus));
  const status = rawStatus ?? (running ? "running" : payload.finished_unix ? "finished" : "");
  const cycleId = firstStr(payload.cycle_id, payload.cycleId) ?? "";
  const model = firstStr(payload.model) ?? "";
  const modelSha = firstStr(payload.model_sha, payload.modelSha) ?? "";
  const seedRaw = payload.seed;
  const seed = isNum(seedRaw) ? String(seedRaw) : firstStr(seedRaw) ?? "";
  const box = firstStr(payload.harness_box, payload.box, payload.harnessBox) ?? "";

  const summary = isDict(payload.summary) ? payload.summary : {};
  const index = isDict(payload.index) ? payload.index : {};
  const suitesDone = firstNum(payload.suites_done, payload.suites_scored, payload.suites_finished, payload.suites_completed, payload.done_suites) ?? rows.length;
  const indexSuites =
    firstNum(payload.index_suites, payload.indexSuites, payload.suites_total, payload.total_suites, index.suites, index.suite_count, index.index_suites) ??
    suitesDone;
  const summedItems = rows.reduce((total, row) => total + (row.itemsNum ?? 0), 0);
  const itemsDone = firstNum(payload.items_done, payload.items_scored, payload.items_completed, payload.scored_items) ?? summedItems;
  const itemsTotal = firstNum(payload.items_total, payload.itemsTotal, payload.total_items, index.items_total, index.items);

  const protocolRows = rows.filter((row) => row.otherSideKind === "holoio_only");
  const derivedProtocolOk = protocolRows.some((row) => row.passedNum !== null) ? protocolRows.reduce((total, row) => total + (row.passedNum ?? 0), 0) : null;
  const derivedProtocolN = protocolRows.some((row) => row.itemsNum !== null) ? protocolRows.reduce((total, row) => total + (row.itemsNum ?? 0), 0) : null;
  const protocolOk = firstNum(summary.protocol_ok, payload.protocol_ok, summary.ok) ?? derivedProtocolOk;
  const protocolN = firstNum(summary.protocol_n, payload.protocol_n, summary.n) ?? derivedProtocolN;

  const counts = readCounts(payload, rows);
  const runners = normalizeRunners(payload.runners ?? payload.runner_state ?? (isDict(payload.digest) ? payload.digest.runners : undefined) ?? []);

  return {
    cycleId,
    status,
    running,
    model,
    modelSha,
    seed,
    box,
    usdTotal: readUsdTotal(payload, rows),
    indexSuites,
    suitesDone,
    itemsTotal,
    itemsDone,
    protocolOk,
    protocolN,
    counts,
    rows,
    runners,
  };
}

export function normalizeCycleSummaries(payload: unknown): CycleSummary[] | null {
  let entries: unknown[] | null = null;
  if (Array.isArray(payload)) entries = payload;
  else if (isDict(payload) && Array.isArray(payload.cycles)) entries = payload.cycles;
  if (!entries) return null;
  const out: CycleSummary[] = [];
  for (const entry of entries) {
    if (!isDict(entry)) continue;
    const cycleId = firstStr(entry.cycle_id, entry.id, entry.cycle);
    if (!cycleId) continue;
    const counts = isDict(entry.counts) ? entry.counts : {};
    out.push({
      cycleId,
      status: firstStr(entry.status) ?? "",
      finishedUnix: firstNum(entry.finished_unix, entry.finished),
      items: firstNum(entry.items, entry.items_scored),
      suites: firstNum(entry.suites, entry.suites_done),
      protocolOk: firstNum(entry.protocol_ok),
      protocolN: firstNum(entry.protocol_n),
      holoioOnly: firstNum(counts.holoio_only, counts.holoioOnly),
      harnessPending: firstNum(counts.harness_pending, counts.harnessPending),
      notMatched: firstNum(counts.not_matched, counts.notMatchedYet),
      outside: firstNum(counts.outside),
    });
  }
  return out;
}

export function normalizeCyclesIndex(payload: unknown): string[] | null {
  let entries: unknown[] | null = null;
  if (Array.isArray(payload)) entries = payload;
  else if (isDict(payload)) {
    for (const key of ["cycles", "items", "data", "index", "cycle_ids", "entries"]) {
      const value = payload[key];
      if (Array.isArray(value)) {
        entries = value;
        break;
      }
    }
  }
  if (!entries) return null;
  const ids: string[] = [];
  for (const entry of entries) {
    const id = typeof entry === "string" ? entry.trim() : isDict(entry) ? firstStr(entry.cycle_id, entry.id, entry.cycle) : null;
    if (id && !ids.includes(id)) ids.push(id);
  }
  return ids;
}

export function normalizeDiff(payload: unknown): DiffData | null {
  if (!isDict(payload)) return null;

  const cyclesPair = Array.isArray(payload.cycles) && payload.cycles.length >= 2 ? payload.cycles : null;
  const left = payload.left ?? payload.previous ?? payload.prev ?? payload.a ?? payload.base ?? payload.old ?? (cyclesPair ? cyclesPair[0] : null);
  const right = payload.right ?? payload.current ?? payload.curr ?? payload.b ?? payload.candidate ?? payload.new ?? (cyclesPair ? cyclesPair[cyclesPair.length - 1] : null);

  const meta = (side: unknown) => {
    if (!isDict(side)) return { cycleId: "", seed: null as string | null, model: null as string | null, settings: null as string | null };
    const settingsRaw = side.settings ?? side.harness_settings ?? side.setting ?? (isDict(side.harness) ? side.harness.settings : side.harness);
    return {
      cycleId: firstStr(side.cycle_id, side.cycleId, side.id) ?? "",
      seed: side.seed === null || side.seed === undefined ? null : String(side.seed),
      model: firstStr(side.model, side.model_name),
      settings: isDict(settingsRaw) ? JSON.stringify(settingsRaw) : firstStr(settingsRaw),
    };
  };
  const leftMeta = meta(left);
  const rightMeta = meta(right);

  const explicitSentence = firstStr(payload.sentence, payload.note, payload.message, payload.warning, payload.diff_note, payload.summary_text);
  const differences: string[] = [];
  if (leftMeta.seed !== null && rightMeta.seed !== null && leftMeta.seed !== rightMeta.seed) {
    differences.push(`Seeds differ: ${leftMeta.seed} vs ${rightMeta.seed}.`);
  }
  if (leftMeta.model && rightMeta.model && leftMeta.model !== rightMeta.model) {
    differences.push(`Models differ: ${leftMeta.model} vs ${rightMeta.model}.`);
  }
  if (leftMeta.settings && rightMeta.settings && leftMeta.settings !== rightMeta.settings) {
    differences.push("Settings differ.");
  }
  const flagsSayDifferent =
    payload.different_seed === true ||
    payload.different_model === true ||
    payload.different_settings === true ||
    payload.seeds_differ === true ||
    payload.comparable === false ||
    payload.same_seed === false ||
    payload.same_model === false ||
    payload.same_settings === false;
  const different = differences.length > 0 || flagsSayDifferent || Boolean(explicitSentence && /differ|not a rung|different/i.test(explicitSentence));
  let sentence: string | null = explicitSentence;
  if (different) {
    const base = sentence ?? (differences.length ? differences.join(" ") : "Seeds, models or settings differ.");
    sentence = /not a rung result/i.test(base) ? base : `${base} Not a rung result.`;
  } else {
    sentence = explicitSentence ?? null;
  }

  let rawRows: unknown = payload.rows ?? payload.metrics ?? payload.diff ?? payload.deltas ?? payload.data ?? payload.changes;
  let entries: Array<[string, unknown]> = [];
  if (Array.isArray(rawRows)) entries = rawRows.map((item, index) => [String(index), item]);
  else if (isDict(rawRows)) entries = Object.entries(rawRows);

  const rows: DiffRow[] = [];
  for (const [key, entry] of entries) {
    if (isDict(entry)) {
      const label = firstStr(entry.suite, entry.metric, entry.name, entry.label, entry.key, entry.id) ?? (/^\d+$/.test(key) ? "" : key);
      const leftVal = firstNum(entry.left, entry.a, entry.previous, entry.prev, entry.old, entry.before, entry.base, entry.lhs, entry.cycle_a);
      const rightVal = firstNum(entry.right, entry.b, entry.current, entry.curr, entry.new, entry.after, entry.candidate, entry.rhs, entry.cycle_b);
      if (leftVal === null && rightVal === null && !("left" in entry || "right" in entry || "a" in entry || "b" in entry || "previous" in entry || "current" in entry)) {
        continue;
      }
      rows.push({ label, left: leftVal === null ? "" : String(leftVal), right: rightVal === null ? "" : String(rightVal) });
    } else if (Array.isArray(entry) && entry.length >= 2) {
      if (typeof entry[0] === "string" && (isNum(entry[1]) || entry[1] === null) && (entry.length >= 3 ? isNum(entry[2]) || entry[2] === null : true)) {
        rows.push({ label: entry[0], left: isNum(entry[1]) ? String(entry[1]) : "", right: isNum(entry[2]) ? String(entry[2]) : "" });
      } else {
        rows.push({ label: /^\d+$/.test(key) ? String(rows.length + 1) : key, left: isNum(entry[0]) ? String(entry[0]) : "", right: isNum(entry[1]) ? String(entry[1]) : "" });
      }
    }
  }

  if (rows.length === 0) {
    const topLeft = firstNum(payload.left, payload.a, payload.previous, payload.prev);
    const topRight = firstNum(payload.right, payload.b, payload.current, payload.curr);
    if (topLeft !== null || topRight !== null) {
      rows.push({
        label: firstStr(payload.metric, payload.name, payload.label) ?? "",
        left: topLeft === null ? "" : String(topLeft),
        right: topRight === null ? "" : String(topRight),
      });
    }
  }

  if (rows.length === 0 && isDict(left) && isDict(right) && isDict(left.rows) && isDict(right.rows)) {
    const keys = [...Object.keys(left.rows), ...Object.keys(right.rows).filter((key) => !(key in (left.rows as Dict)))];
    for (const key of keys) {
      const l = (left.rows as Dict)[key];
      const r = (right.rows as Dict)[key];
      const valueOf = (row: unknown) => {
        if (!isDict(row)) return null;
        return firstNum(row.passed, row.score, row.percent);
      };
      const lv = valueOf(l);
      const rv = valueOf(r);
      rows.push({ label: isDict(l) ? firstStr(l.suite, key) ?? key : key, left: lv === null ? "" : String(lv), right: rv === null ? "" : String(rv) });
    }
  }

  const leftLabel = leftMeta.cycleId || firstStr(payload.left_label, payload.previous_label) || "Previous";
  const rightLabel = rightMeta.cycleId || firstStr(payload.right_label, payload.current_label) || "Current";
  return { sentence, leftLabel, rightLabel, rows };
}

export function normalizeSeries(payload: unknown): SeriesRow[] | null {
  let entries: unknown[] | null = null;
  if (Array.isArray(payload)) entries = payload;
  else if (isDict(payload)) {
    for (const key of ["series", "rows", "cycles", "data", "entries", "items"]) {
      const value = payload[key];
      if (Array.isArray(value)) {
        entries = value;
        break;
      }
    }
  }
  if (!entries) return null;

  const rows: Array<SeriesRow & { sortUnix: number | null }> = [];
  for (const entry of entries) {
    if (!isDict(entry)) continue;
    const cycle = firstStr(entry.cycle_id, entry.cycle, entry.id) ?? "";
    const seedRaw = entry.seed;
    const seed = seedRaw === null || seedRaw === undefined ? "" : String(seedRaw);
    let passed = "";
    if (typeof entry.passed === "string" && entry.passed.trim()) passed = entry.passed.trim();
    else {
      const p = firstNum(entry.protocol_ok, entry.passed, entry.passed_count);
      const n = firstNum(entry.protocol_n, entry.items, entry.total, entry.items_total);
      if (p !== null && n !== null) passed = `${p}/${n}`;
      else {
        const s = firstNum(entry.score, entry.percent);
        if (s !== null) passed = String(s);
      }
    }
    const usdRaw = numOrNull(entry.usd_per_item ?? entry.usdPerItem ?? entry.cost_usd_per_item);
    const usdPerItem = usdRaw === null || usdRaw === 0 ? "" : String(usdRaw);
    const p50 = firstNum(entry.time_p50, entry.time_p50_ms, entry.p50_ms, entry.p50, entry.time_p50_s);
    const timeBasisOk = !("time_basis" in entry) || timeIsEndToEnd(entry);
    const timeP50 = timeBasisOk && p50 !== null ? String(p50) : "";
    const overlapRaw = firstNum(entry.overlap_13gram, entry.overlap_13gram_count, entry.overlap_count, entry.overlap);
    const overlap = overlapRaw !== null ? String(overlapRaw) : "unchecked";
    rows.push({
      cycle,
      seed,
      passed,
      usdPerItem,
      timeP50,
      overlap,
      sortUnix: firstNum(entry.started_unix, entry.finished_unix, entry.t_unix),
    });
  }

  rows.sort((a, b) => {
    if (a.sortUnix !== null && b.sortUnix !== null) return a.sortUnix - b.sortUnix;
    return a.cycle.localeCompare(b.cycle);
  });
  return rows.map(({ sortUnix: _sortUnix, ...row }) => row);
}

function parsePass(value: unknown): boolean | null {
  if (typeof value === "boolean") return value;
  if (typeof value === "number") return value !== 0;
  if (typeof value === "string") {
    const text = value.trim().toLowerCase();
    if (["true", "pass", "passed", "ok", "1", "yes"].includes(text)) return true;
    if (["false", "fail", "failed", "0", "no"].includes(text)) return false;
  }
  return null;
}

export function normalizeItems(payload: unknown): BenchItem[] | null {
  let entries: unknown[] | null = null;
  if (Array.isArray(payload)) entries = payload;
  else if (isDict(payload)) {
    for (const key of ["items", "rows", "data", "results", "entries"]) {
      const value = payload[key];
      if (Array.isArray(value)) {
        entries = value;
        break;
      }
    }
  }
  if (!entries) return null;

  const items: BenchItem[] = [];
  for (const entry of entries) {
    if (!isDict(entry)) continue;
    const tUnix = firstNum(entry.t_unix, entry.tUnix, entry.time_unix, entry.unix);
    const tRaw = entry.t_unix ?? entry.t ?? entry.time ?? entry.ts ?? "";
    const pass = parsePass(entry.pass ?? entry.passed ?? entry.ok);
    const msRaw = firstNum(entry.ms, entry.ms_total, entry.msTotal, entry.latency_ms, entry.time_ms, entry.elapsed_ms, entry.duration_ms);
    const usdNum = readUsdValue(entry) ?? numOrNull(entry.usd);
    const usdVal = usdNum === null || usdNum === 0 ? "" : String(usdNum);
    const runner = firstStr(entry.runner, entry.runner_box, entry.box, entry.runner_id, entry.worker, entry.runner_name) ?? "";
    const replayRaw = entry.replay ?? entry.replay_result ?? entry.replay_status ?? entry.replay_mismatch;
    let replay = "";
    if (typeof replayRaw === "boolean") replay = replayRaw ? "true" : "false";
    else if (isNum(replayRaw)) replay = String(replayRaw);
    else if (typeof replayRaw === "string") replay = replayRaw.trim();
    else if (isDict(replayRaw)) replay = firstStr(replayRaw.status, replayRaw.result, replayRaw.label) ?? "";
    const suite = firstStr(entry.suite, entry.suite_id, entry.family) ?? "";
    const iRaw = entry.i ?? entry.index ?? entry.item ?? entry.id;
    const i = typeof iRaw === "number" ? String(iRaw) : firstStr(iRaw) ?? "";
    const sig = firstStr(entry.sig, entry.signature) ?? "";
    items.push({
      i,
      suite,
      tUnix,
      t: typeof tRaw === "number" ? String(tRaw) : firstStr(tRaw) ?? "",
      pass,
      ms: msRaw === null ? "" : String(msRaw),
      usd: usdVal,
      runner,
      sig,
      replay,
    });
  }

  items.sort((a, b) => {
    if (a.tUnix !== null && b.tUnix !== null) {
      if (a.tUnix !== b.tUnix) return a.tUnix - b.tUnix;
      const ai = Number(a.i);
      const bi = Number(b.i);
      if (Number.isFinite(ai) && Number.isFinite(bi) && ai !== bi) return ai - bi;
      return 0;
    }
    if (a.tUnix === null && b.tUnix !== null) return 1;
    if (a.tUnix !== null && b.tUnix === null) return -1;
    return 0;
  });
  return items;
}
