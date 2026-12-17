# HoloIO deterministic MIME pipeline

Service: holoio-mime.service on lt-1 and chi-1 (`scripts/holoio_mime_server.py`, 127.0.0.1:17470, Caddy `/holoio/v1/mime/*`).
Evidence: results/mime_pipeline_conformance.json (13/13 checks true), scripts/conformance_mime.py.

Endpoints:
- GET /holoio/v1/mime/health: service status + pinned processor versions
- GET /holoio/v1/mime/processors: capabilities + replay policy
- POST /holoio/v1/mime/process: {"mime": "...", "base64": "..."} or {"text": "..."} + optional "out_mime"

Pinned processors (versions reported live):
- html_to_text (script/style stripped, entities unescaped)
- text_normalize
- json_canonicalize (sort_keys, compact)
- table_parse (CSV/TSV -> columns/rows/row_count JSON)
- pdf_layout_text (pdftotext -layout)
- ocr_text + ocr_layout_tsv + ocr_combine (tesseract 5.3.4 --psm 6 -l eng, OMP_THREAD_LIMIT=1, word boxes/conf)
- audio_decode_16k_mono_pyav (PyAV 19.1.0) + asr_transcribe (faster-whisper 1.2.1 tiny.en, beam 1, temperature 0, int8, cpu_threads 1)
- code_exec_python_isolated (python3 -I, temp cwd, minimal env, RLIMIT_CPU 3s, RLIMIT_AS 512MB, RLIMIT_NOFILE 64, RLIMIT_FSIZE 1MB, timeout 5s)
- binary_passthrough for unknown MIME types

Post-processors: text/plain, application/json, text/markdown, text/html, application/octet-stream passthrough.

Receipts: every stage has name, version, params, input_sha256, output_sha256. The hr1 Ed25519 receipt (`X-Holo-Receipt`) signs the response body and directly embeds the compact stage list, stages_root, mime_in, mime_out, input_sha, output_sha, slot and kid; conformance verifies signature, body hash, stage hashes and roots.

Honest limits: ASR model is English tiny.en; code sandbox uses process resource limits and timeout, not a network namespace/container.
