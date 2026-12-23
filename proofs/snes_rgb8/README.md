# HoloIO-1 byte readback at SNES resolution

**172,032 of 172,032 bytes matched.** The offline [inspector](https://github.com/staccDOTsol/holoio/releases/download/holoio-rgb8-proof-v1/HoloIO-RGB8.html) embeds one original synthetic frame. Open the downloaded file, point at a pixel or use the arrow keys, then choose **Download .rgb** to save the exact headerless stream. The [receipt](receipt.json) records the frame, crop and checkpoint digests, coordinates, predictions and failures.

The input is 256 × 224 RGB8, top left first, 768 bytes per row, with no header, padding or alpha. Each channel is an unsigned byte. The model sees short raw byte prompts. Host code supplies addresses and assembles predictions. A separate fitted filter finds the sprite. This experiment does not establish unassisted visual reasoning, game play or live capture.

| Test | Observed result |
| --- | --- |
| Greedy two-byte echo | 86,016 independent prompts in the MLX sweep. All ended with EOS and returned both bytes. NumPy reproduced the frame with 118 distinct prompts and reuse. |
| Coordinates | 12 pixels, both axes, both record orders, both queries. 96/96 four-byte selections with separated candidates. |
| Crop | 48/48 words from an 8 × 8 crop with separated row keys. All 192 bytes matched. |
| Adjacent keys, ordinary generation | **132/144** correct. The crop failed. 116 word pairs had different values. |
| Adjacent keys, one token per rotation | **576/576** correct. 376 queries had different candidate bytes. The crop matched. |
| Host geometry on predicted bytes | 57,344 pixels, 57,120 right neighbors and 57,088 down neighbors matched the independent array. No horizontal wrap. |
| Fitted locator | 16/16 exact top-left positions and crops. Both one-pixel moves tracked. Zero detections on the absent case, two on the duplicate case. |

## Run offline

Use the repository root, the existing HoloIO Python environment and a local copy of the published HoloIO-1 checkpoint. The CLI checks its SHA-256 before loading. No model, image, emulator, ROM, network service or package is fetched. The recorded run used Python 3.12.14, NumPy 2.5.5, safetensors 0.8.0 and MLX 0.32.5. The runtime modules match commit `7ff109ac8da7bf385661eaefb2c7c4a73418226e`.

```sh
export PYTHONPATH=.
python -B proofs/snes_rgb8/test_proof.py -v
python -B proofs/snes_rgb8/proof.py --checkpoint results/holoio-1-clean.safetensors \
    --mlx-sweep --out rgb8-run
cmp rgb8-run/receipt.json proofs/snes_rgb8/receipt.json
python -B proofs/snes_rgb8/proof.py --checkpoint results/holoio-1-clean.safetensors \
    --check-raw rgb8-run/frame.rgb
```

Use a fresh output directory. It contains `index.html`, `frame.rgb` and `receipt.json`. Without `--mlx-sweep`, the CLI runs the NumPy path, reports zero uncached MLX prompts and omits that backend digest by setting it to null. The final command verifies an existing raw file against the pinned synthetic fixture before repeating inference. The unit tests include isolated doubles for failure injection. Actual inference runs in the CLI.

## What was measured

- `holoio.corpus.prompt_for` builds `BOS, task, literal bytes, SEP`. `reader.py` uses the frozen `NumpyByteLlama.forward` and the optional canonical MLX `generate_batched` path. Greedy steps feed back only generated tokens. Invalid controls, early or missing EOS and mismatches fail the exact echo path. No target substitution or oracle retries. Disabling the LM head in memory must break the control, and restoring it must recover the original response.
- `T_FRAME` length-prefixes bytes. It has no raster semantics. Here `T_ECHO` runs on two-byte chunks because longer repeated strings can fail. Three bytes of value 111 failed the exact test. Each RGB triple spans two chunks. The offset of channel `c` is `3 * (256*y + x) + c`. At (21, 0) the channels 99, 21, 203 occupy offsets 63, 64, 65. At (127, 111) the channels 255, 255, 245 start at 85,629.
- `T_CTX` takes two key/value records and a query key. Each value is four raw bytes. Host code selects candidates, tests both keys and reverses record order at each pixel. The separated comparison uses a shift of 112 modulo the axis length. This comparison was chosen during development after observing failures on neighboring values. Both results remain in the receipt. The last column uses a preceding byte to avoid reading into the next row.
- The adjacent test pairs neighboring coordinates and successive crop rows. Its second protocol rotates **both** four-byte candidates through all four cyclic shifts. Each prompt predicts just the first byte. Host code concatenates the four predictions in order. This measures next-token lookup, with no EOS or multi-byte generation claim. No answer-dependent choice of rotation, voting or repair occurs. The 11 × 11 inspector zoom is a display aid.
- `scene.fit` learns a single 8 × 8 ridge filter and threshold on three decoded calibration frames. Features are red minus blue, scaled by 255. Training includes shifted negatives and decoys. `locate` scans every legal origin on the model readback with no access to seed, expected position or frame generator. The test split contains 11 predefined positions plus five further fixed challenges. It varies position, palette and background for one known sprite design. No claim extends to unseen sprite classes. The synthetic proof does not depend on any archived screenshot.

## Reference digests

| SHA-256 | Value |
| --- | --- |
| HoloIO-1 weights | `4cad764072a70523573cc0e312b7be039fb86ebbe98624ae59b049de2b5f5b9f` |
| RGB8 frame | `87eb3407190ae138459774c765f6a5662d939e5917052dc5e6d2ec74a3c169c7` |
| Crop at (123, 107) | `51ab4ea93ed5fbf4a252a92ba732574bb24638565d20700d9ccaa50ff63c8217` |

The proof has no service, startup or configuration changes. For rollback, revert the single proof commit and withdraw its standalone release. Existing checkpoints and inference code are unchanged.
