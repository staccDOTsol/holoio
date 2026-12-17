import { useEffect, useState, type ReactNode } from "react";

import { Milestones } from "@/components/Milestones";
import { Badge } from "@/components/ui/badge";
import { fetchBenchCycle, fetchModelsPayload, fetchMoney, fetchEarnings, normalizeModelsStatus, type ModelsStatusInfo, type MoneyInfo, type EarningsInfo } from "@/lib/api";
import { RECORDED_BURNS } from "@/lib/burnRecorded";
import { cycleStatusLabel, runnerAgeSeconds, type BenchCycle } from "@/lib/bench";

type StatusRow = {
  label: string;
  value: ReactNode;
};

const FALLBACK_MODELS = "On. Listed models: holoio-1, holoio-2.";

function fmtInt(value: number): string {
  return Math.round(value).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}
function fmtDec(value: number, digits: number): string {
  return value.toFixed(digits).replace(/\B(?=(\d{3})+(?!\d))(?=.*\.)/g, ",");
}
function fmtUsd(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return "n/a";
  const n = Number(value);
  if (Math.abs(n) >= 1) return "$" + fmtDec(n, 2);
  return "$" + n.toPrecision(3);
}

function modelsLabel(info: ModelsStatusInfo | null): string {
  if (!info) return FALLBACK_MODELS;
  const parts = ["On."];
  if (info.slot !== null) parts.push(`Slot ${info.slot}.`);
  if (info.ids.length > 0) parts.push(`Lists ${info.ids.join(" + ")}.`);
  if (info.canonicalFalse) parts.push("Canonical false.");
  return parts.join(" ");
}

