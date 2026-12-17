#!/usr/bin/env python3
"""NVIDIA Nemotron 3.5 family discovery + Hugging Face router provider for HoloIO.

Models are discovered live from https://router.huggingface.co/v1/models (no hardcoded
serving list: an entry appears only when the router reports it with at least one live
provider). Specialist lanes are assigned dynamically from model-id family tokens and
live capability flags; they are capability-routed lanes, not fine-tuned LoRA adapters.

The local NVIDIA-Nemotron-3.5-Decision-8B service (GGUF via llama.cpp System One API)
is described in DECISION_INFO and served by scripts/holoio_decision_server.py.
"""
from __future__ import annotations

import json
import os
import pathlib
import time
import urllib.error
import urllib.request

ROUTER_MODELS_URL = "https://router.huggingface.co/v1/models"
ROUTER_CHAT_URL = "https://router.huggingface.co/v1/chat/completions"
TOKEN_PATHS = [
    "/etc/holoio/keys/hf_token",
    "/tmp/hf_valid_token",
    str(pathlib.Path.home() / ".cache" / "huggingface" / "token"),
]

_CACHE = {"ts": 0.0, "models": [], "error": None}

DECISION_INFO = {
    "id": "nvidia/NVIDIA-Nemotron-3.5-Decision-8B",
    "holoio_id": "nemotron-3.5-decision-8b",
    "object": "model",
    "owned_by": "nvidia",
    "source_url": "https://huggingface.co/nvidia/NVIDIA-Nemotron-3.5-Decision-8B-BF16",
    "github_llama_cpp_support": "https://github.com/ggml-org/llama.cpp/pull/33620",
    "license": "OpenMDW-1.1",
    "release_date": "2026-12-15",
    "total_params": "8.49B",
    "architecture": "Ministral 3 dense Transformer with bidirectional attention",
    "max_input_tokens": 131072,
    "precision": ["BF16", "NVFP4"],
    "input_output": "text or JSON state + questions -> JSON choices, yes/no probabilities (noul), rubric scores",
    "inference": "one bidirectional forward pass per read; not a chat-completion model",
    "specialists": ["decision-router", "model-router", "tool-selector", "escalation-gate", "policy-check", "triage", "structured-output"],
    "specialist_source": "purpose-built decision model + dynamic capability map",
    "canonical": False,
}

# Dynamic family-token -> specialist lane map. Order matters: first matches apply.
_FAMILY_RULES = [
    (("decision",), ["routing-decision", "model-router", "tool-selector", "escalation-gate", "policy-check", "triage", "structured-output"]),
    (("transcribe", "asr", "audio"), ["audio", "transcription", "knowledge-citation"]),
    (("embed",), ["retrieval-embedding", "rerank"]),
    (("rerank",), ["rerank", "retrieval-embedding"]),
    (("parse",), ["document-parse", "multimodal", "structured-output"]),
    (("vl", "omni", "vision"), ["multimodal", "science-medical", "knowledge-citation", "legal", "document-parse"]),
    (("lightning",), ["agent-harness", "coding", "finance", "crypto", "reasoning-decision", "structured-output", "knowledge-citation"]),
    (("bolt",), ["language", "creative-style", "structured-output", "agent-harness"]),
    (("ultra",), ["alignment-research", "science-medical", "legal", "reasoning-decision", "knowledge-citation"]),
    (("super",), ["knowledge-citation", "science-medical", "legal", "reasoning-decision", "structured-output"]),
    (("nano",), ["security", "language", "creative-style", "crypto", "structured-output"]),
]


HFINDEX_CATEGORIES = [
    "reasoning-decision", "coding", "structured-output", "science-medical", "security",
    "language", "crypto", "finance", "agent-harness", "knowledge-citation",
    "alignment-research", "creative-style", "legal", "multimodal", "retrieval-embedding",
    "language-fix", "dialogue-care", "marketing-seo",
]

