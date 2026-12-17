export function ReceiptPage() {
  return (
    <>
      <h1 className="text-hero">Receipt</h1>

      <section className="mt-8">
        <h2 className="text-meta font-medium text-muted">On a successful HoloIO-1 call</h2>
        <ul className="mt-3 flex flex-col gap-2 pl-4 text-body text-text">
          <li>model hash</li>
          <li>input hash</li>
          <li>output hash</li>
          <li>body hash</li>
          <li>finalized slot</li>
          <li>Ed25519 signature</li>
          <li>scheme hr1</li>
        </ul>
        <div className="mt-6 flex flex-col gap-1 text-body">
          <p className="text-text">The key is memo 4PQxcE… on Solana.</p>
          <p className="text-muted">Read it from two RPCs. Not from this page.</p>
        </div>
      </section>

      <section className="mt-12">
        <h2 className="text-meta font-medium text-muted">Errors</h2>
        <ul className="mt-3 flex flex-col gap-2 pl-4 text-body text-text">
          <li>no receipt</li>
        </ul>
      </section>

      <section className="mt-12">
        <h2 className="text-meta font-medium text-muted">Replay</h2>
        <div className="mt-3 flex flex-col gap-2 pl-4 text-body">
          <p className="text-text">the swarm's run matched</p>
          <ul className="flex flex-col gap-1 text-muted">
            <li>320/320 mac</li>
            <li>600/600 AMD</li>
            <li>320/320 mac2 after one retry</li>
          </ul>
        </div>
      </section>

      <section className="mt-12">
        <h2 className="text-meta font-medium text-muted">Not this</h2>
        <ul className="mt-3 flex flex-col gap-2 pl-4 text-body text-muted">
          <li>a check by someone else</li>
          <li>a router trace</li>
          <li>a stub or a signer-only HMAC from any other URL</li>
        </ul>
      </section>
    </>
  );
}
