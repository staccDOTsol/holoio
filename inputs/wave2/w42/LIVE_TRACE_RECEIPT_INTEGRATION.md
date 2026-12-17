# Live routed-trace receipt integration patch/hook (w42)

Target: make the two live public issuers (`holo-gw` for
`rpc.holosol.xyz/holoio/v1/run` + `/v1/models` and the `aichat.fyi` edge)
emit the SPEC §2.3/§2.9.2/§2.9.11 routed receipt extension.  Reference
implementation and tests live in `swarm/live_trace_receipt.py` and
`tests/test_live_trace_receipt.py`; the offline probe is
`scripts/live_trace_receipt_probe.py` → `results/live_trace_receipt.json`.

**Current live state (observed by the probe, not changed by w42):** the live
`holo-gw` hr1 header is reachable (HTTP 200) and has `hr1` prefix, but its
canonical JSON payload has **none** of `manifest_slot`, `f_version`, `seed`,
`trace_root`.  Therefore `live_deployed: false`.  No server in this worker was
deployed; this document is the exact edge change required.

---

## 1. Wire contract: exact response/header fields

### 1.1 Response header (authoritative)

Keep the single header name and single-line ASCII wire format:

```
X-Holo-Receipt: hr1.<key_id>.<base64url(canonical-json(receipt))>.<signature-or-mac-b64url>
```

* Header name: `X-Holo-Receipt` (required, exactly one).
* Prefix: `hr1`.
* `key_id`: `holo-gw` for `rpc.holosol.xyz`; the existing aichat edge key id
  for `aichat.fyi` (e.g. `holo-edge`).
* Payload: UTF-8 JSON with **sorted keys, tight separators `(',', ':')`, no
  NaN/Infinity** (`canonical_json` in `swarm/real_receipt.py`).  Encoding the
  payload must reproduce the exact bytes sent in base64url (no padding).
* Signature/MAC: keep each issuer's existing signing step and key discovery:
  * `holo-gw`: existing **Ed25519** over `hr1.<key_id>.<payload_b64>` bytes,
    public key from the Solana pin memo via two RPC witnesses
    (`docs/HOLOIO1_ENDPOINT.md`), payload keeps `sig_alg:"ed25519"`.
  * `aichat` edge: existing hr1 HMAC-SHA256 key model used by
    `swarm/real_receipt.py` (`hmac.new(key, "hr1.<kid>.<payload_b64>")`).
  * The four extension fields are independent of the signature algorithm.
* Total header length ≤ `MAX_HEADER_BYTES` = 1024 ASCII bytes.
* **No extra response header is required.**  Convenience mirrors such as
  `X-Holo-Trace-Root` are optional debug only and must never be treated as
  authoritative; verifiers read the fields inside `X-Holo-Receipt`.

### 1.2 Routed receipt payload fields (canonical JSON object)

Existing base fields (unchanged, 8):

| field | type | value |
|---|---|---|
| `v` | string | `"holo/receipt/1"` |
| `kind` | string | `"inference"` or `"rpc"` |
| `id` | string | request/receipt id, 1..128 chars |
| `slot` | int ≥ 0 | finalized Solana serving slot |
| `f` | string | `holo-f/<n>` (must equal `f_version`) |
| `body` | 64-hex | sha256 of the **exact** response body bytes sent to client (uncompressed entity bytes before any transfer encoding; disable body rewriting/gzip mismatch) |
| `payment` | object/null | demand signal only (`null`, `{"method":"free"}`, micro_pow/x402 shapes) |
| `verification` | object | `{"status":"unverified","ref":null}` or `verified`/`failed` with ref; never derived from payment |

New required extension fields (4):

