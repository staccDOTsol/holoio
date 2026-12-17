import { Link } from "react-router-dom";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

export function HomePage() {
  return (
    <>
      <h1 className="text-hero">Holo</h1>

      <div className="mt-6 flex flex-col gap-1 text-body">
        <p>Run it. Specialize it.</p>
        <p className="text-muted">Replay the answer. Train the expert yourself.</p>
      </div>

      <div className="mt-8 flex flex-wrap items-center gap-3">
        <Button asChild variant="primary">
          <Link to="/run">Run</Link>
        </Button>
        <Button asChild variant="ghost">
          <Link to="/specialize">Specialize</Link>
        </Button>
      </div>

      <section className="mt-12 border-t border-border pt-8" aria-label="Stub">
        <Badge tone="neutral">Stub</Badge>
        <div className="mt-4 flex flex-col gap-1 text-body">
          <p>The header on the public gateways is a clock and noise.</p>
          <p className="text-muted">A receipt is a thing someone else can rerun.</p>
        </div>
      </section>

      <section className="mt-12 flex flex-col gap-1 text-body text-muted" aria-label="What this is not">
        <p>Not a chat box you trust.</p>
        <p>Not a file parked on a chain.</p>
        <p>Not live audits.</p>
      </section>
    </>
  );
}
