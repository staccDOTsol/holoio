export function ReceiptPage() {
  return (
    <>
      <h1 className="text-hero">Receipt</h1>

      <section className="mt-8">
        <h2 className="text-meta font-medium text-muted">On a successful call</h2>
        <ul className="mt-3 flex flex-col gap-2 pl-4 text-body text-text">
          <li>model_sha</li>
          <li>input_sha</li>
          <li>output_sha</li>
          <li>body</li>
          <li>slot</li>
          <li>signature</li>
        </ul>
        <p className="mt-6 text-body text-text">
          HoloIO-1: exact-codec endpoints. HoloIO-2: byte model, self-run, not exact on every protocol item.
        </p>
        <div className="mt-4 flex flex-col gap-1 text-body">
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
          <p className="text-text">HoloIO-1: swarm replay matched 320/320 mac, 600/600 AMD, 320/320 mac2 after one retry.</p>
          <p className="text-muted">
            HoloIO-2: outputs matched byte-for-byte on chi-1 (AMD Ryzen) and lt-1 (Intel Xeon), 3/3 probe tasks, self-run.
          </p>
        </div>
      </section>

      <section className="mt-12">
        <h2 className="text-meta font-medium text-muted">Not this</h2>
        <ul className="mt-3 flex flex-col gap-2 pl-4 text-body text-muted">
          <li>a check by someone else</li>
          <li>a router trace</li>
          <li>a signer-only HMAC from any other URL</li>
        </ul>
      </section>
    </>
  );
}