| field | type | value |
|---|---|---|
| `manifest_slot` | int ≥ 0 | pinned manifest slot actually used for routing; must equal the slot of the manifest served by `/v1/models?slot=`; verifier recomputes `route(manifest_slot, prompt, seed, manifest)` |
| `f_version` | string | `holo-f/<n>`, **must equal base field `f`** and `manifest.f_version` |
| `seed` | string ≤128 or int ≥ 0 | routing seed (e.g. `H(slot_hash ‖ request_id)` or client-supplied seed) |
| `trace_root` | 64 lowercase hex | Merkle root of deterministic CBOR leaves from `swarm/global_hop_trace.py` `build_route_trace` / `TraceMerkleTree` |

Optional extension field (recommended):

| field | type | value |
|---|---|---|
| `manifest_sha256` | 64 lowercase hex | `GlobalHopManifest.manifest_digest()` (binds centroids/prototypes/nodes/families).  If omitted, verifier still catches manifest swaps through recomputed `trace_root`, but include it for O(1) manifest pinning. |

Computed extension policy:

* Routed responses MUST include all four required extension fields.
* Unrouted/exact-codec calls (`/holoio/v1/run?task=&src=` with no routing)
  may keep the 8-field receipt; if a route was executed, all four fields are
  mandatory.
* `payment` and `verification` keep their three-field separation: never let
  payment alter `trace_root` or trust.

### 1.3 Example canonical payload

```json
{"body":"9787a0f6918a...64hex","f":"holo-f/1","f_version":"holo-f/1","id":"req-1","kind":"inference","manifest_sha256":"8e3adcae...64hex","manifest_slot":482428532,"payment":null,"seed":"seed-1","slot":482428532,"trace_root":"edac4bd5...64hex","v":"holo/receipt/1","verification":{"ref":null,"status":"unverified"}}
```

Header shape (signature truncated here; real value is full base64url):

```
X-Holo-Receipt: hr1.holo-gw.<base64url(payload)>.<base64url(sig)>
```

---

## 2. Manifest exposure hook (`/v1/models?slot=<slot>`)

The verifier must be able to reconstruct the exact `GlobalHopManifest` used by
the node.  Extend the pinned manifest JSON response (or a `trace` sub-object)
with these fields for each listed model slot:

```json
{
  "slot": 482428532,
  "f": "holo-f/1",
  "manifest_sha256": "…64hex…",
  "trace_route": {
    "version": "global_hop_trace/1",
    "pool": "qwen3.5-0.8b",
    "dim": 4096,
    "top_k": 4,
    "chunk_size": 64,
    "top_families": 1,
    "lambda_rtt": 10.0,
    "node_ids": ["node-0", "node-1"],
    "node_rtt_ms": {"node-0": 0.0, "node-1": 12.0},
    "family_centroids": {"fam-0000": "<int16 LE bytes base64url>"},
    "family_members": {"fam-0000": ["<expert hash>", "..."]},
    "expert_nodes": {"<expert hash>": ["node-0"]},
    "expert_prototypes": {"<expert hash>": "<int16 LE bytes base64url>"}
  }
}
```

Conversion to `GlobalHopManifest`:
`slot=slot`, `pool=trace_route.pool`, `f_version=f`, `dim=trace_route.dim`,
int16 arrays decoded little-endian (`<i2`), remaining fields verbatim.  Keep
`route_params` pinned by `f_version`; clients/verifiers must use
`swarm.live_trace_receipt.route_params_for(f_version)` (for `holo-f/1`:
`top_k=4, chunk_size=64, top_families=1, lambda_rtt=10.0`).

For `/holoio/v1/run?task=&src=` (unrouted exact codec), keep the response body
unchanged; if the gateway routes specialist traffic through the router, emit
the extension fields on that response too.  For streaming/SSE, put the receipt
header on the response headers and ensure the body bytes hashed are the exact
assembled bytes or documented chunked canonical bytes (do not hash a reserial
that differs from what the client received).

---

## 3. Edge hook points (exact code placement)

### 3.1 `holo-gw` (Rust handler + receipt emitter)

Hook the response construction immediately after final response bytes are
serialized and before headers are written:

