# RESULT — W02 (gap_w02)

## Item

- **ID:** W02 (section 23, priority high)
- **Title:** Wave2 local/sim: outside verifier kit (independent Ed25519 keygen distinct from node, bundle replay/trace proof, verify/retract cairn, local HTTP verifier endpoint + stake/slash ledger)
- **Proposed status:** **partial** (maximally advanced locally)
- **Justification:** All local/sim verifier-kit requirements are implemented, tested and stronger than the prior w43 artifact. Beyond the prior local-second-key evidence, this run:
  1. adds bundle-level commitment checks (`trace_root`, `n_trace_leaves`, `manifest_hash`, opened-leaf `leaf_hash`) so fraud fails 9 checks vs 7;
  2. exercises the complete stake/slash/challenge/retract/vote/uphold flow through real HTTP requests against a local HTTP endpoint (11 requests), plus HTTP conflict-of-interest, withholding and payment endpoints;
  3. reads a real finalized Solana slot/blockhash from a public mainnet RPC and uses it as the local audit-selection seed (honestly labeled public beacon read, not on-chain anchor/stake/VRF);
  4. submits the signed `holo/cairn/1` verify and retract cairns from a fresh independent Ed25519 key to the live public HoloIO cairn transport and retrieves both successfully (HTTP 200 both posts, 200 retrievals).
  Still **partial**, not pass: the ledger/stake and routing trace remain local simulation; there is no live Solana anchor, on-chain stake program, deployed VRF committee, live gateway routing trace, or outside human verifier. **B07 remains unmet** (same operator ran node and verifier keys).

## Files added/changed

Added in this worker directory:

| File | Purpose |
|---|---|
| `swarm/__init__.py` | package marker |
| `swarm/bribe_router.py` | local §2.9 routing/trace/VRF/conflict-graph/stake-slash ledger primitives (from sibling w43 snapshot; template lacked `swarm/`) |
| `swarm/holo_cairn.py` | canonical signed `holo/cairn/1` codec (from sibling w43 snapshot) |
| `swarm/verifier_endpoint.py` | **enhanced** local HTTP + CLI verifier endpoint, conflict graph, beacon support, withholding/payment, HTTP end-to-end evidence |
| `scripts/verify_routing_decision.py` | **enhanced** independent keygen + bundle replay + verify/retract cairn (new bundle commitment checks) |
| `scripts/publish_verifier_cairns_live.py` | posts local-sim verify/retract cairns to live public cairn transport and verifies retrieval |
| `tests/test_outside_verifier.py` | 20 tests (15 prior + 5 new: bundle commitments, live-beacon seed, conflict of interest, withholding/payment HTTP, HTTP beacon audit) |
| `docs/W02_OUTSIDE_VERIFIER.md` | component, reproduce commands and honest-boundary doc |
| `results/outside_verifier.json` | main evidence, `all_checks_true: true`, 21/21 checks |
| `results/live_verifier_cairn_transport.json` | live cairn post/retrieve evidence, 5/5 checks |
| `results/bribe_sim.json` | regenerated local 100-seed bribe/slash simulation evidence |
| `RESULT.md` | this file |

## Commands run (in `/root/holoio-swarm/workers/gap_w02`)

```bash
/root/holoio/.venv/bin/python -m unittest tests.test_outside_verifier -v
# Ran 20 tests ... OK

/root/holoio/.venv/bin/python -m unittest \
  tests.test_outside_verifier tests.test_bribe_router tests.test_holo_cairn -v
# Ran 60 tests in 4.921s ... OK

/root/holoio/.venv/bin/python -m swarm.verifier_endpoint \
  evidence --out results/outside_verifier.json --live-beacon
# all_checks_true: true, failed_checks: [], wrote results/outside_verifier.json

/root/holoio/.venv/bin/python scripts/publish_verifier_cairns_live.py \
  --out results/live_verifier_cairn_transport.json
# all_checks_true: true, post_statuses [200, 200], retrieve_statuses [200, 200]

/root/holoio/.venv/bin/python scripts/bribe_sim.py --out results/bribe_sim.json
# all_checks_true: true, 100 seeds, honest_slashes 0, bribed_all_slashed true
```

