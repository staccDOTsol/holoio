# Structured output and grammar-constrained decoding

Evidence: results/constrained_output_conformance.json (18/18 checks true)
Scripts: scripts/conformance_constrained.py, scripts/holoio_onnx_server.py, scripts/holoio_openai_adapter.py

## Grammar-constrained greedy decode (HoloIO-1 ONNX integer path)

Live endpoints on https://rpc.holosol.xyz:
- POST /holoio/v1/onnx/constrained: {"grammar": "<GBNF>", "prompt_ids": [259], "max_tokens": 32}
- POST /holoio/v1/onnx/json_schema: {"schema": {JSON Schema 2020-12 subset}, "prompt_ids": [259], "max_tokens": 96}

Implementation: GBNF tokenizer/parser -> regex AST -> Thompson byte NFA; JSON Schema subset compiles to the same AST/NFA. At each step the ONNX forward pass produces logits for current ids, bytes not allowed by the NFA transition set are masked, and the highest-logit allowed byte (or EOS 257 if accepting) is chosen greedily. Deterministic repeat, exact local onnxruntime replay byte-identical, outputs validated with jsonschema, hr1 Ed25519 receipts over exact response bytes. Example outputs: {"ok":true}, [4-7], {"ok":true,"n":3,"name":"3m","tags":["j","m"]}, {"mode":"c","code":"cmw","ok":true}.

Supported GBNF subset: rules with ::=, literals with escapes, character classes [a-z0-9] and negated classes, alternation |, sequence, * + ?, grouping (), non-recursive rule refs.
Supported JSON Schema subset: const, enum, type (object, array, string, integer, number, boolean, null), properties/required/additionalProperties false, items/minItems/maxItems, minLength/maxLength, pattern ^[..]+$, minimum/maximum.
Honest limits: recursive GBNF rules, anyOf/oneOf/$ref not supported.

## Routed model response_format / responseSchema

- OpenAI /v1/chat/completions: response_format {"type":"json_schema","json_schema":{"name","schema","strict"}} and {"type":"json_object"} -> schema instruction + JSON extraction + schema validation + one retry; header X-Holoio-Schema-Validated true/false; official openai 3.72.0 SDK pass; hr1 receipt.
- Gemini generateContent / streamGenerateContent: generationConfig responseSchema + responseMimeType application/json -> JSON mode with schema validation; streaming SSE returns validated JSON text; hr1 receipts.
- Routed commercial models are guided by prompt + parse + validate + retry rather than token-level grammar masks; token-level constrained greedy decode is live on HoloIO-1 ONNX.
