import { useEffect, useState, type ReactNode } from "react";

import { Milestones } from "@/components/Milestones";
import { Badge } from "@/components/ui/badge";
import { fetchBenchCycle, fetchModelsPayload, normalizeModelsStatus, type ModelsStatusInfo } from "@/lib/api";
import { cycleStatusLabel, runnerAgeSeconds, type BenchCycle } from "@/lib/bench";

type StatusRow = {
  label: string;
  value: ReactNode;
};

const FALLBACK_MODELS = "On. Listed models: holoio-1, holoio-2.";

function modelsLabel(info: ModelsStatusInfo | null): string {
  if (!info) return FALLBACK_MODELS;
  const parts = ["On."];
  if (info.slot !== null) parts.push(`Slot ${info.slot}.`);
  if (info.ids.length > 0) parts.push(`Lists ${info.ids.join(" + ")}.`);
  if (info.canonicalFalse) parts.push("Canonical false.");
  return parts.join(" ");
}

export function StatusPage() {
  const [modelsInfo, setModelsInfo] = useState<ModelsStatusInfo | null>(null);
  const [benchCycle, setBenchCycle] = useState<BenchCycle | null>(null);

  useEffect(() => {
    let active = true;
    fetchModelsPayload().then((payload) => {
      if (active) setModelsInfo(normalizeModelsStatus(payload));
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
          <span className="text-muted">HoloIO-1 on rpc.holosol.xyz/holoio/v1/run.</span>
        </div>
      ),
    },
    {
      label: "Receipt on success",
      value: (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Badge tone="ok">On</Badge>
          <span className="text-muted">Ed25519 on both served endpoints. Not a check.</span>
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
          <Badge tone="ok">Served</Badge>
          <span className="text-muted">Served at /holoio/v2/run. Not exact. Self-run.</span>
        </div>
      ),
    },
    {
      label: "/v1/models",
      value: <span className="text-muted">{modelsLabel(modelsInfo)}</span>,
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
      value: (
        <div className="flex flex-col items-end gap-1">
          <Badge tone="neutral">Not yet</Badge>
          <span className="text-meta text-muted">Payment index draft; checkout not live.</span>
        </div>
      ),
    },
    {
      label: "Payments",
      value: (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Badge tone="neutral">Draft</Badge>
          <span className="text-muted">Index at /holoio/v1/payments. Checkout not live.</span>
        </div>
      ),
    },
    {
      label: "Coin",
      value: (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Badge tone="ok">Live</Badge>
          <a
            href="https://pump.fun/coin/CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump"
            target="_blank"
            rel="noreferrer"
            className="inline-flex min-h-[44px] items-center text-muted underline-offset-4 hover:text-text hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
          >
            HoloWire (WIRE) · CafNJD…pump
          </a>
        </div>
      ),
    },
    {
      label: "aichat.fyi",
      value: <span className="text-muted">Lists HoloIO manifest models + payment index.</span>,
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

      <div
        role="region"
        aria-label="HoloIO-2 seeds"
        tabIndex={0}
        className="mt-8 overflow-x-auto border-y border-border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
      >
        <table className="data-table wrap-cells border-collapse font-mono text-meta tabular-nums">
          <caption className="sr-only">HoloIO-2 seeds</caption>
          <thead>
            <tr>
              <th scope="col" className="font-medium text-muted">
                Seed
              </th>
              <th scope="col" className="font-medium text-muted">
                Score
              </th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td className="text-text">7007</td>
              <td className="whitespace-normal text-text">394/436</td>
            </tr>
            <tr>
              <td className="text-text">8601</td>
              <td className="whitespace-normal text-text">397/436, beside HoloIO-1 396/436, self-run</td>
            </tr>
            <tr>
              <td className="text-text">9109</td>
              <td className="whitespace-normal text-text">390/436</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p className="mt-3 text-meta text-muted">None of these seeds is a check.</p>

      <p className="mt-4 text-meta text-muted">
        a stale manifest slot returns 409. Memo 2XQFMZ7b… is a hash list, not a manifest.
      </p>

      <Milestones />
    </>
  );
}
