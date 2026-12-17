# Worker gap_u21 — RESULT

## Item
- **ID:** U21 (section 21)
- **Title:** Timed optional 10s human-enter boot window; never a gate; autonomous self-steering loop with own output fed back as next input
- **Original status:** partial
- **Proposed status:** **pass** (with stated local/self-run limits)

## Justification
The missing evidence was the multi-turn autonomous self-steering path and the interactive timed 10s window. Both are now demonstrated against the **real v0.2.0 release artifacts** (verified sha256) on the Cherry server, plus deterministic tests against the unmodified shipped agent:

- **Default 10s timeout never gates:** unset `HOLOIO_HUMAN_WINDOW_S`; measured window close at **10.012s** (release rootfs container `--network none`) and **10.011s** (release ISO QEMU/KVM boot, kernel `6.6.142-0-virt`), then proceeds to boot turn and autonomous loop. Deterministic test also measured ~10s and verified no human required.
- **Interactive Enter/typed nudge:** Enter then steer line on real release rootfs closed the window in **0.001s** (did not wait 10s), emitted `HOLOIO_HUMAN_STEER`, passed `Human at console steers: ...` into the boot prompt, and the autonomous loop continued. Deterministic tests also cover direct typed line and mid-loop human nudge then resumption.
- **Self-steering feedback:** release container autonomous run produced 3 real-model turns (`boot_task`, `self_loop`, `self_loop`); release ISO QEMU run produced 3 real-model turns. In both, every `self_loop` input contains the feedback marker `Your previous output (feed it back as input and steer yourself):` and the prior turn's output tail verbatim (verified turn1→2 and turn2→3). Deterministic test additionally verifies prompt-level feedback across 4 turns and after a human nudge.
- **Receipts:** all **8 real-model hr1 receipts** (3 container autonomous + 2 container interactive + 3 QEMU ISO) verify offline with `userland/scripts/verify_receipt.py` (Ed25519 signature + output body sha256). Container state copies confirm `ai.key` mode 0600, `boot.json`, `cairns.jsonl` (cairn verifies), `receipts.jsonl`, `journal.jsonl`.
- **Summaries:** container E2E checks **22/22 + 17/17 true**; QEMU ISO E2E checks **19/19 true**; deterministic unittest **4/4 pass**.

## Files added/changed (in this worker dir)
Added:
- `tests/test_u21_userland_loop.py` — 4 deterministic tests of unmodified shipped agent (default 10s timeout + 3 self-loop turns; Enter steer; direct typed steer; mid-loop nudge then self-steer). Uses fake `llama-completion` only to make control flow deterministic; hr1 signatures/body hashes/cairns checked.
- `scripts/u21_release_e2e.py` — runs actual release rootfs in `podman run --network none` for autonomous and interactive-Enter scenarios, verifies outputs/receipts, copies `/var/lib/holoio` state.
- `scripts/u21_qemu_iso_e2e.py` — boots actual release ISO under QEMU/KVM serial stdio, default 10s window unattended, captures 3 turns, verifies receipts.
- `userland/agent/userland_agent.py`, `userland/scripts/verify_receipt.py`, `userland/SPEC.md`, `userland/results/v0.2.0/*` — fetched pristine source/evidence from `staccDOTsol/holoio-userland` main (agent sha256 `17b489c7...b7aa7c`).
- `evidence/` — raw logs, event timings, state copies, JSON summaries, receipt verification JSON, sha256 provenance, downloaded release artifacts (`evidence/download/` ~1.2GB).
- `docs/U21_EVIDENCE.md` — condensed evidence writeup.

No code changes were needed to the shipped agent: it already contains the 10s/Enter window and feedback loop; the gap was missing reproducible multi-turn/interactive evidence.

