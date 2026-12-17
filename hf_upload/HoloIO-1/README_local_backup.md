---
license: mit
tags: [holoio, byte-level, holographic, hrr, lecore, qwenputer, in-weight-memory, tcp, udp, bittorrent, tor-v3]
library_name: custom
pipeline_tag: text-generation
---

# HOLOIO-1 — byte-native holographic I/O model

**All input and output is bits and bytes.** 5.25M-parameter byte-level transformer (272 tokens: 256 raw bytes + 16 control tokens) trained from scratch on byte-stream I/O transcripts, packed with qwenputer-style in-weight circuits, a leCore-inspired 2048-D FHRR hologram layer, and a 1024×32 in-weight DeltaRAM. Runs on MLX (macOS) and pure NumPy (Windows/AMD).

Lineage: [qwenputer](https://github.com/divagr18/qwenputer) (compiled in-weight organs / DeltaNet-as-RAM), [leCore](https://github.com/AnOversizedMooseWithSocks/leCore) (holographic n-dimensional objects), [huggingface.co/staccs](https://huggingface.co/staccs).

## Files

- `model.safetensors` — 79 tensors: `embed.*/blocks.*/final_norm/lm_head` (5.25M learned params) + `circ.*` (compiled circuit constants: SHA-256/512/1/SHA3, base32, Ed25519, Tor v3, checksum) + `holo.*` (2048-D FHRR codebook/positions/chunk key) + `delta_ram.weight` [1024, 32] persistent/temporary memory rows.
- `config.json` — transformer config + organ dimensions.
- `code/holoio/` — runtime, daemon, client, circuits, hologram, DeltaRAM, training/eval scripts.
- `scripts/` — cluster E2E, node probe, AMD self-test, persistence/Tor helpers.
- `evidence/` — held-out eval, unit tests, cluster E2E, persistent/temp RAM sync, remote Tor, daemon JSONL logs.

## Training

Trained across machines: mac1 M5 Pro (phase1, 8000 steps) → checkpoint transferred to mac2 M3 Pro (phase2, 4000 steps) → mac1 targeted polish (1500 steps echo double-byte pairs, 2000 steps echo+frame pairs). Total **15,500 steps**, batch 64, max len 128, AdamW warmup+cosine.

Corpus: synthetic byte-stream transcripts `[BOS][TASK]<input bytes>[SEP]<target bytes>[EOS]` for 7 tasks: `echo`, `frame` (length prefix), `bt_hs` (BitTorrent handshake), `bt_msg` (peer wire messages type 0-8), `tracker` (bencode response), `ctx` (in-context recall), `ack` (TCP seq→ack+1).

## Held-out validation (seed 3003, 276 examples)

| Task | Exact | | Task | Exact |
|---|---:|---|---|---:|
| echo | 40/40 | | tracker | 40/40 |
| frame | 40/40 | | ctx | 40/40 |
| bt_hs | 40/40 | | ack | 40/40 |
| bt_msg | 36/36 | | **total** | **276/276 (100%)** |

Target loss 0.00194 nats · perplexity 1.00194 · target token accuracy 99.98% · echo double-byte stress 300/300.

## Organs (compiled in-weight circuits, zero external crypto/protocol libs in inference path)

- Hashing/encoding: SHA-256, SHA-512, SHA-1, SHA3-256, Base32, RFC-1071 internet checksum (verified vs hashlib/base64/scapy).
- Tor v3: Ed25519 + checksum + hostname derivation in-weight; generated hidden-service key files accepted by real Tor 0.4.9.8 (`htgsihh7zgzwdacexf6qg3mgcrmt3cybpq2a6hpoq5ztqvixmvfsolyd.onion`).
- Wire: raw IPv4/TCP SYN → SYN-ACK, IPv4/UDP echo datagrams with valid checksums (scapy validated).
- DeltaRAM: one-hot `q @ M` reads, delta-rule overwrite writes; temp RAM vs persistent checkpoint tensor (`MEM_WP` changed checkpoint SHA-256 `98d08e5e…→3519248f…`, carried to mac2+amd, read same value on all 3 nodes; temp write vanished after restart).
- Hologram: 2048-D FHRR exact roundtrip 100% ≤64 bytes; capacity 32/64/96B→1.0, 128B→0.45, 192B→0.0; 60% slot damage→98.4% byte accuracy; cross-modal store (text/PNG/WAV/MP4/binary) exact retrieval cosine 1.0, half-probes & 25% flips retrieve correctly.

## Cluster E2E (mac1 M5 Pro MLX · mac2 M3 Pro MLX · amd Ryzen AI Max+ 395 NumPy)

- `results/e2e/cluster_main.json`: 13/13 checks each on mac1, mac2, amd; cross-node onion hostnames identical; all_ok true. Transports: mac1→mac2 via LAN 192.168.2.25, mac1↔amd/mac2 over Tailscale direct (Wi-Fi).
- Cross-node probes from every node: 10/10 checks to mac1, mac2, amd (30/30 each origin).
- Remote Tor: AMD daemon generated identity → real Tor on mac1 wrote identical hostname (`accepted_by_real_tor: true`).
- Daemon logs: 653 requests total across 3 nodes, 0 errors.

## Usage

```bash
# one-shot local runtime (MLX on mac, pure NumPy on Windows/Linux)
python -m holoio.eval --checkpoint model.safetensors --out eval.json
python -m holoio.daemon --checkpoint model.safetensors --persist model.safetensors \
    --name mac1 --log daemon_mac1.jsonl
python -m holoio.client 100.108.126.3 onion 000102...1f --tcp
python scripts/cluster_e2e.py --hosts mac1=100.108.126.3,mac2=192.168.2.25,amd=100.116.59.23 main
```

## Honest boundaries

- The 5.25M transformer is trained from scratch on a synthetic byte-task corpus; exact circuits (crypto/wire/RAM/hologram) are compiled fixed-weight layers in the checkpoint (qwenputer-style), not gradient-learned.
- Raw IPv4/TCP/UDP packets are synthesized as bytes and validated with scapy; real sockets carry the protocol bytes over TCP/UDP (no raw-socket/root capture). BitTorrent handshake/messages and tracker bencode are structurally validated, not against a live swarm.
- Tor validation uses real `tor` with `DisableNetwork 1` (offline hidden-service identity/key validation); no live onion circuit was bootstrapped.
- AMD has no MLX: pure-NumPy backend matches MLX greedy outputs byte-for-byte (8/8 parity) but multi-token LM tasks are slower (~0.1–1.5 s vs ~10–180 ms on MLX); compiled circuits are ~ms on all nodes.
- Checkpoint metadata `step` in captured daemon logs reads 19500 (early arithmetic slip); actual total training steps = 15,500. Weights are identical; corrected metadata is in `model.safetensors` here.
