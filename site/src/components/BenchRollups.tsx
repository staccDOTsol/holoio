import { useState } from "react";

import type { BenchCycle, BenchRow } from "@/lib/bench";
import { RECORDED_BENCH } from "@/lib/benchRecorded";

function numStr(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "";
  if (value === 0) return "0";
  return String(Math.round(value * 10000) / 10000);
}

type RowGroup = {
  key: string;
  label: string;
  base: string;
  variant: string;
  node: string;
  rows: BenchRow[];
  scored: number;
  passed: number;
  items: number;
};

function groupRows(rows: BenchRow[], keyOf: (row: BenchRow) => { key: string; label: string; base: string; variant: string; node: string }): RowGroup[] {
  const map = new Map<string, RowGroup>();
  for (const row of rows) {
    const info = keyOf(row);
    let group = map.get(info.key);
    if (!group) {
      group = { ...info, rows: [], scored: 0, passed: 0, items: 0 };
      map.set(info.key, group);
    }
    group.rows.push(row);
    if (row.passedNum !== null && row.itemsNum !== null) {
      group.scored += 1;
      group.passed += row.passedNum;
      group.items += row.itemsNum;
    }
  }
  return [...map.values()].sort((a, b) => b.items - a.items || a.label.localeCompare(b.label));
}

function Score({ passed, items }: { passed: number; items: number }) {
  return <span className="font-mono tabular-nums">{items > 0 ? `${passed}/${items}` : ""}</span>;
}

function SuiteDetail({ rows }: { rows: BenchRow[] }) {
  return (
    <ul className="flex flex-col gap-1 py-2 text-meta text-muted">
      {rows.map((row) => (
        <li key={`${row.suite}-${row.runner}`} className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className="font-mono text-text">{row.suite}</span>
          <span>{row.passed || "unscored"}</span>
          {row.runner ? <span>runner {row.runner}</span> : null}
          {row.tokens ? <span>tokens {row.tokens}</span> : null}
          {row.time ? <span>p50,p95 {row.time}</span> : null}
          {row.usdPerItem ? <span>usd/item {row.usdPerItem}</span> : null}
        </li>
      ))}
    </ul>
  );
}

