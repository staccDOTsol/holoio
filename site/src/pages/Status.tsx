import type { ReactNode } from "react";

import { Badge } from "@/components/ui/badge";

type StatusRow = {
  label: string;
  value: ReactNode;
};

const rows: StatusRow[] = [
  {
    label: "HoloIO-1 on HF",
    value: <Badge tone="ok">On</Badge>,
  },
  {
    label: "HoloIO-2 on HF",
    value: (
      <div className="flex flex-wrap items-center justify-end gap-2">
        <Badge tone="ok">On</Badge>
        <Badge tone="warn">Not exact (89.68%)</Badge>
      </div>
    ),
  },
  {
    label: "Replayable receipt",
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
    value: (
      <div className="flex flex-wrap items-center justify-end gap-2">
        <Badge tone="neutral">Not yet</Badge>
        <Badge tone="warn">Tape</Badge>
        <span className="w-full text-right text-muted sm:w-auto">until a verifier and 7 days of trades</span>
      </div>
    ),
  },
  {
    label: "aichat.fyi",
    value: (
      <div className="flex flex-wrap items-center justify-end gap-2">
        <span className="text-muted">A different model.</span>
        <Badge tone="neutral">Not this</Badge>
      </div>
    ),
  },
];

export function StatusPage() {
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
    </>
  );
}
