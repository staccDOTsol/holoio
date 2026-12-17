# HoloIO INTERWIRE

Model-native intermodel wire graph. The models are the nodes: no gateway, operator daemon, billing layer, or external network calls.

## Checkpoints

| Node | Size | Params | Checkpoint sha256 | Onion | Identity source |
|---|---:|---:|---|---|---|
| holoio-1 | 5.25M | 5254400 | `4cad764072a70523` | `v7m7mzu4creew2lf3efez52siweunqwyhme3h6b7cfhpyfryxxqo3mad.onion` | in-weight Ed25519/Tor v3 circuit |
| holoio-2 | 14.37M | 14371200 | `a25e76defa24ef5a` | `5t2lr3n2w4ykywvurixw7cdlol553acbgik575ksnb2vvnsg6gl7maid.onion` | in-weight Ed25519/Tor v3 circuit |
| holoio-2-polish1 | 14.37M | 14371200 | `91617f66028d28f0` | `5imqn6sywitkzwz5yzskkkklbeqnhc7yo2pfoieg6hp7enlziujilxyd.onion` | in-weight Ed25519/Tor v3 circuit |
| holoio-2-amd-polish | 14.37M | 14371200 | `0f715503605fb936` | `pozoxnylkumewduf3oq44v2iohp6maspbgvc5zyrhd5cicnwttcdkdyd.onion` | Ed25519 key from checkpoint-hash seed (checkpoint has no circ.* tensors); Tor v3 hostname by reference derivation |
| holoio-3 | 48.1M | 48103488 | `7bdf916fbbdf7239` | `hfr2ct2zxl46wnn3vqgmnmpxchqz2vac22gbfuz2unwjchzcuamdpayd.onion` | Ed25519 key from checkpoint-hash seed (checkpoint has no circ.* tensors); Tor v3 hostname by reference derivation |
| holoio-4 | 143.8M | 143825760 | `abe0c2e2a644eef5` | `74hgjvk5phcz6gvg3at3icaxh6tvcnqinen6qjzekwlrpbd2nvpe7qid.onion` | Ed25519 key from checkpoint-hash seed (checkpoint has no circ.* tensors); Tor v3 hostname by reference derivation |

## Exhaustive combos

- Matrix: `model x action x protocol x transport`
- Total rows: **408** (6 models x 17 actions x 4 transports)
- Supported combos exercised: **320**; passed: **320**; `all_supported_combos_ok = True`
- Transports: UDP, TCP, AF_UNIX, TOR (by transport: {"UDP": {"rows": 102, "supported": 80, "ok": 80}, "TCP": {"rows": 102, "supported": 80, "ok": 80}, "AF_UNIX": {"rows": 102, "supported": 80, "ok": 80}, "TOR": {"rows": 102, "supported": 80, "ok": 80}} )
- Actions: echo, frame, ctx, ack, bt_msg, dns_q, tracker, http_req, http_resp, bt_hs, bt_ext, sha256, base32, ed25519, tor_v3, udp_echo_circuit, tcp_synack_circuit
- Unsupported cells are recorded with reasons (HoloIO-1 lacks v2 tasks; HoloIO-3/4 and HoloIO-2-amd-polish have no circ.* tensors).

## Model output feeds next model input chain

`model,action,protocol,TRANSPORT`:

```
holoio-4, echo, raw-byte, UDP
holoio-3, echo, raw-byte, TCP
holoio-2-polish1, echo, raw-byte, UNIX
holoio-2-amd-polish, echo, raw-byte, UDP
holoio-2, echo, raw-byte, TCP
holoio-1, frame, length-prefixed-frame, UDP
holoio-4, echo, raw-byte, UDP
```
All inputs after the seed are the exact raw wire output bytes of the previous model: `True`; `all_steps_ok = True`.

## Discovery / add / remove nodes

- Initial: ['holoio-1', 'holoio-2']; after joins: ['holoio-1', 'holoio-2', 'holoio-2-polish1', 'holoio-2-amd-polish', 'holoio-3', 'holoio-4']; after liveness-probe removal: ['holoio-1', 'holoio-2-amd-polish', 'holoio-2-polish1', 'holoio-3', 'holoio-4']
- Final edges: `[['holoio-1', 'holoio-3'], ['holoio-1', 'holoio-4'], ['holoio-2-amd-polish', 'holoio-2-polish1'], ['holoio-2-polish1', 'holoio-3'], ['holoio-3', 'holoio-4']]`; connected: `True`
- Discovery uses UDP in-weight `dns_q` QNAME bytes -> in-weight bencoded `tracker` response from another model.
- Removal probes: `{"holoio-1": {"peer": "holoio-1", "probe_port": 62496, "reachable": false}, "holoio-2-amd-polish": {"peer": "holoio-2-amd-polish", "probe_port": 62496, "reachable": false}, "holoio-2-polish1": {"peer": "holoio-2-polish1", "probe_port": 62496, "reachable": false}, "holoio-3": {"peer": "holoio-3", "probe_port": 62496, "reachable": false}, "holoio-4": {"peer": "holoio-4", "probe_port": 62496, "reachable": false}}`

## Protocols / circuits / transports

- Learned tasks: ack, bt_ext, bt_hs, bt_msg, ctx, dns_q, echo, frame, http_req, http_resp, tracker
- In-weight circuits: sha256, base32, ed25519_pubkey, tor_v3_identity, udp_echo_circuit (raw IPv4+UDP), tcp_synack_circuit (raw IPv4+TCP SYN-ACK)
- Tor transport: hidden service booted with HoloIO-1 in-weight host keys; bootstrap 8.72s; 80 payloads sent, 80 received, all_exact=True; onion `v7m7mzu4creew2lf3efez52siweunqwyhme3h6b7cfhpyfryxxqo3mad.onion`
- Receipts: 112 total; chains ok=True; verifier matrix ok=True; direct TCP exchange ok=True

Receipt rule: Ed25519 signature + payload sha256 + checkpoint sha + prev-hash chain + sender `.onion` derived from receipt pubkey using the receiver in-weight Tor circuit (where available) or reference Ed25519/Tor derivation.

## Evidence

- `results/interwire/manifest.json`
- `results/interwire/combinations.json` (full 408-row matrix)
- `results/interwire/wire_trace.json` (raw wire bytes, exchanges, receipts)
- Script: `scripts/interwire_demo.py`
- HF dataset: `https://huggingface.co/datasets/staccs/holoio-interwire`

## Honest limits

- Self-run localhost + Tor hidden-service demo; `canonical: false`; no outside verifier; no world-wide deployment claim.
- HoloIO-3, HoloIO-4 and HoloIO-2-amd-polish checkpoints have no `circ.*` tensors: identity and receipt onion checks use reference Ed25519/Tor derivation; HoloIO-1/2/2-polish1 use in-weight circuits.
- HoloIO-3/4 were loaded through the NumPy byte runtime; one canonical input per action; unsupported combos are explicit in `combinations.json`.
