# SPEC v0.13-v0.16 folded (SPEC_one.md) — §18 HOLOIO coin on Solana/pump.fun
- HOLOIO ($HOLOIO) is the bond/work token: stake for serve/verify/challenge/cairn tier; slash burns (1-β) with β=50% challenger bounty; φ=20% USDC fees to verified work; never required to buy a call.
- pump.fun launch with fixed 1B supply, zero dev buy/team/presale, work vault PDA, creator fees -> vault, crank converts SOL to HOLOIO capped 1% pool depth/window; cold start USDC φ until 30d runway; payout vault/210,240 windows.
- TWAP 7d sets bond value; p = kickback_cap/bond_value clamp [1%,10%]; p>p_max stops new listings; challenge path open.
- x402 accepts[] adds HOLOIO at 20% discount (clamp 0-40%), manipulation guard >15% 1h/7d deviation, 50% vault/50% burn.
- Other uses: bounties, agent wallets, eval bonds, personal training, priority lane, relayer pay; never buy routing/trust/canonical/audit exemption.
- Launch order: devnet test mint bond/slash/burn/bounty/vault first, then pump.fun after Gate 1 live (live headers now deployed 2026-12-17; coin not minted yet).