function RollupTable({
  title,
  columns,
  rows,
  open,
  setOpen,
}: {
  title: string;
  columns: string[];
  rows: Array<{ id: string; cells: React.ReactNode[]; label: string; detail: React.ReactNode }>;
  open: string | null;
  setOpen: (id: string | null) => void;
}) {
  if (rows.length === 0) return <p className="mt-3 text-body text-muted">Not yet</p>;
  return (
    <div
      role="region"
      aria-label={title}
      tabIndex={0}
      className="mt-3 overflow-x-auto border-y border-border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
    >
      <table className="data-table border-collapse font-mono text-meta tabular-nums">
        <caption className="sr-only">{title}</caption>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column} scope="col" className="font-medium text-muted">
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const expanded = open === row.id;
            return (
              <FragmentRow
                key={row.id}
                row={row}
                expanded={expanded}
                onToggle={() => setOpen(expanded ? null : row.id)}
                colSpan={columns.length}
              />
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function FragmentRow({
  row,
  expanded,
  onToggle,
  colSpan,
}: {
  row: { id: string; cells: React.ReactNode[]; label: string; detail: React.ReactNode };
  expanded: boolean;
  onToggle: () => void;
  colSpan: number;
}) {
  return (
    <>
      <tr>
        {row.cells.map((cell, index) => (
          <td key={index} className="align-top text-text">
            {index === 0 ? (
              <button
                type="button"
                aria-expanded={expanded}
                onClick={onToggle}
                className="inline-flex min-h-[44px] min-w-[44px] items-center rounded-control text-left text-text underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
              >
                {cell}
              </button>
            ) : (
              cell
            )}
          </td>
        ))}
      </tr>
      {expanded ? (
        <tr>
          <td colSpan={colSpan} className="align-top">
            {row.detail}
          </td>
        </tr>
      ) : null}
    </>
  );
}

type RecordedRun = {
  base: string;
  variant?: string;
  node?: string;
  seed?: string;
  passed?: number;
  items?: number;
  source?: string;
  metrics?: ReadonlyArray<ReadonlyArray<string | number>>;
  details?: ReadonlyArray<{ name: string; passed: number; items: number }>;
  self_run?: boolean;
  canonical?: boolean;
};

export function BenchRollups({ cycle }: { cycle: BenchCycle | null }) {
  const [open, setOpen] = useState<string | null>(null);
  const families = RECORDED_BENCH.families as unknown as ReadonlyArray<{ id: string; label: string; runs: ReadonlyArray<RecordedRun> }>;
  const protocol = families.find((family) => family.id === "protocol");
  const general = families.find((family) => family.id === "general");
  const specialists = families.find((family) => family.id === "specialists");
  const protocolRuns = protocol?.runs ?? [];
  const generalRuns = general?.runs ?? [];
  const specialistRuns = specialists?.runs ?? [];

  const pooledProtocol = protocolRuns.reduce(
    (acc, run) => ({ passed: acc.passed + (run.passed ?? 0), items: acc.items + (run.items ?? 0), runs: acc.runs + 1 }),
    { passed: 0, items: 0, runs: 0 },
  );
  const improvedSpecialists = specialistRuns.filter((run) => {
    const base = run.metrics?.find((m) => m[0] === "base")?.[1];
    const adapter = run.metrics?.find((m) => m[0] === "adapter")?.[1];
    return typeof base === "number" && typeof adapter === "number" && adapter > base;
  }).length;

  const liveRows = cycle?.rows ?? [];
  const liveScored = liveRows.filter((row) => row.passedNum !== null && row.itemsNum !== null);
  const livePassed = liveScored.reduce((sum, row) => sum + (row.passedNum ?? 0), 0);
  const liveItems = liveScored.reduce((sum, row) => sum + (row.itemsNum ?? 0), 0);
  const nodeGroups = groupRows(liveRows, (row) => {
    const node = row.runner || cycle?.box || "unassigned";
    return { key: node, label: node, base: "", variant: "", node };
  });
  const variantGroups = groupRows(liveRows, (row) => {
    const base = row.baseModel || cycle?.model || "unspecified";
    const variant = row.variant || (cycle?.modelSha ? `${base} ${cycle.modelSha.slice(0, 8)}` : base);
    const node = row.runner || cycle?.box || "";
    return { key: `${base}|${variant}`, label: `${base} ${variant}`, base, variant, node };
  });

  const nodeRecorded = new Map<string, { node: string; protocolRuns: number; protocolPassed: number; protocolItems: number; generalRuns: number; specialistRuns: number }>();
  const addNode = (node: string) => {
    if (!nodeRecorded.has(node)) nodeRecorded.set(node, { node, protocolRuns: 0, protocolPassed: 0, protocolItems: 0, generalRuns: 0, specialistRuns: 0 });
    return nodeRecorded.get(node)!;
  };
  for (const run of protocolRuns) {
    const entry = addNode(run.node ?? "unspecified");
    entry.protocolRuns += 1;
    entry.protocolPassed += run.passed ?? 0;
    entry.protocolItems += run.items ?? 0;
  }
  for (const run of generalRuns) addNode(run.node ?? "unspecified").generalRuns += 1;
  for (const run of specialistRuns) addNode(run.node ?? "unspecified").specialistRuns += 1;

  return (
    <>
      <section className="mt-12">
        <h2 className="text-meta font-medium text-muted">Aggregate</h2>
        {cycle ? (
          <p className="mt-3 text-body text-text">
            {liveScored.length} scored suites. <Score passed={livePassed} items={liveItems} /> passed across scored suites. {liveRows.length} suites indexed.
          </p>
        ) : (
          <p className="mt-3 text-body text-muted">Not yet</p>
        )}
        <p className="mt-1 text-meta text-muted">
          Recorded self-run protocol evals: {pooledProtocol.runs} runs, pooled <Score passed={pooledProtocol.passed} items={pooledProtocol.items} />. General lm-eval rows: {generalRuns.length}. Specialist categories: {specialistRuns.length}, improved {improvedSpecialists}/{specialistRuns.length}.
        </p>
        <p className="mt-1 text-meta text-muted">Self-run. Not a check. Different seeds are not a comparison.</p>
      </section>

      <section className="mt-12">
        <h2 className="text-meta font-medium text-muted">By node</h2>
        <p className="mt-1 text-meta text-muted">Live cycle rows grouped by runner node. Open a node for its suites.</p>
        <RollupTable
          title="Bench by node"
          columns={["Node", "Suites", "Scored", "Passed / items"]}
          open={open}
          setOpen={setOpen}
          rows={nodeGroups.map((group) => ({
            id: `node:${group.key}`,
            label: group.label,
            cells: [group.label, String(group.rows.length), String(group.scored), <Score key="s" passed={group.passed} items={group.items} />],
            detail: <SuiteDetail rows={group.rows} />,
          }))}
        />
      </section>

      <section className="mt-12">
        <h2 className="text-meta font-medium text-muted">By base and variant</h2>
        <p className="mt-1 text-meta text-muted">Live cycle rows grouped by base model and variant. Open a row for its suites.</p>
        <RollupTable
          title="Bench by base and variant"
          columns={["Base", "Variant", "Nodes", "Suites", "Scored", "Passed / items"]}
          open={open}
          setOpen={setOpen}
          rows={variantGroups.map((group) => {
            const nodes = [...new Set(group.rows.map((row) => row.runner || cycle?.box || "unassigned"))].join(", ");
            return {
              id: `variant:${group.key}`,
              label: group.label,
              cells: [group.base, group.variant, nodes, String(group.rows.length), String(group.scored), <Score key="s" passed={group.passed} items={group.items} />],
              detail: <SuiteDetail rows={group.rows} />,
            };
          })}
        />
      </section>

      <section className="mt-12">
        <h2 className="text-meta font-medium text-muted">Recorded results</h2>
        <p className="mt-3 text-body text-text">
          Pooled protocol: <Score passed={pooledProtocol.passed} items={pooledProtocol.items} /> across {pooledProtocol.runs} self-run evaluations.
        </p>

        <h3 className="mt-6 text-meta font-medium text-muted">{protocol?.label}</h3>
        <div
          role="region"
          aria-label="Recorded protocol evals"
          tabIndex={0}
          className="mt-3 overflow-x-auto border-y border-border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
        >
          <table className="data-table border-collapse font-mono text-meta tabular-nums">
            <caption className="sr-only">Recorded protocol evals</caption>
            <thead>
              <tr>
                {["Base", "Variant", "Node", "Seed", "Passed / items"].map((column) => (
                  <th key={column} scope="col" className="font-medium text-muted">
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {protocolRuns.map((run, index) => {
                const id = `rec:${run.base}:${run.variant}:${run.seed}:${index}`;
                const expanded = open === id;
                return (
                  <RecordedRow
                    key={id}
                    id={id}
                    expanded={expanded}
                    onToggle={() => setOpen(expanded ? null : id)}
                    cells={[run.base, run.variant ?? "", run.node ?? "", run.seed ?? "", <Score key="s" passed={run.passed ?? 0} items={run.items ?? 0} />]}
                    colSpan={5}
                    detail={
                      <div className="flex flex-col gap-2 py-2 text-meta text-muted">
                        {run.details && run.details.length > 0 ? (
                          <ul className="flex flex-col gap-1">
                            {run.details.map((detail) => (
                              <li key={detail.name} className="flex flex-wrap gap-x-3">
                                <span className="font-mono text-text">{detail.name}</span>
                                <Score passed={detail.passed} items={detail.items} />
                              </li>
                            ))}
                          </ul>
                        ) : null}
                        {run.source ? <span>source {run.source}</span> : null}
                      </div>
                    }
                  />
                );
              })}
            </tbody>
          </table>
        </div>

        <h3 className="mt-6 text-meta font-medium text-muted">{general?.label}</h3>
        <div
          role="region"
          aria-label="Recorded general evals"
          tabIndex={0}
          className="mt-3 overflow-x-auto border-y border-border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
        >
          <table className="data-table border-collapse font-mono text-meta tabular-nums">
            <caption className="sr-only">Recorded general evals</caption>
            <thead>
              <tr>
                {["Base", "Variant", "Node", "ARC-Easy acc", "ARC-Easy acc_norm", "GSM8K flexible", "GSM8K strict"].map((column) => (
                  <th key={column} scope="col" className="font-medium text-muted">
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {generalRuns.map((run) => (
                <tr key={`${run.base}:${run.variant}`}>
                  <td className="text-text">{run.base}</td>
                  <td className="text-text">{run.variant}</td>
                  <td className="text-text">{run.node}</td>
                  <td className="text-text">{numStr(metric(run, "ARC-Easy acc"))}</td>
                  <td className="text-text">{numStr(metric(run, "ARC-Easy acc_norm"))}</td>
                  <td className="text-text">{numStr(metric(run, "GSM8K flexible"))}</td>
                  <td className="text-text">{numStr(metric(run, "GSM8K strict"))}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <h3 className="mt-6 text-meta font-medium text-muted">{specialists?.label}</h3>
        <div
          role="region"
          aria-label="Recorded specialist evals"
          tabIndex={0}
          className="mt-3 overflow-x-auto border-y border-border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
        >
          <table className="data-table border-collapse font-mono text-meta tabular-nums">
            <caption className="sr-only">Recorded specialist evals</caption>
            <thead>
              <tr>
                {["Category", "Base", "Adapter", "Base passed", "Adapter passed"].map((column) => (
                  <th key={column} scope="col" className="font-medium text-muted">
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {specialistRuns.map((run) => {
                const baseDetail = run.details?.find((detail) => detail.name === "base");
                const adapterDetail = run.details?.find((detail) => detail.name === "adapter");
                return (
                  <tr key={`${run.variant}:${run.base}`}>
                    <td className="text-text">{String(run.variant ?? "").replace(/ LoRA$/, "")}</td>
                    <td className="text-text">{numStr(metric(run, "base"))}</td>
                    <td className="text-text">{numStr(metric(run, "adapter"))}</td>
                    <td className="text-text">{baseDetail ? `${baseDetail.passed}/${baseDetail.items}` : ""}</td>
                    <td className="text-text">{adapterDetail ? `${adapterDetail.passed}/${adapterDetail.items}` : ""}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        <h3 className="mt-6 text-meta font-medium text-muted">Recorded by node</h3>
        <div
          role="region"
          aria-label="Recorded evals by node"
          tabIndex={0}
          className="mt-3 overflow-x-auto border-y border-border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
        >
          <table className="data-table border-collapse font-mono text-meta tabular-nums">
            <caption className="sr-only">Recorded evals by node</caption>
            <thead>
              <tr>
                {["Node", "Protocol runs", "Protocol passed / items", "General rows", "Specialist rows"].map((column) => (
                  <th key={column} scope="col" className="font-medium text-muted">
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {[...nodeRecorded.values()].map((entry) => (
                <tr key={entry.node}>
                  <td className="text-text">{entry.node}</td>
                  <td className="text-text">{entry.protocolRuns}</td>
                  <td className="text-text">{entry.protocolItems > 0 ? `${entry.protocolPassed}/${entry.protocolItems}` : ""}</td>
                  <td className="text-text">{entry.generalRuns}</td>
                  <td className="text-text">{entry.specialistRuns}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}

function RecordedRow({
  id,
  expanded,
  onToggle,
  cells,
  colSpan,
  detail,
}: {
  id: string;
  expanded: boolean;
  onToggle: () => void;
  cells: React.ReactNode[];
  colSpan: number;
  detail: React.ReactNode;
}) {
  return (
    <>
      <tr data-row={id}>
        {cells.map((cell, index) => (
          <td key={index} className="align-top text-text">
            {index === 0 ? (
              <button
                type="button"
                aria-expanded={expanded}
                onClick={onToggle}
                className="inline-flex min-h-[44px] min-w-[44px] items-center rounded-control text-left text-text underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
              >
                {cell}
              </button>
            ) : (
              cell
            )}
          </td>
        ))}
      </tr>
      {expanded ? (
        <tr>
          <td colSpan={colSpan} className="align-top">
            {detail}
          </td>
        </tr>
      ) : null}
    </>
  );
}

function metric(run: RecordedRun, name: string): number | null {
  const pair = run.metrics?.find((entry) => entry[0] === name);
  return pair && typeof pair[1] === "number" ? pair[1] : null;
}
