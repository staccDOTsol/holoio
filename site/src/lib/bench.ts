export type BenchRow = {
  suite: string;
  model: string;
  score: string;
  usdPerItem: string;
  tokens: string;
  time: string;
  otherSide: string;
  otherSideUnmatched: boolean;
  harnessLine: string | null;
  notes: string[];
  saturated: boolean;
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

function pairFromArray(value: unknown): [number, number] | null {
  return Array.isArray(value) && value.length >= 2 && isNum(value[0]) && isNum(value[1]) ? [value[0], value[1]] : null;
}

function readTokens(row: Dict): [number, number] | null {
  const flat: Array<[unknown, unknown]> = [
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
  const containers: unknown[] = [row.tokens, row.usage, row.token_usage, row.tokenUsage, row.own, row.ours];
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

function readTime(row: Dict): [number, number] | null {
  const flat: Array<[unknown, unknown]> = [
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
  const containers: unknown[] = [row.time, row.time_to_done, row.timeToDone, row.latency, row.timing, row.own, row.ours];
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

function readUsd(row: Dict): number | null {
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
  const containers: unknown[] = [row.cost, row.cost_usd, row.costUsd, row.usd, row.own, row.ours];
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

function readScore(row: Dict): number | null {
  return firstNum(
    row.score,
    row.accuracy,
    isDict(row.own) ? row.own.score : undefined,
    isDict(row.ours) ? row.ours.score : undefined,
  );
}

function readSuite(row: Dict): { name: string; date: string | null } | null {
  const raw = row.suite ?? row.suite_name ?? row.suiteName;
  let name: string | null = null;
  let date: string | null = null;
  if (isDict(raw)) {
    name = firstStr(raw.name, raw.suite, raw.id, raw.title);
    date = firstStr(raw.date, raw.run_date);
  } else {
    name = asStr(raw);
  }
  if (!name) return null;
  date = date ?? firstStr(row.date, row.suite_date, row.suiteDate);
  return { name, date };
}

function readModel(row: Dict): string | null {
  const raw = row.model ?? row.model_name ?? row.modelName ?? row.served_model ?? row.model_id;
  if (isDict(raw)) return firstStr(raw.name, raw.id, raw.model);
  return asStr(raw);
}

function noteList(value: unknown): string[] {
  if (typeof value === "string") return value.trim() ? [value.trim()] : [];
  if (Array.isArray(value)) return value.flatMap(noteList);
  return [];
}

type OtherSideInfo = {
  text: string;
  unmatched: boolean;
  harnessName: string | null;
  harnessCommit: string | null;
  notes: string[];
};

function readOtherSide(raw: unknown): OtherSideInfo {
  const unmatchedInfo = (extra: Partial<OtherSideInfo> = {}): OtherSideInfo => ({
    text: "Unmatched",
    unmatched: true,
    harnessName: null,
    harnessCommit: null,
    notes: [],
    ...extra,
  });

  if (raw === null || raw === undefined || raw === "") return unmatchedInfo();
  if (isNum(raw)) return { text: String(raw), unmatched: false, harnessName: null, harnessCommit: null, notes: [] };
  if (typeof raw === "string") {
    const text = raw.trim();
    if (!text || /^unmatched$/i.test(text)) return unmatchedInfo();
    return { text, unmatched: false, harnessName: null, harnessCommit: null, notes: [] };
  }
  if (!isDict(raw)) return unmatchedInfo();

  let harnessName: string | null = null;
  let harnessCommit: string | null = null;
  const harness = raw.harness;
  if (isDict(harness)) {
    harnessName = firstStr(harness.name, harness.harness, harness.id);
    harnessCommit = firstStr(harness.commit, harness.revision, harness.rev, harness.sha, harness.version);
  } else {
    harnessName = asStr(harness);
  }
  harnessCommit = harnessCommit ?? firstStr(raw.harness_commit, raw.harnessCommit, raw.commit, raw.revision, raw.rev, raw.sha);

  const notes = [
    ...noteList(raw.note),
    ...noteList(raw.notes),
    ...noteList(raw.harness_note),
    ...noteList(raw.difference),
  ];

  const statusText = asStr(raw.status);
  if (raw.unmatched === true || (statusText && /unmatched/i.test(statusText))) {
    return unmatchedInfo({ harnessName, harnessCommit, notes });
  }

  const textDirect = firstStr(raw.text, raw.display, raw.citation_text, raw.cited_text, raw.formatted);
  const citedString = firstStr(raw.citation, raw.cited, raw.value, raw.number, raw.score, raw.published, raw.frontier_score, raw.accuracy, raw.result);
  const citedNum = firstNum(raw.score, raw.value, raw.number, raw.cited, raw.published, raw.frontier_score, raw.accuracy, raw.result);
  const date = firstStr(raw.date, raw.as_of, raw.asOf, raw.published_date, raw.model_date);
  const model = firstStr(raw.model, raw.name, raw.source_model, raw.label);

  let text: string | null = null;
  if (textDirect) {
    text = textDirect;
  } else if (citedNum !== null) {
    const extras = [model, date].filter(Boolean).join(", ");
    text = extras ? `${citedNum} (${extras})` : String(citedNum);
  } else if (citedString) {
    if (/^unmatched$/i.test(citedString)) return unmatchedInfo({ harnessName, harnessCommit, notes });
    text = date && !citedString.includes(date) ? `${citedString} (${date})` : citedString;
  }

  if (!text) return unmatchedInfo({ harnessName, harnessCommit, notes });
  return { text, unmatched: false, harnessName, harnessCommit, notes };
}

function readHarness(row: Dict, other: OtherSideInfo): { name: string | null; commit: string | null } {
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
  if (!name) name = other.harnessName;
  if (!commit) commit = other.harnessCommit;
  return { name, commit };
}

function readNotes(row: Dict, other: OtherSideInfo): string[] {
  const notes: string[] = [];
  const add = (value: unknown) => {
    for (const note of noteList(value)) if (!notes.includes(note)) notes.push(note);
  };
  add(row.note);
  add(row.notes);
  add(row.harness_note);
  add(row.harnessNote);
  add(row.harness_diff);
  add(row.harnessDiff);
  add(row.difference);
  add(row.mismatch);
  add(row.caveat);
  add(row.shot_note);
  add(row.shotNote);
  add(row.shots_note);
  add(row.shotsNote);
  for (const note of other.notes) if (!notes.includes(note)) notes.push(note);
  if (row.shot_count_diff === true || row.shot_diff === true || row.shots_diff === true || row.different_shots === true || row.differentShots === true) {
    add("Different shot count.");
  }
  if (row.different_harness === true || row.differentHarness === true || row.harness_differs === true) {
    add("Different harness.");
  }
  return notes;
}

function readSaturated(row: Dict): boolean {
  const values = [row.saturated, row.is_saturated, row.isSaturated, row.suite_saturated, row.suiteSaturated];
  return (
    values.some((value) => value === true || (typeof value === "string" && /^(true|yes|saturat)/i.test(value.trim()))) ||
    (typeof row.status === "string" && /saturat/i.test(row.status))
  );
}

function normalizeRow(item: unknown): BenchRow | null {
  if (!isDict(item)) return null;
  const suite = readSuite(item);
  const model = readModel(item);
  const score = readScore(item);
  const usd = readUsd(item);
  const tokens = readTokens(item);
  const time = readTime(item);
  if (!suite || !model || score === null || usd === null || !tokens || !time) return null;

  const other = readOtherSide(item.other_side ?? item.otherSide ?? item.other ?? item.cited ?? item.frontier ?? item.baseline);
  const harness = readHarness(item, other);
  const otherSideUnmatched = other.unmatched || !harness.name;
  const otherSide = otherSideUnmatched ? "Unmatched" : other.text;
  const harnessLine = otherSideUnmatched || !harness.name ? null : harness.commit ? `${harness.name} @ ${harness.commit}` : harness.name;
  const suiteText = suite.date && !suite.name.toLowerCase().includes(suite.date.toLowerCase()) ? `${suite.name}, ${suite.date}` : suite.name;

  return {
    suite: suiteText,
    model,
    score: String(score),
    usdPerItem: String(usd),
    tokens: `${tokens[0]}, ${tokens[1]}`,
    time: `${time[0]}, ${time[1]}`,
    otherSide,
    otherSideUnmatched,
    harnessLine,
    notes: readNotes(item, other),
    saturated: readSaturated(item),
  };
}

export function normalizeBenchRows(payload: unknown): BenchRow[] | null {
  if (!Array.isArray(payload)) return null;
  const rows: BenchRow[] = [];
  for (const item of payload) {
    const row = normalizeRow(item);
    if (!row) return null;
    rows.push(row);
  }
  return rows;
}
