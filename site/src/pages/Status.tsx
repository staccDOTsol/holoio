import { useEffect, useState, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { fetchBenchCycle, fetchModelsPayload, modelsListsHoloio1 } from "@/lib/api";
import type { BenchCycle } from "@/lib/bench";

type StatusRow = {
  label: string;
  value: ReactNode;
};

export function StatusPage() {
  const [modelsListed, setModelsListed] = useState(false);
  const [benchCycle, setBenchCycle] = useState<BenchCycle | null>(null);

  useEffect(() => {
    let active = true;
    fetchModelsPayload().then((payload) => {
      if (active) setModelsListed(modelsListsHoloio1(payload));
    });
    fetchBenchCycle().then((cycle) => {
      if (active) setBenchCycle(cycle);
    });
    return () => {
      active = false;
    };
  }, []);

  const rows: StatusRow[] = [
    {
      label: "HoloIO-1 served",
      value: (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Badge tone="ok">On</Badge>
          <span className="text-muted">5.25M. One URL. Exact.</span>
        </div>
      ),
    },
    {
      label: "Receipt on success",
      value: (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Badge tone="ok">On</Badge>
          <span className="text-muted">Not a check.</span>
        </div>
      ),
    },
    {
      label: "Key on Solana",
      value: (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Badge tone="ok">On</Badge>
          <span className="text-muted">Two witnesses.</span>
        </div>
      ),
    },
    {
      label: "HoloIO-2",
      value: (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Badge tone="neutral">On Hugging Face</Badge>
          <span className="text-muted">Not served. Not exact. 394/436 on seed 7007.</span>
        </div>
      ),
    },
    {
      label: "/v1/models",
      value: modelsListed ? (
        <span className="text-muted">holoio-1, canonical false.</span>
      ) : (
        <Badge tone="neutral">Not yet</Badge>
      ),
    },
    {
      label: "Bench",
      value: benchCycle ? (
        <span className="text-muted">{benchCycle.cycleId ? `${benchCycle.cycleId}. Self-run.` : "Self-run."}</span>
      ) : (
        <Badge tone="neutral">Not yet</Badge>
      ),
    },
    {
      label: "Second verifier",
      value: <Badge tone="neutral">Not yet</Badge>,
    },
    {
      label: "Audits",
      value: <Badge tone="neutral">Not yet</Badge>,
    },
    {
      label: "Retrain",
      value: <Badge tone="neutral">Not yet</Badge>,
    },
    {
      label: "Listing and paid traffic",
      value: <Badge tone="neutral">Not yet</Badge>,
    },
    {
      label: "Coin",
      value: <Badge tone="neutral">Not yet</Badge>,
    },
    {
      label: "aichat.fyi",
      value: <span className="text-muted">A different model.</span>,
    },
  ];

  return (
    <>
      <h1 className="text-hero">Status</h1>

      <div className="mt-8 border-y border-border">
        <table className="status-table border-collapse font-mono text-meta tabular-nums">
          <caption className="sr-only">Status</caption>
          <tbody>
            {rows.map((row, index) => (
              <tr key={row.label} className={index > 0 ? "border-t border-border" : undefined}>
                <th scope="row" className="font-normal text-text">
                  {row.label}
                </th>
                <td>{row.value}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <p className="mt-4 text-meta text-muted">
        a stale manifest slot returns 409. Memo 2XQFMZ7b… is a hash list, not a manifest.
      </p>
    </>
  );
}