export function StatusPage() {
  const [modelsInfo, setModelsInfo] = useState<ModelsStatusInfo | null>(null);
  const [benchCycle, setBenchCycle] = useState<BenchCycle | null>(null);
  const [money, setMoney] = useState<MoneyInfo | null>(null);
  const [earnings, setEarnings] = useState<EarningsInfo | null>(null);

  useEffect(() => {
    let active = true;
    fetchModelsPayload().then((payload) => {
      if (active) setModelsInfo(normalizeModelsStatus(payload));
    });
    fetchBenchCycle().then((result) => {
      if (active) setBenchCycle(result.state === "ok" ? result.data : null);
    });
    fetchMoney().then((info) => {
      if (active) setMoney(info);
    });
    fetchEarnings().then((info) => {
      if (active) setEarnings(info);
    });
    return () => {
      active = false;
    };
  }, []);

  const benchText = benchCycle
    ? (() => {
        const nowSec = Math.floor(Date.now() / 1000);
        const parts = [benchCycle.cycleId ? `${benchCycle.cycleId}.` : "", `${cycleStatusLabel(benchCycle.status)}.`];
        if (benchCycle.runners.length > 0) {
          const heartbeats = benchCycle.runners
            .map((runner) => {
              const age = runnerAgeSeconds(runner, nowSec);
              return age === null ? runner.box : `${runner.box} ${age}s`;
            })
            .join(", ");
          if (heartbeats) parts.push(`${heartbeats}.`);
        }
        parts.push("Self-run.");
        return parts.filter(Boolean).join(" ");
      })()
    : null;

  const rows: StatusRow[] = [
    {
      label: "HoloIO-1 served",
      value: (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Badge tone="ok">On</Badge>
          <span className="text-muted">HoloIO-1 on rpc.holosol.xyz/holoio/v1/run.</span>
        </div>
      ),
    },
    {
      label: "Receipt on success",
      value: (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Badge tone="ok">On</Badge>
          <span className="text-muted">Ed25519 on both served endpoints. Not a check.</span>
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
          <Badge tone="ok">Served</Badge>
          <span className="text-muted">Served at /holoio/v2/run. Not exact. Self-run.</span>
        </div>
      ),
    },
    {
      label: "/v1/models",
      value: <span className="text-muted">{modelsLabel(modelsInfo)}</span>,
    },
    {
      label: "Bench",
      value: benchText ? <span className="text-muted">{benchText}</span> : <Badge tone="neutral">Not yet</Badge>,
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
      value: (
        <div className="flex flex-col items-end gap-1">
          <Badge tone="neutral">Not yet</Badge>
          <span className="text-meta text-muted">Stripe checkout live on holosol.xyz; paid traffic not yet.</span>
        </div>
      ),
    },
    {
      label: "Payments",
      value: (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Badge tone="ok">Live</Badge>
          <span className="text-muted">Index + ledger at /holoio/v1/payments. Stripe checkout at holosol.xyz. Burn crank live.</span>
        </div>
      ),
    },
    {
      label: "Coin",
      value: (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Badge tone="ok">Live</Badge>
          <a
            href="https://pump.fun/coin/CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump"
            target="_blank"
            rel="noreferrer"
            className="inline-flex min-h-[44px] items-center text-muted underline-offset-4 hover:text-text hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
          >
            HoloWire (WIRE) · CafNJD…pump
          </a>
        </div>
      ),
    },
    {
      label: "aichat.fyi",
      value: <span className="text-muted">Lists HoloIO manifest models + payment index.</span>,
    },
  ];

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

      <section aria-label="HoloWire money" className="mt-8 border-y border-border py-6">
        <h2 className="text-meta font-medium text-muted">HoloWire money - follows the fees</h2>
        <p className="mt-1 max-w-3xl text-meta text-muted">
          Live supply, PumpSwap market, vault and payment ledger. Crank buys WIRE via Jupiter (Pump.fun Amm / PumpSwap) and burns it with Token-2022. Self-run, not canonical.
        </p>
        {money ? (
          <div className="mt-4 overflow-x-auto">
          <table className="status-table border-collapse font-mono text-meta tabular-nums">
            <caption className="sr-only">HoloWire money stats</caption>
            <tbody>
              <tr><th scope="row" className="font-normal text-text">Price</th><td className="text-muted">{fmtUsd(money.market?.price_usd)} {money.market?.dex ? `(${money.market.dex})` : ""}</td></tr>
              <tr className="border-t border-border"><th scope="row" className="font-normal text-text">Market cap</th><td className="text-muted">{fmtUsd(money.market?.market_cap_usd)}</td></tr>
              <tr className="border-t border-border"><th scope="row" className="font-normal text-text">Liquidity</th><td className="text-muted">{fmtUsd(money.market?.liquidity_usd)}</td></tr>
              <tr className="border-t border-border"><th scope="row" className="font-normal text-text">Supply</th><td className="text-muted">{money.supply ? fmtDec(money.supply.wire, 2) + " WIRE" : "n/a"}</td></tr>
              <tr className="border-t border-border"><th scope="row" className="font-normal text-text">Burned from 1B</th><td className="text-muted">{money.supply ? fmtDec(money.supply.burned_from_initial_wire, 2) + " WIRE" : "n/a"}</td></tr>
              <tr className="border-t border-border"><th scope="row" className="font-normal text-text">Vault</th><td className="text-muted">{money.vault && money.vault.sol !== null ? fmtDec(money.vault.sol, 4) + " SOL (" + fmtUsd(money.vault.usd) + ")" : "n/a"}</td></tr>
              <tr className="border-t border-border"><th scope="row" className="font-normal text-text">Ledger</th><td className="text-muted">{money.ledger ? `${money.ledger.obligations} obligations, ${fmtUsd(money.ledger.pending_burn_usd)} pending burn, ${fmtUsd(money.ledger.burned_verified_usd)} verified burned` : "n/a"}</td></tr>
              <tr className="border-t border-border"><th scope="row" className="font-normal text-text">Checkout</th><td className="text-muted">Stripe live at holosol.xyz/api/stripe/checkout ({money.checkout?.stripe_packs?.join(", ") || "packs"})</td></tr>
            </tbody>
          </table>
          </div>
        ) : (
          <p className="mt-3 text-meta text-muted">Money feed pending /api/holoio/token.</p>
        )}
        {RECORDED_BURNS.length > 0 ? (
          <div className="mt-6 overflow-x-auto">
            <h3 className="text-meta font-medium text-muted">Recorded buy-and-burn executions</h3>
            <table className="data-table mt-2 border-collapse font-mono text-meta tabular-nums">
              <caption className="sr-only">Recorded buy-and-burn executions</caption>
              <thead>
                <tr>
                  <th scope="col" className="text-left font-medium text-muted">Time UTC</th>
                  <th scope="col" className="text-left font-medium text-muted">SOL in</th>
                  <th scope="col" className="text-left font-medium text-muted">WIRE burned</th>
                  <th scope="col" className="text-left font-medium text-muted">USD</th>
                  <th scope="col" className="text-left font-medium text-muted">Buy tx</th>
                  <th scope="col" className="text-left font-medium text-muted">Burn tx</th>
                </tr>
              </thead>
              <tbody>
                {RECORDED_BURNS.map((burn) => (
                  <tr key={burn.burn_tx} className="border-t border-border">
                    <td className="text-muted">{new Date((burn.ts ?? 0) * 1000).toISOString().replace(".000Z", "Z")}</td>
                    <td className="text-muted">{burn.amount_sol}</td>
                    <td className="text-text">{fmtDec(burn.burned_wire ?? 0, 2)}</td>
                    <td className="text-muted">{fmtUsd(burn.burned_usd)}</td>
                    <td><a className="inline-flex min-h-[44px] items-center text-muted underline underline-offset-4 hover:text-text" href={`https://solscan.io/tx/${burn.buy_tx}`} target="_blank" rel="noreferrer">{String(burn.buy_tx).slice(0, 8)}...</a></td>
                    <td><a className="inline-flex min-h-[44px] items-center text-muted underline underline-offset-4 hover:text-text" href={`https://solscan.io/tx/${burn.burn_tx}`} target="_blank" rel="noreferrer">{String(burn.burn_tx).slice(0, 8)}...</a></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </section>

      <section aria-label="HoloIO earnings and work" className="mt-8 border-y border-border py-6">
        <h2 className="text-meta font-medium text-muted">Earnings and work by operator, node and model</h2>
        <p className="mt-1 max-w-3xl text-meta text-muted">
          Real payment ledger plus self-run bench work. Paid calls attribute to the serving node and model; free chat and free helpers earn nothing.
        </p>
        {earnings ? (
          <>
            <p className="mt-3 font-mono text-meta tabular-nums text-text">
              Paid obligations {earnings.ledger?.paid_obligations ?? 0} of {earnings.ledger?.obligations ?? 0} - paid USD {fmtUsd(earnings.ledger?.paid_usd)} - pending burn {fmtUsd(earnings.ledger?.pending_burn_usd)} - verified burn {fmtUsd(earnings.ledger?.burned_verified_usd)} - bench {earnings.bench?.items_scored !== null && earnings.bench?.items_scored !== undefined ? fmtInt(earnings.bench.items_scored) : "n/a"} items scored, {earnings.bench?.suites_done ?? "n/a"}/{earnings.bench?.total_suites ?? "n/a"} suites.
            </p>
            <div className="mt-4 overflow-x-auto" role="region" aria-label="Earnings by operator and node" tabIndex={0}>
              <table className="data-table border-collapse font-mono text-meta tabular-nums">
                <caption className="sr-only">By operator and node</caption>
                <thead>
                  <tr>
                    <th scope="col" className="text-left font-medium text-muted">Operator</th>
                    <th scope="col" className="text-left font-medium text-muted">Node</th>
                    <th scope="col" className="text-left font-medium text-muted">Region</th>
                    <th scope="col" className="text-left font-medium text-muted">Role</th>
                    <th scope="col" className="text-left font-medium text-muted">Models</th>
                    <th scope="col" className="text-left font-medium text-muted">Status</th>
                    <th scope="col" className="text-left font-medium text-muted">Paid calls</th>
                    <th scope="col" className="text-left font-medium text-muted">Paid USD</th>
                    <th scope="col" className="text-left font-medium text-muted">Work pool</th>
                    <th scope="col" className="text-left font-medium text-muted">Lineage pool</th>
                  </tr>
                </thead>
                <tbody>
                  {earnings.nodes.map((n) => (
                    <tr key={n.node} className="border-t border-border">
                      <td className="text-text">{n.operator}</td>
                      <td className="text-text">{n.node}</td>
                      <td className="text-muted">{n.region}</td>
                      <td className="text-muted">{n.role}</td>
                      <td className="text-muted">{n.models.join(", ")}</td>
                      <td className="text-muted">{n.status}</td>
                      <td className="text-muted">{n.paid_calls}</td>
                      <td className="text-muted">{fmtUsd(n.paid_usd ?? 0)}</td>
                      <td className="text-muted">{fmtUsd(n.earned_verified_usd)}</td>
                      <td className="text-muted">{fmtUsd(n.experts_usd ?? 0)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="mt-6 overflow-x-auto" role="region" aria-label="Earnings by model" tabIndex={0}>
              <table className="data-table border-collapse font-mono text-meta tabular-nums">
                <caption className="sr-only">By model</caption>
                <thead>
                  <tr>
                    <th scope="col" className="text-left font-medium text-muted">Model</th>
                    <th scope="col" className="text-left font-medium text-muted">Domain</th>
                    <th scope="col" className="text-left font-medium text-muted">Nodes</th>
                    <th scope="col" className="text-left font-medium text-muted">Status</th>
                    <th scope="col" className="text-left font-medium text-muted">Paid calls</th>
                    <th scope="col" className="text-left font-medium text-muted">Paid USD</th>
                    <th scope="col" className="text-left font-medium text-muted">Work pool</th>
                    <th scope="col" className="text-left font-medium text-muted">Lineage pool</th>
                    <th scope="col" className="text-left font-medium text-muted">Work / evidence</th>
                  </tr>
                </thead>
                <tbody>
                  {earnings.models.map((m) => (
                    <tr key={m.id} className="border-t border-border">
                      <td className="text-text">{m.id}</td>
                      <td className="text-muted">{m.domain}</td>
                      <td className="text-muted">{m.nodes.join(", ")}</td>
                      <td className="text-muted">{m.status}</td>
                      <td className="text-muted">{m.paid_calls}</td>
                      <td className="text-muted">{fmtUsd(m.paid_usd ?? 0)}</td>
                      <td className="text-muted">{fmtUsd(m.earned_verified_usd)}</td>
                      <td className="text-muted">{fmtUsd(m.experts_usd ?? 0)}</td>
                      <td className="text-muted">{m.work}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {earnings.note ? <p className="mt-3 text-meta text-muted">{earnings.note}</p> : null}
          </>
        ) : (
          <p className="mt-3 text-meta text-muted">Earnings feed pending /api/holoio/earnings.</p>
        )}
      </section>

      <div
        role="region"
        aria-label="HoloIO-2 seeds"
        tabIndex={0}
        className="mt-8 overflow-x-auto border-y border-border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
      >
        <table className="data-table wrap-cells border-collapse font-mono text-meta tabular-nums">
          <caption className="sr-only">HoloIO-2 seeds</caption>
          <thead>
            <tr>
              <th scope="col" className="font-medium text-muted">
                Seed
              </th>
              <th scope="col" className="font-medium text-muted">
                Score
              </th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td className="text-text">7007</td>
              <td className="whitespace-normal text-text">394/436</td>
            </tr>
            <tr>
              <td className="text-text">8601</td>
              <td className="whitespace-normal text-text">397/436, beside HoloIO-1 396/436, self-run</td>
            </tr>
            <tr>
              <td className="text-text">9109</td>
              <td className="whitespace-normal text-text">390/436</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p className="mt-3 text-meta text-muted">None of these seeds is a check.</p>

      <p className="mt-4 text-meta text-muted">
        a stale manifest slot returns 409. Memo 2XQFMZ7b… is a hash list, not a manifest.
      </p>

      <Milestones />
    </>
  );
}
