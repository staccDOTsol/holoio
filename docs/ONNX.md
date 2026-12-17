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
