# HoloIO Market Wire

Raw, free, public exchange WebSocket bytes -> pinned byte processors -> live HoloIO-1 exact model (`task=frame`) -> verified Ed25519 `hr1` receipts.

## What works

- `scripts/market_wire_capture.mjs`: Node built-in WebSocket collector, no API keys, no auth. Captures exact received bytes as base64 JSONL for public market-data streams:
  - Binance (`btcusdt@aggTrade`), Coinbase Exchange (`matches`, BTC-USD), Kraken v2 (`ticker`, BTC/USD), Bybit v5 (`publicTrade.BTCUSDT`), OKX v5 (`trades`, BTC-USDT), Hyperliquid (`trades`, BTC), Bitstamp (`live_trades_btcusdt`), Bitfinex (`trades`, tBTCUSD), Deribit (`trades.BTC_USD.100ms`).
- `scripts/market_wire_demo.py`: picks one trade-like raw message per exchange, chunks it into <=32-byte pieces (HoloIO-1 `frame` limit), sends each chunk to `https://rpc.holosol.xyz/holoio/v1/run?task=frame`, checks exact output `len_byte + chunk`, and verifies the Ed25519 receipt against `docs/HOLOIO1_PUBKEY.json` (key pinned in Solana memo `4PQxcE6w...`).
- Evidence: `results/market_wire/manifest.json` + `results/market_wire/capture.jsonl`.

## Live run evidence (2026-12-17)

- 9 exchanges connected, 277 raw messages / 85,188 raw bytes captured in 3 seconds.
- 8 sampled exchanges (Deribit sent only a subscribe ack in the 3s window): 343 live HoloIO-1 model calls, 343/343 outputs bit-exact, 343/343 receipts Ed25519-verified, live pubkey matches pin.
- Sample message sizes: Binance 168 B, Coinbase 291 B, Kraken 311 B, Bybit 93 B, OKX 88 B, Hyperliquid 8,279 B (batched trades), Bitstamp 292 B, Bitfinex 1,320 B.

## Honest limits

- Bloomberg Terminal / business feeds are licensed and not redistributable; not used. Free public crypto exchange market data only.
- HoloIO-1 `task=frame` is a byte-exact I/O organ: it length-frames raw bytes and signs receipts. It is not a price predictor, not a trading bot, and no orders/custody exist here.
- `payment: null`, `verification: unverified`, `canonical: false`, self-run, no outside verifier.
- For real finance reasoning use the Arrow router + Qwen4 finance specialist separately; the current finance specialist is synthetic-trained and not validated for trading.

## Run

```bash
cd ~/holoio
.venv/bin/python scripts/market_wire_demo.py --seconds 3
```
