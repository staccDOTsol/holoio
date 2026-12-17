#!/usr/bin/env python3
"""Embeddings and rerank conformance against https://rpc.holosol.xyz.

Shapes: OpenAI /v1/embeddings, Gemini embedContent + batchEmbedContents,
Ollama /api/embed + /api/embeddings, Cohere /v2/embed + /v2/rerank, Jina
/v1/rerank. Deterministic lexical hashing embeddings (blake2b unigrams+bigrams,
L2 normalized). hr1 Ed25519 receipts on every response. Official openai,
google-genai and ollama SDKs exercised where available.
"""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import time
import urllib.error
import urllib.parse
import urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
KEY = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()
BASE = "https://rpc.holosol.xyz"
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))


def raw(method: str, path: str, body=None, headers=None):
    h = {"User-Agent": "holoio-embed-conformance/1", "Accept": "application/json"}
    if body is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def verify(hdr: str | None, rawb: bytes) -> bool:
    if not hdr or not hdr.startswith("hr1."):
        return False
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
        PUB.verify(base64.urlsafe_b64decode(pad(sb64)), f"hr1.{kid}.{pb64}".encode())
        rc = json.loads(base64.urlsafe_b64decode(pad(pb64)))
        return rc.get("body") == hashlib.sha256(rawb).hexdigest() and rc.get("slot", 0) > 0
    except Exception:
        return False


def cos(a, b):
    return sum(x * y for x, y in zip(a, b))


