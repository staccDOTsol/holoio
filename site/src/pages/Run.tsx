import { CommandCard, CommandLine } from "@/components/Command";
import { TextList } from "@/components/TextList";
import { Badge } from "@/components/ui/badge";

export function RunPage() {
  return (
    <>
      <h1 className="text-hero">Run a node</h1>

      <div className="mt-6 flex flex-col gap-1 text-body">
        <p>One machine. It serves HoloIO-1.</p>
        <p>The URL that returns a receipt is rpc.holosol.xyz/holoio/v1/run.</p>
        <p className="text-muted">Other paths send a clock or an HMAC only the signer can check. Ignore them.</p>
      </div>

      <div className="mt-8">
        <CommandCard>
          <CommandLine command="holo run" copyLabel="Copy holo run command" disabled />
          <div className="mt-3">
            <Badge tone="neutral">Not shipped</Badge>
          </div>
        </CommandCard>
        <p className="mt-3 text-meta text-muted">
          Not shipped. That verb is not in the published crate. Mac or AMD. The model is small. 109 requests a second on
          Vulkan.
        </p>
      </div>

      <TextList
        className="mt-12"
        label="You get"
        items={["a process that answers", "a receipt on success", "nothing on error"]}
      />

      <TextList className="mt-8" label="You do not get" tone="muted" items={["paid calls", "a listing", "a check"]} />

      <div className="mt-8 flex flex-col gap-1 text-body">
        <p className="text-text">The signing key is that node's memo.</p>
        <p className="text-muted">This page does not hold a copy.</p>
        <p className="text-muted">Two RPC witnesses have to agree, and they cannot both be the box being checked.</p>
      </div>
    </>
  );
}