_LANE_INSTRUCTIONS = {
    "reasoning-decision": "Solve with explicit, minimal reasoning and return the requested answer directly.",
    "coding": "Act as a precise coding specialist. Return correct code or exact technical answers with no filler.",
    "structured-output": "Return strictly valid JSON or the exact structured format requested; no prose outside it.",
    "science-medical": "Apply careful scientific and medical reasoning; state uncertainty where warranted.",
    "security": "Act as a security specialist. Identify risks, exploits, and concrete mitigations precisely.",
    "language": "Act as a language specialist. Follow the target language and concise style exactly.",
    "crypto": "Act as a crypto specialist. Check addresses, amounts, invariants, and calculations carefully.",
    "finance": "Act as a finance specialist. Check arithmetic, units, rates, and assumptions carefully.",
    "agent-harness": "Act as an agent-harness specialist. Produce concise actionable steps or correct tool-call arguments.",
    "knowledge-citation": "Support the answer with verifiable facts and clearly mark what is unsupported.",
    "alignment-research": "Analyze alignment and failure modes rigorously and concisely.",
    "creative-style": "Follow the requested voice, format, and length tightly.",
    "legal": "Act as a legal-analysis specialist. Distinguish requirements, risks, and non-legal-advice limits.",
    "multimodal": "Handle image/document-derived descriptions carefully and stick to the supplied evidence.",
    "retrieval-embedding": "Answer retrieval-style queries with exact matching terms and concise ranking logic.",
    "language-fix": "Correct spelling, grammar, and phrasing minimally; keep meaning and format unchanged.",
    "dialogue-care": "Respond with concise, supportive, context-aware dialogue.",
    "marketing-seo": "Write concise, specific marketing/SEO copy that follows the requested format.",
}


def lane_instruction(category: str) -> str:
    return _LANE_INSTRUCTIONS.get(category) or f"Act as a {category} specialist and follow the user's requested format exactly."


def slug_for(model_id: str) -> str:
    s = str(model_id).split("/")[-1].lower()
    if s.startswith("nvidia-"):
        s = s[len("nvidia-"):]
    for suf in ("-bf16", "-fp8", "-nvfp4"):
        if s.endswith(suf):
            s = s[:-len(suf)]
    return s


def resolve_lane(model: str) -> tuple[str, str] | None:
    """Map '<family-slug>/<hfindex-category>' to (live router model id, category)."""
    if not isinstance(model, str) or "/" not in model:
        return None
    slug, cat = model.rsplit("/", 1)
    slug = slug.split("/")[-1].lower()
    if cat not in HFINDEX_CATEGORIES:
        return None
    models = discover_models()
    if not models:
        discover_models(force=True)
        models = _CACHE["models"]
    for m in models:
        if slug_for(m["id"]) == slug:
            return m["id"], cat
    return None


def lanes_for_models() -> list[dict]:
    out = []
    for m in discover_models():
        slug = slug_for(m["id"])
        for cat in m.get("specialists") or []:
            out.append({"lane_id": f"{slug}/{cat}", "base_model": m["id"], "category": cat,
                        "endpoint": "https://rpc.holosol.xyz/v1/chat/completions",
                        "providers": m.get("providers"), "context_length": m.get("context_length")})
    return out


def load_hf_token() -> str:
    tok = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN") or ""
    if tok.strip():
        return tok.strip()
    for p in TOKEN_PATHS:
        try:
            t = pathlib.Path(p).read_text().strip()
            if t:
                return t
        except Exception:
            continue
    return ""


