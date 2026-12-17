import { CommandCard, CommandLine } from "@/components/Command";
import { TextList } from "@/components/TextList";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

const PROBES = [
  { label: "HoloIO-1 probe", url: "https://rpc.holosol.xyz/holoio/v1/run?task=echo&src=00" },
  { label: "HoloIO-2 probe", url: "https://rpc.holosol.xyz/holoio/v2/run?task=echo&src=00" },
];

async function runProbe(url: string) {
  try {
    await navigator.clipboard?.writeText(url);
  } catch {
    // opening the URL still works when clipboard access is unavailable
  }
  window.open(url, "_blank", "noopener,noreferrer");
}

export function RunPage() {
  return (
    <>
      <h1 className="text-hero">Run</h1>

      <p className="mt-6 text-body text-text">Two models. Signed receipts.</p>

      <div className="mt-8 border-y border-border">
        <table className="data-table wrap-cells border-collapse font-mono text-meta tabular-nums">
          <caption className="sr-only">Served endpoints</caption>
          <tbody>
            <tr>
              <td className="text-text">HoloIO-1</td>
              <td className="text-text">rpc.holosol.xyz/holoio/v1/run</td>
              <td className="text-muted">exact-codec</td>
            </tr>
            <tr>
              <td className="text-text">HoloIO-2</td>
              <td className="text-text">rpc.holosol.xyz/holoio/v2/run</td>
              <td className="text-muted">byte model · self-run</td>
            </tr>
          </tbody>
        </table>
      </div>

      <p className="mt-4 text-body text-text">Only responses carrying X-Holo-Receipt verify. HMAC-only headers are not receipts.</p>

      <div className="mt-8">
        <CommandCard>
          <CommandLine command="holo run" copyLabel="Copy holo run command" disabled />
          <div className="mt-3">
            <Badge tone="neutral">Not shipped</Badge>
          </div>
        </CommandCard>
        <p className="mt-3 text-meta text-muted">Not shipped. That verb is not in the published crate.</p>
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-3">
        {PROBES.map((probe) => (
          <Button key={probe.label} type="button" variant="ghost" size="compact" onClick={() => void runProbe(probe.url)}>
            {probe.label}
          </Button>
        ))}
      </div>

      <TextList className="mt-12" label="You get" items={["a receipt", "a model_sha", "an output hash"]} />

      <TextList className="mt-8" label="You do not get" tone="muted" items={["paid calls", "a listing", "a check"]} />

      <div className="mt-8 flex flex-col gap-1 text-body">
        <p className="text-text">The signing key is the node's memo.</p>
        <p className="text-muted">This page does not hold a copy.</p>
        <p className="text-muted">Two RPC witnesses have to agree, and they cannot both be the box being checked.</p>
      </div>
    </>
  );
}
