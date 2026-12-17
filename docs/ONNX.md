# HoloIO-1 ONNX export and serving

Export: `scripts/export_holoio1_onnx.py`
Artifact: local `artifacts/holoio1.onnx`, sha256 `07a36868556863d959b53fb8d505f470beb14143fc7539dbc1d2c46d4be76308`, 21,037,954 bytes.
Published: HF `staccs/HoloIO-1-ONNX` (`model.onnx`, `holoio1_onnx_manifest.json`, `README.md`).
Serving: `holoio-onnx.service` on lt-1 and chi-1 (`scripts/holoio_onnx_server.py`, 127.0.0.1:17460, Caddy `/holoio/v1/onnx/*`), onnxruntime 1.32.0 CPUExecutionProvider.
Evidence: `results/holoio1_onnx_manifest.json`, `results/onnx_conformance.json` (10/10 checks true).

Endpoints:
- `GET /holoio/v1/onnx/health`
- `GET /holoio/v1/onnx/manifest`
- `POST /holoio/v1/onnx/run` `{"ids":[...]}` (1..128 ints 0..271) -> argmax_last, top5_last, last_logits (272 floats rounded 5), logits_sha256, run_ms; `X-Holo-Receipt` hr1 Ed25519 over exact body bytes.

Parity: graph mirrors NumpyByteLlama bit-for-bit up to float associativity: max abs diff 5.75e-06 at len 5, 1.22e-05 at 16, 1.03e-05 at 32, 1.67e-05 at 64, 6.49e-05 at 128; all argmax positions match; greedy decode matches; deterministic identical outputs on repeat.

## Weight challenge (CW1 / CN7)

Endpoints on `https://rpc.holosol.xyz`:
- `POST /holoio/v1/onnx/challenge` body `{}` or `{"slot": <finalized slot>}`: fetches slot blockhash from Solana RPC, derives prompt ids `[259] + sha256("holoio-challenge:"+slot+":"+blockhash)[:16]`, runs `holoio1_challenge.onnx` (sha256 a360f456c66e6d38fa5c0b4e7674cba044a4601907c5f027d7b5f8fef6c4c3b4, opset 18, outputs final logits + layer_2_logits + layer_4_logits) for 4 temp-0 greedy steps, returns top-5 logits at fixed layers 2/4/6 (2-decimal quantized for cross-CPU hash stability), layer hashes, challenge_hash, artifact sha, manifest_slot, f_version, node, signed with `X-Holo-Receipt`.
- `POST /holoio/v1/onnx/challenge/verify` body `{"challenge": <response>}`: recomputes reference challenge for the slot and returns `match: true/false`, expected hash, submitted hash, signed receipt. Tampered step values return `match:false`.

Evidence: results/weight_challenge_conformance.json 9/9 checks true (slot-hash prompt derivation, temp-0 argmax, layer hash recompute, independent local onnxruntime replay equal, reference verify match, tamper rejection, determinism same slot, missing body 400). Artifact uploaded to HF `staccs/HoloIO-1-ONNX` as `holoio1_challenge.onnx`.