## Test counts

- `tests.test_outside_verifier`: **20/20 OK** (15 prior + 5 new)
- Combined `test_outside_verifier` + `test_bribe_router` + `test_holo_cairn`: **60/60 OK**

## Evidence metrics (`results/outside_verifier.json`)

- `all_checks_true`: **true**, **21/21** top-level checks true
- Honest bundle replay: **22/22** checks passed, emits valid `verify` cairn
- Fraudulent off-trace bundle: rejected, **9** failed checks, valid `retract` cairn under independent key
- Independent key: fresh Ed25519, `verifier_key_equals_node_key: false`
- Serving node key rejected as verifier (CLI + HTTP 403)
- HTTP endpoint end-to-end flow: **11** real HTTP requests, all 200; covering verifier recorded, challenge → k=2 vote → uphold slashes node (stake 1000→0, trust 0), covering verifier (stake 100→0), challenger bounty 500 / burned 500, forfeited fee 100
- Conflict of interest rejected (same owner and same funding source)
- Withholding slash and payment-only-against-anchored-receipt accounting verified
- Live public beacon: finalized Solana slot `482785552`, blockhash `8Yct8zdD84J6YDQtwQqhdmVmb66vak9L5DKfA74WXs16`, seed `924ce43bd6008d838a41fed550ed953c8361472f1af6f7de4350925b6ebec5d7`; local audit selection selected honest receipt with zero slash

## Evidence metrics (`results/live_verifier_cairn_transport.json`)

- `all_checks_true`: **true**, **5/5** checks true
- Live policy: `holo/cairn/1`, no PoW, HTTP 200
- Live verify cairn: POST 200, retrieved by task 200, valid signature, independent key `511a8f00...`
- Live retract cairn: POST 200, retrieved by task 200, valid signature
- `verifier_key_equals_node_key: false`; live public transport only

## Live vs local/sim distinction

- **Live public interactions actually performed:** read finalized Solana slot/blockhash from `https://api.mainnet-beta.solana.com` (audit seed only); POST/GET signed verify + retract cairns against `https://rpc.holosol.xyz/holoio/v1/cairns` (both accepted and retrieved; rate-limit headers recorded).
- **Local simulation:** serving node, client, manifest, routing trace, receipt, verifier key generation/signing, local HTTP verifier endpoint (127.0.0.1), stake/slash ledger, withholding/payment, conflict-graph accounting, and bribe simulation.
- **Not live / not claimed:** no live Solana memo anchor of verifier cairn/key registration, no on-chain stake program, no deployed threshold VRF committee (only local deterministic Shamir simulation), no production gateway routing trace receipt, no publicly deployed verifier endpoint, no outside human verifier party. `live_deployed` remains **false**; `outside_human_party_yet` remains **false**; B07 not satisfied.

## Remaining gap / exact blockers

1. **B07 outside human verifier:** requires a real independent person/organization generating and controlling its own key on a separate machine and independently replaying bundles/posting cairns. Same-operator second-key simulation cannot satisfy this.
2. **Live on-chain staking/slashing:** requires a deployed Solana stake program (or SPL bond integration) holding real funds and slashing on-chain; current accounting is a local ledger model.
3. **Live VRF committee / beacon:** requires a deployed threshold VRF committee; current run only uses a public finalized Solana slot hash as a local seed source and local deterministic Shamir VRF simulation.
4. **Live production routing-trace receipts:** production latest receipts do not yet carry replayable §2.9 trace Merkle roots; bundles here are generated from local route/trace simulation.
5. **Live verifier endpoint:** HTTP endpoint runs locally; not publicly deployed.
