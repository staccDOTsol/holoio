import { Fragment, useEffect, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { BenchRollups } from "@/components/BenchRollups";
import { fetchBenchCycle, fetchCycleSummaries, fetchCyclesIndex, fetchDiff, fetchItems, fetchSeries } from "@/lib/api";
import {
  cycleStatusLabel,
  normalizeBenchCycle,
  normalizeRunners,
  runnerAgeSeconds,
  type BenchCycle,
  type BenchItem,
  type CycleSummary,
  type BenchRow,
  type DiffData,
  type Runner,
  type SeriesRow,
} from "@/lib/bench";
import { cn } from "@/lib/utils";

const POLL_MS = 5000;
const STALE_HEARTBEAT_SECONDS = 600;
const SUITE_COLUMNS = ["Suite", "Passed", "USD / item", "Tokens in, out", "Time p50, p95", "Other side"];

type LoadState<T> = { state: "loading" | "ok" | "invalid" | "absent"; data: T | null };
type ItemsTarget = { cycleId: string; suite: string; mode: "all" | "failed" };
type ItemsState = { status: "loading" | "ok" | "absent"; items: BenchItem[] };

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const num = (value: unknown): number | null => (typeof value === "number" && Number.isFinite(value) ? value : null);
const text = (value: unknown): string | null => (typeof value === "string" && value.trim() ? value.trim() : null);

function SuiteTable({
  cycle,
  onOpenSuite,
  onFailedItems,
}: {
  cycle: BenchCycle;
  onOpenSuite: (suite: string) => void;
  onFailedItems: (suite: string) => void;
}) {
  return (
    <div className="mt-3 border-y border-border">
      <table className="bench-table border-collapse font-mono text-meta tabular-nums">
        <caption className="sr-only">Bench suites</caption>
        <thead>
          <tr>
            {SUITE_COLUMNS.map((label) => (
              <th key={label} scope="col" className="font-medium text-muted">
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {cycle.rows.map((row, index) => (
            <SuiteRow
              key={`${row.suite}-${index}`}
              row={row}
              first={index === 0}
              onOpenSuite={onOpenSuite}
              onFailedItems={onFailedItems}
            />
          ))}
        </tbody>
      </table>
    </div>
  );
}

function SuiteRow({
  row,
  first,
  onOpenSuite,
  onFailedItems,
}: {
  row: BenchRow;
  first: boolean;
  onOpenSuite: (suite: string) => void;
  onFailedItems: (suite: string) => void;
}) {
  const cells: Array<[string, string]> = [
    ["Suite", row.suite],
    ["Passed", row.passed],
    ["USD / item", row.usdPerItem],
    ["Tokens in, out", row.tokens],
    ["Time p50, p95", row.time],
    ["Other side", row.otherSide],
  ];
  const metaLine = [
    row.harnessLine,
    row.shotsLabel,
    row.overlapLabel,
    ...(row.partial ? ["Partial"] : []),
    ...(row.settingDiffers ? ["setting differs from source"] : []),
    ...(row.replayMismatches > 0 ? [`replay mismatches ${row.replayMismatches}`] : []),
  ]
    .filter((token): token is string => Boolean(token))
    .join(" · ");

  return (
    <>
      <tr className={cn("bench-row", !first && "border-t border-border")}>
        {cells.map(([label, value], index) => (
          <td
            key={label}
            data-label={label}
            className={cn(
              "align-top",
              index === cells.length - 1 && row.otherSideKind !== "outside" ? "text-muted" : "text-text",
            )}
          >
            {index === 0 ? (
              <button
                type="button"
                onClick={() => onOpenSuite(row.suite)}
                className="inline-flex min-h-[44px] min-w-[44px] items-center rounded-control text-left text-text underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
              >
                {value}
              </button>
            ) : (
              value
            )}
          </td>
        ))}
      </tr>
      <tr className="bench-notes">
        <td colSpan={cells.length}>
          <div className="flex flex-col gap-1 font-sans text-meta leading-[1.5]">
            {row.description ? <div className="text-text">{row.description}</div> : null}
            {metaLine ? <div className="text-muted">{metaLine}</div> : null}
            <div>
              <button
                type="button"
                onClick={() => onFailedItems(row.suite)}
                className="inline-flex min-h-[44px] items-center rounded-control text-meta text-muted underline-offset-4 hover:text-text hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
              >
                failed items
              </button>
            </div>
          </div>
        </td>
      </tr>
    </>
  );
}

function RunnersBlock({
  runners,
  nowSec,
  eventsState,
}: {
  runners: Runner[];
  nowSec: number;
  eventsState: "idle" | "checking" | "connected" | "absent";
}) {
  if (runners.length === 0) {
    return (
      <p className="mt-3 text-body text-muted">
        {eventsState === "absent" || eventsState === "idle" ? "/api/bench/events" : "Not yet"}
      </p>
    );
  }
  return (
    <div className="mt-3 flex flex-col gap-2">
      {runners.map((runner, index) => {
        const age = runnerAgeSeconds(runner, nowSec);
        const stale = age !== null && age > STALE_HEARTBEAT_SECONDS;
        return (
          <div key={`${runner.box}-${index}`} className="flex flex-wrap items-center gap-x-3 gap-y-1 text-meta">
            <span className="text-text">{runner.box}</span>
            <span className="text-muted">last item {runner.lastItem}</span>
            <Badge tone={age === null ? "neutral" : stale ? "warn" : "ok"}>
              {age === null ? "no heartbeat" : `${age}s since heartbeat`}
            </Badge>
            <span className="text-muted">last restart {runner.lastRestart || "none"}</span>
          </div>
        );
      })}
    </div>
  );
}

function DiffBlock({ state }: { state: LoadState<DiffData> }) {
  if (state.state === "absent" || state.state === "invalid") {
    return <p className="mt-3 text-body text-muted">/api/bench/diff</p>;
  }
  if (state.state === "loading" || !state.data) {
    return <p className="mt-3 text-body text-muted">Not yet</p>;
  }
  const diff = state.data;
  return (
    <div className="mt-3 flex flex-col gap-3">
      {diff.sentence ? <p className="text-body text-text">{diff.sentence}</p> : null}
      <div
        role="region"
        aria-label="Bench diff"
        tabIndex={0}
        className="overflow-x-auto border-y border-border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
      >
        <table className="data-table border-collapse font-mono text-meta tabular-nums">
          <caption className="sr-only">Bench diff</caption>
          <thead>
            <tr>
              <th scope="col" className="sr-only">
                Item
              </th>
              <th scope="col" className="font-medium text-muted">
                {diff.leftLabel}
              </th>
              <th scope="col" className="font-medium text-muted">
                {diff.rightLabel}
              </th>
            </tr>
          </thead>
          <tbody>
            {diff.rows.map((row, index) => (
              <tr key={`${row.label}-${index}`}>
                <td className="text-text">{row.label}</td>
                <td className="text-text">{row.left}</td>
                <td className="text-text">{row.right}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function SeriesBlock({ state, suite }: { state: LoadState<SeriesRow[]>; suite: string | null }) {
  if (state.state === "absent" || state.state === "invalid") {
    return <p className="mt-3 text-body text-muted">/api/bench/series</p>;
  }
  if (state.state === "loading" || !state.data) {
    return <p className="mt-3 text-body text-muted">Not yet</p>;
  }
  if (!suite) {
    return <p className="mt-3 text-body text-muted">Open a suite for its series.</p>;
  }
  const columns = ["Cycle", "Seed", "Passed", "USD / item", "Time p50", "Overlap"];
  return (
    <div
      role="region"
      aria-label="Bench series"
      tabIndex={0}
      className="mt-3 overflow-x-auto border-y border-border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
    >
      <table className="data-table border-collapse font-mono text-meta tabular-nums">
        <caption className="sr-only">Bench series</caption>
        <thead>
          <tr>
            {columns.map((label) => (
              <th key={label} scope="col" className="font-medium text-muted">
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {state.data.map((row, index) => (
            <tr key={`${row.cycle}-${index}`}>
              <td className="text-text">{row.cycle}</td>
              <td className="text-text">{row.seed}</td>
              <td className="text-text">{row.passed}</td>
              <td className="text-text">{row.usdPerItem}</td>
              <td className="text-text">{row.timeP50}</td>
              <td className="text-text">{row.overlap}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function FailedItemsBlock({ target, state }: { target: ItemsTarget; state: ItemsState }) {
  const [expanded, setExpanded] = useState<number | null>(null);

  if (state.status === "absent") {
    return <p className="mt-3 text-body text-muted">{`/api/bench/cycles/${target.cycleId}/items`}</p>;
  }
  const shown = target.mode === "failed" ? state.items.filter((item) => item.pass === false) : state.items;
  const columns = ["#", "t", "pass", "ms", "usd", "runner"];
  const caption = target.mode === "failed" ? "Failed items" : "Items";
  return (
    <div
      role="region"
      aria-label={caption}
      tabIndex={0}
      className="mt-3 overflow-x-auto border-y border-border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
    >
      <table className="data-table border-collapse font-mono text-meta tabular-nums">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            {columns.map((label) => (
              <th key={label} scope="col" className="font-medium text-muted">
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {shown.map((item, index) => {
            const open = expanded === index;
            return (
              <Fragment key={`${item.i}-${item.t}-${index}`}>
                <tr>
                  <td className="text-text">
                    <button
                      type="button"
                      aria-expanded={open}
                      onClick={() => setExpanded(open ? null : index)}
                      className="inline-flex min-h-[44px] min-w-[44px] items-center rounded-control text-left text-text underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
                    >
                      {item.i || String(index + 1)}
                    </button>
                  </td>
                  <td className="text-text">{item.t}</td>
                  <td className="text-text">{item.pass === null ? "" : String(item.pass)}</td>
                  <td className="text-text">{item.ms}</td>
                  <td className="text-text">{item.usd}</td>
                  <td className="text-text">{item.runner}</td>
                </tr>
                {open ? (
                  <tr>
                    <td colSpan={columns.length} className="align-top">
                      <div className="flex flex-col gap-1 pb-2 font-mono text-meta text-muted">
                        {item.sig ? <span className="break-all">sig {item.sig}</span> : null}
                        {item.replay ? <span>replay {item.replay}</span> : null}
                      </div>
                    </td>
                  </tr>
                ) : null}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function patchCycle(prev: BenchCycle, raw: Record<string, unknown>): BenchCycle {
  const next: BenchCycle = { ...prev };
  let changed = false;

  const statusText = text(raw.status);
  if (statusText) {
    next.status = statusText;
    next.running = /^(running|in_progress|active)$/i.test(statusText);
    changed = true;
  }
  const numericFields: Array<[keyof BenchCycle, unknown[]]> = [
    ["indexSuites", [raw.index_suites, raw.suites_total]],
    ["suitesDone", [raw.suites_done, raw.suites_scored, raw.suites_finished]],
    ["itemsTotal", [raw.items_total, raw.total_items]],
    ["itemsDone", [raw.items_done, raw.items_scored]],
  ];
  for (const [field, candidates] of numericFields) {
    for (const candidate of candidates) {
      const value = num(candidate);
      if (value !== null) {
        (next[field] as number) = value;
        changed = true;
        break;
      }
    }
  }
  if (isRecord(raw.summary)) {
    const ok = num(raw.summary.protocol_ok);
    const total = num(raw.summary.protocol_n);
    if (ok !== null) {
      next.protocolOk = ok;
      changed = true;
    }
    if (total !== null) {
      next.protocolN = total;
      changed = true;
    }
  }
  const okDirect = num(raw.protocol_ok);
  const totalDirect = num(raw.protocol_n);
  if (okDirect !== null) {
    next.protocolOk = okDirect;
    changed = true;
  }
  if (totalDirect !== null) {
    next.protocolN = totalDirect;
    changed = true;
  }
  if (isRecord(raw.counts) || isRecord(raw.digest_counts)) {
    const counts = isRecord(raw.counts) ? raw.counts : (raw.digest_counts as Record<string, unknown>);
    const outside = num(counts.outside ?? counts.outside_count);
    const holoioOnly = num(counts.holoio_only ?? counts.holoioOnly);
    const harnessPending = num(counts.harness_pending ?? counts.harnessPending);
    const notMatchedYet = num(counts.not_matched_yet ?? counts.notMatchedYet ?? counts.not_matched);
    if (outside !== null || holoioOnly !== null || harnessPending !== null || notMatchedYet !== null) {
      next.counts = {
        outside: outside ?? next.counts.outside,
        holoioOnly: holoioOnly ?? next.counts.holoioOnly,
        harnessPending: harnessPending ?? next.counts.harnessPending,
        notMatchedYet: notMatchedYet ?? next.counts.notMatchedYet,
      };
      changed = true;
    }
  }

  const item = isRecord(raw.item) ? raw.item : raw;
  const suite = text(item.suite);
  const pass =
    typeof item.pass === "boolean" ? item.pass : typeof item.passed === "boolean" ? item.passed : typeof item.ok === "boolean" ? item.ok : null;
  const explicitItemsDone = num(raw.items_done ?? raw.items_scored) !== null;
  if (suite && pass !== null) {
    let passedDelta = 0;
    next.rows = next.rows.map((row) => {
      if (row.suite !== suite) return row;
      const passedNum = (row.passedNum ?? 0) + (pass ? 1 : 0);
      const itemsNum = (row.itemsNum ?? 0) + 1;
      const scoreNum = itemsNum > 0 ? passedNum / itemsNum : row.scoreNum;
      const pct = scoreNum !== null ? `${Math.round(scoreNum * 10000) / 100}%` : "";
      const passed = `${passedNum}/${itemsNum}${pct ? ` (${pct})` : ""}`;
      passedDelta = pass ? 1 : 0;
      return { ...row, passedNum, itemsNum, scoreNum, passed };
    });
    if (!explicitItemsDone) next.itemsDone = prev.itemsDone + 1;
    if (next.rows.some((row) => row.suite === suite && row.otherSideKind === "holoio_only")) {
      next.protocolOk = (next.protocolOk ?? 0) + passedDelta;
      next.protocolN = (next.protocolN ?? 0) + 1;
    }
    changed = true;
  }
  return changed ? next : prev;
}

export function BenchPage() {
  const [selected, setSelected] = useState<"now" | string>("now");
  const [cycle, setCycle] = useState<BenchCycle | null>(null);
  const [cycleState, setCycleState] = useState<"loading" | "ok" | "invalid" | "absent">("loading");
  const [cyclesState, setCyclesState] = useState<LoadState<string[]>>({ state: "loading", data: null });
  const [cycleSummaries, setCycleSummaries] = useState<CycleSummary[]>([]);
  const [diffState, setDiffState] = useState<LoadState<DiffData>>({ state: "loading", data: null });
  const [seriesState, setSeriesState] = useState<LoadState<SeriesRow[]>>({ state: "loading", data: null });
  const [suiteSeriesState, setSuiteSeriesState] = useState<LoadState<SeriesRow[]>>({ state: "loading", data: null });
  const [latestCycleId, setLatestCycleId] = useState<string>("");
  const [itemsTarget, setItemsTarget] = useState<ItemsTarget | null>(null);
  const [itemsState, setItemsState] = useState<ItemsState>({ status: "loading", items: [] });
  const [eventRunners, setEventRunners] = useState<Runner[] | null>(null);
  const [eventsState, setEventsState] = useState<"idle" | "checking" | "connected" | "absent">("checking");
  const [nowSec, setNowSec] = useState(() => Math.floor(Date.now() / 1000));
  const pendingEventsRef = useRef<unknown[]>([]);
  const snapshotAtRef = useRef<number>(0);
  const seenEventsRef = useRef<Set<string>>(new Set());

  const cyclePath = selected === "now" ? "/api/bench" : `/api/bench/cycles/${selected}`;

  useEffect(() => {
    const timer = window.setInterval(() => setNowSec(Math.floor(Date.now() / 1000)), 1000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    let active = true;
    setCycleState("loading");
    setCycle(null);
    setEventRunners(null);
    setItemsTarget(null);
    pendingEventsRef.current = [];
    fetchBenchCycle(cyclePath).then((result) => {
      if (!active) return;
      if (result.state === "ok") {
        let next = result.data;
        const pending = pendingEventsRef.current;
        pendingEventsRef.current = [];
        for (const ev of pending) if (isRecord(ev)) next = patchCycle(next, ev);
        if (cyclePath === "/api/bench") {
          snapshotAtRef.current = Math.floor(Date.now() / 1000);
          seenEventsRef.current = new Set();
          setLatestCycleId(next.cycleId);
        }
        setCycle(next);
        setCycleState("ok");
      } else if (result.state === "absent") {
        setCycleState("absent");
      } else {
        setCycleState("invalid");
      }
    });
    return () => {
      active = false;
    };
  }, [cyclePath]);

  useEffect(() => {
    let active = true;
    fetchCyclesIndex().then((result) => {
      if (!active) return;
      if (result.state === "ok") setCyclesState({ state: "ok", data: result.data });
      else setCyclesState({ state: "absent", data: null });
    });
    fetchCycleSummaries().then((result) => {
      if (!active) return;
      setCycleSummaries(result.state === "ok" ? result.data : []);
    });
    fetchDiff().then((result) => {
      if (!active) return;
      if (result.state === "ok") setDiffState({ state: "ok", data: result.data });
      else setDiffState({ state: "absent", data: null });
    });
    fetchSeries().then((result) => {
      if (!active) return;
      if (result.state === "ok") setSeriesState({ state: "ok", data: result.data });
      else setSeriesState({ state: "absent", data: null });
    });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!itemsTarget) return;
    let active = true;
    setItemsState({ status: "loading", items: [] });
    setSuiteSeriesState({ state: "loading", data: null });
    fetchItems(itemsTarget.cycleId, itemsTarget.suite).then((result) => {
      if (!active) return;
      if (result.state === "ok") setItemsState({ status: "ok", items: result.data });
      else setItemsState({ status: "absent", items: [] });
    });
    fetchSeries(itemsTarget.suite).then((result) => {
      if (!active) return;
      if (result.state === "ok") setSuiteSeriesState({ state: "ok", data: result.data });
      else setSuiteSeriesState({ state: "absent", data: null });
    });
    return () => {
      active = false;
    };
  }, [itemsTarget]);

  // Live events while viewing "Now". If /api/bench/events is not text/event-stream, poll /api/bench every 5s.
  useEffect(() => {
    if (selected !== "now") {
      setEventsState("idle");
      return;
    }
    let active = true;
    const controller = new AbortController();
    let pollTimer: number | null = null;

    const applySnapshot = (snapshot: unknown) => {
      const next = normalizeBenchCycle(snapshot);
      if (next) {
        setCycle(next);
        setCycleState("ok");
      }
    };

    const applyEvent = (raw: unknown) => {
      if (!isRecord(raw)) return;
      const snapshot = isRecord(raw.cycle)
        ? raw.cycle
        : raw.schema === "holoio/bench_cycle/1"
          ? raw
          : isRecord(raw.snapshot)
            ? raw.snapshot
            : null;
      if (snapshot) {
        applySnapshot(snapshot);
        if (raw.runners !== undefined) setEventRunners(normalizeRunners(raw.runners));
        return;
      }
      if (raw.runners !== undefined) setEventRunners(normalizeRunners(raw.runners));
      else if (raw.runner !== undefined && typeof raw.runner !== "string") {
        setEventRunners(normalizeRunners(Array.isArray(raw.runner) ? raw.runner : [raw.runner]));
      }

      const eventItem = isRecord(raw.item) ? raw.item : raw;
      const eventSuite = text(eventItem.suite ?? raw.suite);
      const eventTime = num(eventItem.t_unix ?? raw.t_unix);
      // The live stream replays every item from cycle start. Ignore events older than the loaded snapshot.
      if (eventTime !== null && snapshotAtRef.current > 0 && eventTime < snapshotAtRef.current - 5 && eventSuite) return;
      if (eventSuite) {
        const eventIndex = eventItem.i ?? raw.i;
        const key = `${String(raw.cycle_id ?? raw.cycleId ?? "")}:${eventSuite}:${String(eventIndex ?? "")}`;
        if (raw.i !== undefined || eventItem.i !== undefined) {
          if (seenEventsRef.current.has(key)) return;
          seenEventsRef.current.add(key);
        }
      }

      setCycle((prev) => {
        if (!prev) {
          pendingEventsRef.current.push(raw);
          return prev;
        }
        return patchCycle(prev, raw);
      });
    };

    const startPolling = () => {
      if (pollTimer !== null) return;
      pollTimer = window.setInterval(() => {
        fetchBenchCycle("/api/bench").then((result) => {
          if (!active) return;
          if (result.state === "ok") {
            let next = result.data;
            const pending = pendingEventsRef.current;
            pendingEventsRef.current = [];
            for (const ev of pending) if (isRecord(ev)) next = patchCycle(next, ev);
            snapshotAtRef.current = Math.floor(Date.now() / 1000);
            seenEventsRef.current = new Set();
            setCycle(next);
            setCycleState("ok");
            setLatestCycleId(next.cycleId);
          } else if (result.state === "absent") {
            setCycle(null);
            setCycleState("absent");
          } else {
            setCycle(null);
            setCycleState("invalid");
          }
        });
      }, POLL_MS);
    };

    (async () => {
      try {
        const response = await fetch("/api/bench/events", {
          headers: { accept: "text/event-stream" },
          signal: controller.signal,
        });
        const contentType = (response.headers.get("content-type") ?? "").toLowerCase();
        if (!active) {
          try {
            await response.body?.cancel();
          } catch {
            // ignore
          }
          return;
        }
        if (!response.ok || !contentType.includes("text/event-stream") || !response.body) {
          try {
            await response.body?.cancel();
          } catch {
            // ignore
          }
          setEventsState("absent");
          startPolling();
          return;
        }
        setEventsState("connected");
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        while (active) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n/g, "\n");
          let separator = buffer.indexOf("\n\n");
          while (separator !== -1) {
            const block = buffer.slice(0, separator);
            buffer = buffer.slice(separator + 2);
            const dataLines = block
              .split("\n")
              .filter((line) => line.startsWith("data:"))
              .map((line) => line.slice(5).trimStart());
            if (dataLines.length > 0) {
              const payload = dataLines.join("\n").trim();
              if (payload && payload !== "[DONE]") {
                try {
                  applyEvent(JSON.parse(payload));
                } catch {
                  // ignore malformed event
                }
              }
            }
            separator = buffer.indexOf("\n\n");
          }
        }
        if (active) {
          setEventsState("absent");
          startPolling();
        }
      } catch (error) {
        if (!active || (error instanceof DOMException && error.name === "AbortError")) return;
        setEventsState("absent");
        startPolling();
      }
    })();

    return () => {
      active = false;
      controller.abort();
      if (pollTimer !== null) window.clearInterval(pollTimer);
    };
  }, [selected]);

  const runners = selected === "now" && eventRunners !== null ? eventRunners : cycle?.runners ?? [];
  const cycleIds = cyclesState.state === "ok" && cyclesState.data ? cyclesState.data : [];
  const earlierIds = cycleIds.filter((id) => id !== latestCycleId);

  const selectCycle = (next: "now" | string) => {
    setSelected(next);
  };

  const previousFinished = cycle
    ? cycleSummaries
        .filter((summary) => summary.finishedUnix !== null && summary.cycleId !== cycle.cycleId && !/running|in_progress|active/i.test(summary.status))
        .sort((a, b) => (b.finishedUnix ?? 0) - (a.finishedUnix ?? 0))[0] ?? null
    : null;
  const biggestChange = (() => {
    if (!cycle || !previousFinished) return null;
    const candidates: Array<{ label: string; delta: number }> = [];
    const add = (label: string, current: number | null, previous: number | null) => {
      if (current !== null && previous !== null) candidates.push({ label, delta: current - previous });
    };
    add("items scored", cycle.itemsDone, previousFinished.items);
    add("suites done", cycle.suitesDone, previousFinished.suites);
    add("protocol passed", cycle.protocolOk, previousFinished.protocolOk);
    add("protocol rows", cycle.protocolN, previousFinished.protocolN);
    add("HoloIO only suites", cycle.counts.holoioOnly, previousFinished.holoioOnly);
    add("harness pending suites", cycle.counts.harnessPending, previousFinished.harnessPending);
    add("not matched suites", cycle.counts.notMatchedYet, previousFinished.notMatched);
    add("outside suites", cycle.counts.outside, previousFinished.outside);
    if (candidates.length === 0) return null;
    candidates.sort((a, b) => Math.abs(b.delta) - Math.abs(a.delta));
    return candidates[0];
  })();

  return (
    <>
      <h1 className="text-hero">Bench</h1>

      {cycleState === "absent" ? (
        <p className="mt-8 text-body text-muted">{cyclePath}</p>
      ) : cycleState === "ok" && cycle ? (
        <div className="mt-8 flex flex-col gap-1 text-body">
          <p className="text-text">{cycle.running ? "Running." : `Cycle ${cycle.cycleId}. ${cycleStatusLabel(cycle.status)}.`}</p>
          <p className="text-muted">
            {cycle.suitesDone} of {cycle.indexSuites} suites.{" "}
            {cycle.itemsTotal !== null && cycle.itemsTotal !== cycle.itemsDone
              ? `${cycle.itemsDone} of ${cycle.itemsTotal} items scored.`
              : `${cycle.itemsDone} items scored.`}
          </p>
          <p className="text-text">
            {[
              cycle.model ? `${cycle.model}.` : "",
              cycle.seed ? `Seed ${cycle.seed}.` : "",
              cycle.box ? `Box ${cycle.box}.` : "",
              cycle.usdTotal !== "" ? `USD ${cycle.usdTotal}.` : "",
            ]
              .filter(Boolean)
              .join(" ")}
          </p>
          <p className="text-muted">Self-run. Not a check.</p>
          {cycle.protocolOk !== null && cycle.protocolN !== null ? (
            <p className="text-text">
              {cycle.protocolOk}/{cycle.protocolN} on the protocol rows in summary.
            </p>
          ) : null}
          <p className="text-muted">
            Outside {cycle.counts.outside}. HoloIO only {cycle.counts.holoioOnly}. Harness pending {cycle.counts.harnessPending}. Not matched yet{" "}
            {cycle.counts.notMatchedYet}.
          </p>
          <p className="text-text" data-testid="digest-biggest-change">
            {biggestChange
              ? `${biggestChange.delta} ${biggestChange.label} since last finished cycle${previousFinished ? ` ${previousFinished.cycleId}` : ""}.`
              : "0 since last finished cycle."}
          </p>
        </div>
      ) : (
        <p className="mt-8 text-body text-muted">Not yet</p>
      )}

      <section className="mt-8">
        <h2 className="text-meta font-medium text-muted">Runners</h2>
        <RunnersBlock runners={runners} nowSec={nowSec} eventsState={eventsState} />
      </section>

      <section className="mt-12">
        <h2 className="text-meta font-medium text-muted">Diff</h2>
        <DiffBlock state={diffState} />
      </section>

      <div className="mt-8 flex flex-wrap items-center gap-x-4 gap-y-0 text-body">
        <button
          type="button"
          onClick={() => selectCycle("now")}
          className={cn(
            "inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-control px-2 text-body underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg",
            selected === "now" ? "text-text" : "text-muted hover:text-text",
          )}
        >
          Now
        </button>
        {cyclesState.state === "absent" || cyclesState.state === "invalid" ? (
          <span className="text-meta text-muted">/api/bench/cycles</span>
        ) : cyclesState.state === "loading" ? null : earlierIds.length === 0 ? (
          <span className="text-meta text-muted">No earlier cycle.</span>
        ) : (
          earlierIds.map((id) => (
            <button
              key={id}
              type="button"
              onClick={() => selectCycle(id)}
              className={cn(
                "inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-control px-2 text-meta underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg",
                selected === id ? "text-text" : "text-muted hover:text-text",
              )}
            >
              {id}
            </button>
          ))
        )}
      </div>

      <section className="mt-8">
        <h2 className="text-meta font-medium text-muted">Suites</h2>
        {cycleState === "absent" ? (
          <p className="mt-3 text-body text-muted">{cyclePath}</p>
        ) : cycleState === "ok" && cycle ? (
          <SuiteTable
            cycle={cycle}
            onOpenSuite={(suite) => setItemsTarget({ cycleId: cycle.cycleId, suite, mode: "all" })}
            onFailedItems={(suite) => setItemsTarget({ cycleId: cycle.cycleId, suite, mode: "failed" })}
          />
        ) : (
          <p className="mt-3 text-body text-muted">Not yet</p>
        )}
      </section>

      {itemsTarget ? (
        <section className="mt-8">
          <h2 className="text-meta font-medium text-muted">
            {itemsTarget.mode === "failed" ? "Failed items" : "Items"}: {itemsTarget.suite}
          </h2>
          <FailedItemsBlock target={itemsTarget} state={itemsState} />
        </section>
      ) : null}

      <section className="mt-12">
        <h2 className="text-meta font-medium text-muted">
          {itemsTarget ? `Series: ${itemsTarget.suite}` : "Series"}
        </h2>
        <SeriesBlock state={itemsTarget ? suiteSeriesState : seriesState} suite={itemsTarget?.suite ?? null} />
      </section>

      <BenchRollups cycle={cycleState === "ok" ? cycle : null} />
    </>
  );
}
