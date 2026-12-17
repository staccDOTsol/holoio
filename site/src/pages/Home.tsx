import { Link } from "react-router-dom";

import { Button } from "@/components/ui/button";

export function HomePage() {
  return (
    <>
      <h1 className="text-hero">Holo</h1>

      <div className="mt-6 flex flex-col gap-1 text-body">
        <p className="text-text">Run it. Specialize it.</p>
        <p className="text-muted">HoloIO-1 and HoloIO-2 return signed receipts. The key is on Solana.</p>
      </div>

      <div className="mt-8 flex flex-wrap items-center gap-3">
        <Button asChild variant="primary">
          <Link to="/run">Run</Link>
        </Button>
        <Button asChild variant="ghost">
          <Link to="/specialize">Specialize</Link>
        </Button>
      </div>

      <p className="mt-4 text-meta text-muted">
        <a
          href="https://pump.fun/coin/CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump"
          target="_blank"
          rel="noreferrer"
          className="inline-flex min-h-[44px] items-center rounded-control underline underline-offset-4 hover:text-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
        >
          network token on pump.fun
        </a>
      </p>

      <p className="mt-8 break-words text-meta text-muted">
        Options: Qubes+Omarchy userland, local byte models, abliterated chat, specialists, Tor mirror, torrent downloads, desktop clients, SDKs, no operator, no human in the loop required.
      </p>

      <div className="mt-12 border-t border-border pt-8 text-body text-muted">
        <p>A receipt is not a check. Some models are self-run.</p>
      </div>
    </>
  );
}
