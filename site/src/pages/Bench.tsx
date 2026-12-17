import { useEffect, useState } from "react";

import { fetchBenchCycle } from "@/lib/api";
import type { BenchCycle, BenchRow } from "@/lib/bench";
import { cn } from "@/lib/utils";

const columns = ["Suite", "Passed", "USD / item", "Tokens in, out", "Time p50, p95", "Other side"];

function BenchTableRow({ row, first }: { row: BenchRow; first: boolean }) {
  const cells: Array<[string, string]> = [
    ["Suite", row.suite],
    ["Passed", row.passed],
    ["USD / item", row.usdPerItem],
    ["Tokens in, out", row.tokens],
    ["Time p50, p95", row.time],
    ["Other side", row.otherSide],
  ];
  const metaLines = [row.harnessLine, ...(row.partial ? ["Partial"] : [])].filter((line): line is string => Boolean(line));

  return (
    <>
      <tr className={cn("bench-row", !first && "border-t border-border")}>
        {cells.map(([label, value], index) => (
          <td
            key={label}
            data-label={label}
            className={cn("align-top text-text", index === cells.length - 1 && row.otherSideUnmatched && "text-muted")}
          >
            {value}
          </td>
        ))}
      </tr>
      {metaLines.length > 0 ? (
        <tr className="bench-notes">
          <td colSpan={cells.length}>
            <div className="flex flex-col gap-1 text-muted">
              {metaLines.map((line, index) => (
                <div key={`${line}-${index}`}>{line}</div>
              ))}
            </div>
          </td>
        </tr>
      ) : null}
    </>
  );
}

export function BenchPage() {
  const [cycle, setCycle] = useState<BenchCycle | null>(null);

  useEffect(() => {
    let active = true;
    fetchBenchCycle().then((next) => {
      if (active) setCycle(next);
    });
    return () => {
      active = false;
    };
  }, []);

  return (
    <>
      <h1 className="text-hero">Bench</h1>

      {!cycle ? (
        <p className="mt-8 text-body text-muted">Not yet</p>
      ) : (
        <>
          <div className="mt-8 flex flex-col gap-1">
            {cycle.cycleId ? <p className="font-mono text-body text-muted">{cycle.cycleId}</p> : null}
            {cycle.model ? <p className="text-body text-text">{cycle.model}</p> : null}
            {cycle.seed ? <p className="text-body text-text">seed {cycle.seed}</p> : null}
            <p className="text-body text-muted">Self-run. Not a check.</p>
            {cycle.summary ? <p className="text-body text-text">{cycle.summary}</p> : null}
          </div>

          <div className="mt-8 border-y border-border">
            <table className="bench-table border-collapse font-mono text-meta tabular-nums">
              <caption className="sr-only">Bench cycle</caption>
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
                {cycle.rows.map((row, index) => (
                  <BenchTableRow key={`${row.suite}-${index}`} row={row} first={index === 0} />
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </>
  );
}
