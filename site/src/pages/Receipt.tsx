import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { cn } from "@/lib/utils";

const fields = [
  { label: "Paid", description: "what they wanted. Not a truth label." },
  { label: "Check", description: "someone else reran it." },
  { label: "Slot", description: "which expert list was allowed." },
];

export function ReceiptPage() {
  return (
    <>
      <h1 className="text-hero">Receipt</h1>

      <p className="mt-6 text-body text-text">A real one has three separate fields.</p>

      <Card className="mt-8 rounded-card p-4 sm:p-6">
        <dl className="flex flex-col">
          {fields.map((field, index) => (
            <div
              key={field.label}
              className={cn(
                "grid grid-cols-[64px_1fr] items-baseline gap-4",
                index > 0 && "mt-3 border-t border-border pt-3",
              )}
            >
              <dt className="text-meta font-medium text-text">{field.label}</dt>
              <dd className="text-body text-muted">{field.description}</dd>
            </div>
          ))}
        </dl>
      </Card>

      <section className="mt-12">
        <h2 className="text-meta font-medium text-muted">Today</h2>
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <code className="font-mono text-meta text-text">holoio.v1.&lt;time&gt;.&lt;random&gt;</code>
          <Badge tone="neutral">Stub</Badge>
        </div>
        <p className="mt-3 text-body text-muted">Do not post it.</p>
      </section>

      <section className="mt-12">
        <h2 className="text-meta font-medium text-muted">When the HoloIO-1 URL is up</h2>
        <div className="mt-3 flex flex-col gap-3 pl-4 text-body">
          <p className="text-text">model hash, slot, input hash, output hash, signature</p>
          <p className="text-muted">320/320 mac. 600/600 AMD. 319/320 mac2, one UDP timeout.</p>
          <p className="text-muted">Not yet for anything routed. No trace until the router ships.</p>
        </div>
      </section>
    </>
  );
}
