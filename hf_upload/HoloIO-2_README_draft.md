---
license: mit
tags: [holoio, byte-level, dns, http, bittorrent, holoio-2, amd-directml, vulkan]
library_name: custom
pipeline_tag: text-generation
---

# HOLOIO-2 — 14.37M byte-native I/O model (v2 tasks, AMD DirectML polish)

HOLOIO-2 is the larger compiled-lane byte model: **14,371,200 learned parameters** (dim 384, 8 layers, 6 heads, ff 1024, max_len 176), trained from scratch on byte transcripts including v1 tasks plus v2 byte tasks: **DNS QNAME encoding** (`dns_q`), **HTTP/1.0 GET** (`http_req`), **HTTP/1.0 200 response** (`http_resp`), **BitTorrent ut_metadata extended handshake** (`bt_ext`). Tokenizer: raw bytes 0..255 + control tokens (vocab 272).

Checkpoint tensors: learned weights + `circ.*` circuits + `holo.*` FHRR/VSA organ + `delta_ram.weight` (97 tensors, 62.9 MB). Same HoloIO runtime/daemon; MLX and NumPy backends; GGUF exportable.

## Training

- Phase 1: mac1 M5 Pro, 8000 steps, corpus v2 (batch 48, max_len 176).
- Polish 1: AMD Radeon 8060S via torch-directml, 2000 steps (63.4 samples/s, batch 16) targeting weak v2 tasks (dns_q/http_resp/frame/ctx).
- Polish 2: AMD DirectML (see updated metrics after completion).

## Held-out evaluation (v2, seed 3003, 436 examples)

Results after AMD DirectML polish 1 (eval bug fix: max_new 160):
- **391/436 exact = 89.68%** overall; target loss 0.00742 nats, ppl 1.00744, token acc 99.71%.
- Per task: ack 40/40, bt_ext 40/40, bt_hs 40/40, bt_msg 35/36, ctx 20/40, dns_q 17/40, echo 40/40, frame 39/40, http_req 40/40, http_resp 40/40, tracker 40/40.
- Honest weak spots: `ctx` and `dns_q` need more training (still improving).

## Provenance / boundaries

Independent HOLOIO model; not leCore engine. Hologram organ is independent minimal FHRR/VSA codec. Training used MLX on mac1 + torch-directml on AMD Radeon 8060S. See HoloIO-1 provenance doc for leCore CAPABILITIES.md crosswalk.

Collection: https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e
