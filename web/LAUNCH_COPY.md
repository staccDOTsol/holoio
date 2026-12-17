# HoloIO Lab — launch copy

All blocks are short, paste-ready, and match the shipped page (`web/index.html`) and measured evidence (`results/*.json`).

---

## Hero

**All input is bytes. All output is bytes.**

A 5.25M-parameter byte-native transformer that does crypto, wire formats, holograms and memory **in-weight** — and a swarm that agrees on manifests, never on weights.

*Eyebrow:* HOLOIO-1 · 5.25M params · 272 byte tokens

*Primary CTA button:* **Open the lab ↓**
*Secondary link:* Models, code & evidence ↗

*Hero stat card:*
- checkpoint — model.safetensors · 79 tensors
- held-out exact — **276 / 276 · 100%**
- target loss / ppl — 0.00194 nats · 1.00194
- cluster E2E — **13/13 · mac1 · mac2 · amd**
- daemon requests — 653 · 0 errors
- in-browser demos — offline, zero dependencies

---

## Three proof bullets

1. **276/276 held-out byte tasks exact — 100%, zero external crypto libs.**
   5.25M-byte model with compiled in-weight circuits (SHA-256/512/1/SHA3, Base32, Ed25519, Tor v3, RFC 1071, TCP/UDP builders), a 2048-D FHRR hologram (100% roundtrip ≤64 B, 98.4% byte accuracy at 60% slot damage), and a 1024×32 DeltaRAM. Trained in 15,500 steps across M5 Pro → M3 Pro → M5 Pro.

2. **Live on real networks and real GPUs.**
   Real Tor 0.4.9.8 bootstrapped 100% and fetched an onion HTTP 200 in 4.17 s. Model-generated 68-byte BitTorrent handshakes accepted by 3 live peers across 25 tried. HOLOIO-1 GGUF on AMD Radeon 8060S via Vulkan: 6/6 tasks exact, 170–1074 tok/s, 26.5 req/s burst. Three-node cluster: 13/13 checks each, 653 requests, 0 errors.

3. **xMemory decouple-then-aggregate: 100% accuracy at a fraction of the context.**
   36 queries, 83-message stream: **100%** vs 63.9% for the best flat RAG baseline (+36.1 points), **77.7% fewer context tokens**, 4.49× throughput at equal decode speed. Plus HoloIO Swarm: three-field receipts, verifier-only trust, signed cairns (`qwg/cairn/1`), and deterministic manifest consensus — weights fork freely, manifests agree.

---

## CTA

**Try it in your browser — nothing to install.**
Byte echo, xMemory toy, and a forward-only zero-order trainer run in the page with zero network calls and zero libraries.

**[Open the lab ↓]** · **[Browse models, code & evidence ↗]**

---

## Collection link

**Hugging Face collection:** https://huggingface.co/collections/staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e

*Link text:* Models, code & evidence ↗
*Footer line:* Hugging Face collection: staccs/holoio-lab ↗

---

## One-liners (optional social / meta)

- **Short:** Bits in, bits out, circuits in the weights. HoloIO Lab runs offline in your browser.
- **Numbers-first:** 276/276 exact · 100% xMemory vs 63.9% RAG · Tor HTTP 200 · 6/6 Vulkan exact · 13/13 × 3 nodes.
- **Swarm:** Nobody agrees on weights. Everyone recomputes the same manifest from signed cairns. Payment is demand; verification is truth; the slot fixes eligibility.
- **Honest:** Every claim above links to an evidence file; compiled organs are fixed-weight layers, then measured — not hand-waved.

---

## Disclosure line (required context beside any CTA)

Open page runs 100% offline in-browser toy demos. The 5.25M transformer is trained on synthetic byte transcripts; crypto/wire/RAM/hologram organs are compiled fixed-weight layers. Tor includes a live onion HTTP fetch; BitTorrent validated live handshakes (3/25 peers tried, no full transfer). Swarm Specialist and Router lanes are not built; local cairn/consensus tests are mock-only (no live posts, inscriptions or wallet spends).
