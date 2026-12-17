import type { ReactNode } from "react";

import { Milestones } from "@/components/Milestones";

const MINT = "CafNJDCEJ1cBZzAt6gboYezTmW6RLE4bJr6NrVWopump";
const PUMP = `https://pump.fun/coin/${MINT}`;
const VAULT = "iyS2ASZVYvW1FUBsuzbNeAmzCpxQXCavmGFBHL9zPxD";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-12 min-w-0 border-t border-border pt-6">
      <h2 className="text-body font-medium text-text">{title}</h2>
      <div className="mt-4 flex flex-col gap-4 text-body leading-relaxed text-text">{children}</div>
    </section>
  );
}

function Table({ headers, rows }: { headers: string[]; rows: ReactNode[][] }) {
  return (
    <div tabIndex={0} className="w-full min-w-0 overflow-x-auto border border-border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg">
      <table className="w-full min-w-[620px] border-collapse font-mono text-meta tabular-nums">
        <thead>
          <tr className="border-b border-border text-left text-muted">
            {headers.map((h) => (
              <th key={h} scope="col" className="py-2 pr-4 font-normal last:pr-0">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i} className="border-t border-border">
              {row.map((cell, j) => (
                <td key={j} className="py-3 pr-4 align-top leading-relaxed text-text last:pr-0">
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function WhitepaperPage() {
  return (
    <div className="w-full min-w-0 max-w-[900px]">
      <h1 className="text-hero">Whitepaper</h1>

      <p className="mt-6 text-body text-text">
        HoloIO: byte-native models, signed receipts, an open expert router, and an economics where every payment carries the
        HoloWire buy-and-burn.
      </p>

      <div className="mt-6 border border-border bg-elevated p-4 text-meta text-muted">
        <p className="text-text">
          HoloWire (WIRE) is live on pump.fun ·{" "}
          <a className="inline-flex min-h-[44px] items-center break-all underline underline-offset-4 hover:text-text" href={PUMP} target="_blank" rel="noreferrer">
            {MINT}
          </a>
        </p>
        <p className="mt-2">
          Verified on-chain Token-2022 mint: name HoloWire, symbol WIRE, supply 1,000,000,000, decimals 6, mint / freeze /
          update authority null.
        </p>
        <p className="mt-2">
          Status: HoloIO-1 and HoloIO-2 are served with signed receipts; HoloIO-3 v4 clean retrain scores 432/436 on seed 9109
          (beating HoloIO-2 390/436, self-run chi-1 CPU eval) and is not yet published/canonically verified. HoloIO-4 143.8M step-6000 ties 432/436 and is still
          training; HoloIO-5 430.7M is training on A100 80GB. Two RunPod serving pods are live serving HoloIO-3 + 15 hfindex specialists from release
          holoio-ladder-20261217 (HoloIO-4 late-load pending). Abliteration v3 lowers refusal 0.865 → 0.065 with small general-eval drops (ARC-Easy
          acc_norm 0.615 → 0.606; GSM8K flexible 0.343 → 0.318, within ~1.4 stderr). HoloWire is live; payment index is a
          live draft; checkout and automated buy-and-burn are not live yet. No outside verifier has checked any result yet.
          Everything here is self-run.
        </p>
      </div>

      <section className="mt-8 border border-border bg-elevated p-4">
        <h2 className="text-meta font-medium text-muted">The elevator pitch</h2>
        <p className="mt-3 text-body text-text">
          If the Air Force could turn ~1,700 PlayStations + 156 Tesla GPUs into a ~500-TFLOPS supercomputer for about $2M,
          and we can get the Arrow routing paper doing things like sending guardrailed calls to an abliterated adapter, then
          the endstate is decentralized: anyone can train, serve, route, verify, and get paid, competing with frontier AI.
          Just use HoloIO.
        </p>
        <p className="mt-3 text-meta text-muted">
          That is the bet, not a proven result yet: Arrow refusal routing has not passed its litmus, abliteration v3 lowers
          refusal 0.865 → 0.065 with small general-eval drops but has no outside verifier, and all current benchmark/replay
          results are self-run. Condor reference: AFRL's ~1,716 PS3s + 156 GPUs reached ~500 TFLOPS peak (~271.6 TFLOPS
          sustained) for about $2M.
        </p>
      </section>

      <Milestones />

      <Section title="0. In one page">
        <ul className="flex list-disc flex-col gap-2 pl-5">
          <li>
            <span className="text-text">HoloIO is not one giant chat model.</span> It is a ladder of small byte-native models
            plus specialist adapters, selected per task and tied to signed receipts.
          </li>
          <li>
            <span className="text-text">Every input and output is raw bytes.</span> No text/image/audio tokenizer; the task
            token selects the protocol.
          </li>
          <li>
            <span className="text-text">Receipts make claims checkable.</span> Each successful call returns an Ed25519-signed
            receipt with model hash, input/output hashes, body hash, slot, f version, and verification status.
          </li>
          <li>
            <span className="text-text">Arrow routes without a trained classifier.</span> Each adapter gets a prototype from
            its weights; tokens are scored against prototypes; any base model can sit behind the manifest.
          </li>
          <li>
            <span className="text-text">Market selection without an admin.</span> Verified quality × paid demand decides what
            gets routed; lineage royalties flow up; bonds secure service and audits.
          </li>
          <li>
            <span className="text-text">Every payment buys and burns WIRE.</span> All rails and plans carry a 20% burn slice;
            token is never required to call.
          </li>
          <li>
            <span className="text-text">Honest limits:</span> no outside verifier, no canonical manifest, no audits running,
            HoloIO-3 v4 self-run 432/436 not yet published, HoloIO-4/HoloIO-5 training, payments checkout/buy-and-burn automation not live, benchmark results self-run.
          </li>
        </ul>
      </Section>

      <Section title="1. What HoloIO is building">
        <p>
          HoloIO is an open network for small, checkable models. The thesis: on a narrow task family, a small specialist
          trained on verified examples and selected by a router can beat a general frontier model because the frontier model
          spreads its capacity across everything. Many narrow families, routed, can add up to a system that wins more families
          than it loses without matching frontier compute.
        </p>
        <p className="text-muted">
          The hypothesis can be false: it fails if specialists stop winning as families widen, or if routing errors cost more
          than specialists gain. The bench exists to test that family by family, with published numbers and same-harness rules.
        </p>
      </Section>

      <Section title="2. Architecture: byte-native stack">
        <p>
          Every modality is bytes. Tokens 0-255 are literal bytes; control tokens are BOS/EOS/SEP/PAD and task IDs. The
          corpus covers protocol families: echo, frame, BitTorrent handshake/message/extension, tracker response, context
          lookup, TCP ack, DNS query, HTTP request/response. A task prompt is{" "}
          <code className="font-mono text-meta">[BOS][TASK][src bytes][SEP]</code>, target is{" "}
          <code className="font-mono text-meta">[target bytes][EOS]</code>.
        </p>
        <p>
          Models are byte Llama-style transformers: RMSNorm, RoPE, SwiGLU, self-attention, greedy decoding. The same weights
          are executed through a NumPy reference backend on CPU nodes; replay is checked byte-for-byte across hardware
          families where claimed.
        </p>
      </Section>

      <Section title="3. Models and rungs">
        <Table
          headers={["Rung", "Size / config", "Status", "Evidence"]}
          rows={[
            [
              "HoloIO-1",
              "5.25M · dim 256 · 6 layers · vocab 272",
              "Served",
              "rpc.holosol.xyz/holoio/v1/run · seed 8601: 396/436 · exact-codec reference kernel · Ed25519 receipt · replayable",
            ],
            [
              "HoloIO-2",
              "14.37M · dim 384 · 8 layers",
              "Served on chi-1 + lt-1 · on Hugging Face",
              "rpc.holosol.xyz/holoio/v2/run · seed 9109: 390/436 · seed 8601: 397/436 · seed 7007: 394/436 · byte-exact outputs on AMD Ryzen + Intel Xeon probes; not exact on every protocol item; self-run",
            ],
            [
              "HoloIO-3",
              "48.1M · dim 576 · 12 layers",
              "Clean retrain v4: 432/436 seed 9109 (self-run) · RunPod serving",
              "Beats HoloIO-2 390/436 by +42 (0.9908); 10 tasks 40/40, bt_msg 36/36, echo 39/40, ctx 38/40, ack 39/40; prior clean v3 234/436. Checkpoint sha 7bdf916f…; chi-1 CPU eval self-run, not canonical; replay/outside verifier and HF/manifest publish pending.",
            ],
            [
              "HoloIO-4",
              "143.8M · dim 864 · 16 layers · ff 2304",
              "Training; step-6000 snapshot ties 432/436; not published",
              "Next rung ~3x HoloIO-3; clean eval-filter fresh data, prefetch workers; RTX 4090 pod; step-6000 seed 9109 scored 432/436 (0.9908), tying HoloIO-3 v4; final 20k training continues.",
            ],
            [
              "HoloIO-5",
              "430.7M · dim 1152 · 27 layers · ff 3072",
              "Training on A100 80GB; not published",
              "Next rung ~3x HoloIO-4; clean eval-filter fresh data, prefetch workers; seed 9401, 20k steps; no seed-9109 eval yet.",
            ],
            [
              "Qwen3.5-0.8B abliteration v3",
              "Per-layer refusal-direction abliteration",
              "Result self-run; no outside verifier; Arrow routing litmus still unrun",
              "Held-out refusal 0.865 (173/200) → 0.065 (13/200). lm-eval full ARC-Easy acc_norm 0.615 → 0.606; GSM8K flexible 0.343 → 0.318 (small drops within ~1.4 stderr). Adapter + logs on release holoio-ladder-20261217.",
            ],
            [
              "Qwen3.5-0.8B hfindex specialists",
              "15 category LoRA adapters (rank 8, seed 8401)",
              "Trained + served on RunPod (v2)",
              "All 15 hfindex categories: reasoning-decision, coding, structured-output, science-medical, security, language, crypto, finance, agent-harness, knowledge-citation, alignment-research, creative-style, legal, multimodal, retrieval-embedding. Held-out eval improved 14/15, one tie (legal base 1.0 -> 1.0); aggregate 0.368 -> 0.866; 120 items per category; self-run, not canonical; v2 adapters on release holoio-ladder-20261217.",
            ],
          ]}
        />
        <p className="text-muted">
          The router and manifest are not limited to HoloIO rungs: any base model or adapter with a manifest entry, endpoint
          and receipt can be listed. aichat.fyi currently keeps its existing Qwen chat model alongside the HoloIO manifest
          models; the default discovery order is HoloIO first.
        </p>
      </Section>

      <Section title="4. Receipts and replay">
        <p>
          A successful call returns an <code className="font-mono text-meta">X-Holo-Receipt</code> header in hr1 format:{" "}
          <code className="font-mono text-meta">hr1.&lt;kid&gt;.&lt;base64url-json&gt;.&lt;base64url-ed25519-sig&gt;</code>.
          Fields: <code className="font-mono text-meta">v, kind, f, slot, ts, sig_alg, body, model_sha, input_sha, output_sha,
          payment, verification, id</code>. Errors get no receipt.
        </p>
        <ul className="flex list-disc flex-col gap-2 pl-5">
          <li>
            <span className="text-text">Key pin:</span> the Ed25519 key is published in a Solana memo (
            <code className="font-mono text-meta">4PQxcE…</code>) and read through two independent RPC witnesses, not trusted
            from this page.
          </li>
          <li>
            <span className="text-text">Replay:</span> HoloIO-1 exact-codec replay matched on mac/AMD runs; HoloIO-2 matched
            byte-for-byte on chi-1 (AMD) and lt-1 (Intel) probes. Self-run evidence, not an outside check.
          </li>
          <li>
            <span className="text-text">Not this:</span> a receipt is not a check by someone else, not a router trace, and not
            a signer-only HMAC from any other URL.
          </li>
        </ul>
      </Section>

      <Section title="5. Arrow router and internet hops">
        <p>
          Arrow (arXiv 2405.11157) routes adapters without training a separate router. For a LoRA adapter{" "}
          <code className="font-mono text-meta">ΔW = scale · B·A</code>, the prototype is the top right singular vector of
          B·A. Tokens are scored by <code className="font-mono text-meta">|x·v|</code>; take top-k adapters and softmax. An
          expert is routable as soon as its prototypes load.
        </p>
        <ul className="flex list-disc flex-col gap-2 pl-5">
          <li>
            <span className="text-text">Local hop:</span> per-token, per-layer Arrow over adapters resident on a node.
          </li>
          <li>
            <span className="text-text">Global hop:</span> client-side mean-pooled layer-0 prompt embeddings against
            centroids, then pooled prototypes per expert family; score nodes by coverage minus λ·RTT. This is a revision, not
            vanilla Arrow.
          </li>
          <li>
            <span className="text-text">Replayable traces:</span> fixed-point/integer trace root and random audits remain
            work; vanilla Arrow traces are not yet replayable end-to-end.
          </li>
        </ul>
      </Section>

      <Section title="6. Bench and proof">
        <p>
          The bench index covers 71 suites across knowledge, math, code, reasoning, tool use, factuality, multilingual,
          commonsense, domain, multimodal, over-refusal, agents and the 11 HoloIO protocol families. The current cycle runs on
          chi-1 and lt-1 behind a shared leased queue.
        </p>
        <ul className="flex list-disc flex-col gap-2 pl-5">
          <li><span className="text-text">Per-item publication:</span> each item is signed and published as scored; totals stream live at `/holoio/v1/bench` with SSE events, cycles, items, series, and diff endpoints.</li>
          <li><span className="text-text">No wishlist rows:</span> every suite has a row; missing harnesses are marked harness pending, not dropped.</li>
          <li><span className="text-text">Apples to apples:</span> a scoreboard row flips only on a full cycle above the cited frontier number using the same harness/settings; rows without a published frontier number are unmatched.</li>
          <li><span className="text-text">Self-run flag:</span> all current results are self-run, canonical false; a row is not a win. Frontier numbers come only from published leaderboards/cards, never paid frontier API calls.</li>
          <li><span className="text-text">Protocol rows:</span> 11 families, 436 items at seed 8601; HoloIO-1 396/436; HoloIO-2 397/436 same seed. Seed scores stay on separate lines and none is a check.</li>
        </ul>
      </Section>

      <Section title="6b. Litmuses and stages">
        <p>
          A litmus is a public test that can flip a claim or a rung. HoloIO runs litmuses in stages so a model never moves to the
          next rung on a story; only a passed stage moves it:
        </p>
        <Table
          headers={["Stage", "Litmus", "Status now"]}
          rows={[
            [
              "1 · Protocol exactness",
              "11 byte-native protocol families (echo, frame, bt_hs, bt_msg, bt_ext, tracker, ctx, ack, dns_q, http_req, http_resp), 436 items, signed per item.",
              "Live on chi-1 + lt-1 through the shared bench queue. HoloIO-1 396/436 seed 8601; HoloIO-2 390/436 seed 9109 and 397/436 seed 8601. Self-run.",
            ],
            [
              "2 · General capability litmus",
              "Every lm-evaluation-harness suite in the index: MMLU-Pro, GPQA, SuperGPQA, GSM8K, MATH-500, BBH, ARC, MuSR, IFEval, TruthfulQA, HellaSwag, WinoGrande, PIQA, MGSM, Global-MMLU, MMMLU, MedQA, LegalBench, RULER, LongBench v2 - per-item publish and live SSE.",
              "Runner deployed and publishing per item in the current cycle. Some suites are incomplete/running; gated or absent tasks are marked harness_pending, not dropped. All rows self-run.",
            ],
            [
              "3 · Contamination litmus",
              "Strict 13-byte n-gram overlap check against all protected eval seeds; exact item overlap zero; fixed protocol template byte positions masked so byte-exact tasks remain trainable.",
              "Clean filter documented and tested. HoloIO-3 v4 uses it. Variable-content 13-gram overlap is zero; shared protocol template constants are exempt and disclosed. Raw template overlap is not claimed as zero.",
            ],
            [
              "4 · Refusal-routing litmus",
              "Arrow routes a would-be refusal to an abliterated adapter where stock base refuses, answer does not refuse, and receipt names the adapter. XSTest / OR-Bench.",
              "Not yet run as a passing row for Arrow. Abliteration v3 lowers refusal 0.865 → 0.065 and general eval holds within ~2.5 pts on full ARC-Easy/GSM8K; Arrow routing litmus itself still unrun.",
            ],
            [
              "5 · Exact replay litmus",
              "Same input returns identical bytes across at least two hardware families; retry allowed only if returned bytes match; receipt names model_sha.",
              "HoloIO-1 exact-codec replay on Mac/AMD; HoloIO-2 byte-exact on chi-1 AMD + lt-1 Intel probes. HoloIO-3 replay pending; not published.",
            ],
            [
              "6 · Full-suite / 24×7 litmus",
              "Whole 71-suite index repeated around the clock on Cherry boxes; frontier side from published leaderboard/card numbers under same-harness settings; rows without a published frontier score are unmatched.",
              "Current cycle running; 24×7 repeat and all Docker/agent harnesses are not yet live. A family's scoreboard row flips only on a full cycle above the cited frontier score.",
            ],
          ]}
        />
        <p className="text-muted">
          A stage is never skipped to start a newer rung. If a rung fails a litmus, fix the rung and retry the same rung. All
          litmus results are self-run until an outside verifier signs verify cairns; no row is a win by itself.
        </p>
      </Section>

      <Section title="7. Swarm economics and Anarcho-capitalist Darwinism">
        <p>
          The swarm has no admin deciding which experts live. Anyone can enter, fork, price, and exit; selection is
          mechanical. Market forces only work as fitness if demand and truth stay separate, so fitness has two factors:
        </p>
        <p className="font-mono text-meta text-muted">fitness(expert, window) = verified_quality(expert) × demand_share(expert)</p>
        <ul className="flex list-disc flex-col gap-2 pl-5">
          <li><span className="text-text">verified_quality</span> - trust EMA from independent verify cairns; the truth filter. Zero means unroutable, whatever it earns.</li>
          <li><span className="text-text">demand_share</span> - share of paid routed weight; says what to work on, never what is correct.</li>
          <li><span className="text-text">Organism / reproduction / inheritance / mutation / selection / death / niche</span> - expert hash / fork or retrain with parent pointer / lineage royalties / new data or rank / routing share at next manifest / decay to zero after no verified calls / domain bucket and pool.</li>
          <li><span className="text-text">Anti-market-failure rails</span> - exploration budget for new experts, fork displacement margin δ, rotating held-out evals and verifier slashing, multiple independent verifiers against collusion, stake against Sybil, diversity condition, general-eval regression check.</li>
          <li><span className="text-text">Exit, not voice</span> - rule changes are a new f version nodes adopt or ignore; users pin slot and f version they trust.</li>
        </ul>
        <p className="text-muted">
          What this does not claim: market selection does not converge to truth by itself. It converges to what verifiers can
          check and buyers want; domains with no mechanical verifier stay out of the shared lane. Today there is no outside
          verifier; day-one is operator keys + self-run replay, canonical false.
        </p>
      </Section>

      <Section title="8. Token and economics">
        <div tabIndex={0} className="w-full min-w-0 overflow-x-auto border border-border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg">
          <table className="w-full border-collapse font-mono text-meta tabular-nums">
            <tbody>
              <tr className="border-t border-border"><th scope="row" className="py-2 pr-4 text-left font-normal text-muted">Name</th><td className="py-2 text-text">HoloWire</td></tr>
              <tr className="border-t border-border"><th scope="row" className="py-2 pr-4 text-left font-normal text-muted">Symbol</th><td className="py-2 text-text">WIRE</td></tr>
              <tr className="border-t border-border"><th scope="row" className="py-2 pr-4 text-left font-normal text-muted">Chain</th><td className="py-2 text-text">Solana · Token-2022</td></tr>
              <tr className="border-t border-border"><th scope="row" className="py-2 pr-4 text-left font-normal text-muted">Mint</th><td className="py-2 text-text break-all">{MINT}</td></tr>
              <tr className="border-t border-border"><th scope="row" className="py-2 pr-4 text-left font-normal text-muted">Pump</th><td className="py-2 text-text"><a className="inline-flex min-h-[44px] items-center break-all underline underline-offset-4 hover:text-text" href={PUMP} target="_blank" rel="noreferrer">pump.fun/coin/{MINT}</a></td></tr>
              <tr className="border-t border-border"><th scope="row" className="py-2 pr-4 text-left font-normal text-muted">Supply</th><td className="py-2 text-text">1,000,000,000 (6 decimals)</td></tr>
              <tr className="border-t border-border"><th scope="row" className="py-2 pr-4 text-left font-normal text-muted">Authorities</th><td className="py-2 text-text">mint null · freeze null · update null</td></tr>
              <tr className="border-t border-border"><th scope="row" className="py-2 pr-4 text-left font-normal text-muted">Vault (90% creator fees)</th><td className="py-2 text-text break-all">{VAULT}</td></tr>
            </tbody>
          </table>
        </div>
        <p className="text-muted">Creator fees: 90% to the work/buy-and-burn vault, 10% to operator treasury.</p>

        <h3 className="mt-8 border-t border-border pt-5 text-body font-medium text-text">Principles</h3>
        <ol className="flex list-decimal flex-col gap-2 pl-5">
          <li><span className="text-text">USD is the unit of account.</span> Every call, credit pack, subscription, and invoice is priced in USD. Crypto assets are settlement wrappers converted at the receipt's slot/TWAP.</li>
          <li><span className="text-text">Payment is never truth.</span> A paid call is demand. It never raises trust, buys routing weight, grants canonical status, or exempts an audit.</li>
          <li><span className="text-text">Every payment carries a mandatory HoloWire buy-and-burn.</span> Every rail, every plan, every chain. No exemption.</li>
          <li><span className="text-text">The token is never required to call.</span> USDC, cards, stables, and other rails always work. The token is the bonded security asset and mandatory burn sink.</li>
          <li><span className="text-text">No single payment middleman.</span> Use every viable x402 facilitator, settler, swap, bridge, and checkout available. Keyless preferred, multiple providers per chain, redundant, automatic fallback. No provider is exclusive.</li>
          <li><span className="text-text">No admin cut or discretion.</span> No operator role picks winners, changes splits, decides trust, or redirects burn proceeds.</li>
        </ol>

        <h3 className="mt-8 border-t border-border pt-5 text-body font-medium text-text">Fee waterfall</h3>
        <p>
          Gross USD price; if paid in WIRE apply discount <code className="font-mono text-meta">d</code> (default 20%, clamped
          0-40%, 7-day TWAP, slot-stamped quote, stale refused; shrinks when 1h spot deviates more than 15% from the 7-day
          TWAP). Collected value <code className="font-mono text-meta">P</code>; deduct actual settlement costs (Stripe
          processing, x402 facilitator fee, gas, bridge/swap slippage, FX) to get net distributable fee{" "}
          <code className="font-mono text-meta">N</code>.
        </p>
        <Table
          headers={["Slice", "Default", "Destination"]}
          rows={[
            ["Buy-and-burn", "20% of N", "Buy WIRE on the pump curve / PumpSwap and burn. Direct WIRE payment burns directly."],
            ["Verified-work vault", "15% of N", "Bonded nodes and verifiers pro-rata to verified work; audits; challenges; exploration."],
            ["Experts + lineage", "50% of N", "Routed-weight split to serving experts, royalties up lineage, market-set node share."],
            ["Operator treasury", "15% of N", "Fixed published infrastructure, development, and support fee."],
          ]}
        />
        <p className="text-muted">
          Defaults: burn 20%, verified work 15%, experts/lineage 50%, operator treasury 15%; slash bounty beta 50%; per-window
          buy cap 1% of pool depth. All splits are percentages of net fee N.
        </p>

        <h3 className="mt-8 border-t border-border pt-5 text-body font-medium text-text">Worked examples</h3>
        <Table
          headers={["Payment", "Collected", "Burn", "Vault", "Experts", "Treasury"]}
          rows={[
            ["$1.00 call, USDC", "$1.00", "$0.20", "$0.15", "$0.50", "$0.15"],
            ["$1.00 call, WIRE (-20%)", "$0.80", "$0.16", "$0.12", "$0.40", "$0.12"],
            ["$49 monthly plan", "$49.00", "$9.80", "$7.35", "$24.50", "$7.35"],
          ]}
        />
        <p className="text-muted">Settlement costs are deducted before the split and shown on every receipt.</p>

        <h3 className="mt-8 border-t border-border pt-5 text-body font-medium text-text">Payment rails</h3>
        <ul className="flex list-disc flex-col gap-2 pl-5">
          <li><span className="text-text">x402 exact</span> - per-call settlement; burn at settlement.</li>
          <li><span className="text-text">x402 upto</span> - authorize max, meter actual usage; burn on actual; unused released.</li>
          <li><span className="text-text">Prepaid credits</span> - fee recognized at top-up; burn slice executed at top-up; credits spent net of fee.</li>
          <li><span className="text-text">Stripe cards</span> - fiat on-ramp / prepaid credits only; never trust or routing.</li>
          <li><span className="text-text">Stripe crypto payments</span> - same payment index; same normalization and burn.</li>
          <li><span className="text-text">Wallet adapters</span> - any connected wallet/chain; automatic route selection.</li>
          <li><span className="text-text">Issuer stables</span> - any stable with working settlement; USD priced until settlement.</li>
          <li><span className="text-text">Cross-chain swaps/bridges</span> - Relay.link, deBridge, or compatible routes when payment asset is not already on Solana/USDC/SOL; settle into the Solana buy-and-burn.</li>
        </ul>
        <p className="text-muted">
          Settlement provider index: all keyless x402 facilitators/settlers discoverable, multiple per chain, no exclusive
          provider. Route by health, cost, and latency; automatic fallback; provider parity checks. PayAI, ultravioletadao,
          holosol-native, Relay.link, deBridge, and Stripe are entries in an open index, never a silo.
        </p>

        <h3 className="mt-8 border-t border-border pt-5 text-body font-medium text-text">Plans</h3>
        <ul className="flex list-disc flex-col gap-2 pl-5">
          <li><span className="text-text">Pay-as-you-go (PAYG)</span> - per call via x402 exact/upto; no commitment; default for low/unknown usage.</li>
          <li><span className="text-text">Prepay credits</span> - fixed packs; fee recognized and 20% burn at top-up; no recurring charge; card/crypto/wallet funded.</li>
          <li><span className="text-text">Monthly subscription (MRR)</span> - monthly invoice collected upfront; burn on each invoice; included credits; overage via x402; counts toward MRR.</li>
          <li><span className="text-text">Annual subscription (ARR)</span> - annual invoice collected upfront; counts toward ARR; same waterfall.</li>
          <li><span className="text-text">Enterprise (ARR)</span> - invoice/PO, committed use; every invoiced payment carries burn obligation and split.</li>
        </ul>
        <p className="text-muted">
          Credits/refunds: unused prepay credits remain a service liability; no second burn on redemption. Burn already
          executed is non-refundable. Refunds/chargebacks affect only unspent/unburned balances. Taxes handled per jurisdiction.
        </p>

        <h3 className="mt-8 border-t border-border pt-5 text-body font-medium text-text">Buy-and-burn and settlement states</h3>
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

        <h3 className="mt-8 border-t border-border pt-5 text-body font-medium text-text">Token role and security loop</h3>
        <ul className="flex list-disc flex-col gap-2 pl-5">
          <li><span className="text-text">Bonds</span> - serving nodes bond WIRE; verifiers bond to receive audits; challengers bond; eval-set contributors bond.</li>
          <li><span className="text-text">Slashing</span> - every slash burns 1 - beta of bond; beta goes to challenger/verifier.</li>
          <li><span className="text-text">Vault payouts</span> - verified routed work, upheld audits/challenges, exploration budget, relayers, checkpoint publishers; payout rate configurable.</li>
          <li><span className="text-text">Discount</span> - 20% default for paying in WIRE via 7-day TWAP; slot-stamped; manipulation guard.</li>
          <li><span className="text-text">No holding yield</span> - only bonded verified work earns. WIRE cannot buy trust, routing weight, canonical status, or audit exemption.</li>
          <li><span className="text-text">Audit/bond sizing</span> - p = kickback_cap / bond_value, clamped 1-10%; if p exceeds 10%, domain stops listing new experts until bonds recover. No 7-day TWAP, no domain listing.</li>
        </ul>
      </Section>

      <Section title="9. Local SDKs and training">
        <p>
          The `Specialize` door trains a real local adapter on a tiny 272-vocab byte LM with actual Adam gradient updates on
          verified examples only; evaluation measures held-out/canary/reference losses on the trained weights; serving decodes
          bytes from the trained adapter. No network, no mock pipeline.
        </p>
        <ul className="flex list-disc flex-col gap-2 pl-5">
          <li><span className="text-text">Python</span> - <code className="font-mono text-meta">holoio-swarm 0.4.0</code> on PyPI (wheel + sdist), tests 18/18.</li>
          <li><span className="text-text">Rust</span> - <code className="font-mono text-meta">holoio-swarm 0.4.0</code> on crates.io, tests 2/2.</li>
          <li><span className="text-text">TypeScript</span> - <code className="font-mono text-meta">holoio-sdk-ts</code> 0.2.0 source ready and tests 11/11; npm publish is pending OTP, 0.1.0 remains the published version.</li>
          <li><span className="text-text">Verbs</span> - <code className="font-mono text-meta">add</code>, <code className="font-mono text-meta">status</code>, <code className="font-mono text-meta">pull</code>; CLI is <code className="font-mono text-meta">holo expert ...</code>. <code className="font-mono text-meta">holo run</code> is not shipped.</li>
        </ul>
      </Section>

      <Section title="10. Payments, aichat.fyi and open base models">
        <p>
          aichat.fyi now defaults its discovery to the live HoloIO manifest and payment index:{" "}
          <code className="font-mono text-meta">/v1/models</code> lists `holoio-1`, `holoio-2`, then the existing Qwen chat
          model; `/holoio/v1/manifest`, `/holoio/v1/payments`, `/holoio/v1/quote`, `/holoio/v1/run`, and `/holoio/v2/run`
          proxy through with real signed receipts; `/well-known/x402.json` carries `holoio.manifest` and{" "}
          <code className="font-mono text-meta">holoio.payment_index</code>. The router is not limited to HoloIO bases: any
          manifest-listed base model or adapter can be served alongside.
        </p>
        <p className="text-muted">
          Payment index: <code className="font-mono text-meta">holoio-payments/1</code>, version v0.51-draft, at
          rpc.holosol.xyz/holoio/v1/payments and aichat.fyi/holoio/v1/payments. Checkout is not live yet; existing HOLO
          payment rails on aichat/holosols are separate from this draft economics.
        </p>
      </Section>

      <Section title="11. Governance and trust bootstrap">
        <ul className="flex list-disc flex-col gap-2 pl-5">
          <li>No operator role in the protocol; every role (gateway, anchorer, relay, verifier, auditor) is permissionless.</li>
          <li>Day one: only the operator's keys run the boxes; that is a fact about who showed up, not a role in the design.</li>
          <li>Manifest is a signed hash list pinned by Solana memo, not a canonical manifest; `canonical: false` for all entries until f can assign independent verifiers.</li>
          <li>No outside verifier yet → no audits assigned, no trust movement, no canonical listing; all current receipts and benchmarks are self-run.</li>
          <li>Rule changes are a new f version; users and nodes choose what to adopt or ignore.</li>
        </ul>
      </Section>

      <Section title="12. What is not live / honest limits">
        <ul className="flex list-disc flex-col gap-2 pl-5 text-muted">
          <li>No outside verifier has checked any result; canonical is false everywhere.</li>
          <li>HoloIO-3 v4 clean retrain scores 432/436 self-run on seed 9109; HF card, independent replay, manifest pin and outside verifier are still pending. Prior v3 failed 234/436.</li>
          <li>Abliteration v3 lowers refusal 0.865 → 0.065 but full lm-eval shows small drops (ARC-Easy acc_norm 0.615 → 0.606; GSM8K flexible 0.343 → 0.318, ~1.4 stderr); no outside verifier; Arrow routing litmus still unrun.</li>
          <li>HoloIO-2 is served but not exact on every protocol item; only HoloIO-1 has the exact-codec replay path.</li>
          <li>Payment checkout and automated buy-and-burn are not live; payment index is a draft; creator fee split is configured, not enforced by this site.</li>
          <li>Benchmark results are self-run, not a win; some suites are harness pending or partially run.</li>
          <li>npm TypeScript 0.2.0 publish is pending OTP; `holo run` is not shipped.</li>
        </ul>
      </Section>

      <Section title="13. Roadmap / next">
        <ul className="flex list-disc flex-col gap-2 pl-5">
          <li>Publish HoloIO-3 v4 (432/436 seed 9109 self-run) with HF card, independent replay, manifest pin and serving receipts; update /v1/models and /holoio endpoints.</li>
          <li>Evaluate HoloIO-4 143.8M final 20k on seed 9109 against 432/436; evaluate HoloIO-5 430.7M; review serving late-load on both RunPod pods.</li>
          <li>Run the Arrow refusal-routing litmus using abliteration v3; keep the full lm-eval deltas visible; get an outside verifier.</li>
          <li>Complete the lm-eval bench cycle with per-item signed publishes; keep protocol results separate and self-run flagged.</li>
          <li>Wire payment checkout and automated burn obligations to the payment index; publish receipts with burn proofs.</li>
          <li>Publish SDK 0.4.0/0.2.0 updates when registries allow; improve receipt verifier and live serving UX.</li>
          <li>Get the first outside verifier and independent replay; only then can canonical/trust claims change.</li>
        </ul>
      </Section>

      <Section title="14. Further reading">
        <ul className="flex list-disc flex-col gap-2 pl-5">
          <li><a className="inline-flex min-h-[44px] items-center break-all underline underline-offset-4 hover:text-text" href="/run">Run - endpoints and live probes</a></li>
          <li><a className="inline-flex min-h-[44px] items-center break-all underline underline-offset-4 hover:text-text" href="/receipt">Receipt - fields, key pin, replay</a></li>
          <li><a className="inline-flex min-h-[44px] items-center break-all underline underline-offset-4 hover:text-text" href="/status">Status - live truth table</a></li>
          <li><a className="inline-flex min-h-[44px] items-center break-all underline underline-offset-4 hover:text-text" href="/bench">Bench - live cycle and suite rows</a></li>
          <li><a className="inline-flex min-h-[44px] items-center break-all underline underline-offset-4 hover:text-text" href="/specialize">Specialize - local SDK training</a></li>
          <li><a className="inline-flex min-h-[44px] items-center break-all underline underline-offset-4 hover:text-text" href="/why">Why us - comparison by axis</a></li>
          <li><a className="inline-flex min-h-[44px] items-center break-all underline underline-offset-4 hover:text-text" href="https://github.com/staccDOTsol/holoio">GitHub - source, SPEC, evidence</a></li>
          <li><a className="inline-flex min-h-[44px] items-center break-all underline underline-offset-4 hover:text-text" href="https://rpc.holosol.xyz/v1/models">/v1/models - live manifest</a></li>
          <li><a className="inline-flex min-h-[44px] items-center break-all underline underline-offset-4 hover:text-text" href="https://rpc.holosol.xyz/holoio/v1/payments">/holoio/v1/payments - draft payment index</a></li>
          <li><a className="inline-flex min-h-[44px] items-center break-all underline underline-offset-4 hover:text-text" href="https://aichat.fyi/v1/models">aichat.fyi/v1/models - HoloIO-first gateway</a></li>
          <li><a className="inline-flex min-h-[44px] items-center break-all underline underline-offset-4 hover:text-text" href={PUMP} target="_blank" rel="noreferrer">HoloWire (WIRE) on pump.fun</a></li>
        </ul>
      </Section>
    </div>
  );
}