def _http_json(url: str, token: str, timeout: float = 8.0) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token, "User-Agent": "holoio-nvidia-family/1", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def specialists_for(model_id: str, providers: list | None = None) -> list[str]:
    low = str(model_id).lower()
    out: list[str] = []
    for tokens, lanes in _FAMILY_RULES:
        if any(t in low for t in tokens):
            for lane in lanes:
                if lane not in out:
                    out.append(lane)
    live = [p for p in (providers or []) if isinstance(p, dict) and p.get("status") == "live"]
    if any(p.get("supports_structured_output") for p in live) and "structured-output" not in out:
        out.append("structured-output")
    if any(p.get("supports_tools") for p in live) and "agent-harness" not in out:
        out.append("agent-harness")
    primary = list(out)
    # Full hfindex category matrix: strong lanes first, then every remaining hfindex category
    for cat in HFINDEX_CATEGORIES:
        if cat not in out:
            out.append(cat)
    return out or list(HFINDEX_CATEGORIES)


def _is_primary(model_id: str, lane: str) -> bool:
    low = str(model_id).lower()
    if lane in ("multimodal", "document-parse"):
        return any(t in low for t in ("vl", "omni", "vision"))
    if lane in ("agent-harness", "coding"):
        return "lightning" in low or "bolt" in low
    if lane in ("alignment-research", "science-medical"):
        return "ultra" in low or "super" in low
    if lane in ("finance", "crypto"):
        return "lightning" in low or "nano" in low
    if lane == "structured-output":
        return True
    return False


def discover_models(force: bool = False, ttl: float = 60.0) -> list[dict]:
    now = time.time()
    if not force and _CACHE["models"] and now - _CACHE["ts"] < ttl:
        return list(_CACHE["models"])
    token = load_hf_token()
    if not token:
        _CACHE["error"] = "missing_hf_token"
        return list(_CACHE["models"])
    try:
        j = _http_json(ROUTER_MODELS_URL, token, timeout=8.0)
        out = []
        for m in j.get("data") or []:
            mid = str(m.get("id") or "")
            if "nemotron" not in mid.lower():
                continue
            providers = m.get("providers") or []
            live = [p for p in providers if isinstance(p, dict) and p.get("status") == "live"]
            if not live:
                continue
            ctx = max([int(p.get("context_length") or 0) for p in live] or [0]) or None
            out.append({
                "id": mid,
                "holoio_id": mid,
                "model": mid,
                "object": "model",
                "owned_by": "nvidia",
                "source": "huggingface-router",
                "available": True,
                "listed": True,
                "canonical": False,
                "self_run": False,
                "chat": True,
                "context_length": ctx,
                "providers": [p.get("provider") for p in live],
                "supports_tools": any(p.get("supports_tools") for p in live),
                "supports_structured_output": any(p.get("supports_structured_output") for p in live),
                "specialists": specialists_for(mid, live),
                "primary_specialists": [x for x in (specialists_for(mid, live)) if x not in HFINDEX_CATEGORIES or _is_primary(mid, x)],
                "specialist_source": "dynamic-family-map/2 (full hfindex category matrix prompt-routed lanes, not fine-tuned LoRA)",
                "listed_reason": "live Hugging Face router probe reported model with live providers",
                "source_url": "https://huggingface.co/" + mid,
            })
        out.sort(key=lambda x: x["id"])
        _CACHE.update({"ts": now, "models": out, "error": None})
    except Exception as e:
        _CACHE["error"] = type(e).__name__ + ": " + str(e)[:160]
    return list(_CACHE["models"])


def resolve_model_id(model: str) -> str | None:
    models = discover_models()
    if not models:
        discover_models(force=True)
        models = _CACHE["models"]
    for m in models:
        if m["id"] == model:
            return m["id"]
    low = str(model or "").lower()
    for m in models:
        if m["id"].lower() == low:
            return m["id"]
    return None


def is_family_model(model: str) -> bool:
    return resolve_model_id(model) is not None or resolve_lane(model) is not None


