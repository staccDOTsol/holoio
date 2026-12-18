# holoio.app site rules (reviewer, Dec 17 2026)

Nothing live moves. A model is served only when the replay is byte-exact. The bench page exists in the spec and stays out of the nav until a cycle has finished.

## Invariants

| # | Rule |
|---|---|
| 1 | Primary actions are only Run and Specialize. One primary per view. |
| 2 | A sentence is true of `rpc.holosol.xyz/holoio/v1/run` today, or it is labeled Not yet. |
| 3 | That URL is the only receipt. Any other header is a stub or an HMAC only its signer can check. Both are no receipt. |
| 4 | A successful HoloIO-1 call returns an Ed25519 `hr1` receipt: model hash, input hash, output hash, body hash, finalized slot. Errors return no receipt. |
| 5 | The signing key is memo `4PQxcE…`, read through two RPC witnesses. The page does not hold a copy. The two witnesses cannot both be the box being checked. |
| 6 | Replay of returned bytes: 320/320 mac, 600/600 AMD, 320/320 mac2 after one retry. The retry stays in the same line. |
| 7 | A receipt is not a check. A check is a verifier `f` assigned. Until an outside key does that, nothing retrains and no trust moves. |
| 8 | A model is on the receipt URL only if returned bytes match on two hardware families. Anything else stays off, including HoloIO-2. `aichat.fyi` is a different model until it passes the same replay. Do not link it from Run or Receipt. |
| 9 | HoloIO-2 is on Hugging Face, not served, not exact. 394/436 on seed 7007. |
| 10 | `/v1/models` lists holoio-1, canonical false. Memo `2XQFMZ7b…` is a hash list, not a manifest. A stale slot returns 409. |
| 11 | No paid traffic, no listing, no earnings. The coin is Not yet, and not above the fold. |
| 12 | Commands are real binaries, or the block says Not shipped. |
| 13 | No competitor, no Condor, no frontier line, no parameter-count comparison on Home, Run, or Specialize, until an outside verifier has scored a named family. |
| 14 | Bench is not in the nav until `rpc.holosol.xyz/holoio/v1/bench` returns a finished cycle. A cycle is self-run. It is not a win. |
| 15 | A bench row has four numbers on our side: score, USD per item, tokens in and out, time to done (p50 and p95). The other side is a cited published number, or the cell says unmatched. A different harness or shot count is written on the row. No row is styled as a win. |
| 16 | Not on the site: RunPod, HoloIO-3, hfindex, fleets, Cherry, a router that picks, a refusal test, the benchmark wishlist. |
| 17 | Do not say the gates passed. Every pass so far is self-run. |
| 18 | No emoji. No purple, violet, magenta, yellow, gold, or acid lime. No gradient, glow, or glass. |

## Design

Near-black. One cool accent. The bluntness is in the sentences.

| Token | Value |
|---|---|
| Background | `#0a0a0b` |
| Elevated | `#121214` |
| Subtle | `#1a1a1e` |
| Text | `#f4f4f5` |
| Muted | `#a1a1aa` |
| Faint | `#71717a` |
| Border | text at 12% |
| Accent | `#c8ccd4`. Primary button is near-white, ink label. |
| Status | green, amber, red on the badge only |

One system-ui family. Body 400, titles 500 to 600, hero tracking `-0.03em`. Mono only in command blocks, hashes, and tables. Three sizes: hero, body, meta. Body line-height 1.5.

Column about 68 characters. Targets at least 44px. Space scale 4, 8, 12, 16, 24, 32, 48, 64. Motion is opacity and transform, open 250ms, close 150ms. Reduced motion is instant.

Run is filled. Specialize is a ghost. Nav is text: Run, Specialize, Receipt, Status. Bench joins the nav only after invariant 14.

## Pages

**Home**

```
Holo

Run it. Specialize it.
HoloIO-1 returns a receipt. You can rerun the answer. The key is on Solana.

[ Run ]    Specialize

A receipt is not a check.
```

**Run**

```
Run a node

One machine. It serves HoloIO-1.
The URL that returns a receipt is rpc.holosol.xyz/holoio/v1/run.
Other paths send a clock or an HMAC only the signer can check. Ignore them.

$ holo run
Not shipped

You get
  a process that answers
  a receipt on success
  nothing on error

You do not get
  paid calls
  a listing
  a check

The signing key is that node's memo.
This page does not hold a copy.
Two RPC witnesses have to agree, and they cannot both be the box being checked.
```

Dim line: Mac or AMD. The model is small. 109 requests a second on Vulkan.

**Specialize**

```
Specialize

Examples in. An expert out. The base does not change.

$ holo expert add ./data.jsonl --base <hash> --domain <name>
$ holo expert status <id>

Same verbs in Python and TypeScript: add, status, pull.

Will not take
  a quant
  the wrong base
  a paid answer that failed the check
  a check you signed yourself

Local only
  Nothing you train is served until a verifier is assigned.
  Until then it stays on your machine.
```

**Receipt**

```
Receipt

On a successful HoloIO-1 call
  model hash
  input hash
  output hash
  body hash
  finalized slot
  Ed25519 signature
  scheme hr1

The key is memo 4PQxcE… on Solana.
Read it from two RPCs. Not from this page.

Errors
  no receipt

Replay
  the swarm's run matched
  320/320 mac
  600/600 AMD
  320/320 mac2 after one retry

Not this
  a check by someone else
  a router trace
  a stub or a signer-only HMAC from any other URL
```

**Status**

| | |
|---|---|
| HoloIO-1 served | On. 5.25M. One URL. Exact. |
| Receipt on success | On. Not a check. |
| Key on Solana | On. Two witnesses. |
| HoloIO-2 | On Hugging Face. Not served. Not exact. 394/436 on seed 7007. |
| `/v1/models` | holoio-1 listed, canonical false. Memo `2XQFMZ7b…` is a hash list, not a manifest. |
| Bench | Not yet. |
| Second verifier | Not yet. |
| Audits | Not yet. |
| Retrain | Not yet. |
| Listing and paid traffic | Not yet. |
| Coin | Not yet. |
| aichat.fyi | A different model. |

Under the table, muted: a stale manifest slot returns 409.

**Bench**

Not linked. When a cycle has finished, one table, rows only for suites in that cycle. No wishlist. No winner color.

| Suite | Score | USD / item | Tokens in, out | Time p50, p95 | Other side |
|---|---|---|---|---|---|
| name, date | number | number | n, n | n, n | cited published number, or Unmatched |

A different harness or shot count is a muted line under that row. The page does not say beat, win, or frontier.