## Commands run (key)
```bash
# fetch release + source evidence
curl -sSL .../v0.2.0/amd64-rootfs.tar.gz .../v0.2.0/holoio-userland-...-amd64.iso .../v0.2.0/amd64-SHA256SUMS
curl ... raw.githubusercontent.com/staccDOTsol/holoio-userland/main/agent/userland_agent.py
sha256sum evidence/download/amd64-rootfs.tar.gz evidence/download/amd64.iso
# -> ed74d087...d4158d (rootfs, matches amd64-SHA256SUMS)
# -> 993c4447...4e4ebb (ISO, matches amd64-SHA256SUMS)

podman import --change 'ENTRYPOINT ["/init"]' evidence/download/amd64-rootfs.tar.gz localhost/u21-release-rootfs:v0.2.0

/root/holoio/.venv/bin/python -m unittest tests.test_u21_userland_loop -v
/root/holoio/.venv/bin/python scripts/u21_release_e2e.py
/root/holoio/.venv/bin/python scripts/u21_qemu_iso_e2e.py

/root/holoio/.venv/bin/python userland/scripts/verify_receipt.py --log evidence/release_container_autonomous.log
/root/holoio/.venv/bin/python userland/scripts/verify_receipt.py --log evidence/release_container_interactive_enter.log
/root/holoio/.venv/bin/python userland/scripts/verify_receipt.py --log evidence/release_qemu_iso_serial.log
```

## Test counts / results
- Deterministic agent tests: **4/4 pass** in 11.990s (`evidence/local_agent_loop_tests.log`). Assertions include 10s default timeout timing, no-gate READY, 3-turn feedback, Enter/direct steering, mid-loop nudge/resume, all hr1/cairn checks.
- Release rootfs container E2E (`--network none`, real model/release):
  - `autonomous`: **22/22 checks true**, 3 turns, 3/3 receipts valid, window **10.012s**.
  - `interactive_enter`: **17/17 checks true**, 2 turns, 2/2 receipts valid, window **0.001s**, `HUMAN_STEER` present.
- Release ISO QEMU/KVM E2E: **19/19 checks true**, 3 turns, 3/3 receipts valid, window **10.011s**.
- Offline receipt verification: **8/8 real-model hr1 receipts valid** across the three captured logs.

## Exact evidence paths
- `evidence/u21_release_container_e2e.json` (summary), `evidence/u21_release_container_e2e_run.log`
- `evidence/release_container_autonomous.log`, `.events.json`, `_state/`, `_verify_receipt.json`
- `evidence/release_container_interactive_enter.log`, `.events.json`, `_state/`, `_verify_receipt.json`
- `evidence/u21_qemu_iso_e2e.json`, `evidence/u21_qemu_iso_e2e_run.log`
- `evidence/release_qemu_iso_serial.log`, `evidence/release_qemu_iso_verify_receipt.json`
- `evidence/local_agent_loop_tests.log`
- `evidence/artifact_sha256.txt`, `evidence/source_sha256.txt`
- `docs/U21_EVIDENCE.md`

## Remaining gap / honest limitations
- All execution is **local on Cherry server against public release artifacts**; **live_deployed=false**. No external/third-party verifier or outside replay; evidence is self-run.
- QEMU ISO interactive-Enter scenario was not separately rerun; interactive Enter is verified on the release rootfs container (same shipped v0.2.0 agent/rootfs) and in deterministic agent tests. QEMU ISO verified the default 10s timeout + 3 autonomous turns.
- The 0.8B model sometimes emits repetitive text instead of a brand-new action; the mechanism (gate-free timeout, human steer injection, own-output feedback, signed receipts) is verified, while autonomous usefulness is model-quality dependent.
- Existing release `results/v0.2.0/e2e_boot_direct.json` still records `turns=1` because it uses `HOLOIO_ONESHOT=1`; left unchanged. New evidence covers the non-oneshot multi-turn loop and interactive window.

## Live vs local/sim distinction
- **Local real release execution (not live/deployed):** container rootfs (`podman --network none`) and QEMU/KVM ISO runs used the real released model (`sha256 98329d11...e99b`), real `llama-completion`, real agent, real Ed25519 receipts.
- **Local simulation (control-flow deterministic):** `tests/test_u21_userland_loop.py` used a fake `llama-completion` only to make turn text deterministic; all agent logic, timing window, signing, and verification are real.
- **Live network:** no live production deployment or live endpoint was modified or claimed.