```rust
// deploy/holo-gw/src/receipts.rs (existing emitter hook)
// 1. Server already has: finalized slot `slot`, request id `id`,
//    body bytes `raw_body`, payment/verification fields.
// 2. Compute/pin routing trace BEFORE emitting the receipt:
let manifest_slot = manifest.slot;                 // slot pinned by ?slot= / active window
let f_version = manifest.f_version.clone();        // e.g. "holo-f/1"
let seed = request_seed_or_H(slot_hash, &id);      // same value passed to router
let trace = build_route_trace(
    &manifest, manifest_slot, &seed, &id, prompt_tokens, n_layers,
    &route_params_for(&f_version),
)?;                                                // global_hop_trace reference kernel
// 3. Populate canonical payload (all four extension fields required):
payload.insert("manifest_slot", json!(manifest_slot));
payload.insert("f_version", json!(f_version));
payload.insert("f", json!(f_version));
payload.insert("seed", json!(seed));
payload.insert("trace_root", json!(trace.root));   // 64-hex CBOR Merkle root
payload.insert("manifest_sha256", json!(manifest.manifest_digest()));
// 4. Canonical JSON: sorted object keys, no whitespace, UTF-8.
let payload_b64 = b64url_nopad(canonical_json(&payload));
let signing_input = format!("hr1.{}.{}", key_id, payload_b64);
let sig = key.sign(signing_input.as_bytes());       // existing Ed25519 key
out_headers.insert("X-Holo-Receipt",
    format!("hr1.{}.{}.{}", key_id, payload_b64, b64url_nopad(sig)));
```

If the handler currently hashes a reserialized JSON body, change `body` to
`sha256(raw_response_bytes)` exactly as sent.  Error responses (4xx/5xx) get
no receipt (unchanged).

### 3.2 `aichat.fyi` edge (Worker middleware / current gateway)

Same hook in the response middleware at the point where the receipt header is
currently emitted:

```js
// aichat-edge-compat/src/receipt.js (existing hr1 emitter)
// route + build trace BEFORE signing, same slot/prompt/seed/manifest:
const trace = await buildRouteTrace(manifest, manifestSlot, seed, requestId, promptEmbeddings, nLayers);
const payload = {
  v: "holo/receipt/1", kind: "inference", id: requestId, slot: finalizedSlot,
  f: fVersion, body: sha256Hex(rawResponseBytes),
  payment: paymentObj, verification: { status: "unverified", ref: null },
  manifest_slot: manifestSlot,
  f_version: fVersion,
  seed: seed,
  trace_root: trace.root,
  manifest_sha256: manifestDigest,
};
const payloadB64 = base64urlNoPad(canonicalJson(payload)); // sorted keys, tight separators
const signingInput = `hr1.${keyId}.${payloadB64}`;
const mac = hmacSha256(key, signingInput);
headers.set("X-Holo-Receipt", `${signingInput}.${base64urlNoPad(mac)}`);
```

Replace the temporary `holoio.v1.<ms>.<seq>.<hex>` stub on both gateways; a
stub or 8-field receipt without the four routed fields fails the SPEC 2.9
replay check.

### 3.3 Shared verifier helper (already implemented)

```python
from swarm import live_trace_receipt as ltr
from swarm import global_hop_trace as ght

manifest = load_global_hop_manifest(models_response)  # exact pinned manifest(slot)
proof = fetch_opened_leaf(receipt_hash, leaf_index)   # from node / challenge endpoint
res = ltr.verify_routed_receipt(
    header_value, signer_or_key, exact_response_bytes, manifest,
    n_layers=model_n_layers, prompt_embeddings=prompt_layer0, proof=proof,
)
assert res["ok"], res["checks"]
```

The verifier recomputes `route(manifest_slot, prompt, seed, manifest)` with
pinned `f_version` params, rebuilds deterministic CBOR leaves, checks
`trace_root`, and checks the Merkle proof/opened leaf at `leaf_index`.
Any mismatch in slot/f version/seed/manifest/response bytes/leaf/proof fails.

---

## 4. Commit-before-audit anchoring / audit draw hook

