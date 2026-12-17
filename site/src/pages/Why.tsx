const CHAIN_TABLE: string[][] = [
  ["Brok, weights.sol", "yes", "no", "no"],
  ["Forever Magnet", "the index and the pieces", "no", "no"],
  ["Dauntless", "24 GB claimed raw; 1.56 TB is a torrent", "a 264K net in sBPF, claimed", "a GPU node they run, claimed receipt, no slash"],
  ["Neuron", "the 260K demo", "claimed, not fraud-proven", "no, the mint gates nothing"],
  ["HoloIO now", "no, two HF repos and memo hashes", "no", "no. HoloIO-1 receipt, no bond"],
  ["HoloIO endgame", "hash only, on purpose", "no, on purpose", "designed, not built"],
];

const AXES = [
  "Brok",
  "weights.sol",
  "Forever Magnet",
  "Dauntless",
  "Neuron",
  "HoloIO now",
  "HoloIO endgame",
];

const COMPARISON_ROWS: string[][] = [
  [
    "Where weights live",
    "Bitcoin inscriptions, 15.7M (3p)",
    "Solana via IQ Code-In. nubs, Dec 16 night: LFM2-VL, MusicGen, and uncensored Qwen 3.5 2B going up. Last file still uploading when he posted",
    "Solana torrent archive. SHA-256 of the file, piece hashes, web seeds. The site is the index",
    "Claims 24.23 GB raw in 5.87M txs (Qwen4-35B Q4 and RealVisXL). nubs: about 23 GB, 30 SOL, cold pull 6h 14m. Both sides: the 1.56 TB Kimi is a torrent plus a Merkle root, not the bytes",
    "Solana plus their rollup. 260K demo on Solana",
    "HF. HoloIO-1 5.25M, HoloIO-2 14.37M. Hashes in Solana memos",
    "Off-chain, content-addressed. Hash, lineage, and trust in a Solana-anchored manifest",
  ],
  [
    "Where inference runs",
    "Your browser",
    "Your browser, after the fetch. Wifi off and it keeps going. He copy-pasted between the three models. No router",
    "Nowhere. It stores the file",
    "Local llama.cpp after a pull. Browser cannot hold the 21 GB. Optional GPU node they operate",
    "Forward pass in rollup txs, claimed. Characters on their servers (Modzy)",
    "`rpc.holosol.xyz/holoio/v1/run`, HoloIO-1 only. Macs and AMD",
    "Any staked node, GPU speed",
  ],
  [
    "Answer tied to a model",
    "no",
    "no. The hash checks the file",
    "no. SHA-256 checks the file",
    "File hash checks the GGUF. Ed25519 receipt claimed only on their GPU node",
    "Block replay, claimed",
    "HoloIO-1 only. `hr1`, memo `4PQxcE…`, two RPC witnesses. 320/320 mac, 600/600 AMD, 320/320 mac2 after one retry. Errors get nothing",
    "Receipt: slot, manifest, `f`, seed, trace root. Replayable",
  ],
  [
    "Execution verified",
    "n/a",
    "n/a",
    "n/a",
    "n/a for the local file. The GPU node is their signature",
    "Key plus a signed claim, not execution (TrakorAI)",
    "none. Bench cycle `20261217T040000Z` is `self_run`",
    "VRF audits, open challenge, slash at least the bribe divided by `p`",
  ],
  [
    "Disputes",
    "none",
    "none",
    "none",
    "none seen",
    '"early"',
    "sim only",
    "Retract within W, k verifiers, slash",
  ],
  [
    "Bootstrap trust",
    "the inscription",
    "the tx",
    "the file hash in a tx",
    "a frozen ManifestPDA, their claim. Their program upgrade key is still live, their claim",
    "genesis plus Solana checkpoints",
    "two Solana memos. A hash list, not a canonical manifest",
    "Anchored manifest every M windows",
  ],
  [
    "Operators",
    "none",
    "none. nubs: anyone may inscribe",
    "none for storage. IQ runs the gateway",
    "They add models. They run the GPU node",
    "observers replay",
    "none by design. Only these keys post. Bench runners on chi-1 and lt-1",
    "Paid servers and staked verifiers, both slashable",
  ],
  [
    "Upgrade control",
    "immutable",
    "IQ program `9KLLch…iQLabs` is upgradeable. Dauntless claims slot 447223071 bricked it until a hotfix",
    "same program",
    "Their authority still active. They say each ManifestPDA is frozen",
    "live upgrade authority (Modzy)",
    "`f` v1 on paper. The only servers can change what they serve",
    "no admin. New `f` at a slot. Client fork",
  ],
  [
    "Models",
    "1",
    "LFM2 350M, Qwen 0.8B, Qwen 3.5 2B, LFM2-VL, MusicGen, image, voice. Same tab, not routed",
    "not a model",
    "Qwen4-35B and RealVisXL claimed on chain. Kimi by torrent",
    "212K, 260K, 362M claimed. Larger ones in test",
    "2 published. `/v1/models` lists holoio-1, canonical false. HoloIO-2 not served",
    "Open expert market, Arrow-routed",
  ],
  [
    "Learning",
    "static",
    "static",
    "static",
    "static",
    "static",
    "offline. SDK `add` / `status` / `pull` is a local mock. It does not train or serve",
    "Forks and retrains on verified results only",
  ],
  [
    "Coin",
    "none",
    "none technical",
    "none",
    "`$DAUNTLESS`. A promo post says holding 1 unlocks browser chat. Their own post sells the GPU node as optional",
    "pump.fun mint, gates nothing",
    "not minted",
    "HOLOIO. Bond, work vault, x402 discount. Off until an outside verifier and a 7-day TWAP",
  ],
  [
    "Fitness",
    "token",
    '"no phone number." Free in the post',
    "free",
    "token for the hosted chat, their promo",
    "token plus agent wallets",
    "x402 live. 0 outside buyers",
    "Verified quality times demand. USDC is the demand. The coin pays checked work",
  ],
  [
    "Privacy",
    "local",
    "local, his claim",
    "n/a",
    "local if you run the GGUF. The GPU node sees the prompt",
    "public on chain",
    "prompts not on the receipt. Hashes are",
    "Prompts off chain. Hashes on the receipt",
  ],
  [
    "Speed",
    "device",
    "device",
    "n/a",
    "cold pull of the 21 GB measured at 6h 14m, their log. Warm HTTP is seconds, and that is a cache",
    "chain-bound",
    "HoloIO-1, Vulkan, 109 req/s, 5.25M. This cycle's protocol items are about 13 ms end to end",
    "GPU. Overhead is the audit term, not the decode",
  ],
  [
    "Outside users",
    "n/a",
    "the site is up. No verified callers",
    "the archive is up",
    "a token crowd, size not counted here",
    "about 300 followers with the mint. Repo had 0 stars",
    "0 outside verified paid calls",
    "Paying callers whose results an outside key verifies",
  ],
];

