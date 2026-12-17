# Cairn transport policy (CA3)

Live holo-gw cairn API accepts signed `holo/cairn/1` JSON only. Legacy `qwg/cairn/1` proof-of-work submissions and PoW post shapes are rejected with HTTP 400 (`legacy qwg/cairn/1 proof-of-work path disabled; submit signed holo/cairn/1 JSON with no proof-of-work`). Historical stored posts remain readable in the store but cannot be extended through the old path.

Live signed policy: `GET https://rpc.holosol.xyz/holoio/v1/cairns/policy` (hr1 Ed25519 receipt):
- accepted_schema: `holo/cairn/1`
- legacy_qwg_pow_path: `disabled`
- pow_bits_required: `0`
- mining: `false`
- transport_neutral: `true`
- sybil_resistance: `holoio-stake-only`
- stake_tier: `{enabled: false, token: HOLOIO, tier: staked, no_pow: true, reason: HOLOIO coin not launched; stake-only tier configured, no proof-of-work fallback}` (configurable via `/etc/holowire/stake_tier.json` on nodes)

`/holoio/v1/cairns/state` includes the same policy and accepted_schema fields.

Conformance `scripts/conformance_ca3_cairn_policy.py` -> `results/ca3_cairn_policy_conformance.json` 6/6 true:
- policy endpoint signed and fields valid
- sybil resistance declared HOLOIO stake-only with stake tier token HOLOIO/no_pow
- signed legacy qwg/cairn/1 rejected 400
- legacy PoW post shape rejected 400
- signed holo/cairn/1 accepted 200 with pow_bits_required=0 and valid receipt
- state policy/counts/task consistent (rejected legacy does not increment post_count)

Honest note: stake_tier.enabled is false until HOLOIO coin launch (K items); no PoW fallback exists. Canonical remains false.
