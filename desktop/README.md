# HoloIO Desktop client

**Just use HoloIO.** One endpoint; the router picks the model and specialist, and every answer carries a signed receipt naming the model that gave it. Nobody has to work out what to run or who to pay.

Small Tkinter desktop client and CLI for HoloIO receipt gateway.

- macOS/Linux: run `./HoloIO-Desktop.command` or `python3 holoio_desktop.py`
- Windows: run `HoloIO-Desktop.bat` or `python holoio_desktop.py`
- CLI: `python3 holoio_desktop.py --cli "Reply with one word: hello"` with `HOLOIO_KEY=hs_...`

Defaults to `https://rpc.holosol.xyz/v1/chat/completions`, stores config at `~/.config/holoio/desktop.json` (0600).
Verifies `X-Holo-Receipt` body hash and Ed25519 signature against pinned holo-gw key when `cryptography` is installed.

Download: https://github.com/staccDOTsol/holoio/releases/tag/holoio-ladder-20261217
