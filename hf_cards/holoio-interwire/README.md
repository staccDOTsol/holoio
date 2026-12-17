---
license: mit
tags: [holoio, interwire, p2p, in-weight, network-stack, protocols, transports, tor, ed25519, byte-model]
pretty_name: HoloIO INTERWIRE - model-native wire graph
---

# HoloIO INTERWIRE - models are the nodes

Two-checkpoint and multi-checkpoint model-to-model transport graph using only bytes generated inside HoloIO checkpoints over direct sockets and Tor. No gateway, no operator daemon, no billing layer, no external network calls.

**Blog post (HF static Space):** https://huggingface.co/spaces/staccs/interwire-testrun

**Result: `all_ok = true`**

## Checkpoints / model nodes

| Node | Size | Checkpoint sha256 | Tor v3 .onion | Identity source |
|---|---:|---|---|---|
| holoio-1 | 5.25M | `4cad764072a7` | `v7m7mzu4creew2lf3efez52siweunqwyhme3h6b7cfhpyfryxxqo3mad.onion` | in-weight Ed25519/Tor v3 circuit |
| holoio-2 | 14.37M | `a25e76defa24` | `5t2lr3n2w4ykywvurixw7cdlol553acbgik575ksnb2vvnsg6gl7maid.onion` | in-weight Ed25519/Tor v3 circuit |
| holoio-2-polish1 | 14.37M | `91617f66028d` | `5imqn6sywitkzwz5yzskkkklbeqnhc7yo2pfoieg6hp7enlziujilxyd.onion` | in-weight Ed25519/Tor v3 circuit |
| holoio-2-amd-polish | 14.37M | `0f715503605f` | `pozoxnylkumewduf3oq44v2iohp6maspbgvc5zyrhd5cicnwttcdkdyd.onion` | Ed25519 key from checkpoint-hash seed (checkpoint has no circ.* tensors); Tor v3 hostname by reference derivation |
| holoio-3 | 48.1M | `7bdf916fbbdf` | `hfr2ct2zxl46wnn3vqgmnmpxchqz2vac22gbfuz2unwjchzcuamdpayd.onion` | Ed25519 key from checkpoint-hash seed (checkpoint has no circ.* tensors); Tor v3 hostname by reference derivation |
| holoio-4 | 143.8M | `abe0c2e2a644` | `74hgjvk5phcz6gvg3at3icaxh6tvcnqinen6qjzekwlrpbd2nvpe7qid.onion` | Ed25519 key from checkpoint-hash seed (checkpoint has no circ.* tensors); Tor v3 hostname by reference derivation |

## Exhaustive combinations

`model x action x protocol x transport` matrix: **408 total rows**, **320 supported combos**, **320 supported combos passed**, `all_supported_combos_ok = true`.

- Models: `holoio-1`, `holoio-2`, `holoio-2-polish1`, `holoio-2-amd-polish`, `holoio-3`, `holoio-4`
- Actions/protocols: `echo`, `frame`, `ctx`, `ack`, `bt_msg`, `dns_q`, `tracker`, `http_req`, `http_resp`, `bt_hs`, `bt_ext`, `sha256`, `base32`, `ed25519`, `tor_v3`, `udp_echo_circuit`, `tcp_synack_circuit`
- Transports: `UDP`, `TCP`, `AF_UNIX`, `TOR`
- Supported means the checkpoint has that learned task or the `circ.*` in-weight circuit organ; unsupported cells are recorded with a reason instead of hidden.
- By transport: {"AF_UNIX": {"ok": 80, "rows": 102, "supported": 80}, "TCP": {"ok": 80, "rows": 102, "supported": 80}, "TOR": {"ok": 80, "rows": 102, "supported": 80}, "UDP": {"ok": 80, "rows": 102, "supported": 80}}
- By model: {"holoio-1": {"ok": 52, "rows": 68, "supported": 52}, "holoio-2": {"ok": 68, "rows": 68, "supported": 68}, "holoio-2-amd-polish": {"ok": 44, "rows": 68, "supported": 44}, "holoio-2-polish1": {"ok": 68, "rows": 68, "supported": 68}, "holoio-3": {"ok": 44, "rows": 68, "supported": 44}, "holoio-4": {"ok": 44, "rows": 68, "supported": 44}}

## Model-output-feeds-model-input chain

``holoio-4`:echo[raw-byte]/UDP -> `holoio-3`:echo[raw-byte]/TCP -> `holoio-2-polish1`:echo[raw-byte]/UNIX -> `holoio-2-amd-polish`:echo[raw-byte]/UDP -> `holoio-2`:echo[raw-byte]/TCP -> `holoio-1`:frame[length-prefixed-frame]/UDP -> `holoio-4`:echo[raw-byte]/UDP`

Each edge passes the exact raw wire output bytes of one model as the input `src` of the next model over UDP/TCP/AF_UNIX; `all_inputs_from_previous_model_output = true`, `all_steps_ok = true`.

## Graph discovery / add / remove