export function WhyPage() {
  return (
    <>
      <h1 className="text-hero">Why us</h1>

      <section className="mt-8">
        <div
          role="region"
          aria-label="Chain, math, and GPU comparison"
          tabIndex={0}
          className="overflow-x-auto border-y border-border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
        >
          <table className="data-table wrap-cells border-collapse font-mono text-meta tabular-nums">
            <caption className="sr-only">File on a chain, math in public txs, GPU plus a slashable bond</caption>
            <thead>
              <tr>
                <th scope="col" className="font-medium text-muted">
                  <span className="sr-only">Model</span>
                </th>
                <th scope="col" className="font-medium text-muted">File on a chain</th>
                <th scope="col" className="font-medium text-muted">Math in public txs</th>
                <th scope="col" className="font-medium text-muted">GPU plus a slashable bond</th>
              </tr>
            </thead>
            <tbody>
              {CHAIN_TABLE.map((row) => (
                <tr key={row[0]}>
                  {row.map((cell, index) => (
                    <td key={index} className={index === 0 ? "min-w-[140px] text-text" : "min-w-[170px] text-muted"}>
                      {cell}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="mt-12">
        <div
          role="region"
          aria-label="Detailed comparison by axis"
          tabIndex={0}
          className="overflow-x-auto border-y border-border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg"
        >
          <table className="data-table wrap-cells border-collapse font-mono text-meta tabular-nums">
            <caption className="sr-only">Comparison by axis</caption>
            <thead>
              <tr>
                <th scope="col" className="min-w-[120px] font-medium text-muted">Axis</th>
                {AXES.map((axis) => (
                  <th key={axis} scope="col" className="min-w-[150px] font-medium text-muted">
                    {axis}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {COMPARISON_ROWS.map((row) => (
                <tr key={row[0]}>
                  {row.map((cell, index) => (
                    <td key={index} className={index === 0 ? "min-w-[120px] text-text" : "min-w-[150px] text-muted"}>
                      {cell}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <p className="mt-8 text-body text-text">
        Same seed, self-run, not a row in their table. Seed 8601: HoloIO-1 396/436, HoloIO-2 397/436. Seed 9109: HoloIO-2
        390/436. Seed 7007: HoloIO-2 394/436. Different seeds are not a comparison.
      </p>

      <section className="mt-12 flex flex-col gap-3 text-body">
        <p className="text-text">
          <strong className="font-medium">Now.</strong> One URL returns a receipt a stranger can replay, and only for
          HoloIO-1. The bench is running, 11 of 71 suites, 436 items, both boxes heartbeating, and it is not a check. The
          coin does not exist. No outside verifier, so nothing retrains.
        </p>
        <p className="text-text">
          <strong className="font-medium">Endgame.</strong> The weights stay off chain. The chain holds the hash, the
          order, and the bond. A node serves at GPU speed. A random verifier, not the server and not the expert's owner,
          replays a sample and can slash. An answer that fails is marked failed even if it was paid for. That column is
          the design. None of the bond, the audit, or the router is live.
        </p>
      </section>
    </>
  );
}