Receipts must be committed before any audit is drawn (SPEC §2.9.2, §2.9.7,
§2.9.10).  After responses are served, the node/batcher MUST:

1. Build the next cairn batch:
   ```json
   POST /cairn/v1
   {
     "kind": "holo/trace_batch/1",
     "anchor_slot": 482428600,
     "window_slots": 4500,
     "receipt_hashes": ["<sha256(canonical routed receipt)>", "..."],
     "merkle_root": "<TraceMerkleTree root over sorted receipt hashes>"
   }
   ```
   Exact root matches `ltr.commit_receipt_batch(receipts, anchor_slot=..., window_slots=...)`.
   Batch ordering is sorted by receipt hash; duplicates rejected.
2. Anchor the batch `merkle_root` in the usual Solana memo cairn at
   `anchor_slot` (next cairn batch).  A receipt is valid only if its hash is
   included within one anchor window of serving (`ltr.check_inclusion_window`);
   a signed receipt never anchored is proof of withholding (§2.9.10).
3. Only after the beacon slot `anchor_slot + D` (D=32) is finalized may audit
   selection run:
   `seed = SHA256("holoio-live-trace-beacon-v1" ‖ anchor_slot_u64be ‖ finalized_slot_hash)`.
   Draw with `ltr.select_audits_after_anchor(batch, finalized_slot_hashes, p_audit=0.01 or 0.10)`.
   Before that slot is finalized, `ltr.audit_beacon` raises
   `AnchorNotFinalized` — this is the commit-before-audit property.
4. Provide an opened-leaf endpoint for auditors/challengers:
   ```
   GET /holoio/v1/trace?receipt_hash=<hash>&leaf_index=<i>
   -> {"leaf_index": i, "n_leaves": N, "leaf": "<base64url(CBOR leaf)>",
       "path": [{"position": "left|right|promote", "sibling": "<hex|null>"}],
       "root": "<trace_root>"}
   ```
   The proof must match `TraceMerkleTree.open(i)` over recomputed leaves.
5. `POST /cairn/v1/retract` accepts `{receipt_hash, leaf_index, leaf_obj, proof}`
   for the §2.9.5 paid open challenge; verifier calls
   `ltr.verify_routed_receipt(..., proof=proof, opened_leaf=leaf_obj)` and
   slashes if the recomputed leaf disagrees.

---

## 5. Go-live acceptance checks (operator, from a machine with edge access)

1. Deploy the hook to `holo-gw` and `aichat` with backup/rollback.
2. `curl -sD- "https://rpc.holosol.xyz/holoio/v1/run?task=ack&src=000000070040"`
   and decode the `X-Holo-Receipt` payload: require `manifest_slot`,
   `f_version`, `seed`, `trace_root` present, `f == f_version`, header ≤1024 B.
3. Run the public verifier against the pinned manifest from
   `/v1/models?slot=<manifest_slot>` with the exact response bytes and an
   opened proof; require all check booleans true.
4. Confirm `/v1/models` exposes the `trace_route` global-hop data and matches
   `manifest_sha256`.
5. Confirm a served receipt appears in the next anchored cairn batch within
   one anchor window, and that audits cannot be selected until `anchor_slot+32`
   is finalized.
6. Record the live curl/verification transcript in `results/` and set the
   deployment evidence `live_deployed: true` only from that transcript.

Rollback: restore the previous edge binary/Worker and stub/receipt header; no
on-chain state changes are needed for the header hook itself.

---

## 6. Reference commands run by this worker

```bash
/root/holoio/.venv/bin/python -m unittest tests.test_live_trace_receipt -v
/root/holoio/.venv/bin/python scripts/live_trace_receipt_probe.py
```

Offline outputs: `results/live_trace_receipt.json` (`all_checks_true: true`,
`live_deployed: false`, 34 checks).  The probe's optional live observation of
`rpc.holosol.xyz` showed HTTP 200 with an `hr1` header but no trace extension
fields, confirming the edge patch has not shipped yet.