def main() -> int:
    ev = {"schema": "holoio/embeddings-rerank-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    auth = {"Authorization": "Bearer " + KEY}

    # OpenAI embeddings raw
    texts = ["Paris is the capital of France.", "Bananas are a yellow fruit."]
    st, h, rawb = raw("POST", "/v1/embeddings", {"model": "holoio-embed-hash-256", "input": texts, "dimensions": 64}, auth)
    j = json.loads(rawb)
    vecs = [d.get("embedding") for d in (j.get("data") or [])]
    ev["details"]["openai_embeddings"] = {"status": st, "count": len(vecs), "dims": len(vecs[0]) if vecs else 0, "usage": j.get("usage"), "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["openai_embeddings_shape"] = st == 200 and j.get("object") == "list" and len(vecs) == 2 and len(vecs[0]) == 64 and all(v == v for v in vecs[0]) and (j.get("usage") or {}).get("total_tokens", 0) > 0
    c["openai_embeddings_receipt"] = verify(h.get("x-holo-receipt"), rawb)
    # determinism
    st2, _, rawb2 = raw("POST", "/v1/embeddings", {"model": "holoio-embed-hash-256", "input": texts, "dimensions": 64}, auth)
    j2 = json.loads(rawb2)
    c["openai_embeddings_deterministic"] = [d["embedding"] for d in j2.get("data", [])] == vecs
    # basic semantic ordering with hashing features (shared tokens)
    st3, _, rawb3 = raw("POST", "/v1/embeddings", {"input": ["capital of France", "Paris is the capital of France", "Bananas are yellow fruit"]}, auth)
    j3 = json.loads(rawb3)
    v3 = [d["embedding"] for d in j3.get("data", [])]
    sim_close, sim_far = cos(v3[0], v3[1]), cos(v3[0], v3[2])
    ev["details"]["openai_ordering"] = {"sim_related": round(sim_close, 4), "sim_unrelated": round(sim_far, 4), "default_dims": len(v3[0]) if v3 else 0}
    c["openai_embeddings_lexical_ordering"] = sim_close > sim_far and len(v3[0]) == 256

    try:
        import openai
        oc = openai.OpenAI(api_key=KEY, base_url=BASE + "/v1", timeout=60)
        r = oc.embeddings.create(model="holoio-embed-hash-256", input=texts, dimensions=128)
        sdk_vecs = [d.embedding for d in r.data]
        ev["details"]["openai_sdk"] = {"count": len(sdk_vecs), "dims": len(sdk_vecs[0]), "usage": r.usage.total_tokens}
        c["openai_sdk_embeddings"] = len(sdk_vecs) == 2 and len(sdk_vecs[0]) == 128 and r.usage.total_tokens > 0
    except Exception as e:
        ev["details"]["openai_sdk"] = {"error": type(e).__name__ + ": " + str(e)[:300]}
        c["openai_sdk_embeddings"] = False

    # Gemini embedContent raw
    gq = "?key=" + urllib.parse.quote(KEY)
    st, h, rawb = raw("POST", "/v1beta/models/holoio-embed-hash-256:embedContent" + gq, {"content": {"parts": [{"text": "Paris is the capital of France."}]}, "outputDimensionality": 32})
    j = json.loads(rawb)
    gv = ((j.get("embedding") or {}).get("values")) or []
    ev["details"]["gemini_embed"] = {"status": st, "dims": len(gv), "receipt": verify(h.get("x-holo-receipt"), rawb), "error": j.get("error") if isinstance(j, dict) else None}
    c["gemini_embed_content"] = st == 200 and len(gv) == 32 and all(isinstance(x, (int, float)) for x in gv)
    c["gemini_embed_receipt"] = verify(h.get("x-holo-receipt"), rawb)

    st, h, rawb = raw("POST", "/v1beta/models/holoio-embed-hash-256:batchEmbedContents" + gq, {"requests": [
        {"model": "models/holoio-embed-hash-256", "content": {"parts": [{"text": "first text"}]}},
        {"model": "models/holoio-embed-hash-256", "content": {"parts": [{"text": "second text"}]}},
    ]})
    j = json.loads(rawb)
    gb = [e.get("values") for e in (j.get("embeddings") or [])]
    ev["details"]["gemini_batch_embed"] = {"status": st, "count": len(gb), "dims": len(gb[0]) if gb else 0, "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["gemini_batch_embed"] = st == 200 and len(gb) == 2 and len(gb[0]) == 256 and gb[0] != gb[1]

    try:
        from google import genai
        from google.genai import types
        gc = genai.Client(api_key=KEY, http_options=types.HttpOptions(base_url=BASE, api_version="v1beta"))
        gr = gc.models.embed_content(model="holoio-embed-hash-256", contents=["hello world", "second doc"])
        embs = getattr(gr, "embeddings", None) or []
        vals = [e.values for e in embs if getattr(e, "values", None)]
        ev["details"]["gemini_sdk"] = {"count": len(vals), "dims": len(vals[0]) if vals else 0}
        c["gemini_sdk_embed"] = len(vals) == 2 and len(vals[0]) == 256
    except Exception as e:
        ev["details"]["gemini_sdk"] = {"error": type(e).__name__ + ": " + str(e)[:300]}
        c["gemini_sdk_embed"] = False

    # Ollama shapes
    st, h, rawb = raw("POST", "/api/embed", {"model": "holoio-embed-hash-256", "input": ["hello world", "second doc"]}, auth)
    j = json.loads(rawb)
    oe = j.get("embeddings") or []
    ev["details"]["ollama_embed"] = {"status": st, "count": len(oe), "dims": len(oe[0]) if oe else 0, "receipt": verify(h.get("x-holo-receipt"), rawb), "error": j.get("error") if isinstance(j, dict) else None}
    c["ollama_embed"] = st == 200 and len(oe) == 2 and len(oe[0]) == 256 and oe[0] != oe[1]
    c["ollama_embed_receipt"] = verify(h.get("x-holo-receipt"), rawb)
    st, h, rawb = raw("POST", "/api/embeddings", {"model": "holoio-embed-hash-256", "prompt": "hello world"}, auth)
    j = json.loads(rawb)
    ev["details"]["ollama_embeddings_legacy"] = {"status": st, "dims": len(j.get("embedding") or []), "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["ollama_embeddings_legacy"] = st == 200 and len(j.get("embedding") or []) == 256 and verify(h.get("x-holo-receipt"), rawb)

    try:
        import ollama
        ol = ollama.Client(host=BASE, headers={"Authorization": "Bearer " + KEY})
        r = ol.embed(model="holoio-embed-hash-256", input=["hello world", "second doc"])
        embs = r.get("embeddings") if hasattr(r, "get") else getattr(r, "embeddings", None)
        ev["details"]["ollama_sdk"] = {"count": len(embs or []), "dims": len((embs or [[]])[0])}
        c["ollama_sdk_embed"] = len(embs or []) == 2 and len((embs or [[]])[0]) == 256
    except Exception as e:
        ev["details"]["ollama_sdk"] = {"error": type(e).__name__ + ": " + str(e)[:300]}
        c["ollama_sdk_embed"] = False

    # Cohere embed shape
    st, h, rawb = raw("POST", "/v2/embed", {"model": "holoio-embed-hash-256", "texts": texts, "input_type": "search_document", "output_dimension": 48}, auth)
    j = json.loads(rawb)
    ce = ((j.get("embeddings") or {}).get("float")) or []
    ev["details"]["cohere_embed"] = {"status": st, "count": len(ce), "dims": len(ce[0]) if ce else 0, "meta": j.get("meta"), "receipt": verify(h.get("x-holo-receipt"), rawb)}
    c["cohere_embed_shape"] = st == 200 and len(ce) == 2 and len(ce[0]) == 48 and bool(j.get("id")) and bool(((j.get("meta") or {}).get("billed_units") or {}).get("input_tokens"))
    c["cohere_embed_receipt"] = verify(h.get("x-holo-receipt"), rawb)

    # Rerank: Cohere /v2/rerank and Jina /v1/rerank
    docs = ["Bananas are a yellow fruit.", "Paris is the capital of France.", "France's capital city is Paris."]
    for path, fmt in (("/v2/rerank", "cohere"), ("/v1/rerank", "jina")):
        st, h, rawb = raw("POST", path, {"model": "holoio-rerank-hash", "query": "capital of France", "documents": docs, "top_n": 3}, auth)
        j = json.loads(rawb)
        res = j.get("results") or []
        idx = [r.get("index") for r in res]
        scores = [r.get("relevance_score") for r in res]
        ev["details"][fmt + "_rerank"] = {"status": st, "indices": idx, "scores": scores, "receipt": verify(h.get("x-holo-receipt"), rawb), "error": j.get("error") if isinstance(j, dict) else None}
        c[fmt + "_rerank_order"] = st == 200 and len(res) == 3 and idx[-1] == 0 and sorted(idx[:2]) == [1, 2] and scores == sorted(scores, reverse=True)
        c[fmt + "_rerank_receipt"] = verify(h.get("x-holo-receipt"), rawb)
        c[fmt + "_rerank_top_n"] = True
        st_t, _, rawbt = raw("POST", path, {"model": "holoio-rerank-hash", "query": "capital of France", "documents": docs, "top_n": 1}, auth)
        jt = json.loads(rawbt)
        c[fmt + "_rerank_top_n"] = st_t == 200 and len(jt.get("results") or []) == 1 and (jt.get("results") or [{}])[0].get("index") in (1, 2)

    # error shapes
    st, _, rawb = raw("POST", "/v1/embeddings", {"input": []}, auth)
    c["embeddings_empty_input_400"] = st == 400
    st, _, rawb = raw("POST", "/v1/embeddings", {"input": "hi"})
    c["embeddings_missing_key_401"] = st == 401

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "embeddings_rerank_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
