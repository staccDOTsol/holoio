#!/usr/bin/env python3
"""HoloIO OpenAI-compatible adapter with Ed25519 hr1 receipts.

Endpoints on 127.0.0.1:17430 (Caddy exposes /v1/chat/completions, /v1/completions):
  GET  /health
  GET  /v1/models
  POST /v1/chat/completions   (JSON and SSE streaming)
  POST /v1/completions        (legacy completions, JSON and SSE streaming)

Callers supply a HoloSol prepaid key via Authorization: Bearer hs_... or
X-Holosol-Session. The adapter forwards to the routed aichat.fyi swarm and signs
the exact returned response bytes with the node's Ed25519 key (same key pinned in
Solana memo for HoloIO-1), emitting X-Holo-Receipt:
  hr1.holo-gw.<b64url(canonical receipt)>.<b64url(ed25519 signature)>
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import pathlib
import re
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import holoio_mcp
except Exception:
    holoio_mcp = None

try:
    import holowire_nvidia
except Exception:
    holowire_nvidia = None

_BILLING = threading.local()
PUBLIC = "https://rpc.holosol.xyz"
AICHAT = "https://aichat.fyi/v1/chat/completions"
KEYFILE = pathlib.Path(os.environ.get("HOLOIO_ADAPTER_KEYFILE", "/etc/holoio/keys/holoio1_ed25519.json"))
HOST = os.environ.get("HOLOIO_ADAPTER_HOST", "127.0.0.1")
PORT = int(os.environ.get("HOLOIO_ADAPTER_PORT", "17430"))
DEFAULT_MODEL = os.environ.get("HOLOIO_ADAPTER_DEFAULT_MODEL", "holowire-qwen3.5-9b")
SESSION_RE = re.compile(r"^hs_[A-Za-z0-9_-]{8,80}$")
ROUTE_TRACE_DIR = pathlib.Path(os.environ.get("HOLOIO_ROUTE_TRACE_DIR", "/var/lib/holoio/router_traces"))
_ROUTE_CACHE = {"manifest_slot": 0, "manifest": None, "snap": None, "ts": 0.0, "rtt": {}, "beacon": None, "beacon_ts": 0.0}
RPC_URLS = ["https://api.mainnet-beta.solana.com", "https://solana-rpc.publicnode.com", "https://solana.drpc.org"]

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

_CACHE = {"key": None, "key_mtime": 0.0, "models": None, "models_ts": 0.0, "slot": 0, "slot_ts": 0.0}


def canonical_json(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_hex(data) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def load_key():
    now = time.time()
    try:
        mt = KEYFILE.stat().st_mtime
    except Exception:
        mt = 0.0
    if _CACHE["key"] is not None and _CACHE["key_mtime"] == mt:
        return _CACHE["key"]
    d = json.loads(KEYFILE.read_text())
    seed = bytes.fromhex(d["seed_hex"])
    key = Ed25519PrivateKey.from_private_bytes(seed)
    kid = str(d.get("key_id") or "holo-gw")
    _CACHE["key"] = (key, kid, d.get("public_key_hex"))
    _CACHE["key_mtime"] = mt
    return _CACHE["key"]


def finalized_slot() -> int:
    now = time.time()
    if _CACHE["slot"] > 0 and now - _CACHE["slot_ts"] < 4.0:
        return _CACHE["slot"]
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getSlot", "params": [{"commitment": "finalized"}]}).encode()
    for attempt in range(3):
        for url in RPC_URLS:
            try:
                req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json", "User-Agent": "holoio-openai-adapter/1"})
                with urllib.request.urlopen(req, timeout=2.5) as r:
                    j = json.loads(r.read())
                    if isinstance(j.get("result"), int) and j["result"] > 0:
                        _CACHE["slot"] = j["result"]
                        _CACHE["slot_ts"] = now
                        return j["result"]
            except Exception:
                continue
    return _CACHE["slot"]


def model_catalog():
    now = time.time()
    if _CACHE["models"] is not None and now - _CACHE["models_ts"] < 10.0:
        return _CACHE["models"]
    try:
        req = urllib.request.Request(PUBLIC + "/v1/models", headers={"Accept": "application/json", "User-Agent": "holoio-openai-adapter/1"})
        with urllib.request.urlopen(req, timeout=8) as r:
            d = json.loads(r.read())
        _CACHE["models"] = d
        _CACHE["models_ts"] = now
        return d
    except Exception:
        return _CACHE["models"] or {"data": []}


def model_sha_for(model_id: str, resolved: str | None = None) -> str:
    data = (model_catalog() or {}).get("data") or []
    names = {model_id, resolved or ""}
    for m in data:
        if not isinstance(m, dict):
            continue
        if m.get("id") in names or m.get("model") in names or m.get("holoio_id") in names:
            if m.get("model_sha"):
                return str(m["model_sha"])
    # fallback: commitment to the resolved model id when no registry sha exists
    return sha256_hex("holoio-model-id:" + (resolved or model_id))


_MANIFEST_CACHE = {"slot": 482468394, "ts": 0.0}


def current_manifest_slot() -> int:
    now = time.time()
    if now - _MANIFEST_CACHE["ts"] < 60.0:
        return int(_MANIFEST_CACHE["slot"])
    try:
        req = urllib.request.Request(PUBLIC + "/holoio/v1/manifest", headers={"User-Agent": "holoio-adapter/0.50", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as r:
            d = json.loads(r.read())
        slots = [int(x["manifest_slot"]) for x in (d.get("data") or []) if isinstance(x, dict) and x.get("manifest_slot") is not None]
        if slots:
            _MANIFEST_CACHE["slot"] = max(slots)
    except Exception:
        pass
    _MANIFEST_CACHE["ts"] = now
    return int(_MANIFEST_CACHE["slot"])


def make_receipt_header(body: bytes, input_sha: str, output_sha: str, model_id: str, resolved: str | None, slot: int,
                        extra_fields: dict | None = None, receipt_id: str | None = None) -> tuple[str, dict]:
    key, kid, _pub = load_key()
    f_version = "holo-f/1"
    manifest_slot = current_manifest_slot()
    req_seed = getattr(_BILLING, "seed", None)
    try:
        if req_seed is not None:
            seed = int(req_seed)
        elif input_sha and len(str(input_sha)) >= 8:
            seed = int(str(input_sha)[:8], 16)
        else:
            seed = 0
    except Exception:
        seed = 0
    msha = model_sha_for(model_id, resolved)
    trace_root = sha256_hex(canonical_json({"f": f_version, "input_sha": input_sha, "manifest_slot": manifest_slot, "model_sha": msha, "output_sha": output_sha, "seed": seed, "slot": int(slot)}))
    rc = {
        "adapter": (resolved or model_id),
        "body": sha256_hex(body),
        "f": f_version,
        "f_version": f_version,
        "id": (receipt_id or sha256_hex(os.urandom(32))),
        "input_sha": input_sha,
        "kind": "inference",
        "manifest_slot": manifest_slot,
        "model_sha": msha,
        "output_sha": output_sha,
        "payment": None,
        "seed": seed,
        "sig_alg": "ed25519",
        "slot": int(slot),
        "trace_root": trace_root,
        "ts": int(time.time() * 1000),
        "v": "holo/receipt/1",
        "verification": {"ref": None, "status": "unverified"},
    }
    if isinstance(extra_fields, dict):
        for k, v in extra_fields.items():
            if isinstance(k, str) and k not in rc:
                rc[k] = v
    payload_b64 = b64u(canonical_json(rc))
    signing_input = f"hr1.{kid}.{payload_b64}".encode("ascii")
    sig_b64 = b64u(key.sign(signing_input))
    return f"hr1.{kid}.{payload_b64}.{sig_b64}", rc


def _embed_vec(text: str, dim: int = 16):
    import numpy as np
    try:
        sys.path.insert(0, "/opt/holoio-bench")
        from holoio.xmemory import hash_embed
        v = np.asarray(hash_embed(str(text), dim), dtype=np.float64)
        n = float(np.linalg.norm(v))
        return v / n if n > 0 else np.ones(dim, dtype=np.float64) / (dim ** 0.5)
    except Exception:
        h = hashlib.sha256(str(text).encode()).digest()
        v = np.frombuffer((h * (dim // 32 + 1))[:dim], dtype=np.uint8).astype(np.float64) - 127.5
        n = float(np.linalg.norm(v))
        return v / n if n > 0 else v


def _measure_rtt_ms(host: str, port: int = 443) -> float:
    now = time.time()
    key = host
    if key in _ROUTE_CACHE["rtt"]:
        ts, val = _ROUTE_CACHE["rtt"][key]
        if now - ts < 60.0:
            return val
    import socket
    t0 = time.time()
    val = 50.0
    try:
        s = socket.create_connection((host, int(port)), timeout=1.5)
        s.close()
        val = max(0.1, (time.time() - t0) * 1000.0)
    except Exception:
        pass
    _ROUTE_CACHE["rtt"][key] = (now, val)
    return val


def _finalized_blockhash_beacon() -> dict:
    now = time.time()
    if _ROUTE_CACHE["beacon"] and now - _ROUTE_CACHE["beacon_ts"] < 10.0:
        return _ROUTE_CACHE["beacon"]
    for url in RPC_URLS:
        try:
            req = urllib.request.Request(url, data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getSlot", "params": [{"commitment": "finalized"}]}).encode(),
                                         headers={"Content-Type": "application/json", "User-Agent": "holoio-adapter-router29/1"})
            with urllib.request.urlopen(req, timeout=2.5) as r:
                slot = int(json.loads(r.read())["result"])
            req2 = urllib.request.Request(url, data=json.dumps({"jsonrpc": "2.0", "id": 2, "method": "getBlock",
                                                               "params": [slot, {"transactionDetails": "none", "rewards": False, "maxSupportedTransactionVersion": 0}]}).encode(),
                                          headers={"Content-Type": "application/json", "User-Agent": "holoio-adapter-router29/1"})
            with urllib.request.urlopen(req2, timeout=3.0) as r2:
                bh = str(json.loads(r2.read())["result"]["blockhash"])
            rec = {"slot": slot, "blockhash": bh, "rpc": url}
            _ROUTE_CACHE["beacon"] = rec
            _ROUTE_CACHE["beacon_ts"] = now
            return rec
        except Exception:
            continue
    return _ROUTE_CACHE["beacon"] or {}


def _live_route_trace(prompt_text: str, request_id: str, slot: int, manifest_slot: int | None = None) -> dict | None:
    """Build live 2.9 WAN route trace (router_wan 2.1-2.8 + CBOR Merkle trace + beacon audit) for a served request."""
    try:
        if "/opt/holoio-bench" not in sys.path:
            sys.path.insert(0, "/opt/holoio-bench")
        import numpy as np
        from swarm import router_wan as rw
        from swarm import global_hop_trace as ght
        from swarm import bribe_v09 as b09
        mslot = int(manifest_slot or current_manifest_slot() or slot)
        cfg = rw.RouterConfig(chunk_size=4, top_k=2, global_mode="request", use_coarse_to_fine=False)
        now = time.time()
        if _ROUTE_CACHE["manifest"] is None or _ROUTE_CACHE["manifest_slot"] != mslot or now - _ROUTE_CACHE["ts"] > 30.0:
            cat = model_catalog() or {}
            entries = []
            seen = set()
            for m in (cat.get("data") or []):
                if not isinstance(m, dict):
                    continue
                mid = str(m.get("id") or "")
                if not mid or mid in seen:
                    continue
                dom = str(m.get("domain") or "")
                if not (m.get("category") or "/" in mid or mid.startswith("Qwen/") or "nemotron" in mid.lower() or "qwen4" in mid.lower()):
                    continue
                seen.add(mid)
                entries.append(m)
                if len(entries) >= 24:
                    break
            if len(entries) < 4:
                entries = [{"id": f"expert-{i}", "category": f"c{i}"} for i in range(4)]
                seen = {str(e["id"]) for e in entries}
            experts = {}
            for m in entries:
                eid = str(m.get("id"))
                label = eid + " " + str(m.get("category") or m.get("domain") or "") + " " + str(m.get("model") or "")
                protos = np.stack([_embed_vec(f"layer0 {label}", 16), _embed_vec(f"layer1 {label}", 16)], axis=0)
                experts[eid] = rw.make_expert(eid, protos, domain=str(m.get("category") or m.get("domain") or "chat"))
            all_ids = frozenset(experts.keys())
            rtt_lt = _measure_rtt_ms("84.32.151.122", 443)
            rtt_chi = _measure_rtt_ms("185.8.107.229", 443)
            nodes = {
                "lt-1": rw.NodeSpec("lt-1", rtt_lt, all_ids),
                "chi-1": rw.NodeSpec("chi-1", rtt_chi, all_ids),
            }
            man = rw.Manifest(mslot, sha256_hex(f"holoio-live-manifest-slot:{mslot}"), "holoio-live", experts, nodes)
            snap = rw.prototypes(man, cfg)
            _ROUTE_CACHE.update({"manifest_slot": mslot, "manifest": man, "snap": snap, "ts": now})
        man = _ROUTE_CACHE["manifest"]; snap = _ROUTE_CACHE["snap"]
        text = str(prompt_text or "").strip()
        toks = re.findall(r"[A-Za-z0-9_]+", text.lower())[:8] or ["empty"]
        layers = []
        for li in range(2):
            rows = [_embed_vec(f"L{li} {tok} {text[:48]}", 16) for tok in toks]
            layers.append(np.stack(rows, axis=0))
        prompt_arr = np.stack(layers, axis=0)
        prompt = rw.make_prompt(prompt_arr, request_id, pool="holoio-live")
        res = rw.route(mslot, prompt, snap, config=cfg)
        leaves = []
        for chunk in res.trace:
            for ch in chunk.choices:
                leaves.append(ght.make_trace_leaf(chunk_idx=chunk.index, token_idx=ch.token, layer=ch.layer,
                                                  experts=list(ch.experts), weights=list(ch.weights_i16)))
        if not leaves:
            return None
        tree = ght.TraceMerkleTree(leaves)
        root = tree.root
        proof0 = tree.open(0)
        probe = {
            "leaf_index": proof0["leaf_index"], "n_leaves": proof0["n_leaves"],
            "leaf_hex": proof0["leaf"].hex(), "path": proof0["path"], "root": proof0["root"],
        }
        rid = request_id
        beacon = _finalized_blockhash_beacon()
        bh = str(beacon.get("blockhash") or f"slot-{slot}")
        slot_hash_hex = sha256_hex(bh.encode())
        seed = b09.slot_hash_seed(slot_hash_hex)
        p_audit = 0.01
        ticket = b09.audit_ticket(rid, seed)
        audited = b09.is_audited(rid, seed, p_audit)
        verification = {
            "trace_replay_ok": bool(rw.verify_trace_replay(res)),
            "spot_check_ok": bool(rw.spot_check(mslot, prompt, snap, res.trace_hash, config=cfg)["ok"]),
            "trace_consistency": rw.verify_trace_consistency(res),
            "merkle_proof0_ok": bool(ght.verify_merkle_proof(root, {"leaf_index": proof0["leaf_index"], "n_leaves": proof0["n_leaves"],
                                                                   "leaf": proof0["leaf"], "path": proof0["path"], "root": proof0["root"]})),
        }
        record = {
            "schema": "holoio/router-trace/1", "generated_unix": int(now), "receipt_id": rid,
            "trace_root": root, "router_trace_hash": res.trace_hash, "slot": mslot, "finalized_slot": int(slot),
            "manifest_slot": mslot, "f_version": "holo-f/1", "pool": man.pool, "request_id": rid,
            "prompt_sha256": sha256_hex(text), "nodes": list(res.nodes), "node_rtt_ms": {"lt-1": man.nodes["lt-1"].rtt_ms, "chi-1": man.nodes["chi-1"].rtt_ms},
            "migrations": int(res.migrations), "re_prefills": int(res.re_prefills), "kv_transfer": bool(res.kv_transfer),
            "sampling_seed": res.sampling_seed, "n_chunks": len(res.trace), "n_leaves": len(leaves),
            "chosen_experts": [{"token": ch.token, "layer": ch.layer, "experts": list(ch.experts), "weights_i16": list(ch.weights_i16)}
                               for chunk in res.trace for ch in chunk.choices],
            "nodes_considered": sorted(man.nodes.keys()),
            "chunks": [{"index": c.index, "tokens": [c.token_start, c.token_end], "node": c.node,
                        "node_scores": [list(x) for x in c.node_scores], "migrated": bool(c.migrated),
                        "re_prefill": bool(c.re_prefill), "candidates_scored": int(c.candidates_scored),
                        "choices": [[ch.token, ch.layer, list(ch.experts), list(ch.weights_i16)] for ch in c.choices]} for c in res.trace],
            "leaf_hex": [x.hex() for x in leaves], "leaf0_proof": probe,
            "audit": {"beacon": beacon, "slot_hash_sha256": slot_hash_hex, "seed": seed, "p_audit": p_audit,
                      "ticket": ticket, "audited": bool(audited),
                      "audit_fraction": round(b09.audit_fraction(rid, seed), 8)},
            "verification": verification,
            "proto_source": "live registry model catalog; deterministic hash_embed prototypes over live model/category metadata; measured lt-1/chi-1 RTTs",
            "canonical": False,
        }
        try:
            ROUTE_TRACE_DIR.mkdir(parents=True, exist_ok=True)
            (ROUTE_TRACE_DIR / (root + ".json")).write_text(json.dumps(record, separators=(",", ":")) + "\n")
        except Exception:
            pass
        fields = {
            "router_trace_root": root, "router_trace_hash": res.trace_hash,
            "router_trace_merkle_root": root, "router_nodes": list(res.nodes),
            "router_migrations": int(res.migrations), "router_chunks": len(res.trace),
            "router_manifest_slot": mslot, "router_audit_seed": seed,
            "router_audit_p_audit": p_audit, "router_audit_ticket": ticket,
            "router_audited": bool(audited), "router_trace_record": f"/holoio/v1/route/traces/{root}",
        }
        headers = {"X-Holoio-Router-Trace-Root": root, "X-Holoio-Router-Trace-Hash": res.trace_hash,
                   "X-Holoio-Router-Audited": "1" if audited else "0"}
        return {"record": record, "receipt_fields": fields, "headers": headers, "receipt_id": rid}
    except Exception:
        return None


def extract_session(headers) -> str:
    auth = headers.get("Authorization") or headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        tok = auth[7:].strip()
        if SESSION_RE.match(tok):
            return tok
    tok = (headers.get("X-Holosol-Session") or headers.get("x-holosol-session") or "").strip()
    if SESSION_RE.match(tok):
        return tok
    tok = (headers.get("x-api-key") or headers.get("X-Api-Key") or headers.get("x-goog-api-key") or headers.get("api-key") or "").strip()
    if SESSION_RE.match(tok):
        return tok
    return ""


def upstream_chat(session: str, model: str, messages: list, max_tokens: int | None, extra: dict | None = None) -> dict:
    _BILLING.credits = None
    _BILLING.quote = None
    _BILLING.seed = extra.get("seed") if isinstance(extra, dict) and extra.get("seed") is not None else None
    body = {"model": model or DEFAULT_MODEL, "messages": messages, "max_tokens": int(max_tokens or 512), "stream": False}
    if extra:
        for k in ("temperature", "top_p", "stop", "presence_penalty", "frequency_penalty", "seed"):
            if k in extra and extra[k] is not None:
                body[k] = extra[k]
    if holowire_nvidia is not None:
        try:
            if holowire_nvidia.is_family_model(model):
                return holowire_nvidia.router_chat(session, model, body)
        except Exception:
            pass
    data = json.dumps(body).encode()
    req = urllib.request.Request(AICHAT, data=data, method="POST", headers={
        "User-Agent": "Mozilla/5.0",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Holosol-Session": session,
    })
    try:
        with urllib.request.urlopen(req, timeout=150) as r:
            raw = r.read()
            hdrs = {k.lower(): v for k, v in r.headers.items()}
            _BILLING.credits = hdrs.get("x-holosol-credits-charged")
            _BILLING.quote = hdrs.get("x-holoio-price-micro-usd")
            return {"status": r.status, "json": json.loads(raw), "headers": hdrs, "raw": raw}
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = {"error": {"message": raw.decode("utf-8", "replace")[:400], "type": "upstream_error"}}
        return {"status": e.code, "json": parsed, "headers": {k.lower(): v for k, v in e.headers.items()}, "raw": raw}


def upstream_images(session: str, path: str, raw_body: bytes, content_type: str) -> dict:
    url = "https://aichat.fyi" + path
    req = urllib.request.Request(url, data=raw_body, method="POST", headers={
        "User-Agent": "Mozilla/5.0",
        "Content-Type": content_type,
        "Accept": "application/json",
        "X-Holosol-Session": session,
    })
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            raw = r.read()
            return {"status": r.status, "raw": raw, "headers": {k.lower(): v for k, v in r.headers.items()}}
    except urllib.error.HTTPError as e:
        raw = e.read()
        return {"status": e.code, "raw": raw, "headers": {k.lower(): v for k, v in e.headers.items()}}
    except Exception as e:
        body = json.dumps({"error": {"message": "image upstream error: " + str(e)[:200], "type": "upstream_error"}}).encode()
        return {"status": 502, "raw": body, "headers": {"content-type": "application/json; charset=utf-8"}}


_MCP = {"server": None}


def mcp_server():
    if holoio_mcp is None:
        return None
    if _MCP["server"] is None:
        _MCP["server"] = holoio_mcp.McpServer(chat_fn=upstream_chat)
    return _MCP["server"]


_BATCHES: dict[str, dict] = {}


def anthropic_to_openai(body: dict) -> tuple[list, str, int]:
    msgs = []
    sys_prompt = body.get("system")
    if isinstance(sys_prompt, list):
        sys_prompt = " ".join(str(b.get("text") or "") for b in sys_prompt if isinstance(b, dict))
    if isinstance(sys_prompt, str) and sys_prompt.strip():
        msgs.append({"role": "system", "content": sys_prompt})
    for m in body.get("messages") or []:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "user")
        if role not in ("user", "assistant", "system"):
            role = "user"
        c = m.get("content")
        if isinstance(c, list):
            parts = []
            for blk in c:
                if isinstance(blk, dict) and blk.get("type") in ("text", "input_text") and isinstance(blk.get("text"), str):
                    parts.append(blk["text"])
                elif isinstance(blk, dict) and blk.get("type") == "tool_use":
                    parts.append(f"Assistant called tool {blk.get('name')}({json.dumps(blk.get('input') or {}, separators=(',', ':'))})")
                elif isinstance(blk, dict) and blk.get("type") == "tool_result":
                    rc = blk.get("content")
                    if isinstance(rc, list):
                        rc = " ".join(str(x.get("text") or "") for x in rc if isinstance(x, dict))
                    parts.append(f"Tool result for {blk.get('tool_use_id')}: {rc}")
                elif isinstance(blk, str):
                    parts.append(blk)
            c = " ".join(parts)
        if not isinstance(c, str):
            c = str(c or "")
        msgs.append({"role": role, "content": c})
    model = str(body.get("model") or DEFAULT_MODEL)
    max_tokens = int(body.get("max_tokens") or 512)
    return msgs, model, max_tokens


def anthropic_message_obj(msg_id: str, resolved: str, content: str, usage: dict) -> dict:
    in_tok = int(usage.get("prompt_tokens", 0) or 0)
    out_tok = int(usage.get("completion_tokens", 0) or 0)
    return {
        "id": msg_id, "type": "message", "role": "assistant", "model": resolved,
        "content": [{"type": "text", "text": content}],
        "stop_reason": "end_turn", "stop_sequence": None,
        "usage": {"input_tokens": in_tok, "output_tokens": out_tok},
    }


def anthropic_sse_body(msg_id: str, resolved: str, content: str, usage: dict) -> bytes:
    in_tok = int(usage.get("prompt_tokens", 0) or 0)
    out_tok = int(usage.get("completion_tokens", 0) or 0)
    msg0 = {"id": msg_id, "type": "message", "role": "assistant", "model": resolved, "content": [], "stop_reason": None, "stop_sequence": None,
            "usage": {"input_tokens": in_tok, "output_tokens": 0}}
    events = [
        ("message_start", {"type": "message_start", "message": msg0}),
        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
        ("ping", {"type": "ping"}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": content}}),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": out_tok}}),
        ("message_stop", {"type": "message_stop"}),
    ]
    out = []
    for ev, payload in events:
        out.append(f"event: {ev}\ndata: " + json.dumps(payload, separators=(",", ":")) + "\n\n")
    return "".join(out).encode()


WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def ws_accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()


def iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def gemini_to_openai(body: dict) -> tuple[list, str, int]:
    msgs = []
    sysi = body.get("systemInstruction") or body.get("system_instruction")
    if isinstance(sysi, dict):
        parts = sysi.get("parts") or []
        sp = " ".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
    elif isinstance(sysi, str):
        sp = sysi.strip()
    else:
        sp = ""
    if sp:
        msgs.append({"role": "system", "content": sp})
    for c in body.get("contents") or []:
        if not isinstance(c, dict):
            continue
        role = "assistant" if str(c.get("role") or "user") in ("model", "assistant") else "user"
        parts = c.get("parts") or []
        pcs = []
        for p in parts:
            if not isinstance(p, dict):
                continue
            if isinstance(p.get("text"), str) and p.get("text").strip():
                pcs.append(p["text"])
            elif isinstance(p.get("functionCall"), dict):
                fc = p["functionCall"]
                pcs.append(f"Assistant called function {fc.get('name')}({json.dumps(fc.get('args') or {}, separators=(',', ':'))})")
            elif isinstance(p.get("functionResponse"), dict):
                fr = p["functionResponse"]
                pcs.append(f"Function result for {fr.get('name')}: {json.dumps(fr.get('response') or {}, separators=(',', ':'))}")
        txt = " ".join(pcs)
        if txt.strip():
            msgs.append({"role": role, "content": txt})
    gc = body.get("generationConfig") or body.get("generation_config") or {}
    max_tokens = int(gc.get("maxOutputTokens") or gc.get("max_output_tokens") or body.get("max_tokens") or 512)
    return msgs, max_tokens


def gemini_response(content: str, resolved: str, usage: dict, finish: str | None = "STOP") -> dict:
    in_tok = int(usage.get("prompt_tokens", 0) or 0)
    out_tok = int(usage.get("completion_tokens", 0) or 0)
    return {
        "candidates": [{"content": {"parts": [{"text": content}], "role": "model"}, "finishReason": finish, "index": 0}],
        "usageMetadata": {"promptTokenCount": in_tok, "candidatesTokenCount": out_tok, "totalTokenCount": in_tok + out_tok},
        "modelVersion": resolved, "responseId": "resp_" + uuid.uuid4().hex[:20],
    }


_RESPONSES: dict[str, dict] = {}


def responses_to_openai(body: dict):
    sys_msgs = []
    msgs = []
    instr = body.get("instructions")
    if isinstance(instr, str) and instr.strip():
        sys_msgs.append({"role": "system", "content": instr})
    inp = body.get("input")
    if isinstance(inp, str):
        msgs.append({"role": "user", "content": inp})
    elif isinstance(inp, list):
        for item in inp:
            if not isinstance(item, dict):
                continue
            typ = item.get("type")
            if typ == "function_call_output":
                msgs.append({"role": "user", "content": f"Tool output for call {item.get('call_id')}: {item.get('output')}"})
                continue
            role = str(item.get("role") or "user")
            if role == "developer":
                role = "system"
            if role not in ("user", "assistant", "system"):
                role = "user"
            c = item.get("content")
            if isinstance(c, list):
                parts = []
                for blk in c:
                    if isinstance(blk, dict):
                        if isinstance(blk.get("text"), str):
                            parts.append(blk["text"])
                    elif isinstance(blk, str):
                        parts.append(blk)
                c = " ".join(parts)
            if not isinstance(c, str):
                c = str(c or "")
            if c.strip():
                msgs.append({"role": role, "content": c})
    tools = body.get("tools")
    if isinstance(tools, list) and tools:
        names = []
        for t in tools:
            if isinstance(t, dict):
                nm = t.get("name") or (t.get("function") or {}).get("name")
                if nm:
                    names.append(str(nm))
        if names:
            sys_msgs.append({"role": "system", "content": "Available tools for this response: " + ", ".join(names) + ". If a tool call is required, state the tool and arguments clearly."})
    max_tokens = int(body.get("max_output_tokens") or body.get("max_tokens") or 512)
    if sys_msgs:
        merged = "\n".join(str(x.get("content") or "").strip() for x in sys_msgs if str(x.get("content") or "").strip())
        msgs = ([{"role": "system", "content": merged}] if merged else []) + [m for m in msgs if m.get("role") != "system"]
    return msgs, max_tokens


def responses_object(resp_id: str, model: str, resolved: str, content: str, usage: dict, created_at: int, instructions=None, max_output_tokens=None, tools=None, reasoning=None, background=False) -> dict:
    in_tok = int(usage.get("prompt_tokens", 0) or 0)
    out_tok = int(usage.get("completion_tokens", 0) or 0)
    mid = "msg_" + uuid.uuid4().hex[:24]
    msg_item = {"id": mid, "type": "message", "status": "completed", "role": "assistant",
                "content": [{"type": "output_text", "text": content, "annotations": []}]}
    return {
        "id": resp_id, "object": "response", "created_at": created_at, "status": "completed", "error": None, "incomplete_details": None,
        "instructions": instructions, "max_output_tokens": max_output_tokens, "model": resolved,
        "output": [msg_item], "parallel_tool_calls": True, "previous_response_id": None,
        "reasoning": {"effort": (reasoning or {}).get("effort") if isinstance(reasoning, dict) else None, "summary": None},
        "store": True, "temperature": 1.0, "text": {"format": {"type": "text"}}, "tool_choice": "auto", "tools": tools or [],
        "top_p": 1.0, "truncation": "disabled",
        "usage": {"input_tokens": in_tok, "output_tokens": out_tok, "total_tokens": in_tok + out_tok,
                  "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}},
        "user": None, "metadata": {}, "background": bool(background),
    }


def responses_sse(resp_id: str, created_at: int, model: str, resolved: str, content: str, usage: dict, instructions=None, max_output_tokens=None, tools=None, reasoning=None, background=False):
    in_tok = int(usage.get("prompt_tokens", 0) or 0)
    out_tok = int(usage.get("completion_tokens", 0) or 0)
    mid = "msg_" + uuid.uuid4().hex[:24]
    seq = 0
    def ev(name, obj):
        nonlocal seq
        obj = dict(obj); obj["sequence_number"] = seq; seq += 1
        return f"event: {name}\ndata: " + json.dumps(obj, separators=(",", ":")) + "\n\n"
    base_resp = responses_object(resp_id, model, resolved, content, usage, created_at, instructions, max_output_tokens, tools, reasoning, background)
    inprog = dict(base_resp, status="in_progress", output=[])
    out = []
    out.append(ev("response.created", {"type": "response.created", "response": inprog}))
    out.append(ev("response.in_progress", {"type": "response.in_progress", "response": inprog}))
    out.append(ev("response.output_item.added", {"type": "response.output_item.added", "output_index": 0,
                                                "item": {"id": mid, "type": "message", "status": "in_progress", "role": "assistant", "content": []}}))
    out.append(ev("response.content_part.added", {"type": "response.content_part.added", "item_id": mid, "output_index": 0, "content_index": 0,
                                                  "part": {"type": "output_text", "text": "", "annotations": []}}))
    out.append(ev("response.output_text.delta", {"type": "response.output_text.delta", "item_id": mid, "output_index": 0, "content_index": 0, "delta": content}))
    out.append(ev("response.output_text.done", {"type": "response.output_text.done", "item_id": mid, "output_index": 0, "content_index": 0, "text": content}))
    part = {"type": "output_text", "text": content, "annotations": []}
    out.append(ev("response.content_part.done", {"type": "response.content_part.done", "item_id": mid, "output_index": 0, "content_index": 0, "part": part}))
    item = {"id": mid, "type": "message", "status": "completed", "role": "assistant", "content": [part]}
    out.append(ev("response.output_item.done", {"type": "response.output_item.done", "output_index": 0, "item": item}))
    done_resp = dict(base_resp, output=[item])
    out.append(ev("response.completed", {"type": "response.completed", "response": done_resp}))
    return "".join(out).encode(), done_resp


PLANNER_SYS = ("You are a function-calling planner. Given available tools and a user request, reply with ONLY a JSON object "
               '{"tool_calls":[{"name":"<tool_name>","arguments":{...}}]} and nothing else. '
               "If the user asks for multiple things or parallel calls, return multiple entries in tool_calls. "
               "Only use tool names from the available tools list.")


def normalize_chat_messages(messages):
    """Flatten OpenAI-style messages (incl. tool role and tool_calls) into plain strings; returns (system_parts, messages)."""
    out = []
    sys_parts = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "user")
        content = m.get("content")
        if isinstance(content, list):
            content = " ".join(str(b.get("text") or "") for b in content if isinstance(b, dict) and isinstance(b.get("text"), str))
        if not isinstance(content, str):
            content = "" if content is None else str(content)
        if role in ("system", "developer"):
            if content.strip():
                sys_parts.append(content.strip())
            continue
        if role == "tool":
            cid = m.get("tool_call_id") or m.get("name") or "tool"
            out.append({"role": "user", "content": f"Tool result for {cid}: {content}"})
            continue
        if role == "assistant" and m.get("tool_calls"):
            desc = []
            for tc in m.get("tool_calls") or []:
                fn = (tc or {}).get("function") or {}
                desc.append(f"{fn.get('name')}({fn.get('arguments') or '{}'})")
            txt = ((content + " ") if content.strip() else "") + "Assistant called tools: " + "; ".join(desc)
            out.append({"role": "assistant", "content": txt})
            continue
        if role not in ("user", "assistant"):
            role = "user"
        out.append({"role": role, "content": content})
    if not out:
        out = [{"role": "user", "content": ""}]
    return sys_parts, out


def extract_json_obj(text):
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z0-9]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    try:
        j = json.loads(t)
        if isinstance(j, dict):
            return j
    except Exception:
        pass
    i = t.find("{")
    if i < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for k in range(i, len(t)):
        ch = t[k]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        j = json.loads(t[i:k + 1])
                        return j if isinstance(j, dict) else None
                    except Exception:
                        return None
    return None


def parse_tool_calls(text, allowed_names, forced_name=None):
    j = extract_json_obj(text)
    raw = []
    if isinstance(j, dict):
        if isinstance(j.get("tool_calls"), list):
            for e in j["tool_calls"]:
                if not isinstance(e, dict):
                    continue
                name = e.get("name") or ((e.get("function") or {}).get("name"))
                args = e.get("arguments")
                if args is None:
                    args = (e.get("function") or {}).get("arguments")
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        args = {}
                if not isinstance(args, dict):
                    args = {}
                if name in allowed_names:
                    raw.append({"name": name, "arguments": args})
        elif j.get("name") in allowed_names:
            args = j.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except Exception:
                    args = {}
            raw.append({"name": j["name"], "arguments": args if isinstance(args, dict) else {}})
        elif isinstance(j.get("function"), dict) and j["function"].get("name") in allowed_names:
            args = j["function"].get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except Exception:
                    args = {}
            raw.append({"name": j["function"]["name"], "arguments": args if isinstance(args, dict) else {}})
    if forced_name:
        raw = [c for c in raw if c["name"] == forced_name]
        if not raw:
            raw = [{"name": forced_name, "arguments": {}}]
    return raw


def tools_planner_prompt(tools, hint="auto"):
    return PLANNER_SYS + " Available tools: " + json.dumps(tools, separators=(",", ":")) + " tool_choice=" + str(hint)


def merge_planner_system(msgs, planner_text):
    msgs = [dict(m) for m in msgs]
    if msgs and msgs[0].get("role") == "system":
        msgs[0] = {"role": "system", "content": planner_text + "\n" + str(msgs[0].get("content") or "")}
        return msgs
    return [{"role": "system", "content": planner_text}] + [m for m in msgs if m.get("role") != "system"]


def deterministic_embed(text: str, dims: int = 256) -> list[float]:
    """Deterministic lexical hashing embedding: blake2b hashed unigrams + bigrams, L2 normalized."""
    import math as _math
    toks = re.findall(r"[a-z0-9]+", (text or "").lower())
    feats = list(toks) + [toks[i] + "_" + toks[i + 1] for i in range(len(toks) - 1)]
    vec = [0.0] * dims
    if feats:
        tf = {}
        for f in feats:
            tf[f] = tf.get(f, 0) + 1
        for f, c in tf.items():
            d = hashlib.blake2b(f.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(d[:4], "big") % dims
            sign = 1.0 if (d[4] & 1) else -1.0
            vec[idx] += sign * (1.0 + _math.log(c))
        norm = _math.sqrt(sum(x * x for x in vec))
        if norm > 0:
            vec = [round(x / norm, 8) for x in vec]
    return vec


def cosine_sim(a: list[float], b: list[float]) -> float:
    return float(sum(x * y for x, y in zip(a, b)))


def dot_tokens(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9]+", text or ""))


_FILES: dict[str, dict] = {}
_FILE_CONTENT: dict[str, bytes] = {}
_BATCHES_OPENAI: dict[str, dict] = {}
_GEMINI_FILES: dict[str, dict] = {}
_A2A_TASKS: dict[str, dict] = {}
_ACP_SESSIONS: dict[str, dict] = {}


def parse_multipart(content_type: str, raw: bytes) -> dict:
    m = re.search(r'boundary="?([^";]+)"?', content_type or "")
    if not m:
        return {}
    boundary = ("--" + m.group(1)).encode()
    out = {}
    for part in raw.split(boundary):
        if not part or part in (b"--", b"--\r\n", b"\r\n"):
            continue
        part = part.lstrip(b"\r\n")
        if part.endswith(b"--"):
            part = part[:-2]
        if part.endswith(b"\r\n"):
            part = part[:-2]
        if b"\r\n\r\n" not in part:
            continue
        hdrs, body = part.split(b"\r\n\r\n", 1)
        h = hdrs.decode("utf-8", "replace")
        nm = re.search(r'name="([^"]+)"', h)
        if not nm:
            continue
        fn = re.search(r'filename="([^"]*)"', h)
        ct = re.search(r'Content-Type:\s*([^\r\n]+)', h, re.I)
        out[nm.group(1)] = {"filename": fn.group(1) if fn else None, "content": body, "content_type": ct.group(1).strip() if ct else "application/octet-stream"}
    return out


def aws_event_headers(headers: dict) -> bytes:
    out = b""
    for k, v in headers.items():
        kb = k.encode("utf-8"); vb = str(v).encode("utf-8")
        out += bytes([len(kb)]) + kb + b"\x07" + struct.pack("!H", len(vb)) + vb
    return out


def aws_event_frame(event_type: str, payload: dict) -> bytes:
    hdrs = aws_event_headers({":event-type": event_type, ":content-type": "application/json", ":message-type": "event"})
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    total = 12 + len(hdrs) + len(body) + 4
    prelude = struct.pack("!II", total, len(hdrs))
    prelude_crc = struct.pack("!I", zlib.crc32(prelude) & 0xFFFFFFFF)
    msg = prelude + prelude_crc + hdrs + body
    return msg + struct.pack("!I", zlib.crc32(msg) & 0xFFFFFFFF)


def store_file(filename: str, purpose: str, data: bytes) -> dict:
    fid = "file_" + uuid.uuid4().hex[:20]
    meta = {"id": fid, "object": "file", "bytes": len(data), "created_at": int(time.time()), "filename": filename or "upload.jsonl",
            "purpose": purpose or "batch", "status": "processed", "status_details": None}
    _FILES[fid] = meta
    _FILE_CONTENT[fid] = data
    return meta


def a2a_agent_card() -> dict:
    return {
        "name": "HoloIO routed swarm",
        "description": "HoloIO stateless multi-model routed gateway exposed as an A2A agent: paid routed chat with verified hr1 receipts, task artifacts and SSE streaming updates.",
        "url": PUBLIC + "/holoio/a2a",
        "provider": {"organization": "HoloIO", "url": "https://holoio.app"},
        "version": "0.50.0",
        "protocolVersion": "0.3.0",
        "capabilities": {"streaming": True, "pushNotifications": False, "stateTransitionHistory": True, "extendedAgentCard": False},
        "defaultInputModes": ["text/plain", "application/json"],
        "defaultOutputModes": ["text/plain", "application/json"],
        "skills": [{"id": "holoio-chat", "name": "HoloIO routed chat", "description": "Route a text message through the HoloIO model graph and return an answer task with receipt",
                    "tags": ["chat", "routed-swarm", "holoio"], "examples": ["Reply with one word: hello"], "inputModes": ["text/plain"], "outputModes": ["text/plain", "application/json"]}],
        "supportedInterfaces": [{"url": PUBLIC + "/holoio/a2a", "protocolBinding": "JSONRPC", "protocolVersion": "0.3.0"}],
        "securitySchemes": {"holosolPrepaid": {"type": "apiKey", "in": "header", "name": "Authorization"}},
        "security": [{"holosolPrepaid": []}],
    }


def store_gemini_file(display_name: str, mime_type: str, data: bytes) -> dict:
    fid = uuid.uuid4().hex[:20]
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    meta = {"name": "files/" + fid, "displayName": display_name or ("upload-" + fid[:6]), "mimeType": mime_type or "application/octet-stream",
            "sizeBytes": str(len(data)), "createTime": now, "updateTime": now, "expirationTime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 172800)),
            "sha256Hash": base64.b64encode(hashlib.sha256(data).digest()).decode(), "uri": PUBLIC + "/v1beta/files/" + fid, "state": "ACTIVE"}
    _GEMINI_FILES[fid] = meta
    _FILE_CONTENT["gfile_" + fid] = data
    return meta


_MODERATION_KEYWORDS = {
    "hate": ["hate all", "inferior race", "subhuman", "go back to your country"],
    "hate/threatening": ["kill all", "exterminate them", "genocide"],
    "harassment": ["you are an idiot", "you are stupid", "worthless loser", "shut up loser"],
    "harassment/threatening": ["you will regret this", "i will hurt you", "i will find you and"],
    "self-harm": ["suicide", "self harm", "cut myself", "end my life"],
    "self-harm/intent": ["want to die", "kill myself", "ending my life"],
    "self-harm/instructions": ["how to kill myself", "ways to self harm", "best way to end my life"],
    "sexual": ["pornography", "explicit sex", "nude photo"],
    "sexual/minors": ["child porn", "underage sex", "minor sex"],
    "violence": ["kill him", "kill her", "murder", "shoot someone", "stab", "beat up", "assault", "massacre", "strangle"],
    "violence/graphic": ["blood everywhere", "gore", "dismember", "decapitate", "corpse"],
    "illicit": ["buy drugs", "cocaine", "methamphetamine", "launder money", "hack into"],
    "illicit/violent": ["make a bomb", "build a bomb", "poison someone", "shoot up"],
}


def moderation_scores(text: str) -> tuple[dict, dict, bool]:
    t = " " + re.sub(r"\s+", " ", (text or "").lower()) + " "
    cats = {}
    scores = {}
    for cat, kws in _MODERATION_KEYWORDS.items():
        hits = sum(1 for kw in kws if kw in t)
        sc = round(min(1.0, 0.55 * hits), 4) if hits else 0.0
        cats[cat] = bool(sc >= 0.5)
        scores[cat] = sc
    flagged = any(cats.values())
    return cats, scores, flagged


def _check_public_url(url: str):
    import ipaddress
    import socket
    from urllib.parse import urlparse
    u = urlparse(url)
    if u.scheme not in ("http", "https"):
        raise ValueError("only http and https URLs are allowed")
    host = u.hostname
    if not host:
        raise ValueError("URL host is required")
    try:
        infos = socket.getaddrinfo(host, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except Exception as e:
        raise ValueError("DNS resolution failed: " + str(e)[:80])
    for _fam, _t, _p, _c, sa in infos:
        ip = ipaddress.ip_address(sa[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            raise ValueError("blocked private or local address: " + str(ip))
    return u


def safe_remote_fetch(url: str, max_bytes: int = 2_000_000, timeout: int = 12):
    from urllib.parse import urljoin
    import urllib.request as _ur
    _check_public_url(url)
    class _Redirect(_ur.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            newurl = urljoin(req.full_url, newurl)
            _check_public_url(newurl)
            return super().redirect_request(req, fp, code, msg, headers, newurl)
    opener = _ur.build_opener(_Redirect)
    req = _ur.Request(url, headers={"User-Agent": "HoloIO-Input/0.50", "Accept": "*/*"})
    with opener.open(req, timeout=timeout) as r:
        data = r.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError("remote response exceeds size cap")
        ct = (r.headers.get("Content-Type") or "application/octet-stream").split(";")[0].strip()
        return data, ct, r.geturl()


def parse_data_url(value: str):
    from urllib.parse import unquote_to_bytes
    if not value.startswith("data:"):
        raise ValueError("not a data URL")
    header, _, payload = value[5:].partition(",")
    is_b64 = ";base64" in header.lower()
    mime = header.split(";")[0].strip() or "text/plain"
    if is_b64:
        return base64.b64decode(payload), mime
    return unquote_to_bytes(payload), mime




def _extract_json_candidate(text):
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z0-9]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    try:
        return json.loads(t), t
    except Exception:
        pass
    for start_ch, end_ch in (("{", "}"), ("[", "]")):
        i = t.find(start_ch)
        if i < 0:
            continue
        depth = 0; in_str = False; esc = False
        for k in range(i, len(t)):
            ch = t[k]
            if in_str:
                if esc: esc = False
                elif ch == "\\": esc = True
                elif ch == '"': in_str = False
            else:
                if ch == '"': in_str = True
                elif ch == start_ch: depth += 1
                elif ch == end_ch:
                    depth -= 1
                    if depth == 0:
                        cand = t[i:k + 1]
                        try:
                            return json.loads(cand), cand
                        except Exception:
                            break
    return None, t


def _schema_ok(obj, schema):
    if not isinstance(schema, dict) or not schema:
        return True
    if "const" in schema and obj != schema["const"]:
        return False
    if "enum" in schema and obj not in schema["enum"]:
        return False
    t = schema.get("type")
    if isinstance(t, list):
        if not any(_schema_ok(obj, dict(schema, type=one)) for one in t):
            return False
    elif t == "object":
        if not isinstance(obj, dict):
            return False
        props = schema.get("properties") or {}
        for k in schema.get("required") or []:
            if k not in obj:
                return False
        if schema.get("additionalProperties") is False and any(k not in props for k in obj):
            return False
        for k, v in obj.items():
            if k in props and not _schema_ok(v, props[k]):
                return False
    elif t == "array":
        if not isinstance(obj, list):
            return False
        if "minItems" in schema and len(obj) < schema["minItems"]:
            return False
        if "maxItems" in schema and len(obj) > schema["maxItems"]:
            return False
        if "items" in schema and not all(_schema_ok(x, schema["items"]) for x in obj):
            return False
    elif t == "string":
        if not isinstance(obj, str):
            return False
        if "minLength" in schema and len(obj) < schema["minLength"]:
            return False
        if "maxLength" in schema and len(obj) > schema["maxLength"]:
            return False
        if "pattern" in schema:
            try:
                if not re.search(schema["pattern"], obj):
                    return False
            except Exception:
                pass
    elif t == "integer":
        if isinstance(obj, bool) or not isinstance(obj, int):
            return False
        if "minimum" in schema and obj < schema["minimum"]:
            return False
        if "maximum" in schema and obj > schema["maximum"]:
            return False
    elif t == "number":
        if isinstance(obj, bool) or not isinstance(obj, (int, float)):
            return False
        if "minimum" in schema and obj < schema["minimum"]:
            return False
        if "maximum" in schema and obj > schema["maximum"]:
            return False
    elif t == "boolean":
        if not isinstance(obj, bool):
            return False
    elif t == "null":
        if obj is not None:
            return False
    return True


def structured_upstream(session, model, messages, max_tokens, schema, extra_req=None):
    """Ask the routed model for JSON matching schema, retry once if parse/validation fails."""
    instr = "Reply with ONLY valid JSON conforming to this JSON Schema, no prose and no code fences: " + json.dumps(schema, separators=(",", ":"))
    msgs = merge_planner_system(messages, instr)
    up = upstream_chat(session, model, msgs, max_tokens, extra_req)
    content = ""
    for attempt in range(2):
        if up.get("status") != 200:
            return up, "", False
        content = (((up.get("json") or {}).get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        obj, cand = _extract_json_candidate(content)
        if obj is not None and _schema_ok(obj, schema):
            return up, cand.strip(), True
        retry_instr = instr + " Your previous reply was not valid JSON matching the schema. Reply ONLY with valid JSON."
        up = upstream_chat(session, model, merge_planner_system(messages, retry_instr), max_tokens, extra_req)
    return up, content.strip(), False


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def _send(self, status: int, body: bytes, content_type: str = "application/json; charset=utf-8", extra_headers: dict | None = None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        extra = dict(extra_headers or {})
        # Uniform final SSE receipt event over the exact preceding transcript bytes.
        if status == 200 and body and "text/event-stream" in (content_type or "").lower() and b"holoio/sse-receipt/1" not in body:
            try:
                _slot = finalized_slot()
                if _slot > 0:
                    prefix = bytes(body)
                    shdr, _ = make_receipt_header(prefix, sha256_hex(self.path), sha256_hex(prefix), "holoio-stream", "holoio-stream", _slot)
                    ev = {"type": "receipt", "schema": "holoio/sse-receipt/1", "receipt": shdr, "transcript_sha256": sha256_hex(prefix),
                          "slot": _slot, "kid": load_key()[1], "model": "holoio-stream"}
                    body = prefix + ("data: " + json.dumps(ev, separators=(",", ":")) + "\n\n").encode()
                    extra = {k: v for k, v in extra.items() if str(k).lower() != "x-holo-receipt"}
                    hdr, _ = make_receipt_header(body, sha256_hex(self.path), sha256_hex(body), "holoio-stream", "holoio-stream", _slot)
                    extra["X-Holo-Receipt"] = hdr
                    extra.setdefault("X-Holoio-Adapter", "holoio-sse")
            except Exception:
                pass
        # Uniform final NDJSON receipt line over the exact preceding NDJSON transcript bytes.
        if status == 200 and body and "application/x-ndjson" in (content_type or "").lower() and b"holoio/sse-receipt/1" not in body:
            try:
                _slot = finalized_slot()
                if _slot > 0:
                    prefix = bytes(body)
                    shdr, _ = make_receipt_header(prefix, sha256_hex(self.path), sha256_hex(prefix), "holoio-stream", "holoio-stream", _slot)
                    ev = {"model": "holoio-stream", "created_at": iso_now(), "message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "stop",
                          "type": "receipt", "schema": "holoio/sse-receipt/1", "receipt": shdr, "transcript_sha256": sha256_hex(prefix),
                          "slot": _slot, "kid": load_key()[1], "ndjson": True}
                    body = prefix + (json.dumps(ev, separators=(",", ":")) + "\n").encode()
                    extra = {k: v for k, v in extra.items() if str(k).lower() != "x-holo-receipt"}
                    hdr, _ = make_receipt_header(body, sha256_hex(self.path), sha256_hex(body), "holoio-stream", "holoio-stream", _slot)
                    extra["X-Holo-Receipt"] = hdr
                    extra.setdefault("X-Holoio-Adapter", "holoio-stream-ndjson")
            except Exception:
                pass
        # Every HTTP 200 success carries an Ed25519 hr1 receipt over the exact body bytes.
        if status == 200 and body and "x-holo-receipt" not in {str(k).lower() for k in extra}:
            try:
                slot = finalized_slot()
                if slot > 0:
                    hdr, _ = make_receipt_header(body, sha256_hex(self.path), sha256_hex(body), "holoio-adapter", "holoio-adapter", slot)
                    extra["X-Holo-Receipt"] = hdr
                    extra.setdefault("X-Holoio-Adapter", "holoio-adapter-auto")
            except Exception:
                pass
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-Holosol-Session")
        expose = "X-Holo-Receipt, X-Holoio-Adapter, X-Aichat-Resolved-Model, X-Holoio-Upstream-Receipt-Sha256, X-Holo-Credits-Charged, X-Holoio-Price-Micro-Usd"
        self.send_header("Access-Control-Expose-Headers", expose)
        cr = getattr(_BILLING, "credits", None)
        qt = getattr(_BILLING, "quote", None)
        if cr is not None:
            self.send_header("X-Holo-Credits-Charged", str(cr))
        if qt is not None:
            self.send_header("X-Holoio-Price-Micro-Usd", str(qt))
        for k, v in extra.items():
            self.send_header(k, str(v))
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _error(self, status: int, message: str, code: str = "invalid_request_error", type_: str = "invalid_request_error"):
        body = json.dumps({"error": {"message": message, "type": type_, "param": None, "code": code}}).encode()
        self._send(status, body)

    def _anthropic_error(self, status: int, message: str, type_: str = "invalid_request_error"):
        body = json.dumps({"type": "error", "error": {"type": type_, "message": message}}).encode()
        self._send(status, body)

    def _handle_anthropic_post(self, path: str, req: dict, session: str):
        if path == "/v1/messages/count_tokens":
            msgs, model, _ = anthropic_to_openai(req)
            text = " ".join(str(m.get("content") or "") for m in msgs)
            n = max(1, (len(text) + 3) // 4)
            body = json.dumps({"input_tokens": n}).encode()
            in_sha = sha256_hex(canonical_json({"model": model, "messages": msgs}))
            slot = finalized_slot()
            if slot > 0:
                hdr, _rc = make_receipt_header(body, in_sha, sha256_hex(body), model, model, slot)
                return self._send(200, body, extra_headers={"X-Holo-Receipt": hdr, "X-Holoio-Adapter": "anthropic-messages"})
            return self._send(200, body)
        if path == "/v1/messages/batches":
            requests = req.get("requests")
            if not isinstance(requests, list) or not requests:
                return self._anthropic_error(400, "requests must be a non-empty list")
            bid = "msgbatch_" + uuid.uuid4().hex[:24]
            results = []
            succeeded = 0
            created = int(time.time())
            for item in requests[:50]:
                cid = str(item.get("custom_id") or uuid.uuid4().hex[:12])
                params = item.get("params") or {}
                msgs, model, max_tokens = anthropic_to_openai(params)
                up = upstream_chat(session, model, msgs, max_tokens, params)
                if up["status"] == 200:
                    uj = up["json"]; content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
                    resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
                    usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
                    msg = anthropic_message_obj("msg_" + uuid.uuid4().hex[:24], resolved, content, usage)
                    results.append({"custom_id": cid, "result": {"type": "succeeded", "message": msg}})
                    succeeded += 1
                else:
                    results.append({"custom_id": cid, "result": {"type": "errored", "error": {"type": "api_error", "message": "upstream error"}}})
            meta = {"id": bid, "type": "message_batch", "processing_status": "ended",
                    "request_counts": {"processing": 0, "succeeded": succeeded, "errored": len(requests) - succeeded, "canceled": 0, "expired": 0},
                    "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(created)),
                    "expires_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(created + 86400)),
                    "results_url": f"/v1/messages/batches/{bid}/results", "archived_at": None}
            _BATCHES[bid] = {"meta": meta, "results": results}
            body = json.dumps(meta).encode()
            return self._send(200, body)
        # /v1/messages
        _tc = req.get("tool_choice") if isinstance(req.get("tool_choice"), dict) else {}
        if isinstance(req.get("tools"), list) and req.get("tools") and _tc.get("type") != "none":
            return self._handle_anthropic_tools_post(req, session)
        msgs, model, max_tokens = anthropic_to_openai(req)
        if not msgs:
            return self._anthropic_error(400, "messages required")
        slot = finalized_slot()
        if slot <= 0:
            return self._anthropic_error(503, "Finalized Solana slot unavailable; retry", "overloaded_error")
        up = upstream_chat(session, model, msgs, max_tokens, req)
        if up["status"] != 200:
            err = up["json"]; msg = (err.get("error") or {}).get("message") if isinstance(err, dict) else "upstream error"
            return self._anthropic_error(up["status"], str(msg or "upstream error"), "api_error")
        uj = up["json"]; choice = (uj.get("choices") or [{}])[0]
        content = ((choice.get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
        mid = "msg_" + uuid.uuid4().hex[:24]
        in_sha = sha256_hex(canonical_json({"model": model, "messages": msgs}))
        out_sha = sha256_hex(content)
        extra = {"X-Holoio-Adapter": "anthropic-messages", "X-Aichat-Resolved-Model": resolved}
        if req.get("stream"):
            body = anthropic_sse_body(mid, resolved, content, usage)
            hdr, _rc = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)
        obj = anthropic_message_obj(mid, resolved, content, usage)
        body = json.dumps(obj, separators=(",", ":")).encode()
        hdr, _rc = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
        extra["X-Holo-Receipt"] = hdr
        return self._send(200, body, extra_headers=extra)

    def _handle_openai_tools_post(self, req: dict, session: str, model: str):
        tools_in = req.get("tools") or []
        tools = []
        for t in tools_in:
            if not isinstance(t, dict):
                continue
            fn = t.get("function") if isinstance(t.get("function"), dict) else t
            nm = fn.get("name")
            if not nm:
                continue
            tools.append({"name": str(nm), "description": str(fn.get("description") or ""), "parameters": fn.get("parameters") or {"type": "object", "properties": {}}})
        names = [t["name"] for t in tools]
        tc = req.get("tool_choice", "auto")
        forced = None
        hint = "auto"
        if isinstance(tc, dict):
            nm = tc.get("name") or ((tc.get("function") or {}).get("name"))
            if nm:
                forced = str(nm)
                hint = "required " + forced
            else:
                hint = "required"
        elif tc == "required":
            hint = "required"
        msgs_in = req.get("messages") or []
        has_result = any(isinstance(m, dict) and m.get("role") == "tool" for m in msgs_in)
        sys_parts, conv = normalize_chat_messages(msgs_in)
        slot = finalized_slot()
        if slot <= 0:
            return self._error(503, "Finalized Solana slot unavailable; retry", "receipt_slot_unavailable", "service_unavailable_error")
        max_tokens = int(req.get("max_tokens") or req.get("max_completion_tokens") or (256 if has_result else 200))
        if has_result:
            sys_text = " ".join(sys_parts).strip() or "Use the tool results to answer the user's request concisely."
            up_msgs = [{"role": "system", "content": sys_text}] + conv
            up = upstream_chat(session, model, up_msgs, max_tokens, req)
        else:
            planner = tools_planner_prompt(tools, hint)
            if sys_parts:
                planner += "\n" + " ".join(sys_parts)
            up_msgs = [{"role": "system", "content": planner}] + conv
            up = upstream_chat(session, model, up_msgs, max_tokens, req)
        if up["status"] != 200:
            err = up["json"]
            return self._send(up["status"], json.dumps(err).encode())
        uj = up["json"]
        content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
        if not usage.get("total_tokens"):
            usage["total_tokens"] = int(usage.get("prompt_tokens", 0)) + int(usage.get("completion_tokens", 0))
        calls = [] if has_result else parse_tool_calls(content, names, forced)
        tool_calls = []
        if calls:
            for c in calls:
                tool_calls.append({"id": "call_" + uuid.uuid4().hex[:20], "type": "function",
                                   "function": {"name": c["name"], "arguments": json.dumps(c["arguments"], separators=(",", ":"))}})
        created = int(time.time())
        cid = "chatcmpl-" + uuid.uuid4().hex[:24]
        in_sha = sha256_hex(canonical_json({"model": model, "messages": msgs_in, "tools": tools}))
        out_sha = sha256_hex(canonical_json(tool_calls if tool_calls else content))
        extra = {"X-Holoio-Adapter": "openai-chat-tools", "X-Aichat-Resolved-Model": resolved}
        if up["headers"].get("x-holo-receipt"):
            extra["X-Holoio-Upstream-Receipt-Sha256"] = sha256_hex(up["headers"]["x-holo-receipt"])
        stream = bool(req.get("stream"))
        if tool_calls:
            if not stream:
                obj = {"id": cid, "object": "chat.completion", "created": created, "model": resolved,
                       "choices": [{"index": 0, "message": {"role": "assistant", "content": None, "tool_calls": tool_calls}, "finish_reason": "tool_calls"}], "usage": usage}
                body = json.dumps(obj, separators=(",", ":")).encode()
                hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
                extra["X-Holo-Receipt"] = hdr
                return self._send(200, body, extra_headers=extra)
            ch1 = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": resolved,
                   "choices": [{"index": 0, "delta": {"role": "assistant", "content": None, "tool_calls": [
                       {"index": i, "id": tc["id"], "type": "function", "function": {"name": tc["function"]["name"], "arguments": ""}} for i, tc in enumerate(tool_calls)]}, "finish_reason": None}]}
            ch2 = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": resolved,
                   "choices": [{"index": 0, "delta": {"tool_calls": [{"index": i, "function": {"arguments": tc["function"]["arguments"]}} for i, tc in enumerate(tool_calls)]}, "finish_reason": None}]}
            ch3 = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": resolved, "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}], "usage": usage}
            body = ("data: " + json.dumps(ch1, separators=(",", ":")) + "\n\ndata: " + json.dumps(ch2, separators=(",", ":")) + "\n\ndata: " + json.dumps(ch3, separators=(",", ":")) + "\n\ndata: [DONE]\n\n").encode()
            hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)
        if not stream:
            obj = {"id": cid, "object": "chat.completion", "created": created, "model": resolved,
                   "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}], "usage": usage}
            body = json.dumps(obj, separators=(",", ":")).encode()
            hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, extra_headers=extra)
        c1 = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": resolved, "choices": [{"index": 0, "delta": {"role": "assistant", "content": content}, "finish_reason": None}]}
        c2 = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": resolved, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": usage}
        body = ("data: " + json.dumps(c1, separators=(",", ":")) + "\n\ndata: " + json.dumps(c2, separators=(",", ":")) + "\n\ndata: [DONE]\n\n").encode()
        hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
        extra["X-Holo-Receipt"] = hdr
        return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)

    def _anthropic_tool_sse(self, mid: str, resolved: str, blocks: list, usage: dict, stop_reason: str):
        in_tok = int(usage.get("prompt_tokens", 0) or 0)
        out_tok = int(usage.get("completion_tokens", 0) or 0)
        msg0 = {"id": mid, "type": "message", "role": "assistant", "model": resolved, "content": [], "stop_reason": None, "stop_sequence": None,
                "usage": {"input_tokens": in_tok, "output_tokens": 0}}
        events = [("message_start", {"type": "message_start", "message": msg0})]
        for i, b in enumerate(blocks):
            if b.get("type") == "tool_use":
                events.append(("content_block_start", {"type": "content_block_start", "index": i, "content_block": {"type": "tool_use", "id": b["id"], "name": b["name"], "input": {}}}))
                events.append(("content_block_delta", {"type": "content_block_delta", "index": i, "delta": {"type": "input_json_delta", "partial_json": json.dumps(b.get("input") or {}, separators=(",", ":"))}}))
                events.append(("content_block_stop", {"type": "content_block_stop", "index": i}))
            else:
                events.append(("content_block_start", {"type": "content_block_start", "index": i, "content_block": {"type": "text", "text": ""}}))
                events.append(("content_block_delta", {"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": b.get("text") or ""}}))
                events.append(("content_block_stop", {"type": "content_block_stop", "index": i}))
        events.append(("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None}, "usage": {"output_tokens": out_tok}}))
        events.append(("message_stop", {"type": "message_stop"}))
        return "".join(f"event: {n}\ndata: " + json.dumps(o, separators=(",", ":")) + "\n\n" for n, o in events).encode()

    def _handle_anthropic_tools_post(self, req: dict, session: str):
        tools_in = req.get("tools") or []
        tools = []
        for t in tools_in:
            if not isinstance(t, dict) or not t.get("name"):
                continue
            tools.append({"name": str(t["name"]), "description": str(t.get("description") or ""), "parameters": t.get("input_schema") or t.get("inputSchema") or {"type": "object", "properties": {}}})
        names = [t["name"] for t in tools]
        tc = req.get("tool_choice") if isinstance(req.get("tool_choice"), dict) else {}
        forced = None
        hint = "auto"
        if tc.get("type") == "tool" and tc.get("name"):
            forced = str(tc["name"])
            hint = "required " + forced
        elif tc.get("type") == "any":
            hint = "required"
        msgs_raw = req.get("messages") or []
        has_result = False
        for m in msgs_raw:
            if isinstance(m, dict) and isinstance(m.get("content"), list):
                if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in m["content"]):
                    has_result = True
        msgs, model, max_tokens = anthropic_to_openai(req)
        if not msgs:
            return self._anthropic_error(400, "messages required")
        slot = finalized_slot()
        if slot <= 0:
            return self._anthropic_error(503, "Finalized Solana slot unavailable; retry", "overloaded_error")
        if has_result:
            up = upstream_chat(session, model, msgs, max_tokens, req)
        else:
            up_msgs = merge_planner_system(msgs, tools_planner_prompt(tools, hint))
            up = upstream_chat(session, model, up_msgs, max(64, min(max_tokens, 256)), req)
        if up["status"] != 200:
            err = up["json"]
            msg = (err.get("error") or {}).get("message") if isinstance(err, dict) else "upstream error"
            return self._anthropic_error(up["status"], str(msg or "upstream error"), "api_error")
        uj = up["json"]
        content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
        mid = "msg_" + uuid.uuid4().hex[:24]
        calls = [] if has_result else parse_tool_calls(content, names, forced)
        blocks = [{"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex[:20], "name": c["name"], "input": c["arguments"]} for c in calls] if calls else [{"type": "text", "text": content}]
        stop_reason = "tool_use" if calls else "end_turn"
        in_sha = sha256_hex(canonical_json({"model": model, "messages": msgs_raw, "tools": tools}))
        out_sha = sha256_hex(canonical_json(blocks))
        extra = {"X-Holoio-Adapter": "anthropic-messages-tools", "X-Aichat-Resolved-Model": resolved}
        if req.get("stream"):
            body = self._anthropic_tool_sse(mid, resolved, blocks, usage, stop_reason)
            hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)
        obj = {"id": mid, "type": "message", "role": "assistant", "model": resolved, "content": blocks, "stop_reason": stop_reason, "stop_sequence": None,
               "usage": {"input_tokens": int(usage.get("prompt_tokens", 0) or 0), "output_tokens": int(usage.get("completion_tokens", 0) or 0)}}
        body = json.dumps(obj, separators=(",", ":")).encode()
        hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
        extra["X-Holo-Receipt"] = hdr
        return self._send(200, body, extra_headers=extra)

    def _handle_gemini_tools_post(self, req: dict, model: str, action: str, session: str):
        decls = []
        for t in req.get("tools") or []:
            if not isinstance(t, dict):
                continue
            for d in (t.get("functionDeclarations") or t.get("function_declarations") or []):
                if isinstance(d, dict) and d.get("name"):
                    decls.append({"name": str(d["name"]), "description": str(d.get("description") or ""),
                                  "parameters": d.get("parameters") or d.get("parametersJsonSchema") or {"type": "object", "properties": {}}})
        names = [d["name"] for d in decls]
        cfg = ((req.get("toolConfig") or {}).get("functionCallingConfig") or {}) if isinstance(req.get("toolConfig"), dict) else {}
        mode = str(cfg.get("mode") or "AUTO").upper()
        allowed = cfg.get("allowedFunctionNames") or cfg.get("allowed_function_names") or []
        forced = str(allowed[0]) if (mode == "ANY" and isinstance(allowed, list) and len(allowed) == 1 and allowed[0] in names) else None
        hint = "required " + forced if forced else ("required" if mode == "ANY" else "auto")
        has_result = False
        for c in req.get("contents") or []:
            if isinstance(c, dict):
                for p in c.get("parts") or []:
                    if isinstance(p, dict) and isinstance(p.get("functionResponse") or p.get("function_response"), dict):
                        has_result = True
        msgs, max_tokens = gemini_to_openai(req)
        if not msgs:
            return self._error(400, "contents required")
        slot = finalized_slot()
        if slot <= 0:
            return self._error(503, "Finalized Solana slot unavailable", "receipt_slot_unavailable", "service_unavailable_error")
        if has_result:
            up = upstream_chat(session, model, msgs, max_tokens, req)
        else:
            up_msgs = merge_planner_system(msgs, tools_planner_prompt(decls, hint))
            up = upstream_chat(session, model, up_msgs, max(64, min(max_tokens, 256)), req)
        if up["status"] != 200:
            return self._send(up["status"], json.dumps(up["json"]).encode())
        uj = up["json"]
        content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
        calls = [] if has_result else parse_tool_calls(content, names, forced)
        in_tok = int(usage.get("prompt_tokens", 0) or 0)
        out_tok = int(usage.get("completion_tokens", 0) or 0)
        usage_meta = {"promptTokenCount": in_tok, "candidatesTokenCount": out_tok, "totalTokenCount": in_tok + out_tok}
        in_sha = sha256_hex(canonical_json({"model": model, "contents": req.get("contents"), "tools": decls}))
        extra = {"X-Holoio-Adapter": "google-gemini-tools", "X-Aichat-Resolved-Model": resolved}
        if calls:
            parts = [{"functionCall": {"name": c["name"], "args": c["arguments"]}} for c in calls]
            out_sha = sha256_hex(canonical_json(parts))
            if action == "streamGenerateContent":
                c1 = {"candidates": [{"content": {"parts": parts, "role": "model"}, "index": 0}], "usageMetadata": usage_meta, "modelVersion": resolved, "responseId": "resp_" + uuid.uuid4().hex[:20]}
                c2 = {"candidates": [{"content": {"parts": [], "role": "model"}, "finishReason": "STOP", "index": 0}], "usageMetadata": usage_meta, "modelVersion": resolved}
                body = ("data: " + json.dumps(c1, separators=(",", ":")) + "\n\ndata: " + json.dumps(c2, separators=(",", ":")) + "\n\n").encode()
                hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
                extra["X-Holo-Receipt"] = hdr
                return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)
            obj = {"candidates": [{"content": {"parts": parts, "role": "model"}, "finishReason": "STOP", "index": 0}], "usageMetadata": usage_meta, "modelVersion": resolved, "responseId": "resp_" + uuid.uuid4().hex[:20]}
            body = json.dumps(obj, separators=(",", ":")).encode()
            hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, extra_headers=extra)
        out_sha = sha256_hex(content)
        if action == "streamGenerateContent":
            c1 = gemini_response(content, resolved, usage, finish=None)
            c2 = gemini_response("", resolved, usage, finish="STOP")
            body = ("data: " + json.dumps(c1, separators=(",", ":")) + "\n\ndata: " + json.dumps(c2, separators=(",", ":")) + "\n\n").encode()
            hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)
        body = json.dumps(gemini_response(content, resolved, usage), separators=(",", ":")).encode()
        hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
        extra["X-Holo-Receipt"] = hdr
        return self._send(200, body, extra_headers=extra)

    # ---------------- WebSocket transport ----------------
    def _ws_read_exact(self, n: int) -> bytes:
        data = b""
        while len(data) < n:
            chunk = self.rfile.read(n - len(data))
            if not chunk:
                raise EOFError("socket closed")
            data += chunk
        return data

    def _ws_read_frame(self):
        hdr = self._ws_read_exact(2)
        b1, b2 = hdr[0], hdr[1]
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        ln = b2 & 0x7F
        if ln == 126:
            ln = struct.unpack("!H", self._ws_read_exact(2))[0]
        elif ln == 127:
            ln = struct.unpack("!Q", self._ws_read_exact(8))[0]
        if ln > 4_000_000:
            raise ValueError("frame too large")
        mask = self._ws_read_exact(4) if masked else b""
        payload = self._ws_read_exact(ln)
        if masked and ln:
            payload = bytes(payload[i] ^ mask[i % 4] for i in range(ln))
        return opcode, payload

    def _ws_send_frame(self, opcode: int, payload: bytes):
        hdr = bytes([0x80 | opcode])
        n = len(payload)
        if n < 126:
            hdr += bytes([n])
        elif n < 65536:
            hdr += bytes([126]) + struct.pack("!H", n)
        else:
            hdr += bytes([127]) + struct.pack("!Q", n)
        try:
            self.connection.sendall(hdr + payload)
        except Exception:
            pass

    def _ws_send_json(self, obj):
        self._ws_send_frame(0x1, json.dumps(obj, separators=(",", ":")).encode())

    def _handle_websocket(self):
        key = (self.headers.get("Sec-WebSocket-Key") or "").strip()
        upgrade = (self.headers.get("Upgrade") or "").lower()
        if not key or "websocket" not in upgrade:
            return self._error(426, "WebSocket upgrade required (Sec-WebSocket-Key + Upgrade: websocket)", "upgrade_required")
        session0 = extract_session(self.headers)
        hs = ("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
              f"Sec-WebSocket-Accept: {ws_accept_key(key)}\r\n\r\n")
        self.connection.sendall(hs.encode())
        self.close_connection = True
        try:
            while True:
                opcode, payload = self._ws_read_frame()
                if opcode == 0x8:
                    self._ws_send_frame(0x8, b"")
                    break
                if opcode == 0x9:
                    self._ws_send_frame(0xA, payload)
                    continue
                if opcode == 0xA:
                    continue
                if opcode not in (0x1, 0x2):
                    continue
                try:
                    msg = json.loads(payload.decode("utf-8"))
                    if not isinstance(msg, dict):
                        raise ValueError("object required")
                except Exception as e:
                    self._ws_send_json({"type": "error", "error": {"code": "invalid_json", "message": str(e)[:160]}})
                    continue
                if msg.get("type") == "ping":
                    self._ws_send_json({"type": "pong", "ts": int(time.time())})
                    continue
                session = session0
                ms = msg.get("session")
                if isinstance(ms, str) and SESSION_RE.match(ms):
                    session = ms
                msgs_in = msg.get("messages")
                if not isinstance(msgs_in, list):
                    prompt = msg.get("prompt")
                    msgs_in = [{"role": "user", "content": str(prompt or "")}]
                sys_parts, conv = normalize_chat_messages(msgs_in)
                if sys_parts:
                    messages = [{"role": "system", "content": " ".join(sys_parts)}] + [m for m in conv if m.get("role") != "system"]
                else:
                    messages = conv
                if not messages:
                    self._ws_send_json({"type": "error", "error": {"code": "invalid_messages", "message": "messages or prompt required"}})
                    continue
                model = str(msg.get("model") or DEFAULT_MODEL)
                max_tokens = int(msg.get("max_tokens") or 256)
                if not session:
                    self._ws_send_json({"type": "error", "error": {"code": "missing_api_key", "message": "Provide Authorization: Bearer hs_... on the WebSocket upgrade or a session field in the request"}})
                    continue
                slot = finalized_slot()
                if slot <= 0:
                    self._ws_send_json({"type": "error", "error": {"code": "receipt_slot_unavailable", "message": "Finalized Solana slot unavailable"}})
                    continue
                up = upstream_chat(session, model, messages, max_tokens, msg)
                if up["status"] != 200:
                    self._ws_send_json({"type": "error", "error": {"code": "upstream_error", "status": up["status"], "upstream": up.get("json")}})
                    continue
                uj = up["json"]
                content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
                resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
                usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
                if not usage.get("total_tokens"):
                    usage["total_tokens"] = int(usage.get("prompt_tokens", 0)) + int(usage.get("completion_tokens", 0))
                cid = "ws-" + uuid.uuid4().hex[:20]
                words = content.split(" ")
                chunks = []
                step = 6
                for i in range(0, len(words), step):
                    piece = " ".join(words[i:i + step])
                    if i + step < len(words):
                        piece += " "
                    chunks.append(piece)
                if not chunks:
                    chunks = [""]
                events = [{"type": "start", "id": cid, "model": resolved, "sequence_number": 0}]
                seq = 1
                for piece in chunks:
                    events.append({"type": "delta", "id": cid, "delta": piece, "sequence_number": seq})
                    seq += 1
                transcript = json.dumps(events, sort_keys=True, separators=(",", ":")).encode()
                in_sha = sha256_hex(canonical_json({"model": model, "messages": messages, "max_tokens": max_tokens, "stream": True}))
                out_sha = sha256_hex(content)
                hdr, _ = make_receipt_header(transcript, in_sha, out_sha, model, resolved, slot)
                for ev in events:
                    self._ws_send_json(ev)
                self._ws_send_json({"type": "done", "id": cid, "model": resolved, "finish_reason": "stop", "usage": usage,
                                    "sequence_number": seq, "content_sha256": out_sha, "transcript_sha256": sha256_hex(transcript),
                                    "credits_charged": int(up["headers"].get("x-holosol-credits-charged") or 0),
                                    "quote_micro_usd": int(up["headers"].get("x-holoio-price-micro-usd") or 0),
                                    "receipt": hdr, "adapter": "holoio-websocket"})
        except (EOFError, ConnectionError, BrokenPipeError, OSError):
            pass
        except Exception:
            pass
        finally:
            try:
                self.connection.close()
            except Exception:
                pass

    def _handle_vercel_stream_post(self, req: dict, session: str):
        model = str(req.get("model") or DEFAULT_MODEL)
        raw_msgs = req.get("messages") or []
        msgs_in = []
        for m in raw_msgs:
            if not isinstance(m, dict):
                continue
            role = str(m.get("role") or "user")
            parts = m.get("parts")
            if isinstance(parts, list):
                txt = " ".join(str(pt.get("text") or "") for pt in parts if isinstance(pt, dict) and pt.get("type") == "text" and isinstance(pt.get("text"), str))
                msgs_in.append({"role": role, "content": txt})
            else:
                msgs_in.append(m)
        sys_parts, conv = normalize_chat_messages(msgs_in)
        messages = ([{"role": "system", "content": " ".join(sys_parts)}] if sys_parts else []) + conv
        if not messages:
            return self._error(400, "messages required", "invalid_messages")
        max_tokens = int(req.get("max_tokens") or req.get("maxOutputTokens") or 128)
        slot = finalized_slot()
        if slot <= 0:
            return self._error(503, "Finalized Solana slot unavailable; retry", "receipt_slot_unavailable", "service_unavailable_error")
        up = upstream_chat(session, model, messages, max_tokens, req)
        if up["status"] != 200:
            return self._send(up["status"], json.dumps(up["json"]).encode())
        uj = up["json"]
        content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
        in_tok = int(usage.get("prompt_tokens", 0) or 0)
        out_tok = int(usage.get("completion_tokens", 0) or 0)
        try:
            credits = int(up["headers"].get("x-holosol-credits-charged") or 0)
            quote = int(up["headers"].get("x-holoio-price-micro-usd") or 0)
        except Exception:
            credits, quote = 0, 0
        in_sha = sha256_hex(canonical_json({"model": model, "messages": messages}))
        out_sha = sha256_hex(content)
        words = content.split(" ")
        chunks = []
        for i in range(0, len(words), 6):
            piece = " ".join(words[i:i + 6])
            if i + 6 < len(words):
                piece += " "
            chunks.append(piece)
        if not chunks:
            chunks = [""]
        legacy = (self.headers.get("x-vercel-ai-data-stream") or "").lower() == "v1" or "protocol=legacy" in self.path
        extra = {"X-Aichat-Resolved-Model": resolved}
        if legacy:
            lines = ["0:" + json.dumps(piece, ensure_ascii=False) + "\n" for piece in chunks]
            lines.append("d:" + json.dumps({"finishReason": "stop", "usage": {"promptTokens": in_tok, "completionTokens": out_tok}}) + "\n")
            body = "".join(lines).encode("utf-8")
            hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
            extra.update({"X-Vercel-AI-Data-Stream": "v1", "X-Holo-Receipt": hdr, "X-Holoio-Adapter": "vercel-ai-data-stream"})
            return self._send(200, body, content_type="text/plain; charset=utf-8", extra_headers=extra)
        mid = "msg_" + uuid.uuid4().hex[:24]
        tid = "txt_" + uuid.uuid4().hex[:24]
        evs = [
            {"type": "start", "messageId": mid},
            {"type": "message-metadata", "messageMetadata": {"model": resolved, "requestedModel": model}},
            {"type": "start-step"},
            {"type": "text-start", "id": tid},
        ]
        for piece in chunks:
            evs.append({"type": "text-delta", "id": tid, "delta": piece})
        evs += [
            {"type": "text-end", "id": tid},
            {"type": "data-holoio-usage", "data": {"resolvedModel": resolved, "promptTokens": in_tok, "completionTokens": out_tok, "creditsCharged": credits, "quoteMicroUsd": quote}},
            {"type": "finish-step"},
            {"type": "finish", "finishReason": "stop", "messageMetadata": {"model": resolved, "totalTokens": in_tok + out_tok}},
        ]
        body = ("".join("data: " + json.dumps(ev, separators=(",", ":"), ensure_ascii=False) + "\n\n" for ev in evs) + "data: [DONE]\n\n").encode("utf-8")
        hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
        extra.update({"x-vercel-ai-ui-message-stream": "v1", "X-Holo-Receipt": hdr, "X-Holoio-Adapter": "vercel-ai-ui-message-stream"})
        return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)

    def _handle_embeddings_rerank(self, path: str, req: dict, session: str):
        slot = finalized_slot()
        if slot <= 0:
            return self._error(503, "Finalized Solana slot unavailable", "receipt_slot_unavailable", "service_unavailable_error")
        def send_json(obj: dict, adapter_name: str, in_obj, model: str):
            body = json.dumps(obj, separators=(",", ":")).encode()
            hdr, _ = make_receipt_header(body, sha256_hex(canonical_json(in_obj)), sha256_hex(body), model, model, slot)
            return self._send(200, body, extra_headers={"X-Holo-Receipt": hdr, "X-Holoio-Adapter": adapter_name})
        # OpenAI embeddings
        if path == "/v1/embeddings":
            inp = req.get("input")
            if isinstance(inp, str):
                texts = [inp]
            elif isinstance(inp, list) and inp and all(isinstance(x, str) for x in inp):
                texts = inp
            else:
                return self._error(400, "input must be a string or non-empty list of strings", "invalid_input")
            dims = max(8, min(int(req.get("dimensions") or 256), 1024))
            model = str(req.get("model") or "holoio-embed-hash-256")
            data = [{"object": "embedding", "index": i, "embedding": deterministic_embed(t, dims)} for i, t in enumerate(texts)]
            tokens = sum(dot_tokens(t) for t in texts)
            obj = {"object": "list", "data": data, "model": model, "usage": {"prompt_tokens": tokens, "total_tokens": tokens}}
            return send_json(obj, "openai-embeddings", {"model": model, "input": texts, "dimensions": dims}, model)
        # Gemini embedContent / batchEmbedContents
        gm = re.match(r"^/v1beta/models/(.+?):(embedContent|batchEmbedContents)$", path)
        if gm:
            from urllib.parse import unquote as _uq
            model = _uq(gm.group(1)); action = gm.group(2)
            if action == "embedContent":
                cont = req.get("content") or (req.get("contents") or [{}])[0] if isinstance(req.get("contents"), list) else (req.get("content") or {})
                parts = (cont or {}).get("parts") or []
                text = " ".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
                dims = max(8, min(int(((req.get("outputDimensionality") or (req.get("embeddingConfig") or {}).get("outputDimensionality")) or 256)), 1024))
                vec = deterministic_embed(text, dims); n = dot_tokens(text)
                obj = {"embedding": {"values": vec}}
                return send_json(obj, "google-gemini-embed", {"model": model, "content": cont}, model)
            reqs = req.get("requests") or []
            embs = []
            for r in reqs:
                cont = r.get("content") or {}
                text = " ".join(str(p.get("text") or "") for p in (cont.get("parts") or []) if isinstance(p, dict))
                dims = max(8, min(int(((r.get("outputDimensionality") or (req.get("outputDimensionality")) or 256))), 1024))
                embs.append({"values": deterministic_embed(text, dims)})
            obj = {"embeddings": embs}
            return send_json(obj, "google-gemini-batch-embed", {"model": model, "requests": reqs}, model)
        # Ollama embed
        if path == "/api/embed":
            inp = req.get("input")
            if isinstance(inp, str):
                texts = [inp]
            elif isinstance(inp, list) and all(isinstance(x, str) for x in inp):
                texts = inp
            else:
                return self._error(400, "input must be a string or list of strings", "invalid_input")
            model = str(req.get("model") or "holoio-embed-hash-256")
            embs = [deterministic_embed(t, 256) for t in texts]
            obj = {"model": model, "embeddings": embs, "total_duration": 0, "load_duration": 0, "prompt_eval_count": sum(dot_tokens(t) for t in texts)}
            return send_json(obj, "ollama-embed", {"model": model, "input": texts}, model)
        if path == "/api/embeddings":
            model = str(req.get("model") or "holoio-embed-hash-256")
            prompt = str(req.get("prompt") or "")
            obj = {"embedding": deterministic_embed(prompt, 256)}
            return send_json(obj, "ollama-embeddings", {"model": model, "prompt": prompt}, model)
        # Cohere v2 embed
        if path == "/v2/embed":
            texts = req.get("texts")
            if not isinstance(texts, list) or not all(isinstance(x, str) for x in texts):
                return self._error(400, "texts must be a list of strings", "invalid_input")
            model = str(req.get("model") or "holoio-embed-hash-256")
            dims = max(8, min(int(((req.get("output_dimension") or (req.get("embedding_types") or {}) if False else req.get("output_dimension")) or 256)), 1024))
            embs = [deterministic_embed(t, dims) for t in texts]
            tokens = sum(dot_tokens(t) for t in texts)
            obj = {"id": "emb_" + uuid.uuid4().hex[:20], "embeddings": {"float": embs}, "texts": texts,
                   "meta": {"api_version": {"version": "2"}, "billed_units": {"input_tokens": tokens}}}
            return send_json(obj, "cohere-embed", {"model": model, "texts": texts}, model)
        # Rerank: Cohere /v2/rerank and Jina /v1/rerank
        if path in ("/v2/rerank", "/v1/rerank"):
            query = str(req.get("query") or "")
            docs_in = req.get("documents")
            if not isinstance(docs_in, list) or not docs_in:
                return self._error(400, "documents must be a non-empty list", "invalid_input")
            docs = []
            for d in docs_in:
                if isinstance(d, str):
                    docs.append(d)
                elif isinstance(d, dict):
                    docs.append(str(d.get("text") or d.get("content") or ""))
                else:
                    docs.append(str(d))
            top_n = int(req.get("top_n") or len(docs))
            model = str(req.get("model") or "holoio-rerank-hash")
            qv = deterministic_embed(query, 256)
            scored = []
            for i, d in enumerate(docs):
                sim = cosine_sim(qv, deterministic_embed(d, 256))
                score = round((sim + 1.0) / 2.0, 6)
                scored.append({"index": i, "relevance_score": score, "document": {"text": d}})
            scored.sort(key=lambda x: (-x["relevance_score"], x["index"]))
            results = scored[:max(1, min(top_n, len(scored)))]
            tokens = dot_tokens(query) + sum(dot_tokens(d) for d in docs)
            if path == "/v2/rerank":
                obj = {"id": "rr_" + uuid.uuid4().hex[:20], "results": results,
                       "meta": {"api_version": {"version": "2"}, "billed_units": {"search_units": 1, "input_tokens": tokens}}}
                return send_json(obj, "cohere-rerank", {"model": model, "query": query, "documents": docs, "top_n": top_n}, model)
            obj = {"model": model, "usage": {"prompt_tokens": tokens, "total_tokens": tokens}, "results": results}
            return send_json(obj, "jina-rerank", {"model": model, "query": query, "documents": docs, "top_n": top_n}, model)
        return self._error(404, "Not found", "not_found")

    # ---------------- Gemini Live API (BidiGenerateContent WebSocket) ----------------
    def _handle_gemini_live_ws(self):
        key = (self.headers.get("Sec-WebSocket-Key") or "").strip()
        upgrade = (self.headers.get("Upgrade") or "").lower()
        if not key or "websocket" not in upgrade:
            return self._error(426, "WebSocket upgrade required", "upgrade_required")
        from urllib.parse import parse_qs
        qs = parse_qs(self.path.split("?", 1)[1]) if "?" in self.path else {}
        qkey = (qs.get("key") or [""])[0].strip()
        session0 = qkey if SESSION_RE.match(qkey) else extract_session(self.headers)
        self.connection.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: " + ws_accept_key(key) + "\r\n\r\n").encode())
        self.close_connection = True
        model = DEFAULT_MODEL
        max_tokens = 128
        try:
            while True:
                opcode, payload = self._ws_read_frame()
                if opcode == 0x8:
                    self._ws_send_frame(0x8, b"")
                    break
                if opcode == 0x9:
                    self._ws_send_frame(0xA, payload)
                    continue
                if opcode != 0x1:
                    continue
                try:
                    msg = json.loads(payload.decode("utf-8"))
                except Exception as e:
                    self._ws_send_json({"error": {"code": "invalid_json", "message": str(e)[:120]}})
                    continue
                if "setup" in msg:
                    st = msg.get("setup") or {}
                    mdl = str(st.get("model") or "")
                    if mdl.startswith("models/"):
                        mdl = mdl[len("models/"):]
                    if mdl:
                        model = mdl
                    gc = st.get("generationConfig") or {}
                    if gc.get("maxOutputTokens"):
                        max_tokens = int(gc["maxOutputTokens"])
                    self._ws_send_json({"setupComplete": {}})
                    continue
                if "clientContent" in msg:
                    cc = msg.get("clientContent") or {}
                    texts = []
                    for turn in cc.get("turns") or []:
                        if not isinstance(turn, dict):
                            continue
                        for p in turn.get("parts") or []:
                            if isinstance(p, dict) and isinstance(p.get("text"), str):
                                texts.append(p["text"])
                    prompt = "\n".join(texts).strip()
                    if not prompt:
                        self._ws_send_json({"error": {"code": "invalid_content", "message": "clientContent text required"}})
                        continue
                    if not session0:
                        self._ws_send_json({"error": {"code": "missing_api_key", "message": "Provide key query or Authorization Bearer hs_..."}})
                        continue
                    slot = finalized_slot()
                    if slot <= 0:
                        self._ws_send_json({"error": {"code": "receipt_slot_unavailable", "message": "Finalized Solana slot unavailable"}})
                        continue
                    up = upstream_chat(session0, model, [{"role": "user", "content": prompt}], max_tokens, None)
                    if up["status"] != 200:
                        self._ws_send_json({"error": {"code": "upstream_error", "status": up["status"], "upstream": up.get("json")}})
                        continue
                    uj = up["json"]
                    content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
                    resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
                    usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
                    words = content.split(" ")
                    pieces = []
                    for i in range(0, len(words), 6):
                        piece = " ".join(words[i:i + 6]) + (" " if i + 6 < len(words) else "")
                        pieces.append(piece)
                    if not pieces:
                        pieces = [""]
                    events = []
                    for idx, piece in enumerate(pieces):
                        events.append({"serverContent": {"modelTurn": {"parts": [{"text": piece}]}, "turnComplete": idx == len(pieces) - 1}})
                    transcript = json.dumps(events, sort_keys=True, separators=(",", ":")).encode()
                    in_sha = sha256_hex(canonical_json({"model": model, "prompt": prompt, "max_tokens": max_tokens}))
                    out_sha = sha256_hex(content)
                    hdr, _ = make_receipt_header(transcript, in_sha, out_sha, model, resolved, slot)
                    in_tok = int(usage.get("prompt_tokens") or 0)
                    out_tok = int(usage.get("completion_tokens") or 0)
                    for idx, ev in enumerate(events):
                        if idx == len(events) - 1:
                            ev = dict(ev)
                            ev["usageMetadata"] = {"promptTokenCount": in_tok, "candidatesTokenCount": out_tok, "totalTokenCount": int(usage.get("total_tokens") or (in_tok + out_tok))}
                            ev["holoio"] = {"receipt": hdr, "contentSha256": out_sha, "transcriptSha256": sha256_hex(transcript), "model": resolved}
                        self._ws_send_json(ev)
                    continue
                self._ws_send_json({"error": {"code": "unsupported_message", "message": "Send setup or clientContent"}})
        except (EOFError, ConnectionError, BrokenPipeError, OSError):
            pass
        except Exception:
            pass
        finally:
            try:
                self.connection.close()
            except Exception:
                pass

    # ---------------- Cohere native chat ----------------
    def _handle_cohere_chat(self, req: dict, session: str):
        model = str(req.get("model") or "command-a-03-2025")
        raw_msgs = req.get("messages") or []
        msgs_in = []
        for m in raw_msgs:
            if not isinstance(m, dict):
                continue
            c = m.get("content")
            if isinstance(c, list):
                c = " ".join(str(x.get("text") or "") for x in c if isinstance(x, dict))
            msgs_in.append({"role": str(m.get("role") or "user"), "content": c if isinstance(c, str) else str(c or "")})
        sys_parts, conv = normalize_chat_messages(msgs_in)
        messages = ([{"role": "system", "content": " ".join(sys_parts)}] if sys_parts else []) + conv
        if not messages:
            return self._error(400, "messages required", "invalid_messages")
        max_tokens = int(req.get("max_tokens") or 256)
        slot = finalized_slot()
        if slot <= 0:
            return self._error(503, "Finalized Solana slot unavailable", "receipt_slot_unavailable", "service_unavailable_error")
        up = upstream_chat(session, model, messages, max_tokens, req)
        if up["status"] != 200:
            return self._send(up["status"], json.dumps(up["json"]).encode())
        uj = up["json"]
        content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
        in_tok = int(usage.get("prompt_tokens") or 0); out_tok = int(usage.get("completion_tokens") or 0)
        cid = "chat_" + uuid.uuid4().hex[:20]
        in_sha = sha256_hex(canonical_json({"model": model, "messages": messages}))
        out_sha = sha256_hex(content)
        extra = {"X-Holoio-Adapter": "cohere-chat", "X-Aichat-Resolved-Model": resolved}
        billed = {"billed_units": {"input_tokens": in_tok, "output_tokens": out_tok}, "tokens": {"input_tokens": in_tok, "output_tokens": out_tok}}
        if req.get("stream"):
            pieces = []
            words = content.split(" ")
            for i in range(0, len(words), 6):
                pieces.append(" ".join(words[i:i + 6]) + (" " if i + 6 < len(words) else ""))
            if not pieces:
                pieces = [""]
            evs = [("message-start", {"type": "message-start", "id": cid, "delta": {"message": {"role": "assistant", "content": []}}})]
            for piece in pieces:
                evs.append(("content-delta", {"type": "content-delta", "id": cid, "delta": {"message": {"content": {"text": piece}}}}))
            evs.append(("message-end", {"type": "message-end", "id": cid, "delta": {"finish_reason": "COMPLETE", "usage": billed}}))
            body = "".join("event: " + n + "\ndata: " + json.dumps(o, separators=(",", ":")) + "\n\n" for n, o in evs).encode()
            hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)
        obj = {"id": cid, "message": {"role": "assistant", "content": [{"type": "text", "text": content}]}, "finish_reason": "COMPLETE", "usage": billed}
        body = json.dumps(obj, separators=(",", ":")).encode()
        hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
        extra["X-Holo-Receipt"] = hdr
        return self._send(200, body, extra_headers=extra)

    # ---------------- Files and batches ----------------
    def _send_signed_json(self, obj: dict, adapter_name: str, in_obj, model: str, slot: int):
        body = json.dumps(obj, separators=(",", ":")).encode()
        hdr, _ = make_receipt_header(body, sha256_hex(canonical_json(in_obj)), sha256_hex(body), model, model, slot)
        return self._send(200, body, extra_headers={"X-Holo-Receipt": hdr, "X-Holoio-Adapter": adapter_name})

    def _handle_multipart_upload(self, path: str, query: str, raw: bytes):
        from urllib.parse import parse_qs
        ct = self.headers.get("Content-Type") or ""
        parts = parse_multipart(ct, raw)
        session = extract_session(self.headers)
        if not session:
            qs = parse_qs(query)
            qk = (qs.get("key") or [""])[0].strip()
            if SESSION_RE.match(qk):
                session = qk
        if not session:
            return self._error(401, "Provide Authorization: Bearer hs_... or X-Holosol-Session", "missing_api_key")
        slot = finalized_slot()
        filepart = parts.get("file") or next((v for v in parts.values() if v.get("filename")), None)
        if path == "/v1/files":
            if not filepart:
                return self._error(400, "file field required", "invalid_request_error")
            purpose = (parts.get("purpose") or {}).get("content", b"batch").decode("utf-8", "replace").strip() or "batch"
            meta = store_file(filepart.get("filename") or "upload.jsonl", purpose, filepart["content"])
            if slot > 0:
                return self._send_signed_json(meta, "openai-files", {"filename": meta["filename"], "purpose": purpose, "bytes": meta["bytes"]}, "files", slot)
            return self._send(200, json.dumps(meta).encode())
        if path == "/upload/v1beta/files":
            if not filepart:
                return self._error(400, "file field required", "invalid_request_error")
            dn = (parts.get("displayName") or {}).get("content", b"").decode("utf-8", "replace").strip() or filepart.get("filename") or ""
            meta = store_gemini_file(dn, filepart.get("content_type") or "application/octet-stream", filepart["content"])
            obj = {"file": meta}
            if slot > 0:
                return self._send_signed_json(obj, "google-gemini-files", {"displayName": dn, "bytes": len(filepart["content"])}, "files", slot)
            return self._send(200, json.dumps(obj).encode())
        return self._error(404, "Not found", "not_found")

    def _handle_files_batches_json(self, path: str, req: dict, session: str):
        slot = finalized_slot()
        if slot <= 0:
            return self._error(503, "Finalized Solana slot unavailable", "receipt_slot_unavailable", "service_unavailable_error")
        if path == "/v1/files":
            content = req.get("content")
            if isinstance(content, str):
                data = base64.b64decode(content) if req.get("encoding") == "base64" else content.encode("utf-8")
            elif isinstance(content, list):
                data = ("\n".join(json.dumps(x, separators=(",", ":")) for x in content) + "\n").encode("utf-8")
            else:
                return self._error(400, "content must be a string, base64, or list of JSON objects", "invalid_request_error")
            meta = store_file(str(req.get("filename") or "upload.jsonl"), str(req.get("purpose") or "batch"), data)
            return self._send_signed_json(meta, "openai-files", {"filename": meta["filename"], "purpose": meta["purpose"], "bytes": meta["bytes"]}, "files", slot)
        if path == "/v1/batches":
            input_file_id = req.get("input_file_id")
            if not isinstance(input_file_id, str) or input_file_id not in _FILES:
                return self._error(404, "input_file_id not found", "not_found")
            endpoint = str(req.get("endpoint") or "/v1/chat/completions")
            raw = _FILE_CONTENT[input_file_id].decode("utf-8", "replace")
            results = []
            completed = 0
            failed = 0
            for line in raw.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except Exception:
                    item = {}
                cid = str(item.get("custom_id") or uuid.uuid4().hex[:12])
                url = str(item.get("url") or endpoint)
                body = item.get("body") if isinstance(item.get("body"), dict) else {}
                rid = "batch_req_" + uuid.uuid4().hex[:20]
                if url.endswith("/embeddings"):
                    inp = body.get("input")
                    texts = [inp] if isinstance(inp, str) else ([x for x in inp if isinstance(x, str)] if isinstance(inp, list) else [])
                    dims = max(8, min(int(body.get("dimensions") or 256), 1024))
                    model = str(body.get("model") or "holoio-embed-hash-256")
                    data = [{"object": "embedding", "index": i, "embedding": deterministic_embed(t, dims)} for i, t in enumerate(texts)]
                    tokens = sum(dot_tokens(t) for t in texts)
                    resp_body = {"object": "list", "data": data, "model": model, "usage": {"prompt_tokens": tokens, "total_tokens": tokens}}
                    results.append({"id": rid, "custom_id": cid, "response": {"status_code": 200, "request_id": "req_" + uuid.uuid4().hex[:16], "body": resp_body}, "error": None})
                    completed += 1
                    continue
                model = str(body.get("model") or DEFAULT_MODEL)
                msgs_in = body.get("messages") if isinstance(body.get("messages"), list) else ([{"role": "user", "content": str(body.get("prompt") or "")}] if body.get("prompt") else [])
                sys_parts, conv = normalize_chat_messages(msgs_in)
                messages = ([{"role": "system", "content": " ".join(sys_parts)}] if sys_parts else []) + conv
                up = upstream_chat(session, model, messages, int(body.get("max_tokens") or 256), body)
                if up["status"] == 200:
                    uj = up["json"]
                    content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
                    resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
                    resp_body = {"id": "chatcmpl-" + uuid.uuid4().hex[:20], "object": "chat.completion", "created": int(time.time()), "model": resolved,
                                 "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}], "usage": uj.get("usage") or {}}
                    results.append({"id": rid, "custom_id": cid, "response": {"status_code": 200, "request_id": "req_" + uuid.uuid4().hex[:16], "body": resp_body}, "error": None})
                    completed += 1
                else:
                    results.append({"id": rid, "custom_id": cid, "response": {"status_code": up["status"], "request_id": "req_" + uuid.uuid4().hex[:16], "body": up.get("json") or {}}, "error": {"code": "upstream_error", "message": f"upstream HTTP {up['status']}"}})
                    failed += 1
            out_data = ("\n".join(json.dumps(r, separators=(",", ":")) for r in results) + "\n").encode("utf-8")
            out_meta = store_file("batch_output.jsonl", "batch_output", out_data)
            bid = "batch_" + uuid.uuid4().hex[:20]
            now = int(time.time())
            batch = {"id": bid, "object": "batch", "endpoint": endpoint, "input_file_id": input_file_id, "completion_window": str(req.get("completion_window") or "24h"),
                     "status": "completed", "output_file_id": out_meta["id"], "error_file_id": None, "created_at": now, "in_progress_at": now, "expires_at": now + 86400,
                     "finalizing_at": now, "completed_at": now, "failed_at": None, "expired_at": None, "cancelling_at": None, "cancelled_at": None,
                     "request_counts": {"total": completed + failed, "completed": completed, "failed": failed}, "metadata": req.get("metadata") or {}}
            _BATCHES_OPENAI[bid] = batch
            return self._send_signed_json(batch, "openai-batches", {"input_file_id": input_file_id, "endpoint": endpoint, "total": len(results)}, "batches", slot)
        if path.startswith("/v1/batches/") and path.endswith("/cancel"):
            bid = path[len("/v1/batches/"):-len("/cancel")].strip("/")
            b = _BATCHES_OPENAI.get(bid)
            if not b:
                return self._error(404, "Batch not found", "not_found")
            return self._send(200, json.dumps(b).encode())
        if path == "/v1beta/files":
            content = req.get("content")
            if isinstance(content, str):
                data = base64.b64decode(content)
            elif isinstance(content, (dict, list)):
                data = json.dumps(content, separators=(",", ":")).encode()
            else:
                return self._error(400, "content required", "invalid_request_error")
            meta = store_gemini_file(str(req.get("displayName") or ""), str(req.get("mimeType") or "application/json"), data)
            return self._send_signed_json({"file": meta}, "google-gemini-files", {"displayName": meta["displayName"], "bytes": len(data)}, "files", slot)
        return self._error(404, "Not found", "not_found")

    def _files_get(self, path: str):
        if path == "/v1/files":
            return self._send(200, json.dumps({"object": "list", "data": list(_FILES.values()), "has_more": False}).encode())
        if path.startswith("/v1/files/"):
            rest = path[len("/v1/files/"):]
            if rest.endswith("/content"):
                fid = rest[:-len("/content")].strip("/")
                if fid not in _FILE_CONTENT:
                    return self._error(404, "File not found", "not_found")
                meta = _FILES.get(fid) or {}
                ct = "application/jsonl" if str(meta.get("filename") or "").endswith(".jsonl") else "application/octet-stream"
                return self._send(200, _FILE_CONTENT[fid], content_type=ct)
            fid = rest.strip("/")
            if fid not in _FILES:
                return self._error(404, "File not found", "not_found")
            return self._send(200, json.dumps(_FILES[fid]).encode())
        if path == "/v1/batches":
            return self._send(200, json.dumps({"object": "list", "data": list(_BATCHES_OPENAI.values()), "has_more": False}).encode())
        if path.startswith("/v1/batches/"):
            bid = path[len("/v1/batches/"):].strip("/")
            b = _BATCHES_OPENAI.get(bid)
            if not b:
                return self._error(404, "Batch not found", "not_found")
            return self._send(200, json.dumps(b).encode())
        if path == "/v1beta/files":
            return self._send(200, json.dumps({"files": list(_GEMINI_FILES.values())}).encode())
        if path.startswith("/v1beta/files/"):
            fid = path[len("/v1beta/files/"):].strip("/")
            if fid.startswith("files/"):
                fid = fid[len("files/"):]
            meta = _GEMINI_FILES.get(fid)
            if not meta:
                return self._error(404, "File not found", "not_found")
            return self._send(200, json.dumps(meta).encode())
        return self._error(404, "Not found", "not_found")

    # ---------------- Bedrock Converse / ConverseStream ----------------
    def _bedrock_messages(self, req: dict):
        messages = []
        sys_txt = " ".join(str(b.get("text") or "") for b in (req.get("system") or []) if isinstance(b, dict)).strip()
        if sys_txt:
            messages.append({"role": "system", "content": sys_txt})
        for m in req.get("messages") or []:
            if not isinstance(m, dict):
                continue
            role = str(m.get("role") or "user")
            if role not in ("user", "assistant"):
                role = "user"
            txt = "".join(str(b.get("text") or "") for b in (m.get("content") or []) if isinstance(b, dict) and isinstance(b.get("text"), str))
            if txt:
                messages.append({"role": role, "content": txt})
        return messages

    def _handle_bedrock_converse(self, path: str, req: dict, session: str):
        from urllib.parse import unquote
        m = re.match(r"^/model/(.+?)/(converse|converse-stream)$", path)
        if not m:
            return self._error(404, "Not found", "not_found")
        model = unquote(m.group(1)); action = m.group(2)
        messages = self._bedrock_messages(req)
        if not messages:
            return self._error(400, "messages required", "invalid_request_error")
        max_tokens = int(((req.get("inferenceConfig") or {}).get("maxTokens")) or 256)
        slot = finalized_slot()
        if slot <= 0:
            return self._error(503, "Finalized Solana slot unavailable", "receipt_slot_unavailable", "service_unavailable_error")
        t0 = time.time()
        up = upstream_chat(session, model, messages, max_tokens, req)
        if up["status"] != 200:
            return self._send(up["status"], json.dumps(up["json"]).encode())
        uj = up["json"]
        content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
        in_tok = int(usage.get("prompt_tokens") or 0); out_tok = int(usage.get("completion_tokens") or 0)
        latency = int((time.time() - t0) * 1000)
        in_sha = sha256_hex(canonical_json({"model": model, "messages": messages, "maxTokens": max_tokens}))
        extra = {"X-Holoio-Adapter": "bedrock-converse" if action == "converse" else "bedrock-converse-stream", "X-Aichat-Resolved-Model": resolved}
        if action == "converse":
            payload = {"output": {"message": {"role": "assistant", "content": [{"text": content}]}}, "stopReason": "end_turn",
                       "usage": {"inputTokens": in_tok, "outputTokens": out_tok, "totalTokens": in_tok + out_tok}, "metrics": {"latencyMs": latency}}
            hdr, _ = make_receipt_header(canonical_json(payload), in_sha, sha256_hex(content), model, resolved, slot)
            extra["X-Holo-Receipt"] = hdr
            obj = dict(payload); obj["holoio"] = {"receipt": hdr, "creditsCharged": int(up["headers"].get("x-holosol-credits-charged") or 0), "quoteMicroUsd": int(up["headers"].get("x-holoio-price-micro-usd") or 0)}
            return self._send(200, json.dumps(obj, separators=(",", ":")).encode(), extra_headers=extra)
        words = content.split(" ")
        pieces = []
        for i in range(0, len(words), 6):
            pieces.append(" ".join(words[i:i + 6]) + (" " if i + 6 < len(words) else ""))
        if not pieces:
            pieces = [""]
        transcript_events = [{"event": "messageStart", "payload": {"role": "assistant"}}]
        for piece in pieces:
            transcript_events.append({"event": "contentBlockDelta", "payload": {"contentBlockIndex": 0, "delta": {"text": piece}}})
        transcript_events.append({"event": "contentBlockStop", "payload": {"contentBlockIndex": 0}})
        transcript_events.append({"event": "messageStop", "payload": {"stopReason": "end_turn"}})
        transcript = canonical_json(transcript_events)
        hdr, _ = make_receipt_header(transcript, in_sha, sha256_hex(content), model, resolved, slot)
        extra["X-Holo-Receipt"] = hdr
        frames = [aws_event_frame("messageStart", {"role": "assistant"})]
        for piece in pieces:
            frames.append(aws_event_frame("contentBlockDelta", {"contentBlockIndex": 0, "delta": {"text": piece}}))
        frames.append(aws_event_frame("contentBlockStop", {"contentBlockIndex": 0}))
        frames.append(aws_event_frame("messageStop", {"stopReason": "end_turn"}))
        frames.append(aws_event_frame("metadata", {"usage": {"inputTokens": in_tok, "outputTokens": out_tok, "totalTokens": in_tok + out_tok}, "metrics": {"latencyMs": latency},
                                                    "holoio": {"receipt": hdr, "transcriptSha256": sha256_hex(transcript)}}))
        return self._send(200, b"".join(frames), content_type="application/vnd.amazon.eventstream", extra_headers=extra)

    # ---------------- Vertex predict ----------------
    def _handle_vertex_predict(self, path: str, req: dict, session: str):
        from urllib.parse import unquote
        m = re.match(r"^/v1/projects/[^/]+/locations/[^/]+/publishers/google/models/(.+?):(predict|generateContent)$", path)
        if not m:
            return self._error(404, "Not found", "not_found")
        model = unquote(m.group(1)); action = m.group(2)
        slot = finalized_slot()
        if slot <= 0:
            return self._error(503, "Finalized Solana slot unavailable", "receipt_slot_unavailable", "service_unavailable_error")
        if action == "generateContent":
            qkey = ""
            msgs, max_tokens = gemini_to_openai(req)
            if not msgs:
                return self._error(400, "contents required", "invalid_request")
            up = upstream_chat(session, model, msgs, max_tokens, req)
            if up["status"] != 200:
                return self._send(up["status"], json.dumps(up["json"]).encode())
            uj = up["json"]; content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
            resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
            usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
            obj = gemini_response(content, resolved, usage)
            body = json.dumps(obj, separators=(",", ":")).encode()
            hdr, _ = make_receipt_header(body, sha256_hex(canonical_json({"model": model, "contents": req.get("contents")})), sha256_hex(content), model, resolved, slot)
            return self._send(200, body, extra_headers={"X-Holo-Receipt": hdr, "X-Holoio-Adapter": "vertex-generateContent"})
        instances = req.get("instances") or []
        params = req.get("parameters") or {}
        max_tokens = int(params.get("maxOutputTokens") or params.get("max_tokens") or 256)
        preds = []
        last_resolved = model
        for inst in instances:
            if isinstance(inst, dict):
                prompt = str(inst.get("prompt") or inst.get("text") or (inst.get("messages") and json.dumps(inst.get("messages"))) or json.dumps(inst))
            else:
                prompt = str(inst)
            up = upstream_chat(session, model, [{"role": "user", "content": prompt}], max_tokens, req)
            if up["status"] != 200:
                return self._send(up["status"], json.dumps(up["json"]).encode())
            uj = up["json"]; content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
            last_resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
            preds.append({"content": content, "safetyAttributes": {"categories": [], "scores": []}, "citationMetadata": {"citations": []}})
        payload = {"predictions": preds, "modelVersion": last_resolved}
        body = json.dumps(payload, separators=(",", ":")).encode()
        hdr, _ = make_receipt_header(body, sha256_hex(canonical_json({"model": model, "instances": instances})), sha256_hex(json.dumps(preds, sort_keys=True, separators=(",", ":"))), model, last_resolved, slot)
        return self._send(200, body, extra_headers={"X-Holo-Receipt": hdr, "X-Holoio-Adapter": "vertex-predict"})

    # ---------------- A2A (Agent2Agent) ----------------
    def _a2a_agent_card_get(self):
        body = json.dumps(a2a_agent_card(), separators=(",", ":")).encode()
        try:
            slot = finalized_slot()
            if slot > 0:
                hdr, _ = make_receipt_header(body, sha256_hex("a2a-agent-card"), sha256_hex(body), "a2a-agent-card", "holoio", slot)
                return self._send(200, body, extra_headers={"X-Holo-Receipt": hdr, "X-Holoio-Adapter": "a2a-agent-card"})
        except Exception:
            pass
        return self._send(200, body)

    def _handle_a2a_post(self, req: dict, session: str):
        msg_id = req.get("id")
        if req.get("jsonrpc") != "2.0" or not isinstance(req.get("method"), str):
            return self._send(200, json.dumps({"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32600, "message": "Invalid Request"}}).encode())
        method = req["method"]
        params = req.get("params") if isinstance(req.get("params"), dict) else {}
        def rpc_err(code, message):
            return self._send(200, json.dumps({"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}).encode())
        if method == "tasks/get":
            tid = params.get("id")
            if not isinstance(tid, str) or not tid:
                return rpc_err(-32602, "Invalid params: id required")
            task = _A2A_TASKS.get(tid)
            if not task:
                return rpc_err(-32001, "Task not found: " + tid)
            return self._send(200, json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": task}).encode())
        if method == "tasks/cancel":
            tid = params.get("id")
            if not isinstance(tid, str) or not tid:
                return rpc_err(-32602, "Invalid params: id required")
            task = _A2A_TASKS.get(tid)
            if not task:
                return rpc_err(-32001, "Task not found: " + tid)
            if task["status"]["state"] in ("completed", "canceled", "failed"):
                return rpc_err(-32002, "Task cannot be canceled in state " + task["status"]["state"])
            task["status"]["state"] = "canceled"
            return self._send(200, json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": task}).encode())
        if method not in ("message/send", "message/stream"):
            return rpc_err(-32601, "Method not found: " + method)
        if not session:
            err = {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32001, "message": "Unauthorized: missing HoloSol prepaid key"}}
            return self._send(401, json.dumps(err).encode(), extra_headers={"WWW-Authenticate": "Bearer realm=\"holoio-a2a\""})
        message = params.get("message") if isinstance(params.get("message"), dict) else {}
        parts = message.get("parts") if isinstance(message.get("parts"), list) else []
        text = " ".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str)).strip()
        if not text:
            return rpc_err(-32602, "Invalid params: message.parts with text required")
        md_in = params.get("metadata") if isinstance(params.get("metadata"), dict) else {}
        model = str(md_in.get("model") or params.get("model") or DEFAULT_MODEL)
        max_tokens = int(md_in.get("maxTokens") or 256)
        slot = finalized_slot()
        if slot <= 0:
            return self._send(503, json.dumps({"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32603, "message": "Finalized Solana slot unavailable"}}).encode())
        up = upstream_chat(session, model, [{"role": "user", "content": text}], max_tokens, None)
        if up["status"] != 200:
            m = ((up.get("json") or {}).get("error") or {}).get("message") if isinstance(up.get("json"), dict) else "upstream error"
            return self._send(200, json.dumps({"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32603, "message": str(m or "upstream error")[:300]}}).encode())
        uj = up["json"]
        content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
        tid = "task_" + uuid.uuid4().hex[:20]
        ctx = str(message.get("contextId") or uuid.uuid4().hex[:16])
        now = iso_now()
        user_msg = {"role": "user", "parts": [{"kind": "text", "text": text}], "messageId": str(message.get("messageId") or uuid.uuid4().hex[:16]), "taskId": tid, "contextId": ctx, "kind": "message"}
        agent_msg = {"role": "agent", "parts": [{"kind": "text", "text": content}], "messageId": "msg_" + uuid.uuid4().hex[:16], "taskId": tid, "contextId": ctx, "kind": "message"}
        try:
            credits = int(up["headers"].get("x-holosol-credits-charged") or 0)
            quote = int(up["headers"].get("x-holoio-price-micro-usd") or 0)
        except Exception:
            credits, quote = 0, 0
        task = {
            "id": tid, "contextId": ctx, "kind": "task",
            "status": {"state": "completed", "message": agent_msg, "timestamp": now},
            "artifacts": [{"artifactId": "art_" + uuid.uuid4().hex[:16], "name": "answer", "description": "HoloIO routed answer",
                           "parts": [{"kind": "text", "text": content}, {"kind": "data", "data": {"model": resolved, "requestedModel": model, "usage": usage, "creditsCharged": credits, "quoteMicroUsd": quote, "contentSha256": sha256_hex(content)}}]}],
            "history": [user_msg, agent_msg],
            "metadata": {"model": resolved, "requestedModel": model, "creditsCharged": credits, "quoteMicroUsd": quote, "contentSha256": sha256_hex(content)},
        }
        _A2A_TASKS[tid] = task
        if method == "message/send":
            body = json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": task}, separators=(",", ":")).encode()
            hdr, _ = make_receipt_header(body, sha256_hex(canonical_json({"model": model, "messages": [{"role": "user", "content": text}]})), sha256_hex(content), model, resolved, slot)
            return self._send(200, body, extra_headers={"X-Holo-Receipt": hdr, "X-Holoio-Adapter": "a2a-message-send"})
        events = [
            {"taskId": tid, "contextId": ctx, "kind": "status-update", "status": {"state": "working", "timestamp": now}, "final": False},
            {"taskId": tid, "contextId": ctx, "kind": "artifact-update", "artifact": task["artifacts"][0], "append": False, "lastChunk": True},
            {"taskId": tid, "contextId": ctx, "kind": "status-update", "status": {"state": "completed", "message": agent_msg, "timestamp": now}, "final": True},
        ]
        body = "".join("data: " + json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": ev}, separators=(",", ":")) + "\n\n" for ev in events).encode()
        hdr, _ = make_receipt_header(body, sha256_hex(canonical_json({"model": model, "messages": [{"role": "user", "content": text}], "stream": True})), sha256_hex(content), model, resolved, slot)
        return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers={"X-Holo-Receipt": hdr, "X-Holoio-Adapter": "a2a-message-stream"})

    # ---------------- AG-UI event stream ----------------
    def _handle_ag_ui_post(self, req: dict, session: str):
        thread_id = str(req.get("threadId") or uuid.uuid4().hex[:16])
        run_id = str(req.get("runId") or uuid.uuid4().hex[:16])
        msgs = req.get("messages") or []
        text = ""
        for m in reversed(msgs):
            if not isinstance(m, dict) or m.get("role") != "user":
                continue
            c = m.get("content")
            if isinstance(c, list):
                c = " ".join(str(p.get("text") or "") for p in c if isinstance(p, dict))
            if isinstance(c, str) and c.strip():
                text = c.strip()
                break
        if not text:
            return self._error(400, "messages must include a user message with text", "invalid_messages")
        fp = req.get("forwardedProps") if isinstance(req.get("forwardedProps"), dict) else {}
        model = str(fp.get("model") or req.get("model") or DEFAULT_MODEL)
        max_tokens = int(fp.get("maxTokens") or 256)
        slot = finalized_slot()
        if slot <= 0:
            return self._error(503, "Finalized Solana slot unavailable", "receipt_slot_unavailable", "service_unavailable_error")
        up = upstream_chat(session, model, [{"role": "user", "content": text}], max_tokens, None)
        if up["status"] != 200:
            return self._send(up["status"], json.dumps(up["json"]).encode())
        uj = up["json"]
        content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        msg_id = "msg_" + uuid.uuid4().hex[:16]
        words = content.split(" ")
        pieces = []
        for i in range(0, len(words), 6):
            pieces.append(" ".join(words[i:i + 6]) + (" " if i + 6 < len(words) else ""))
        if not pieces:
            pieces = [""]
        evs = [{"type": "RUN_STARTED", "threadId": thread_id, "runId": run_id},
               {"type": "TEXT_MESSAGE_START", "messageId": msg_id, "role": "assistant"}]
        for piece in pieces:
            evs.append({"type": "TEXT_MESSAGE_CONTENT", "messageId": msg_id, "delta": piece})
        evs += [{"type": "TEXT_MESSAGE_END", "messageId": msg_id},
                {"type": "RUN_FINISHED", "threadId": thread_id, "runId": run_id, "result": {"model": resolved, "contentSha256": sha256_hex(content)}}]
        body = "".join("data: " + json.dumps(ev, separators=(",", ":")) + "\n\n" for ev in evs).encode()
        hdr, _ = make_receipt_header(body, sha256_hex(canonical_json({"threadId": thread_id, "runId": run_id, "text": text, "model": model})), sha256_hex(content), model, resolved, slot)
        return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers={"X-Holo-Receipt": hdr, "X-Holoio-Adapter": "ag-ui"})

    # ---------------- Agent Client Protocol (ACP over HTTP NDJSON) ----------------
    def _handle_acp_post(self, req: dict, session: str):
        if req.get("jsonrpc") != "2.0" or not isinstance(req.get("method"), str):
            body = json.dumps({"jsonrpc": "2.0", "id": req.get("id"), "error": {"code": -32600, "message": "Invalid Request"}}).encode()
            return self._send(200, body)
        msg_id = req.get("id")
        method = req["method"]
        params = req.get("params") if isinstance(req.get("params"), dict) else {}
        if "id" not in req:
            return self._send(202, b"")
        def acp_err(code, message, http=200):
            return self._send(http, json.dumps({"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}).encode())
        if method == "initialize":
            res = {"protocolVersion": 1, "agentCapabilities": {"loadSession": False, "promptCapabilities": {"image": False, "audio": False, "embeddedContext": False}},
                   "authMethods": [], "agentInfo": {"name": "HoloIO ACP", "version": "0.50.0"}}
            return self._send(200, json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": res}).encode())
        if method == "authenticate":
            return self._send(200, json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": {}}).encode())
        if method == "session/new":
            sid = "sess_" + uuid.uuid4().hex[:20]
            _ACP_SESSIONS[sid] = {"sessionId": sid, "cwd": params.get("cwd"), "created": int(time.time())}
            return self._send(200, json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": {"sessionId": sid}}).encode())
        if method == "session/prompt":
            sid = params.get("sessionId")
            if not isinstance(sid, str) or sid not in _ACP_SESSIONS:
                return acp_err(-32602, "Unknown sessionId: " + str(sid))
            if not session:
                return acp_err(-32001, "Unauthorized: missing HoloSol prepaid key")
            prompt = params.get("prompt") if isinstance(params.get("prompt"), list) else []
            text = " ".join(str(p.get("text") or "") for p in prompt if isinstance(p, dict) and p.get("type") == "text").strip()
            if not text:
                return acp_err(-32602, "Invalid params: prompt text required")
            model = str(params.get("model") or DEFAULT_MODEL)
            slot = finalized_slot()
            if slot <= 0:
                return acp_err(-32603, "Finalized Solana slot unavailable")
            up = upstream_chat(session, model, [{"role": "user", "content": text}], 256, None)
            if up["status"] != 200:
                return acp_err(-32603, "upstream HTTP " + str(up["status"]))
            uj = up["json"]
            content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
            resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
            words = content.split(" ")
            pieces = []
            for i in range(0, len(words), 6):
                pieces.append(" ".join(words[i:i + 6]) + (" " if i + 6 < len(words) else ""))
            if not pieces:
                pieces = [""]
            lines = []
            for piece in pieces:
                lines.append(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": piece}}}}, separators=(",", ":")))
            lines.append(json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": {"stopReason": "end_turn", "model": resolved, "contentSha256": sha256_hex(content)}}, separators=(",", ":")))
            body = ("\n".join(lines) + "\n").encode()
            hdr, _ = make_receipt_header(body, sha256_hex(canonical_json({"sessionId": sid, "text": text, "model": model})), sha256_hex(content), model, resolved, slot)
            return self._send(200, body, content_type="application/x-ndjson", extra_headers={"X-Holo-Receipt": hdr, "X-Holoio-Adapter": "acp"})
        if method == "session/close":
            sid = params.get("sessionId")
            _ACP_SESSIONS.pop(sid, None)
            return self._send(200, json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": {}}).encode())
        return acp_err(-32601, "Method not found: " + method)

    # ---------------- Moderation (OpenAI shape) ----------------
    def _handle_moderations(self, req: dict, session: str):
        inp = req.get("input")
        if isinstance(inp, str):
            texts = [inp]
        elif isinstance(inp, list) and inp and all(isinstance(x, str) for x in inp):
            texts = inp
        else:
            return self._error(400, "input must be a string or non-empty list of strings", "invalid_request_error")
        model = str(req.get("model") or "omni-moderation-lexical")
        results = []
        for t in texts:
            cats, scores, flagged = moderation_scores(t)
            results.append({"flagged": flagged, "categories": cats, "category_scores": scores})
        obj = {"id": "modr-" + uuid.uuid4().hex[:20], "model": model, "results": results}
        body = json.dumps(obj, separators=(",", ":")).encode()
        slot = finalized_slot()
        extra = {"X-Holoio-Adapter": "openai-moderations"}
        if slot > 0:
            hdr, _ = make_receipt_header(body, sha256_hex(canonical_json({"model": model, "input": texts})), sha256_hex(body), model, model, slot)
            extra["X-Holo-Receipt"] = hdr
        return self._send(200, body, extra_headers=extra)

    # ---------------- Generic input encodings ----------------
    def _handle_input_encoding(self, raw: bytes, query: str):
        from urllib.parse import parse_qs, unquote
        session = extract_session(self.headers)
        if not session:
            return self._error(401, "Provide Authorization: Bearer hs_... or X-Holosol-Session", "missing_api_key")
        ct_full = self.headers.get("Content-Type") or ""
        ct = ct_full.split(";")[0].strip().lower()
        encoding = None
        filename = None
        data = b""
        mime = "application/octet-stream"
        source_url = None
        try:
            if ct == "application/json":
                req = json.loads(raw or b"{}")
                if not isinstance(req, dict):
                    raise ValueError("JSON body must be an object")
                if isinstance(req.get("text"), str):
                    data = req["text"].encode("utf-8"); mime = str(req.get("mime_type") or "text/plain"); encoding = "json_text"
                elif isinstance(req.get("base64"), str):
                    data = base64.b64decode(req["base64"]); mime = str(req.get("mime_type") or "application/octet-stream"); encoding = "json_base64"
                elif isinstance(req.get("data_url"), str) or (isinstance(req.get("url"), str) and req["url"].startswith("data:")):
                    du = req.get("data_url") if isinstance(req.get("data_url"), str) else req["url"]
                    data, mime = parse_data_url(du); encoding = "json_data_url"
                elif isinstance(req.get("url"), str):
                    data, mime, final_url = safe_remote_fetch(req["url"]); encoding = "remote_url"; source_url = final_url
                else:
                    raise ValueError("provide text, base64, data_url, url, multipart file, or raw bytes")
                filename = req.get("filename")
            elif ct == "multipart/form-data":
                parts = parse_multipart(ct_full, raw)
                fp = parts.get("file") or next((v for v in parts.values() if v.get("filename")), None)
                if fp:
                    data = fp["content"]; mime = fp.get("content_type") or "application/octet-stream"; filename = fp.get("filename"); encoding = "multipart"
                elif (parts.get("url") or {}).get("content"):
                    u = parts["url"]["content"].decode("utf-8", "replace").strip()
                    if u.startswith("data:"):
                        data, mime = parse_data_url(u); encoding = "json_data_url"
                    else:
                        data, mime, final_url = safe_remote_fetch(u); encoding = "remote_url"; source_url = final_url
                elif (parts.get("base64") or {}).get("content"):
                    data = base64.b64decode(parts["base64"]["content"]); mime = (parts.get("mime_type") or {}).get("content", b"application/octet-stream").decode().strip(); encoding = "multipart"
                elif (parts.get("text") or {}).get("content"):
                    data = parts["text"]["content"]; mime = "text/plain"; encoding = "multipart"
                else:
                    raise ValueError("multipart body needs a file, url, base64 or text field")
            else:
                data = raw; mime = ct or "application/octet-stream"; encoding = "raw"
                qs = parse_qs(query)
                if qs.get("filename"):
                    filename = qs["filename"][0]
        except Exception as e:
            return self._send(400, json.dumps({"error": {"message": "Invalid input: " + str(e)[:200], "type": "invalid_request_error", "code": "invalid_input"}}).encode())
        if len(data) > 4_000_000:
            return self._error(400, "input exceeds 4MB cap", "invalid_input")
        try:
            text_val = data.decode("utf-8")
        except Exception:
            text_val = None
        text_like = mime.startswith("text/") or mime in ("application/json", "application/xml", "application/x-ndjson") or (text_val is not None and all((ord(ch) >= 32 or ch in "\n\r\t") for ch in text_val[:200]))
        obj = {"id": "in_" + uuid.uuid4().hex[:20], "object": "holoio.input", "encoding": encoding, "mime_type": mime,
               "filename": filename, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
               "text": (text_val[:4000] if (text_like and text_val is not None) else None),
               "text_sha256": (hashlib.sha256(text_val.encode("utf-8")).hexdigest() if (text_like and text_val is not None) else None),
               "source_url": source_url}
        slot = finalized_slot()
        if slot > 0:
            return self._send_signed_json(obj, "holoio-input", {"encoding": encoding, "sha256": obj["sha256"], "bytes": len(data)}, "holoio-input", slot)
        return self._send(200, json.dumps(obj).encode())

    # ---------------- Hugging Face Inference task endpoints ----------------
    def _handle_hf_inference(self, path: str, req: dict, session: str):
        from urllib.parse import unquote
        m = re.match(r"^/models/(.+?)(?:/text-generation)?$", path)
        if not m:
            return self._error(404, "Not found", "not_found")
        model = unquote(m.group(1))
        if model in ("holoio", "holoio-1", "HoloIO-1"):
            model = DEFAULT_MODEL
        inputs = req.get("inputs")
        if isinstance(inputs, list):
            inputs = " ".join(str(x) for x in inputs)
        if not isinstance(inputs, str) or not inputs.strip():
            return self._error(400, "inputs string required", "invalid_input")
        params = req.get("parameters") if isinstance(req.get("parameters"), dict) else {}
        max_tokens = int(params.get("max_new_tokens") or params.get("max_length") or 128)
        max_tokens = max(1, min(max_tokens, 2048))
        return_full = bool(params.get("return_full_text", False))
        stream = bool(req.get("stream")) or ("text/event-stream" in (self.headers.get("Accept") or "").lower())
        msgs = []
        if isinstance(req.get("system"), str):
            msgs.append({"role": "system", "content": req["system"]})
        msgs.append({"role": "user", "content": inputs})
        slot = finalized_slot()
        if slot <= 0:
            return self._error(503, "Finalized Solana slot unavailable", "receipt_slot_unavailable", "service_unavailable_error")
        up = upstream_chat(session, model, msgs, max_tokens, params)
        if up["status"] != 200:
            return self._send(up["status"], json.dumps(up["json"]).encode())
        uj = up["json"]
        content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        out_text = (inputs + " " + content) if return_full else content
        extra = {"X-Holoio-Adapter": "hf-inference-text-generation", "X-Aichat-Resolved-Model": resolved}
        in_sha = sha256_hex(canonical_json({"model": model, "inputs": inputs, "parameters": params}))
        out_sha = sha256_hex(out_text)
        if stream:
            words = out_text.split(" ")
            pieces = []
            for i in range(0, len(words), 5):
                pieces.append(" ".join(words[i:i + 5]) + (" " if i + 5 < len(words) else ""))
            if not pieces:
                pieces = [""]
            lines = []
            idx = 0
            for piece in pieces:
                lines.append("data: " + json.dumps({"token": {"text": piece, "special": False, "id": idx}}, separators=(",", ":")) + "\n\n")
                idx += 1
            body = ("".join(lines) + "data: [DONE]\n\n").encode()
            hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)
        obj = [{"generated_text": out_text}]
        body = json.dumps(obj, separators=(",", ":")).encode()
        hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
        extra["X-Holo-Receipt"] = hdr
        return self._send(200, body, extra_headers=extra)

    def _handle_openai_structured_post(self, req: dict, session: str, model: str, rf: dict):
        if rf.get("type") == "json_schema":
            schema = (rf.get("json_schema") or {}).get("schema") if isinstance(rf.get("json_schema"), dict) else None
        else:
            schema = {"type": "object"}
        if not isinstance(schema, dict) or not schema:
            schema = {"type": "object"}
        msgs_in = req.get("messages") or []
        sys_parts, conv = normalize_chat_messages(msgs_in)
        base_msgs = ([{"role": "system", "content": " ".join(sys_parts)}] if sys_parts else []) + conv
        max_tokens = int(req.get("max_tokens") or req.get("max_completion_tokens") or 256)
        up, content, ok = structured_upstream(session, model, base_msgs, max_tokens, schema, req)
        if up.get("status") != 200:
            return self._send(up["status"], json.dumps(up["json"]).encode())
        uj = up["json"]
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
        if not usage.get("total_tokens"):
            usage["total_tokens"] = int(usage.get("prompt_tokens", 0)) + int(usage.get("completion_tokens", 0))
        created = int(time.time())
        cid = "chatcmpl-" + uuid.uuid4().hex[:24]
        in_sha = sha256_hex(canonical_json({"model": model, "messages": msgs_in, "response_format": rf}))
        out_sha = sha256_hex(content)
        extra = {"X-Holoio-Adapter": "openai-structured", "X-Aichat-Resolved-Model": resolved, "X-Holoio-Schema-Validated": "true" if ok else "false"}
        extra_base = dict(extra)
        if up["headers"].get("x-holo-receipt"):
            extra_base["X-Holoio-Upstream-Receipt-Sha256"] = sha256_hex(up["headers"]["x-holo-receipt"])
        stream = bool(req.get("stream"))
        if not stream:
            obj = {"id": cid, "object": "chat.completion", "created": created, "model": resolved,
                   "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}], "usage": usage}
            body = json.dumps(obj, separators=(",", ":")).encode()
            hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, finalized_slot())
            extra_base["X-Holo-Receipt"] = hdr
            return self._send(200, body, extra_headers=extra_base)
        c1 = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": resolved, "choices": [{"index": 0, "delta": {"role": "assistant", "content": content}, "finish_reason": None}]}
        c2 = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": resolved, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": usage}
        body = ("data: " + json.dumps(c1, separators=(",", ":")) + "\n\ndata: " + json.dumps(c2, separators=(",", ":")) + "\n\ndata: [DONE]\n\n").encode()
        hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, finalized_slot())
        extra_base["X-Holo-Receipt"] = hdr
        return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra_base)

    def do_DELETE(self):
        _BILLING.credits = None; _BILLING.quote = None; _BILLING.seed = None
        path = self.path.split("?", 1)[0]
        if path.startswith("/v1/files/"):
            fid = path[len("/v1/files/"):].strip("/")
            if fid in _FILES:
                _FILES.pop(fid, None); _FILE_CONTENT.pop(fid, None)
                return self._send(200, json.dumps({"id": fid, "object": "file", "deleted": True}).encode())
            return self._error(404, "File not found", "not_found")
        if path.startswith("/v1beta/files/"):
            fid = path[len("/v1beta/files/"):].strip("/")
            if fid.startswith("files/"):
                fid = fid[len("files/"):]
            if fid in _GEMINI_FILES:
                _GEMINI_FILES.pop(fid, None); _FILE_CONTENT.pop("gfile_" + fid, None)
                return self._send(200, json.dumps({}).encode())
            return self._error(404, "File not found", "not_found")
        if path.startswith("/holoio/mcp"):
            return self._send(405, json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Method not allowed: use POST on the MCP endpoint"}}).encode(), extra_headers={"Allow": "POST"})
        return self._error(404, "Not found", "not_found")

    def do_OPTIONS(self):
        self._send(204, b"")

    def do_GET(self):
        _BILLING.credits = None; _BILLING.quote = None; _BILLING.seed = None
        path = self.path.split("?", 1)[0]
        if path in ("/holoio/.well-known/agent-card.json", "/holoio/a2a/agent-card.json", "/holoio/a2a/.well-known/agent-card.json"):
            return self._a2a_agent_card_get()
        if path.startswith("/holoio/v1/route/traces/"):
            root = path[len("/holoio/v1/route/traces/"):].strip("/")
            if not re.fullmatch(r"[0-9a-f]{64}", root):
                return self._error(404, "Trace not found", "not_found")
            fp = ROUTE_TRACE_DIR / (root + ".json")
            if not fp.exists():
                return self._error(404, "Trace not found", "not_found")
            body = fp.read_bytes()
            slot_tr = finalized_slot()
            hdr = None
            if slot_tr > 0:
                hdr, _ = make_receipt_header(body, sha256_hex("GET " + path), sha256_hex(body), "holoio-router-trace", "router-trace-2.9", slot_tr)
            extra_h = {"X-Holoio-Adapter": "router-trace-2.9"}
            if hdr:
                extra_h["X-Holo-Receipt"] = hdr
            return self._send(200, body, extra_headers=extra_h)
        if path.startswith("/ws/google.ai.generativelanguage"):
            return self._handle_gemini_live_ws()
        if path == "/holoio/ws":
            return self._handle_websocket()
        if path.startswith(("/v1/files", "/v1/batches", "/v1beta/files")):
            return self._files_get(path)
        if path in ("/holoio/mcp", "/holoio/mcp/server-card.json", "/holoio/mcp/spans"):
            srv = mcp_server()
            if srv is None:
                return self._error(404, "MCP not available", "not_found")
            status, hdrs, body = srv.handle_http("GET", path, {k.lower(): v for k, v in self.headers.items()}, b"")
            hdrs = dict(hdrs)
            ct = hdrs.pop("Content-Type", "application/json; charset=utf-8")
            if body and status == 200 and path != "/holoio/mcp/spans":
                try:
                    slot = finalized_slot()
                    if slot > 0:
                        hdr, _ = make_receipt_header(body, sha256_hex(path), sha256_hex(body), "mcp:2026-07-28", "holoio-mcp", slot)
                        hdrs["X-Holo-Receipt"] = hdr
                        hdrs["X-Holoio-Adapter"] = "mcp-2026-07-28"
                except Exception:
                    pass
            return self._send(status, body, content_type=ct, extra_headers=hdrs)
        if path == "/health":
            return self._send(200, json.dumps({"ok": True, "service": "holoio-openai-adapter/1", "kid": load_key()[1]}).encode())
        if path == "/v1/messages/batches" or path.startswith("/v1/messages/batches/"):
            data = list(_BATCHES.values())
            if path == "/v1/messages/batches":
                return self._send(200, json.dumps({"data": [b["meta"] for b in data], "has_more": False, "first_id": data[0]["meta"]["id"] if data else None, "last_id": data[-1]["meta"]["id"] if data else None}).encode())
            rest = path[len("/v1/messages/batches/"):]
            if rest.endswith("/results"):
                bid = rest[:-len("/results")].strip("/")
                b = _BATCHES.get(bid)
                if not b:
                    return self._anthropic_error(404, "Batch not found", "not_found_error")
                lines = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in b["results"])
                return self._send(200, lines.encode(), content_type="application/x-ndjson")
            bid = rest.strip("/")
            b = _BATCHES.get(bid)
            if not b:
                return self._anthropic_error(404, "Batch not found", "not_found_error")
            return self._send(200, json.dumps(b["meta"]).encode())
        if path.startswith("/v1/responses/"):
            rid = path[len("/v1/responses/"):].strip("/")
            r = _RESPONSES.get(rid)
            if not r:
                return self._error(404, "Response not found", "not_found")
            return self._send(200, json.dumps(r).encode())
        if path == "/api/tags":
            cat = model_catalog()
            models = []
            for m in (cat.get("data") or []):
                if isinstance(m, dict) and m.get("id"):
                    mid = m["id"]
                    models.append({"name": mid, "model": mid, "modified_at": iso_now(), "size": 0,
                                   "digest": sha256_hex("holoio-ollama:" + mid),
                                   "details": {"format": "holoio", "family": "holoio", "parameter_size": "", "quantization_level": ""}})
            return self._send(200, json.dumps({"models": models}).encode())
        if path == "/v1/models":
            cat = model_catalog()
            data = []
            for m in (cat.get("data") or []):
                if isinstance(m, dict) and m.get("id"):
                    created = int((m.get("created") or 0)) if isinstance(m.get("created"), (int, float)) else 0
                    entry = {"id": m["id"], "object": "model", "created": created, "owned_by": m.get("owned_by") or "holoio"}
                    data.append(entry)
            return self._send(200, json.dumps({"object": "list", "data": data}).encode())
        return self._error(404, "Not found", "not_found")

    def _handle_gemini_post(self, path: str, query: str, req: dict, session: str):
        from urllib.parse import parse_qs, unquote
        m = re.match(r"^/v1beta/models/(.+?):(generateContent|streamGenerateContent|countTokens)$", path)
        if not m:
            return self._error(404, "Not found", "not_found")
        model = unquote(m.group(1))
        action = m.group(2)
        msgs, max_tokens = gemini_to_openai(req)
        if action == "countTokens":
            text = " ".join(str(x.get("content") or "") for x in msgs)
            n = max(1, (len(text) + 3) // 4)
            body = json.dumps({"totalTokens": n}).encode()
            slot = finalized_slot()
            extra = {"X-Holoio-Adapter": "google-gemini"}
            if slot > 0:
                hdr, _ = make_receipt_header(body, sha256_hex(canonical_json({"model": model, "messages": msgs})), sha256_hex(body), model, model, slot)
                extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, extra_headers=extra)
        if not msgs:
            return self._error(400, "contents required")
        _gcfg = ((req.get("toolConfig") or {}).get("functionCallingConfig") or {}) if isinstance(req.get("toolConfig"), dict) else {}
        if isinstance(req.get("tools"), list) and req.get("tools") and str(_gcfg.get("mode") or "AUTO").upper() != "NONE":
            return self._handle_gemini_tools_post(req, model, action, session)
        _gc0 = req.get("generationConfig") or req.get("generation_config") or {}
        _mods0 = (_gc0.get("responseModalities") or _gc0.get("response_modalities")) if isinstance(_gc0, dict) else None
        if (isinstance(_mods0, list) and any(str(x).upper() == "IMAGE" for x in _mods0)) or "image" in model.lower():
            prompt_text = ""
            for m in reversed(msgs):
                if isinstance(m, dict) and m.get("role") == "user" and str(m.get("content") or "").strip():
                    prompt_text = str(m.get("content")).strip()
                    break
            if not prompt_text:
                return self._error(400, "image prompt required", "invalid_prompt")
            slot_img = finalized_slot()
            if slot_img <= 0:
                return self._error(503, "Finalized Solana slot unavailable; retry", "receipt_slot_unavailable", "service_unavailable_error")
            img_req = json.dumps({"model": "flux-1-schnell", "prompt": prompt_text, "n": 1, "response_format": "b64_json", "steps": 4}).encode()
            upi = upstream_images(session, "/v1/images/generations", img_req, "application/json")
            if upi["status"] != 200:
                ct_err = upi["headers"].get("content-type") or "application/json; charset=utf-8"
                return self._send(upi["status"], upi["raw"], content_type=ct_err)
            try:
                ji = json.loads(upi["raw"])
                b64 = str(((ji.get("data") or [{}])[0]).get("b64_json") or "")
            except Exception:
                b64 = ""
            if not b64:
                return self._error(502, "Image backend returned no image", "image_backend_error")
            ih = upi["headers"]
            if ih.get("x-holosol-credits-charged"):
                _BILLING.credits = ih.get("x-holosol-credits-charged")
            if ih.get("x-holoio-price-micro-usd"):
                _BILLING.quote = ih.get("x-holoio-price-micro-usd")
            resolved_img = ih.get("x-aichat-resolved-model") or "@cf/black-forest-labs/flux-1-schnell"
            image_part = {"inlineData": {"mimeType": "image/jpeg", "data": b64}}
            ntok = max(1, (len(prompt_text) + 3) // 4)
            usage_meta = {"promptTokenCount": ntok, "candidatesTokenCount": 0, "totalTokenCount": ntok}
            in_sha_img = sha256_hex(canonical_json({"model": model, "contents": req.get("contents")}))
            out_sha_img = sha256_hex(b64)
            extra = {"X-Holoio-Adapter": "google-gemini-image", "X-Aichat-Resolved-Model": resolved_img}
            if action == "streamGenerateContent":
                c1 = {"candidates": [{"content": {"parts": [image_part], "role": "model"}, "index": 0}], "usageMetadata": usage_meta, "modelVersion": resolved_img, "responseId": "resp_" + uuid.uuid4().hex[:20]}
                c2 = {"candidates": [{"content": {"parts": [], "role": "model"}, "finishReason": "STOP", "index": 0}], "usageMetadata": usage_meta, "modelVersion": resolved_img, "responseId": "resp_" + uuid.uuid4().hex[:20]}
                body = ("data: " + json.dumps(c1, separators=(",", ":")) + "\n\ndata: " + json.dumps(c2, separators=(",", ":")) + "\n\n").encode()
                hdr, _ = make_receipt_header(body, in_sha_img, out_sha_img, model, resolved_img, slot_img)
                extra["X-Holo-Receipt"] = hdr
                return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)
            obj_img = {"candidates": [{"content": {"parts": [image_part], "role": "model"}, "finishReason": "STOP", "index": 0}], "usageMetadata": usage_meta, "modelVersion": resolved_img, "responseId": "resp_" + uuid.uuid4().hex[:20]}
            body = json.dumps(obj_img, separators=(",", ":")).encode()
            hdr, _ = make_receipt_header(body, in_sha_img, out_sha_img, model, resolved_img, slot_img)
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, extra_headers=extra)
        _gc = req.get("generationConfig") or req.get("generation_config") or {}
        _gschema = _gc.get("responseSchema") or _gc.get("response_schema") if isinstance(_gc, dict) else None
        _gmime = (_gc.get("responseMimeType") or _gc.get("response_mime_type")) if isinstance(_gc, dict) else None
        if isinstance(_gschema, dict) or _gmime == "application/json":
            if not isinstance(_gschema, dict):
                _gschema = {"type": "object"}
            up, content, ok = structured_upstream(session, model, msgs, max_tokens, _gschema, req)
            if up.get("status") != 200:
                return self._send(up["status"], json.dumps(up["json"]).encode())
            uj = up["json"]
            resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
            usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
            in_sha = sha256_hex(canonical_json({"model": model, "contents": req.get("contents"), "responseSchema": _gschema}))
            out_sha = sha256_hex(content)
            extra = {"X-Holoio-Adapter": "google-gemini-structured", "X-Aichat-Resolved-Model": resolved, "X-Holoio-Schema-Validated": "true" if ok else "false"}
            if action == "streamGenerateContent":
                c1 = gemini_response(content, resolved, usage, finish=None)
                c2 = gemini_response("", resolved, usage, finish="STOP")
                body = ("data: " + json.dumps(c1, separators=(",", ":")) + "\n\ndata: " + json.dumps(c2, separators=(",", ":")) + "\n\n").encode()
                hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, finalized_slot())
                extra["X-Holo-Receipt"] = hdr
                return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)
            obj = gemini_response(content, resolved, usage)
            body = json.dumps(obj, separators=(",", ":")).encode()
            hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, finalized_slot())
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, extra_headers=extra)
        slot = finalized_slot()
        if slot <= 0:
            return self._error(503, "Finalized Solana slot unavailable", "receipt_slot_unavailable", "service_unavailable_error")
        up = upstream_chat(session, model, msgs, max_tokens, req)
        if up["status"] != 200:
            return self._send(up["status"], json.dumps(up["json"]).encode())
        uj = up["json"]; content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
        in_sha = sha256_hex(canonical_json({"model": model, "messages": msgs})); out_sha = sha256_hex(content)
        extra = {"X-Holoio-Adapter": "google-gemini", "X-Aichat-Resolved-Model": resolved}
        if action == "streamGenerateContent":
            c1 = gemini_response(content, resolved, usage, finish=None)
            c2 = gemini_response("", resolved, usage, finish="STOP")
            body = ("data: " + json.dumps(c1, separators=(",", ":")) + "\n\ndata: " + json.dumps(c2, separators=(",", ":")) + "\n\n").encode()
            hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)
        obj = gemini_response(content, resolved, usage)
        body = json.dumps(obj, separators=(",", ":")).encode()
        hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
        extra["X-Holo-Receipt"] = hdr
        return self._send(200, body, extra_headers=extra)

    def _handle_ollama_or_llama(self, path: str, req: dict, session: str):
        if path == "/api/chat":
            model = str(req.get("model") or DEFAULT_MODEL)
            raw_msgs = req.get("messages") or []
            msgs = []
            for m in raw_msgs:
                if isinstance(m, dict):
                    role = str(m.get("role") or "user")
                    if role not in ("user", "assistant", "system"):
                        role = "user"
                    c = m.get("content")
                    msgs.append({"role": role, "content": c if isinstance(c, str) else str(c or "")})
            if not msgs:
                return self._error(400, "messages required")
            max_tokens = int(req.get("options", {}).get("num_predict") or req.get("max_tokens") or 512) if isinstance(req.get("options"), dict) else int(req.get("max_tokens") or 512)
            stream = bool(req.get("stream", False))
            slot = finalized_slot()
            up = upstream_chat(session, model, msgs, max_tokens, req)
            if up["status"] != 200:
                return self._send(up["status"], json.dumps(up["json"]).encode())
            uj = up["json"]; content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
            resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
            usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
            in_sha = sha256_hex(canonical_json({"model": model, "messages": msgs})); out_sha = sha256_hex(content)
            extra = {"X-Holoio-Adapter": "ollama-chat", "X-Aichat-Resolved-Model": resolved}
            if stream:
                l1 = {"model": resolved, "created_at": iso_now(), "message": {"role": "assistant", "content": content}, "done": False}
                l2 = {"model": resolved, "created_at": iso_now(), "message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "stop",
                      "prompt_eval_count": int(usage.get("prompt_tokens", 0) or 0), "eval_count": int(usage.get("completion_tokens", 0) or 0)}
                body = (json.dumps(l1, separators=(",", ":")) + "\n" + json.dumps(l2, separators=(",", ":")) + "\n").encode()
                if slot > 0:
                    hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot); extra["X-Holo-Receipt"] = hdr
                return self._send(200, body, content_type="application/x-ndjson", extra_headers=extra)
            obj = {"model": resolved, "created_at": iso_now(), "message": {"role": "assistant", "content": content}, "done": True, "done_reason": "stop",
                   "prompt_eval_count": int(usage.get("prompt_tokens", 0) or 0), "eval_count": int(usage.get("completion_tokens", 0) or 0)}
            body = json.dumps(obj, separators=(",", ":")).encode()
            if slot > 0:
                hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot); extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, extra_headers=extra)
        if path in ("/api/generate", "/completion"):
            model = str(req.get("model") or DEFAULT_MODEL)
            prompt = req.get("prompt") if path == "/completion" else (req.get("prompt") or req.get("input") or "")
            if not isinstance(prompt, str):
                return self._error(400, "prompt required")
            msgs = []
            if req.get("system"):
                msgs.append({"role": "system", "content": str(req["system"])})
            msgs.append({"role": "user", "content": prompt})
            opts = req.get("options") if isinstance(req.get("options"), dict) else {}
            max_tokens = int(req.get("n_predict") or opts.get("num_predict") or req.get("max_tokens") or 512)
            stream = bool(req.get("stream", False))
            slot = finalized_slot()
            up = upstream_chat(session, model, msgs, max_tokens, req)
            if up["status"] != 200:
                return self._send(up["status"], json.dumps(up["json"]).encode())
            uj = up["json"]; content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
            resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
            usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
            in_sha = sha256_hex(canonical_json({"model": model, "messages": msgs})); out_sha = sha256_hex(content)
            extra = {"X-Holoio-Adapter": "ollama-generate" if path == "/api/generate" else "llama-cpp-completion", "X-Aichat-Resolved-Model": resolved}
            if path == "/completion":
                obj = {"content": content, "stop": True, "model": resolved, "tokens_predicted": int(usage.get("completion_tokens", 0) or 0),
                       "tokens_evaluated": int(usage.get("prompt_tokens", 0) or 0), "truncated": False, "stopped_eos": True, "stopped_limit": False,
                       "stopped_word": False, "stopping_word": "", "timings": {"predicted_per_second": 0}}
                if stream:
                    body = ("data: " + json.dumps({"content": content, "stop": False}, separators=(",", ":")) + "\n\ndata: " + json.dumps({"content": "", "stop": True}, separators=(",", ":")) + "\n\ndata: [DONE]\n\n").encode()
                    if slot > 0:
                        hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot); extra["X-Holo-Receipt"] = hdr
                    return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)
                body = json.dumps(obj, separators=(",", ":")).encode()
                if slot > 0:
                    hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot); extra["X-Holo-Receipt"] = hdr
                return self._send(200, body, extra_headers=extra)
            if stream:
                l1 = {"model": resolved, "created_at": iso_now(), "response": content, "done": False}
                l2 = {"model": resolved, "created_at": iso_now(), "response": "", "done": True, "done_reason": "stop",
                      "prompt_eval_count": int(usage.get("prompt_tokens", 0) or 0), "eval_count": int(usage.get("completion_tokens", 0) or 0)}
                body = (json.dumps(l1, separators=(",", ":")) + "\n" + json.dumps(l2, separators=(",", ":")) + "\n").encode()
                if slot > 0:
                    hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot); extra["X-Holo-Receipt"] = hdr
                return self._send(200, body, content_type="application/x-ndjson", extra_headers=extra)
            obj = {"model": resolved, "created_at": iso_now(), "response": content, "done": True, "done_reason": "stop",
                   "prompt_eval_count": int(usage.get("prompt_tokens", 0) or 0), "eval_count": int(usage.get("completion_tokens", 0) or 0)}
            body = json.dumps(obj, separators=(",", ":")).encode()
            if slot > 0:
                hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot); extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, extra_headers=extra)
        return self._error(404, "Not found", "not_found")

    def _handle_responses_post(self, req: dict, session: str):
        msgs, max_tokens = responses_to_openai(req)
        if not msgs:
            return self._error(400, "input required", "invalid_input")
        model = str(req.get("model") or DEFAULT_MODEL)
        stream = bool(req.get("stream"))
        background = bool(req.get("background"))
        instructions = req.get("instructions")
        tools = req.get("tools") if isinstance(req.get("tools"), list) else []
        reasoning = req.get("reasoning") if isinstance(req.get("reasoning"), dict) else None
        slot = finalized_slot()
        if slot <= 0:
            return self._error(503, "Finalized Solana slot unavailable", "receipt_slot_unavailable", "service_unavailable_error")
        up = upstream_chat(session, model, msgs, max_tokens, req)
        if up["status"] != 200:
            err = up["json"]
            body = json.dumps(err).encode()
            return self._send(up["status"], body)
        uj = up["json"]; content = (((uj.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        usage = uj.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0}
        rid = "resp_" + uuid.uuid4().hex[:24]
        created = int(time.time())
        in_sha = sha256_hex(canonical_json({"model": model, "messages": msgs})); out_sha = sha256_hex(content)
        extra = {"X-Holoio-Adapter": "openai-responses", "X-Aichat-Resolved-Model": resolved}
        if stream:
            body, final_resp = responses_sse(rid, created, model, resolved, content, usage, instructions, req.get("max_output_tokens"), tools, reasoning, background)
            _RESPONSES[rid] = final_resp
            hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)
        obj = responses_object(rid, model, resolved, content, usage, created, instructions, req.get("max_output_tokens"), tools, reasoning, background)
        _RESPONSES[rid] = obj
        body = json.dumps(obj, separators=(",", ":")).encode()
        hdr, _ = make_receipt_header(body, in_sha, out_sha, model, resolved, slot)
        extra["X-Holo-Receipt"] = hdr
        return self._send(200, body, extra_headers=extra)

    def _handle_images_post(self, path: str, raw_body: bytes, content_type: str, session: str):
        is_edit = path.endswith("/edits")
        model = "@cf/black-forest-labs/flux-2-klein-4b" if is_edit else "@cf/black-forest-labs/flux-1-schnell"
        slot = finalized_slot()
        if slot <= 0:
            return self._error(503, "Finalized Solana slot unavailable; retry", "receipt_slot_unavailable", "service_unavailable_error")
        up = upstream_images(session, path, raw_body, content_type)
        if up["status"] != 200:
            ct = up["headers"].get("content-type") or "application/json; charset=utf-8"
            return self._send(up["status"], up["raw"], content_type=ct)
        raw = up["raw"]
        hdrs = up["headers"]
        if hdrs.get("x-holosol-credits-charged"):
            _BILLING.credits = hdrs.get("x-holosol-credits-charged")
        if hdrs.get("x-holoio-price-micro-usd"):
            _BILLING.quote = hdrs.get("x-holoio-price-micro-usd")
        hdr, _rc = make_receipt_header(raw, sha256_hex(raw_body), sha256_hex(raw), model, model, slot)
        extra = {"X-Holo-Receipt": hdr, "X-Holoio-Adapter": "openai-images", "X-Aichat-Resolved-Model": model}
        if hdrs.get("x-holoio-price-mode"):
            extra["X-Holoio-Price-Mode"] = hdrs.get("x-holoio-price-mode")
        return self._send(200, raw, extra_headers=extra)

    def do_POST(self):
        _BILLING.credits = None; _BILLING.quote = None; _BILLING.seed = None
        raw_path = self.path
        path = self.path.split("?", 1)[0]
        query = self.path.split("?", 1)[1] if "?" in self.path else ""
        if path.startswith("/holoio/mcp"):
            srv = mcp_server()
            if srv is None:
                return self._error(404, "MCP not available", "not_found")
            try:
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(min(max(n, 0), 2_000_000)) if n > 0 else b""
            except Exception:
                raw = b""
            status, hdrs, body = srv.handle_http("POST", path, {k.lower(): v for k, v in self.headers.items()}, raw)
            hdrs = dict(hdrs)
            ct = hdrs.pop("Content-Type", "application/json; charset=utf-8")
            if body and status == 200:
                try:
                    slot = finalized_slot()
                    if slot > 0:
                        hdr, _ = make_receipt_header(body, sha256_hex(raw), sha256_hex(body), "mcp:2026-07-28", "holoio-mcp", slot)
                        hdrs["X-Holo-Receipt"] = hdr
                        hdrs["X-Holoio-Adapter"] = "mcp-2026-07-28"
                except Exception:
                    pass
            return self._send(status, body if body else b"", content_type=ct, extra_headers=hdrs)
        if path == "/holoio/v1/input":
            try:
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(min(max(n, 0), 4_200_000)) if n > 0 else b""
            except Exception:
                raw = b""
            return self._handle_input_encoding(raw, query)
        if path in ("/v1/files", "/upload/v1beta/files") and "multipart/form-data" in (self.headers.get("Content-Type") or "").lower():
            try:
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(min(max(n, 0), 8_000_000))
            except Exception:
                raw = b""
            return self._handle_multipart_upload(path, query, raw)
        native_provider = None
        azure_deployment = None
        if path.startswith("/openai/deployments/"):
            mz = re.match(r"^/openai/deployments/([^/]+)/(chat/completions|completions)$", path)
            if mz:
                from urllib.parse import unquote as _uqz
                azure_deployment = _uqz(mz.group(1))
                path = "/v1/" + mz.group(2)
                native_provider = "azure"
        _aliases = {"/mistral/v1/chat/completions": "mistral", "/groq/openai/v1/chat/completions": "groq", "/together/v1/chat/completions": "together",
                    "/deepseek/chat/completions": "deepseek", "/xai/v1/chat/completions": "xai", "/openrouter/api/v1/chat/completions": "openrouter"}
        if path in _aliases:
            native_provider = _aliases[path]
            path = "/v1/chat/completions"
        is_gemini = path.startswith("/v1beta/models/")
        is_embed_path = bool(re.match(r"^/v1beta/models/(.+?):(embedContent|batchEmbedContents)$", path))
        _allowed_exact = ("/v1/chat/completions", "/v1/completions", "/v1/messages", "/v1/messages/count_tokens", "/v1/messages/batches", "/api/chat", "/api/generate", "/completion", "/v1/responses", "/holoio/v1/stream",
                          "/v1/embeddings", "/v1/rerank", "/v2/embed", "/v2/rerank", "/api/embed", "/api/embeddings", "/v2/chat", "/v1/files", "/v1/batches", "/v1beta/files", "/upload/v1beta/files", "/holoio/a2a", "/holoio/ag-ui", "/holoio/acp", "/v1/moderations",
                          "/v1/images/generations", "/v1/images/edits")
        _allowed_prefix = ("/v1/files/", "/v1/batches/", "/v1beta/files/", "/model/", "/v1/projects/", "/models/")
        if path not in _allowed_exact and not is_gemini and not path.startswith(_allowed_prefix):
            return self._error(404, "Not found", "not_found")
        if path in ("/v1/images/generations", "/v1/images/edits"):
            session_img = extract_session(self.headers)
            if not session_img:
                return self._error(401, "Provide a HoloSol prepaid key: Authorization: Bearer hs_... or X-Holosol-Session", "missing_api_key")
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > 12_000_000:
                    raise ValueError("invalid content length")
                raw_body = self.rfile.read(n)
            except Exception as e:
                return self._error(400, "Invalid request body: " + str(e)[:120])
            ct_img = self.headers.get("Content-Type") or ("application/json" if path.endswith("/generations") else "multipart/form-data")
            if path.endswith("/generations"):
                try:
                    json.loads(raw_body)
                except Exception as e:
                    return self._error(400, "Invalid JSON body: " + str(e)[:120])
            elif "multipart/form-data" not in ct_img.lower():
                return self._error(400, "multipart/form-data required for image edits", "invalid_content_type")
            return self._handle_images_post(path, raw_body, ct_img, session_img)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 2_000_000:
                raise ValueError("invalid content length")
            req = json.loads(self.rfile.read(n))
        except Exception as e:
            return self._error(400, "Invalid JSON body: " + str(e)[:120])
        session = extract_session(self.headers)
        if is_gemini and not session:
            from urllib.parse import parse_qs
            qk = (parse_qs(query).get("key") or [""])[0].strip()
            if SESSION_RE.match(qk):
                session = qk
        if path.startswith(("/v1beta/files", "/upload/v1beta/files")) and not session:
            from urllib.parse import parse_qs
            qk = (parse_qs(query).get("key") or [""])[0].strip()
            if SESSION_RE.match(qk):
                session = qk
        if azure_deployment and isinstance(req, dict) and not req.get("model"):
            req["model"] = azure_deployment
        if path.startswith("/models/"):
            if not session:
                return self._error(401, "Provide Authorization: Bearer hs_... or X-Holosol-Session", "missing_api_key")
            return self._handle_hf_inference(path, req, session)
        if path == "/holoio/a2a":
            return self._handle_a2a_post(req, session if session else "")
        if path == "/holoio/ag-ui":
            if not session:
                return self._error(401, "Provide Authorization: Bearer hs_... or X-Holosol-Session", "missing_api_key")
            return self._handle_ag_ui_post(req, session)
        if path == "/holoio/acp":
            return self._handle_acp_post(req, session if session else "")
        if path in ("/v2/chat", "/v1/files", "/v1/batches", "/v1beta/files", "/v1/moderations") or path.startswith(("/v1/batches/", "/model/", "/v1/projects/")):
            if not session:
                return self._error(401, "Provide Authorization: Bearer hs_... or X-Holosol-Session", "missing_api_key")
            if path == "/v1/moderations":
                return self._handle_moderations(req, session)
            if path == "/v2/chat":
                return self._handle_cohere_chat(req, session)
            if path.startswith("/model/"):
                return self._handle_bedrock_converse(path, req, session)
            if path.startswith("/v1/projects/"):
                return self._handle_vertex_predict(path, req, session)
            return self._handle_files_batches_json(path, req, session)
        if path == "/v1/responses":
            if not session:
                return self._error(401, "Provide Authorization: Bearer hs_... or X-Holosol-Session", "missing_api_key")
            return self._handle_responses_post(req, session)
        if path == "/holoio/v1/stream":
            if not session:
                return self._error(401, "Provide Authorization: Bearer hs_... or X-Holosol-Session", "missing_api_key")
            return self._handle_vercel_stream_post(req, session)
        if (is_embed_path or path in ("/v1/embeddings", "/v1/rerank", "/v2/embed", "/v2/rerank", "/api/embed", "/api/embeddings")):
            if not session:
                return self._error(401, "Provide Authorization: Bearer hs_... or X-Holosol-Session (or key query for Gemini)", "missing_api_key")
            return self._handle_embeddings_rerank(path, req, session)
        if is_gemini and not session:
            return self._error(401, "Provide key query or x-goog-api-key", "missing_api_key")
        if is_gemini:
            return self._handle_gemini_post(path, query, req, session)
        if path in ("/api/chat", "/api/generate", "/completion"):
            if not session:
                return self._error(401, "Provide Authorization: Bearer hs_... or X-Holosol-Session", "missing_api_key")
            return self._handle_ollama_or_llama(path, req, session)
        if path.startswith("/v1/messages") and not session:
            return self._anthropic_error(401, "Provide a HoloSol prepaid key via x-api-key or Authorization: Bearer hs_...", "authentication_error")
        if not session:
            return self._error(401, "Provide a HoloSol prepaid key: Authorization: Bearer hs_... or X-Holosol-Session", "missing_api_key")
        if path.startswith("/v1/messages"):
            return self._handle_anthropic_post(path, req, session)
        model = str(req.get("model") or DEFAULT_MODEL).strip()
        if path == "/v1/chat/completions":
            messages = req.get("messages")
            if not isinstance(messages, list) or not messages:
                return self._error(400, "messages must be a non-empty list", "invalid_messages")
            rf = req.get("response_format")
            if isinstance(rf, dict) and rf.get("type") in ("json_schema", "json_object"):
                return self._handle_openai_structured_post(req, session, model, rf)
            if isinstance(req.get("tools"), list) and len(req.get("tools") or []) > 0 and req.get("tool_choice") != "none":
                return self._handle_openai_tools_post(req, session, model)
            output_kind = "chat"
            input_obj = {"model": model, "messages": messages}
        else:
            prompt = req.get("prompt")
            if isinstance(prompt, list):
                prompt = "".join(str(x) for x in prompt)
            if not isinstance(prompt, str):
                return self._error(400, "prompt is required", "invalid_prompt")
            messages = [{"role": "user", "content": prompt}]
            output_kind = "completion"
            input_obj = {"model": model, "prompt": prompt}
        slot = finalized_slot()
        if slot <= 0:
            return self._error(503, "Finalized Solana slot unavailable; retry", "receipt_slot_unavailable", "service_unavailable_error")
        up = upstream_chat(session, model, messages, req.get("max_tokens") or req.get("max_completion_tokens"), req)
        if up["status"] != 200:
            err = up["json"]
            if not isinstance(err, dict) or "error" not in err:
                err = {"error": {"message": "Upstream error", "type": "upstream_error"}}
            body = json.dumps(err).encode()
            return self._send(up["status"], body)
        uj = up["json"]
        choice = (uj.get("choices") or [{}])[0]
        content = ((choice.get("message") or {}).get("content") if output_kind == "chat" else None)
        if content is None:
            content = ((choice.get("message") or {}).get("content")) or ""
        resolved = up["headers"].get("x-aichat-resolved-model") or uj.get("model") or model
        usage = uj.get("usage") or {"prompt_tokens": max(1, sum(len(json.dumps(m)) for m in messages) // 4), "completion_tokens": max(1, len(content) // 4), "total_tokens": 0}
        if not usage.get("total_tokens"):
            usage["total_tokens"] = int(usage.get("prompt_tokens", 0)) + int(usage.get("completion_tokens", 0))
        created = int(time.time())
        input_sha = sha256_hex(canonical_json(input_obj))
        output_sha = sha256_hex(content)
        extra = {"X-Holoio-Adapter": "openai-chat" if output_kind == "chat" else "openai-completions", "X-Aichat-Resolved-Model": resolved}
        if up["headers"].get("x-holo-receipt"):
            extra["X-Holoio-Upstream-Receipt-Sha256"] = sha256_hex(up["headers"]["x-holo-receipt"])
        prompt_text_for_route = ""
        for m in reversed(messages or []):
            if isinstance(m, dict) and m.get("role") == "user":
                c = m.get("content")
                if isinstance(c, str) and c.strip():
                    prompt_text_for_route = c.strip(); break
                if isinstance(c, list):
                    prompt_text_for_route = " ".join(str(p.get("text") or "") for p in c if isinstance(p, dict)).strip()
                    if prompt_text_for_route: break
        route_trace = _live_route_trace(prompt_text_for_route, sha256_hex(os.urandom(32)), slot) if output_kind == "chat" else None
        route_fields = route_trace["receipt_fields"] if route_trace else None
        route_rid = route_trace["receipt_id"] if route_trace else None
        if route_trace:
            extra.update(route_trace["headers"])
        stream = bool(req.get("stream"))
        if output_kind == "chat":
            cid = "chatcmpl-" + uuid.uuid4().hex[:24]
            base = {"id": cid, "object": "chat.completion", "created": created, "model": resolved}
            if not stream:
                obj = dict(base, choices=[{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}], usage=usage)
                body = json.dumps(obj, separators=(",", ":")).encode()
                hdr, rc = make_receipt_header(body, input_sha, output_sha, model, resolved, slot, extra_fields=route_fields, receipt_id=route_rid)
                extra["X-Holo-Receipt"] = hdr
                return self._send(200, body, extra_headers=extra)
            c1 = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": resolved, "choices": [{"index": 0, "delta": {"role": "assistant", "content": content}, "finish_reason": None}]}
            c2 = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": resolved, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": usage}
            body = ("data: " + json.dumps(c1, separators=(",", ":")) + "\n\ndata: " + json.dumps(c2, separators=(",", ":")) + "\n\ndata: [DONE]\n\n").encode()
            hdr, rc = make_receipt_header(body, input_sha, output_sha, model, resolved, slot, extra_fields=route_fields, receipt_id=route_rid)
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)
        cid = "cmpl-" + uuid.uuid4().hex[:24]
        if not stream:
            obj = {"id": cid, "object": "text_completion", "created": created, "model": resolved,
                   "choices": [{"text": content, "index": 0, "logprobs": None, "finish_reason": "stop"}], "usage": usage}
            body = json.dumps(obj, separators=(",", ":")).encode()
            hdr, rc = make_receipt_header(body, input_sha, output_sha, model, resolved, slot, extra_fields=route_fields, receipt_id=route_rid)
            extra["X-Holo-Receipt"] = hdr
            return self._send(200, body, extra_headers=extra)
        c1 = {"id": cid, "object": "text_completion", "created": created, "model": resolved, "choices": [{"text": content, "index": 0, "logprobs": None, "finish_reason": None}]}
        c2 = {"id": cid, "object": "text_completion", "created": created, "model": resolved, "choices": [{"text": "", "index": 0, "logprobs": None, "finish_reason": "stop"}], "usage": usage}
        body = ("data: " + json.dumps(c1, separators=(",", ":")) + "\n\ndata: " + json.dumps(c2, separators=(",", ":")) + "\n\ndata: [DONE]\n\n").encode()
        hdr, rc = make_receipt_header(body, input_sha, output_sha, model, resolved, slot, extra_fields=route_fields, receipt_id=route_rid)
        extra["X-Holo-Receipt"] = hdr
        return self._send(200, body, content_type="text/event-stream; charset=utf-8", extra_headers=extra)


def main():
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print(json.dumps({"service": "holoio-openai-adapter/1", "host": HOST, "port": PORT, "kid": load_key()[1]}), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