def router_chat(session: str, model: str, body: dict, timeout: float = 150.0) -> dict:
    """OpenAI-compatible chat through HF router for a discovered Nemotron model."""
    token = load_hf_token()
    lane = resolve_lane(model)
    lane_cat = None
    if lane is not None:
        resolved_req, lane_cat = lane
    else:
        resolved_req = resolve_model_id(model)
    if not token or not resolved_req:
        raw = json.dumps({"error": {"message": "model not in live Hugging Face router Nemotron discovery", "type": "invalid_request_error", "code": "model_not_found"}}).encode()
        return {"status": 404, "json": json.loads(raw), "headers": {}, "raw": raw}
    msgs = list(body.get("messages") or [])
    if lane_cat:
        instr = lane_instruction(lane_cat) + " [Dynamic specialist lane: " + lane_cat + "]"
        if msgs and msgs[0].get("role") == "system":
            first = dict(msgs[0]); first["content"] = instr + "\n" + str(first.get("content") or "")
            msgs[0] = first
        else:
            msgs.insert(0, {"role": "system", "content": instr})
    fwd = {"model": resolved_req, "messages": msgs, "stream": False}
    for k in ("max_tokens", "max_completion_tokens", "temperature", "top_p", "stop", "seed", "response_format", "tools", "tool_choice", "presence_penalty", "frequency_penalty", "reasoning"):
        if k in body and body[k] is not None:
            fwd[k] = body[k]
    if "max_tokens" not in fwd and "max_completion_tokens" not in fwd:
        fwd["max_tokens"] = 256
    # Default reasoning off: avoids hidden thinking tokens burning budget and leaving content null.
    if "reasoning" not in fwd:
        fwd["reasoning"] = {"enabled": False}
    req = urllib.request.Request(ROUTER_CHAT_URL, data=json.dumps(fwd).encode(), method="POST", headers={
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "holoio-nvidia-family/1",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            hdrs = {k.lower(): v for k, v in r.headers.items()}
            parsed = json.loads(raw)
            resolved = str(parsed.get("model") or resolved_req)
            if lane_cat:
                parsed["holoio_lane"] = {"category": lane_cat, "base_model": resolved_req, "lane_id": slug_for(resolved_req) + "/" + lane_cat,
                                         "note": "dynamic prompt-routed capability lane; not a fine-tuned LoRA"}
                resolved = slug_for(resolved_req) + "/" + lane_cat
            hdrs["x-aichat-resolved-model"] = resolved
            hdrs["x-holoio-provider"] = "huggingface-router:" + str(parsed.get("provider") or "unknown")
            if lane_cat:
                hdrs["x-holoio-lane"] = lane_cat
            return {"status": r.status, "json": parsed, "headers": hdrs, "raw": raw}
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = {"error": {"message": raw.decode("utf-8", "replace")[:400], "type": "upstream_error"}}
        return {"status": e.code, "json": parsed, "headers": {k.lower(): v for k, v in e.headers.items()}, "raw": raw}
    except Exception as e:
        raw = json.dumps({"error": {"message": str(e)[:300], "type": "upstream_error"}}).encode()
        return {"status": 502, "json": json.loads(raw), "headers": {}, "raw": raw}


def catalog_payload() -> dict:
    """Payload for /holoio/v1/nvidia/models (discovered family + local decision model)."""
    models = discover_models()
    decision = dict(DECISION_INFO)
    try:
        meta = json.loads(pathlib.Path("/opt/holoio-decision/artifact.json").read_text())
        decision["artifact"] = meta
    except Exception:
        pass
    lanes: dict[str, list[str]] = {}
    for m in models:
        for lane in m.get("specialists") or []:
            lanes.setdefault(lane, []).append(m["id"])
    for lane in decision.get("specialists") or []:
        if decision["holoio_id"] not in lanes.setdefault(lane, []):
            lanes[lane].append(decision["holoio_id"])
    return {
        "schema": "holoio/nvidia-family/1",
        "source": ROUTER_MODELS_URL,
        "discovered_unix": int(_CACHE["ts"]) or int(time.time()),
        "discovery_error": _CACHE["error"],
        "router_models": models,
        "local_decision_model": decision,
        "specialist_lanes": {k: sorted(v) for k, v in sorted(lanes.items())},
        "canonical": False,
    }


if __name__ == "__main__":
    print(json.dumps(catalog_payload(), indent=2))
