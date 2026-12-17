import type { ReactNode } from "react";

import { Badge } from "@/components/ui/badge";

type StatusRow = {
  label: string;
  value: ReactNode;
};

const rows: StatusRow[] = [
  {
    label: "HoloIO-1 served",
    value: (
      <div className="flex flex-wrap items-center justify-end gap-2">
        <Badge tone="ok">On</Badge>
        <span className="text-muted">5.25M. One URL.</span>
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
    label: "Weights on a chain",
    value: (
      <div className="flex flex-wrap items-center justify-end gap-2">
        <Badge tone="neutral">No</Badge>
        <span className="text-muted">Theirs are. Ours are files.</span>
      </div>
    ),
  },
  {
    label: "aichat.fyi",
    value: <span className="text-muted">A different model.</span>,
  },
  {
    label: "/v1/models",
    value: (
      <span className="text-muted">holoio-1 listed, canonical false. Memo 2XQFMZ7b… is a hash list, not a manifest.</span>
    ),
  },
  {
    label: "Frontier",
    value: <span className="text-muted">0 families measured.</span>,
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

      <p className="mt-4 text-meta text-muted">Stale slot returns 409.</p>
    </>
  );
}
