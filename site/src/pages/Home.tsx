import { Link } from "react-router-dom";

import { Button } from "@/components/ui/button";

export function HomePage() {
  return (
    <>
      <h1 className="text-hero">Holo</h1>

      <div className="mt-6 flex flex-col gap-1 text-body">
        <p>Run it. Specialize it.</p>
        <p className="text-muted">HoloIO-1 returns a receipt. You can rerun the answer. The key is on Solana.</p>
      </div>

      <div className="mt-8 flex flex-wrap items-center gap-3">
        <Button asChild variant="primary">
          <Link to="/run">Run</Link>
        </Button>
        <Button asChild variant="ghost">
          <Link to="/specialize">Specialize</Link>
        </Button>
      </div>

      <div className="mt-12 flex flex-col gap-1 border-t border-border pt-8 text-body text-muted">
        <p>A receipt is not a check.</p>
        <p>The weights are not on a chain.</p>
        <p>5.25M. Not a bigger model.</p>
        <p>Scored one family at a time, against a named model. 0 measured.</p>
      </div>
    </>
  );
}