- Initial nodes: `['holoio-1', 'holoio-2']`; after joins: `['holoio-1', 'holoio-2', 'holoio-2-polish1', 'holoio-2-amd-polish', 'holoio-3', 'holoio-4']`; after liveness-probe removal: `['holoio-1', 'holoio-2-amd-polish', 'holoio-2-polish1', 'holoio-3', 'holoio-4']`; connected final: `True`.
- Edges final: `[['holoio-1', 'holoio-3'], ['holoio-1', 'holoio-4'], ['holoio-2-amd-polish', 'holoio-2-polish1'], ['holoio-2-polish1', 'holoio-3'], ['holoio-3', 'holoio-4']]`
- Discovery: UDP in-weight `dns_q` QNAME -> bencoded `tracker` response from another model.
- Removal probe: `{"holoio-1": {"peer": "holoio-1", "probe_port": 62496, "reachable": false}, "holoio-2-amd-polish": {"peer": "holoio-2-amd-polish", "probe_port": 62496, "reachable": false}, "holoio-2-polish1": {"peer": "holoio-2-polish1", "probe_port": 62496, "reachable": false}, "holoio-3": {"peer": "holoio-3", "probe_port": 62496, "reachable": false}, "holoio-4": {"peer": "holoio-4", "probe_port": 62496, "reachable": false}}`
- Events:
- `node_added` node `holoio-1`
- `node_added` node `holoio-2`
- `edge_added` edge `holoio-2` - `holoio-1` (udp_discovery(dns_q->tracker))
- `node_added` node `holoio-3`
- `edge_added` edge `holoio-3` - `holoio-2` (udp_discovery(dns_q->tracker))
- `node_added` node `holoio-4`
- `edge_added` edge `holoio-4` - `holoio-2` (udp_discovery(dns_q->tracker))
- `node_added` node `holoio-2-polish1`
- `edge_added` edge `holoio-2-polish1` - `holoio-2` (udp_discovery(dns_q->tracker))
- `node_added` node `holoio-2-amd-polish`
- `edge_added` edge `holoio-2-amd-polish` - `holoio-2` (udp_discovery(dns_q->tracker))
- `edge_added` edge `holoio-4` - `holoio-1` (udp_datagram(echo))
- `edge_added` edge `holoio-3` - `holoio-4` (unix_socket(frame))
- `edge_added` edge `holoio-3` - `holoio-2-polish1` (model_output_feed(holoio-3->holoio-2-polish1:echo))
- `edge_added` edge `holoio-2-polish1` - `holoio-2-amd-polish` (model_output_feed(holoio-2-polish1->holoio-2-amd-polish:echo))
- `node_removed` node `holoio-2`
- `edge_added` edge `holoio-1` - `holoio-3` (tcp_bittorrent(bt_hs+bt_ext))

## Transports and protocols covered

- UDP: discovery, learned task datagrams, in-weight raw IPv4+UDP echo circuit bytes.
- TCP: HTTP request/response, BitTorrent handshake + extension bencode, direct receipt exchange.
- AF_UNIX: in-weight `frame` wire bytes and model feed chain edges.
- TOR: hidden service booted with HoloIO-1's in-weight Ed25519/Tor v3 host keys, Tor hidden service accepted in-weight keys and carried all 80 payloads: bootstrap 8.72s, received 80, all_exact=True. Onion: `v7m7mzu4creew2lf3efez52siweunqwyhme3h6b7cfhpyfryxxqo3mad.onion`.
- Protocols/tasks: `ack`, `bt_ext`, `bt_hs`, `bt_msg`, `ctx`, `dns_q`, `echo`, `frame`, `http_req`, `http_resp`, `tracker` + in-weight circuits `sha256`, `base32`, `ed25519`, `tor_v3`, `udp_echo_circuit`, `tcp_synack_circuit`.

## Receipts

- Total receipts: **112**; all chains ok: `true`; all verifier matrix ok: `true`; direct TCP receipt exchange ok: `true`.
- Rule: Ed25519 signature + payload sha256 + checkpoint sha + `prev_receipt` hash chain + sender `.onion` derived from receipt pubkey using the receiver's in-weight Tor v3 circuit (HoloIO-1/2/2-polish1) or reference derivation where the checkpoint has no `circ.*` organ (HoloIO-2-amd-polish, HoloIO-3, HoloIO-4).

## Files

- `manifest.json` - complete run manifest
- `combinations.json` - full `model, action, protocol, transport` matrix rows
- `wire_trace.json` - raw wire generations, exchanges, receipts
- `docs/INTERWIRE.md`, `scripts/interwire_demo.py` - documentation and demo source

## Honest limits

- Self-run loopback/Tor demo, `canonical: false`; no outside verifier; no claims of world-wide deployment beyond this run.
- `payment`/billing/operator layer intentionally absent; zero external HTTP calls; models are the only nodes.
- HoloIO-3/4 and HoloIO-2-amd-polish checkpoints have no `circ.*` tensors, so their identity and receipt onion check uses reference Ed25519/Tor derivation; HoloIO-1/2/2-polish1 use in-weight circuits.
- HoloIO-3/4 loaded through the NumPy byte runtime; a canonical input was used per action; unsupported model/action combos are marked `supported: false` in `combinations.json`.

Live Tor identity pipeline evidence: `results/oracle_onion/manifest.json` in the HoloIO repo.
