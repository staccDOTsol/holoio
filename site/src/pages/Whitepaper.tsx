import type { ReactNode } from "react";

const MINT = "CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump";
const PUMP = `https://pump.fun/coin/${MINT}`;
const VAULT = "iyS2ASZVYvW1FUBsuzbNeAmzCpxQXCavmGFBHL9zPxD";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-10">
      <h2 className="text-meta font-medium text-muted">{title}</h2>
      <div className="mt-3 flex flex-col gap-3 text-body text-text">{children}</div>
    </section>
  );
}

export function WhitepaperPage() {
  return (
    <>
      <h1 className="text-hero">Whitepaper</h1>

      <p className="mt-6 text-body text-text">
        HoloWire economics: every paid call carries the token buy-and-burn.
      </p>

      <div className="mt-6 border border-border bg-elevated p-4 text-meta text-muted">
        <p className="text-text">
          HoloWire (WIRE) is live on pump.fun ·{" "}
          <a className="underline underline-offset-4 hover:text-text" href={PUMP} target="_blank" rel="noreferrer">
            {MINT}
          </a>
        </p>
        <p className="mt-2">
          Verified on-chain Token-2022 mint: name HoloWire, symbol WIRE, supply 1,000,000,000, decimals 6, mint / freeze /
          update authority null.
        </p>
        <p className="mt-2">
          Status: coin live. Payment index live as a draft at rpc.holosol.xyz/holoio/v1/payments. Checkout and automated
          buy-and-burn execution are not live yet. The mechanics below are the target design and published parameters.
        </p>
      </div>

      <Section title="1. Principles">
        <ol className="flex list-decimal flex-col gap-2 pl-5">
          <li>
            <span className="text-text">USD is the unit of account.</span> Every call, credit pack, subscription, and
            invoice is priced in USD. Crypto assets are settlement wrappers converted at the receipt's slot/TWAP.
          </li>
          <li>
            <span className="text-text">Payment is never truth.</span> A paid call is demand. It never raises trust, buys
            routing weight, grants canonical status, or exempts an audit.
          </li>
          <li>
            <span className="text-text">Every payment carries a mandatory HoloWire buy-and-burn.</span> Every rail, every
            plan, every chain. No exemption.
          </li>
          <li>
            <span className="text-text">The token is never required to call.</span> USDC, cards, stables, and other rails
            always work. The token is the bonded security asset and mandatory burn sink.
          </li>
          <li>
            <span className="text-text">No single payment middleman.</span> Use every viable x402 facilitator, settler,
            swap, bridge, and checkout available. Keyless preferred, multiple providers per chain, redundant, automatic
            fallback. No provider is exclusive.
          </li>
          <li>
            <span className="text-text">No admin cut or discretion.</span> No operator role picks winners, changes splits,
            decides trust, or redirects burn proceeds.
          </li>
        </ol>
      </Section>

      <Section title="2. Token">
        <div className="overflow-x-auto">
          <table className="w-full border-collapse font-mono text-meta tabular-nums">
            <tbody>
              <tr className="border-t border-border">
                <th scope="row" className="py-2 pr-4 text-left font-normal text-muted">Name</th>
                <td className="py-2 text-text">HoloWire</td>
              </tr>
              <tr className="border-t border-border">
                <th scope="row" className="py-2 pr-4 text-left font-normal text-muted">Symbol</th>
                <td className="py-2 text-text">WIRE</td>
              </tr>
              <tr className="border-t border-border">
                <th scope="row" className="py-2 pr-4 text-left font-normal text-muted">Chain</th>
                <td className="py-2 text-text">Solana · Token-2022</td>
              </tr>
              <tr className="border-t border-border">
                <th scope="row" className="py-2 pr-4 text-left font-normal text-muted">Mint</th>
                <td className="py-2 text-text break-all">{MINT}</td>
              </tr>
              <tr className="border-t border-border">
                <th scope="row" className="py-2 pr-4 text-left font-normal text-muted">Pump</th>
                <td className="py-2 text-text">
                  <a className="underline underline-offset-4 hover:text-text" href={PUMP} target="_blank" rel="noreferrer">
                    pump.fun/coin/{MINT}
                  </a>
                </td>
              </tr>
              <tr className="border-t border-border">
                <th scope="row" className="py-2 pr-4 text-left font-normal text-muted">Supply</th>
                <td className="py-2 text-text">1,000,000,000 (6 decimals)</td>
              </tr>
              <tr className="border-t border-border">
                <th scope="row" className="py-2 pr-4 text-left font-normal text-muted">Authorities</th>
                <td className="py-2 text-text">mint null · freeze null · update null</td>
              </tr>
              <tr className="border-t border-border">
                <th scope="row" className="py-2 pr-4 text-left font-normal text-muted">Vault (90% creator fees)</th>
                <td className="py-2 text-text break-all">{VAULT}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p className="text-muted">Creator fees: 90% to the work/buy-and-burn vault, 10% to operator treasury.</p>
      </Section>

      <Section title="3. Fee waterfall">
        <p>
          Every call has a gross USD price. If paid in HoloWire, apply discount <code className="font-mono text-meta">d</code>{" "}
          (default 20%, clamped 0–40%, 7-day TWAP, slot-stamped quote, stale refused; shrinks when 1h spot deviates more than
          15% from the 7-day TWAP). Collected value is <code className="font-mono text-meta">P</code>; deduct actual
          settlement costs (Stripe processing, x402 facilitator fee, gas, bridge/swap slippage, FX) to get net distributable
          fee <code className="font-mono text-meta">N</code>.
        </p>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse font-mono text-meta tabular-nums">
            <thead>
              <tr className="border-b border-border text-left text-muted">
                <th scope="col" className="py-2 pr-4 font-normal">Slice</th>
                <th scope="col" className="py-2 pr-4 font-normal">Default</th>
                <th scope="col" className="py-2 font-normal">Destination</th>
              </tr>
            </thead>
            <tbody>
              <tr className="border-t border-border">
                <td className="py-2 pr-4 text-text">Buy-and-burn</td>
                <td className="py-2 pr-4 text-text">20% of N</td>
                <td className="py-2 text-muted">Buy WIRE on the pump curve / PumpSwap and burn. Direct WIRE payment burns directly.</td>
              </tr>
              <tr className="border-t border-border">
                <td className="py-2 pr-4 text-text">Verified-work vault</td>
                <td className="py-2 pr-4 text-text">15% of N</td>
                <td className="py-2 text-muted">Bonded nodes and verifiers pro-rata to verified work; audits; challenges; exploration.</td>
              </tr>
              <tr className="border-t border-border">
                <td className="py-2 pr-4 text-text">Experts + lineage</td>
                <td className="py-2 pr-4 text-text">50% of N</td>
                <td className="py-2 text-muted">Routed-weight split to serving experts, royalties up lineage, market-set node share.</td>
              </tr>
              <tr className="border-t border-border">
                <td className="py-2 pr-4 text-text">Operator treasury</td>
                <td className="py-2 pr-4 text-text">15% of N</td>
                <td className="py-2 text-muted">Fixed published infrastructure, development, and support fee.</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p className="text-muted">
          Defaults: burn 20%, verified work 15%, experts/lineage 50%, operator treasury 15%; slash bounty beta 50%; per-window
          buy cap 1% of pool depth. All splits are percentages of net fee N.
        </p>
      </Section>

      <Section title="4. Worked examples">
        <div className="overflow-x-auto">
          <table className="w-full border-collapse font-mono text-meta tabular-nums">
            <thead>
              <tr className="border-b border-border text-left text-muted">
                <th scope="col" className="py-2 pr-3 font-normal">Payment</th>
                <th scope="col" className="py-2 pr-3 font-normal">Collected</th>
                <th scope="col" className="py-2 pr-3 font-normal">Burn</th>
                <th scope="col" className="py-2 pr-3 font-normal">Vault</th>
                <th scope="col" className="py-2 pr-3 font-normal">Experts</th>
                <th scope="col" className="py-2 font-normal">Treasury</th>
              </tr>
            </thead>
            <tbody>
              <tr className="border-t border-border">
                <td className="py-2 pr-3 text-text">$1.00 call, USDC</td>
                <td className="py-2 pr-3 text-text">$1.00</td>
                <td className="py-2 pr-3 text-text">$0.20</td>
                <td className="py-2 pr-3 text-text">$0.15</td>
                <td className="py-2 pr-3 text-text">$0.50</td>
                <td className="py-2 text-text">$0.15</td>
              </tr>
              <tr className="border-t border-border">
                <td className="py-2 pr-3 text-text">$1.00 call, WIRE (-20%)</td>
                <td className="py-2 pr-3 text-text">$0.80</td>
                <td className="py-2 pr-3 text-text">$0.16</td>
                <td className="py-2 pr-3 text-text">$0.12</td>
                <td className="py-2 pr-3 text-text">$0.40</td>
                <td className="py-2 text-text">$0.12</td>
              </tr>
              <tr className="border-t border-border">
                <td className="py-2 pr-3 text-text">$49 monthly plan</td>
                <td className="py-2 pr-3 text-text">$49.00</td>
                <td className="py-2 pr-3 text-text">$9.80</td>
                <td className="py-2 pr-3 text-text">$7.35</td>
                <td className="py-2 pr-3 text-text">$24.50</td>
                <td className="py-2 text-text">$7.35</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p className="text-muted">Settlement costs are deducted before the split and shown on every receipt.</p>
      </Section>

      <Section title="5. Payment rails">
        <ul className="flex list-disc flex-col gap-2 pl-5">
          <li><span className="text-text">x402 exact</span> — per-call settlement; burn at settlement.</li>
          <li><span className="text-text">x402 upto</span> — authorize max, meter actual usage; burn on actual; unused released.</li>
          <li><span className="text-text">Prepaid credits</span> — fee recognized at top-up; burn slice executed at top-up; credits spent net of fee.</li>
          <li><span className="text-text">Stripe cards</span> — fiat on-ramp / prepaid credits only; never trust or routing.</li>
          <li><span className="text-text">Stripe crypto payments</span> — same payment index; same normalization and burn.</li>
          <li><span className="text-text">Wallet adapters</span> — any connected wallet/chain; automatic route selection.</li>
          <li><span className="text-text">Issuer stables</span> — any stable with working settlement; USD priced until settlement.</li>
          <li>
            <span className="text-text">Cross-chain swaps/bridges</span> — Relay.link, deBridge, or compatible routes when
            payment asset is not already on Solana/USDC/SOL; settle into the Solana buy-and-burn.
          </li>
        </ul>
        <p className="text-muted">
          Settlement provider index: all keyless x402 facilitators/settlers discoverable, multiple per chain, no exclusive
          provider. Route by health, cost, and latency; automatic fallback; provider parity checks. PayAI, ultravioletadao,
          holosol-native, Relay.link, deBridge, and Stripe are entries in an open index, never a silo.
        </p>
      </Section>

      <Section title="6. Plans">
        <ul className="flex list-disc flex-col gap-2 pl-5">
          <li><span className="text-text">Pay-as-you-go (PAYG)</span> — per call via x402 exact/upto; no commitment; default for low/unknown usage.</li>
          <li><span className="text-text">Prepay credits</span> — fixed packs; fee recognized and 20% burn at top-up; no recurring charge; card/crypto/wallet funded.</li>
          <li><span className="text-text">Monthly subscription (MRR)</span> — monthly invoice collected upfront; burn on each invoice; included credits; overage via x402; counts toward MRR.</li>
          <li><span className="text-text">Annual subscription (ARR)</span> — annual invoice collected upfront; counts toward ARR; same waterfall.</li>
          <li><span className="text-text">Enterprise (ARR)</span> — invoice/PO, committed use; every invoiced payment carries burn obligation and split.</li>
        </ul>
        <p className="text-muted">
          Credits/refunds: unused prepay credits remain a service liability; no second burn on redemption. Burn already
          executed is non-refundable. Refunds/chargebacks affect only unspent/unburned balances. Taxes handled per jurisdiction.
        </p>
      </Section>

      <Section title="7. Buy-and-burn and settlement states">
        <p>
          Every payment creates a burn obligation: the receipt records the obligation hash and USD value; a permissionless
          crank batches obligations per anchor window; executed buys produce a Solana burn instruction; the receipt is updated
          with burn tx/amount. Slow rails can be authorized/captured before the burn runs; split payouts are not released until
          burn proof lands.
        </p>
        <p className="font-mono text-meta text-muted">authorized → paid → burn_pending → burned → finalized</p>
        <ul className="flex list-disc flex-col gap-2 pl-5">
          <li>Direct WIRE payment: burn slice sent directly to the burn instruction; no swap.</li>
          <li>Cross-chain: Relay.link / deBridge / issuer path settles into SOL/USDC, then buys and burns on Solana.</li>
          <li>Price-impact guard: max 1% of pool depth per window; FIFO queue does not expire.</li>
          <li>No operator key control: route and burn destination protocol-fixed/PDA where possible; cranks permissionless; gaps visible.</li>
        </ul>
      </Section>

      <Section title="8. Token role and security loop">
        <ul className="flex list-disc flex-col gap-2 pl-5">
          <li><span className="text-text">Bonds</span> — serving nodes bond WIRE; verifiers bond to receive audits; challengers bond; eval-set contributors bond.</li>
          <li><span className="text-text">Slashing</span> — every slash burns 1 - beta of bond; beta goes to challenger/verifier.</li>
          <li><span className="text-text">Vault payouts</span> — verified routed work, upheld audits/challenges, exploration budget, relayers, checkpoint publishers; payout rate configurable.</li>
          <li><span className="text-text">Discount</span> — 20% default for paying in WIRE via 7-day TWAP; slot-stamped; manipulation guard.</li>
          <li><span className="text-text">No holding yield</span> — only bonded verified work earns. WIRE cannot buy trust, routing weight, canonical status, or audit exemption.</li>
          <li><span className="text-text">Audit/bond sizing</span> — p = kickback_cap / bond_value, clamped 1–10%; if p exceeds 10%, domain stops listing new experts until bonds recover. No 7-day TWAP, no domain listing.</li>
        </ul>
      </Section>

      <Section title="9. Receipts and accounting">
        <p>
          Every receipt/invoice records: rail, chain, asset; provider/facilitator/bridge used; plan and billing period; gross
          USD, discount, settlement cost, collected USD, net fee; burn USD, WIRE amount, burn tx/instruction; verified-work
          USD; expert/lineage USD; TWAP slot; verification status <code className="font-mono text-meta">unverified</code>{" "}
          until an independent verify cairn exists.
        </p>
        <p className="text-muted">
          Public metrics: gross paid USD by rail and plan; settlement costs; net fees; burn USD, WIRE burned, burn tx count;
          vault balance and runway; expert/lineage payouts; MRR and ARR; bonded supply; verified-work payouts; outside
          verified paid calls; burn vs circulating supply.
        </p>
      </Section>

      <Section title="10. UI/UX">
        <p>
          One payment drawer: preselect best plan from live usage; plan cards for PAYG / Prepay / Monthly / Annual /
          Enterprise with live prices; wallet detection + compact rail chips; one primary CTA; compact disclosure beside the
          action; quote expiry; live settlement states; receipt drawer; credit balance pill; billing portal for recurring
          plans. No fake prices, no hidden fees, no walls of text.
        </p>
      </Section>

      <Section title="11. Constraints and non-claims">
        <ul className="flex list-disc flex-col gap-2 pl-5 text-muted">
          <li>Payment never equals verification, trust, routing weight, or canonical status.</li>
          <li>Every rail and plan carries the mandatory burn slice.</li>
          <li>No exclusive payment provider; keyless, redundant settlement providers.</li>
          <li>Status now: HoloWire live on pump.fun; payment index draft; HoloIO checkout and automated buy-and-burn execution not live yet.</li>
          <li>HoloIO-1 and HoloIO-2 serving is separate from this draft payment economics.</li>
        </ul>
      </Section>
    </>
  );
}
