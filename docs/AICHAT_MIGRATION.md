# aichat.fyi migration to HoloIO manifest/payment index

Deployed to Cloudflare Worker `aichat-edge-compat` on 2026-12-17.

## Live changes
- `GET https://aichat.fyi/v1/models` merges the live HoloIO manifest models (`holoio-1`, `holoio-2`) alongside existing aichat base models (`staccs/Qwen3.5-9B-Ablit-Qwencoin-GGUF`) and includes `holoio_manifest` metadata.
- `GET https://aichat.fyi/holoio/v1/manifest` proxies `https://rpc.holosol.xyz/v1/models`.
- `GET https://aichat.fyi/holoio/v1/payments` proxies the draft payment index (`holoio-payments/1`, v0.51-draft); `/holoio/v1/payment-plans` and `/holoio/v1/quote` proxy too.
- `GET https://aichat.fyi/holoio/v1/run` and `/holoio/v2/run` proxy to holo-gw and pass through real X-Holo-Receipt headers.
- `GET https://aichat.fyi/.well-known/x402.json` keeps existing accepts[] and adds `holoio.manifest` + `holoio.payment_index`.
- Existing aichat routes/models remain intact; base models are not restricted to HoloIO rungs.

Evidence: `results/aichat_migration.json` (all_checks_true).
