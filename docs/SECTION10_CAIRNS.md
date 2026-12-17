# Section 10 full cairn coverage (FT10 / CA9)

`scripts/section10_cairns_full.py` -> `results/section10_cairns_full.json` all checks true.

- Steps 10.1 through 10.8 (8 steps) each written as signed `holo/cairn/1` claim -> result -> verify triple (24 cairns total), distinct worker and verifier keys, eval_set_hash + tolerance_band, all <=2000 canonical bytes.
- Transport A: live holo-gw POST /holoio/v1/cairns accepts all 24 signed holo/cairn/1 cairns; tampered signature rejected 400 (CA3 legacy PoW path disabled).
- Transport B: Hugging Face dataset `staccs/holoio-cairns` files `section10/<hash>.json` uploaded and re-read; all 24 signatures verify.
- Two independent anchorers (player-1 / player-2 Solana keypairs) build same Merkle root `d5ddf6bd...`, upload leaf list, and send Solana memo anchor transactions:
  - `49gd7C9RTPG6oFfizrTcAjkBY6AggUvLNRHjN5bq1xAW1nBNwynbSTZ1FAfCPThzbgPmmjAzjWnmjGxn86MSifLo`
  - `5rmWuT2FNvfVAqgm5FbgBj1UKvZYJncJhfdhGmkphz8kEY3qx3Pr2aBjEpTTy8RqT7dZXvBsiMwWaUX92Rs3TTGD`
- f manifest is identical from anchorer1 leaves, anchorer2 leaves, and union (24 unique hashes); all 8 results verified by distinct verifier key.
- Honest caveat: worker/verifier keys are configured distinct keys; staked tier is pending HOLOIO coin launch (stake_tier.enabled false), canonical false.
