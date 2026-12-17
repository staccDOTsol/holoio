# HoloIO Oracle Onion

Live market tape -> HoloIO-1 in-weight SHA-256 Merkle root -> in-weight Ed25519 / Tor v3 identity -> real Tor hidden service -> Qwen4-35B-A3B verified market brief.

## Pipeline

1. `scripts/market_wire_capture.mjs` captures raw public exchange WebSocket bytes (free, no keys).
2. `holoio.circuits.CircuitBank` / `sha256` have (the compiled SHA-256 circuit in `hf_upload/HoloIO-1/model.safetensors`) hash every raw message and build the Merkle root inside the model weights.
3. First 32 bytes of the root seed `tor_v3_identity` (compiled Ed25519 + Tor v3 circuit) -> keypair, Tor host-key files, `.onion`.
4. `aichat.fyi` Qwen4-35B-A3B (`holowire-qwen4-35b-a3b`) produces a compact market brief JSON over the venue prices; its signed `X-Holo-Receipt` is replay-verified with the `aichat-edge` key.
5. Tor 0.4.9.8 loads the circuit-derived host keys and serves the attestation JSON at `http://<onion>/`.
6. The script fetches the onion through Tor and checks HTTP 200 + onion + Merkle root match.

## Live evidence (2026-12-17)

- Run: `scripts/oracle_onion_demo.py --seconds 2.5`
- Captured: 51 raw messages / 22,234 bytes
- In-weight SHA-256: all 51 leaves matched hashlib reference; Merkle root `3ac2244d34c754c1...` matched reference; seal 0.052s
- Market-derived onion: `dlbwj6dxx3uswbxm24apge4fqp73fuqk43jlmbwvdwu3ibmda24etzyd.onion` (in-weight Ed25519 pubkey + Tor v3 hostname matched cryptography reference)
- Tor: bootstrapped in 5.51s, circuit hostname matched Tor-written hostname, HTTP 200 via SOCKS in 9.58s, response onion + Merkle root matched
- Qwen4 brief: parsed JSON (Binance high 45101.97, Kraken low 45041.6, spread 0.134%) with verified `X-Holo-Receipt`
- Evidence: `results/oracle_onion/manifest.json`, `attestation.json`, `capture.jsonl`, `tor_response.json`
- All checks `all_ok: true`; self-run, canonical false, no trading/price-prediction claim.

## Run

```bash
cd ~/holoio
.venv/bin/python scripts/oracle_onion_demo.py --seconds 2.5
```
