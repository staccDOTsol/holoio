import { useEffect, useState, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { fetchBenchCycle, fetchModelsPayload, modelsListsHoloio1 } from "@/lib/api";
import { cycleStatusLabel, runnerAgeSeconds, type BenchCycle } from "@/lib/bench";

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
    fetchBenchCycle().then((result) => {
      if (active) setBenchCycle(result.state === "ok" ? result.data : null);
    });
    return () => {
      active = false;
    };
  }, []);

  const benchText = benchCycle
    ? (() => {
        const nowSec = Math.floor(Date.now() / 1000);
        const parts = [benchCycle.cycleId ? `${benchCycle.cycleId}.` : "", `${cycleStatusLabel(benchCycle.status)}.`];
        if (benchCycle.runners.length > 0) {
          const heartbeats = benchCycle.runners
            .map((runner) => {
              const age = runnerAgeSeconds(runner, nowSec);
              return age === null ? runner.box : `${runner.box} ${age}s`;
            })
            .join(", ");
          if (heartbeats) parts.push(`${heartbeats}.`);
        }
        parts.push("Self-run.");
        return parts.filter(Boolean).join(" ");
      })()
    : null;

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
        <div className="flex flex-col items-end gap-2">
          <div className="flex flex-wrap items-center justify-end gap-2">
            <Badge tone="neutral">On Hugging Face</Badge>
            <span className="text-muted">Not served. Not exact.</span>
          </div>
          <table className="text-meta tabular-nums text-muted">
            <caption className="sr-only">HoloIO-2 held-out scores by seed</caption>
            <thead>
              <tr>
                <th scope="col" className="pr-4 text-left font-normal">Seed</th>
                <th scope="col" className="text-right font-normal">Score</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td className="pr-4 text-left">7007</td>
                <td className="text-right">394/436</td>
              </tr>
              <tr>
                <td className="pr-4 text-left">8601</td>
                <td className="text-right">397/436, beside HoloIO-1 396/436, self-run</td>
              </tr>
              <tr>
                <td className="pr-4 text-left">9109</td>
                <td className="text-right">390/436</td>
              </tr>
            </tbody>
          </table>
          <span className="text-meta text-muted">Self-run. None is a check.</span>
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
      value: benchText ? <span className="text-muted">{benchText}</span> : <Badge tone="neutral">Not yet</Badge>,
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
