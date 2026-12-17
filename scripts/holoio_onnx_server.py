#!/usr/bin/env python3
"""HoloIO ONNX serving endpoint (holoio-onnx.service, 127.0.0.1:17460).

Loads HoloIO-1 exported ONNX (ops 18, dynamic sequence T) with onnxruntime and
serves:
  GET  /holoio/v1/onnx/health    -> service/model/runtime status
  GET  /holoio/v1/onnx/manifest  -> export manifest (sha256, parity, shapes)
  POST /holoio/v1/onnx/run       -> {"ids":[int,...]} (1..128) -> logits summary
Every 200 response carries X-Holo-Receipt hr1 Ed25519 over exact body bytes.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import platform
import re
import sys
import time
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import onnxruntime as ort

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import holoio_openai_adapter as adapter  # noqa: E402

HOST = "127.0.0.1"
PORT = int(os.environ.get("HOLOIO_ONNX_PORT", "17460"))
BASE_DIR = pathlib.Path(os.environ.get("HOLOIO_ONNX_DIR", "/opt/holoio-onnx"))
if (BASE_DIR / "holoio1.onnx").exists():
    MODEL_PATH = BASE_DIR / "holoio1.onnx"
elif (HERE.parent / "artifacts" / "holoio1.onnx").exists():
    MODEL_PATH = HERE.parent / "artifacts" / "holoio1.onnx"
else:
    MODEL_PATH = HERE / "holoio1.onnx"
if (BASE_DIR / "holoio1_onnx_manifest.json").exists():
    MANIFEST_PATH = BASE_DIR / "holoio1_onnx_manifest.json"
elif (HERE.parent / "results" / "holoio1_onnx_manifest.json").exists():
    MANIFEST_PATH = HERE.parent / "results" / "holoio1_onnx_manifest.json"
else:
    MANIFEST_PATH = HERE / "holoio1_onnx_manifest.json"
SESS = ort.InferenceSession(str(MODEL_PATH), providers=["CPUExecutionProvider"])
if (BASE_DIR / "holoio1_challenge.onnx").exists():
    CH_PATH = BASE_DIR / "holoio1_challenge.onnx"
elif (HERE.parent / "artifacts" / "holoio1_challenge.onnx").exists():
    CH_PATH = HERE.parent / "artifacts" / "holoio1_challenge.onnx"
else:
    CH_PATH = HERE / "holoio1_challenge.onnx"
MANIFEST = json.loads(MANIFEST_PATH.read_text()) if MANIFEST_PATH.exists() else {}
_CH_SESS = {"s": None, "names": None}
_RPC = ["https://api.mainnet-beta.solana.com", "https://solana-rpc.publicnode.com", "https://solana.drpc.org"]
_SLOT_HASH_CACHE: dict[int, str] = {}


def challenge_session():
    if _CH_SESS["s"] is None:
        _CH_SESS["s"] = ort.InferenceSession(str(CH_PATH), providers=["CPUExecutionProvider"])
        _CH_SESS["names"] = [o.name for o in _CH_SESS["s"].get_outputs()]
    return _CH_SESS["s"], _CH_SESS["names"]


def _rpc_call(method: str, params: list, timeout: int = 12):
    last = None
    for url in _RPC:
        try:
            req = urllib.request.Request(url, data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
                                         headers={"Content-Type": "application/json", "User-Agent": "holoio-onnx-challenge/1"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                j = json.loads(r.read())
            if "result" in j and j["result"] is not None:
                return j["result"]
            last = j.get("error")
        except Exception as e:
            last = str(e)[:160]
    raise RuntimeError(f"solana rpc {method} failed: {last}")


def slot_hash(slot: int | None = None) -> tuple[int, str]:
    if slot is None:
        slot = int(_rpc_call("getSlot", [{"commitment": "finalized"}]))
    slot = int(slot)
    if slot in _SLOT_HASH_CACHE:
        return slot, _SLOT_HASH_CACHE[slot]
    blk = _rpc_call("getBlock", [slot, {"transactionDetails": "none", "rewards": False, "encoding": "json", "maxSupportedTransactionVersion": 0}], timeout=20)
    bh = str(blk.get("blockhash") or "")
    if len(bh) < 32:
        raise RuntimeError("blockhash unavailable for slot " + str(slot))
    _SLOT_HASH_CACHE[slot] = bh
    return slot, bh


def derive_prompt(slot: int, blockhash: str) -> list[int]:
    h = hashlib.sha256(f"holoio-challenge:{slot}:{blockhash}".encode()).digest()
    return [259] + list(h[:16])


def run_weight_challenge(slot: int | None = None, steps: int = 4, top_k: int = 5):
    sess, names = challenge_session()
    ch_meta = (MANIFEST.get("challenge_onnx") or {})
    slot, blockhash = slot_hash(slot)
    prompt = derive_prompt(slot, blockhash)
    ids = list(prompt)
    step_list = []
    fixed_layers = [2, 4, 6]
    for step_i in range(steps):
        outs = sess.run(None, {"ids": np.array(ids, dtype=np.int64)})
        by_name = dict(zip(names, outs))
        layer_vecs = {2: by_name[names[1]][-1], 4: by_name[names[2]][-1], 6: by_name[names[0]][-1]}
        layers = {}
        layer_hashes = {}
        for layer in fixed_layers:
            vec = layer_vecs[layer].astype(np.float64)
            order = np.lexsort((np.arange(len(vec)), -vec))[:top_k]
            entries = [{"id": int(i), "value": round(float(vec[i]), 2)} for i in order]
            layers[str(layer)] = entries
            layer_hashes[str(layer)] = adapter.sha256_hex(adapter.canonical_json(entries))
        next_tok = int(np.argmax(layer_vecs[6]))
        step_list.append({"step": step_i, "input_len": len(ids), "layers": layers, "layer_hashes": layer_hashes, "next_token": next_tok})
        if next_tok == 257:
            break
        ids.append(next_tok)
    core = {
        "schema": "holoio/weight-challenge/1", "slot": slot, "blockhash": blockhash,
        "prompt_derivation": "sha256('holoio-challenge:'+slot+':'+blockhash)[:16] prefixed with T_ECHO(259)",
        "prompt_ids": prompt, "fixed_layers": fixed_layers, "top_k": top_k, "steps": step_list,
        "artifact_sha256": ch_meta.get("sha256"), "f_version": "holo-f/1", "manifest_slot": adapter.current_manifest_slot(),
        "node": platform.node(), "temp": 0.0,
    }
    core["challenge_hash"] = adapter.sha256_hex(adapter.canonical_json(core))
    return core


def sign_headers(path: str, body: bytes, extra: dict | None = None) -> dict:
    h = dict(extra or {})
    try:
        slot = adapter.finalized_slot()
        if slot > 0:
            hdr, _ = adapter.make_receipt_header(body, adapter.sha256_hex(path), adapter.sha256_hex(body), "holoio-onnx", "HoloIO-1", slot)
            h["X-Holo-Receipt"] = hdr
            h["X-Holoio-Adapter"] = "holoio-onnx"
    except Exception:
        pass
    return h




# ---------------- Grammar / JSON Schema constrained greedy decoding ----------------
# AST nodes: ("empty",) ("lit", bytes) ("class", frozenset[int]) ("seq", [nodes]) ("alt", [nodes]) ("star", node) ("plus", node) ("opt", node)
def _lit(b: bytes):
    return ("lit", b)


def _seq(items):
    flat = []
    for it in items:
        if it[0] == "empty":
            continue
        if it[0] == "seq":
            flat.extend(it[1])
        else:
            flat.append(it)
    if not flat:
        return ("empty",)
    return flat[0] if len(flat) == 1 else ("seq", flat)


def _alt(items):
    flat = []
    for it in items:
        if it[0] == "alt":
            flat.extend(it[1])
        else:
            flat.append(it)
    return flat[0] if len(flat) == 1 else ("alt", flat)


def _tokenize_gbnf(text: str):
    toks = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1; continue
        if c == "#":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if c == ":" and text[i:i + 3] == "::=":
            toks.append(("::=", "::=")); i += 3; continue
        if c in "|()*+?":
            toks.append((c, c)); i += 1; continue
        if c == '"':
            j = i + 1; buf = bytearray()
            while j < n and text[j] != '"':
                if text[j] == "\\":
                    j += 1
                    if j >= n: raise ValueError("unterminated escape")
                    esc = text[j]
                    mapping = {"n": 10, "r": 13, "t": 9, '"': 34, "\\": 92, "[": 91, "]": 93}
                    if esc in mapping:
                        buf.append(mapping[esc]); j += 1
                    elif esc == "x" and j + 2 < n:
                        buf.append(int(text[j + 1:j + 3], 16)); j += 3
                    else:
                        buf.extend(esc.encode()); j += 1
                else:
                    buf.extend(text[j].encode("utf-8")); j += 1
            if j >= n: raise ValueError("unterminated string")
            toks.append(("STR", bytes(buf))); i = j + 1; continue
        if c == "[":
            j = i + 1; chars = set(); neg = False
            if j < n and text[j] == "^":
                neg = True; j += 1
            while j < n and text[j] != "]":
                if text[j] == "\\" and j + 1 < n:
                    esc = text[j + 1]
                    mp = {"n": 10, "r": 13, "t": 9, "]": 93, "[": 91, "\\": 92, "-": 45}
                    if esc in mp:
                        ch = mp[esc]; j += 2
                    elif esc == "x" and j + 3 < n:
                        ch = int(text[j + 2:j + 4], 16); j += 4
                    else:
                        ch = ord(esc); j += 2
                else:
                    ch = ord(text[j]); j += 1
                if j + 1 < n and text[j] == "-" and text[j + 1] != "]":
                    endc = ord(text[j + 1]); j += 2
                    for x in range(ch, endc + 1):
                        chars.add(x)
                else:
                    chars.add(ch)
            if j >= n: raise ValueError("unterminated char class")
            if neg:
                chars = set(range(256)) - chars
            toks.append(("CLASS", frozenset(chars))); i = j + 1; continue
        m = re.match(r"[A-Za-z_][A-Za-z0-9_-]*", text[i:])
        if not m:
            raise ValueError("unexpected character in grammar: " + repr(c))
        toks.append(("ID", m.group(0))); i += len(m.group(0))
    return toks


def parse_gbnf(text: str):
    toks = _tokenize_gbnf(text)
    rules = {}
    pos = 0

    def peek():
        return toks[pos][0] if pos < len(toks) else None

    def take():
        nonlocal pos
        t = toks[pos]; pos += 1; return t

    def parse_alt():
        items = [parse_seq()]
        while peek() == "|":
            take(); items.append(parse_seq())
        return _alt(items)

    def parse_seq():
        items = []
        while pos < len(toks) and peek() not in ("|", ")", "::=", "ID"):
            items.append(parse_postfix())
        return _seq(items)

    def parse_postfix():
        node = parse_atom()
        while peek() in ("*", "+", "?"):
            op = take()[0]
            node = ({"*": "star", "+": "plus", "?": "opt"}[op], node)
        return node

    def parse_atom():
        nonlocal pos
        if pos >= len(toks):
            raise ValueError("unexpected end of grammar")
        kind, val = take()
        if kind == "STR":
            return _lit(val)
        if kind == "CLASS":
            return ("class", val)
        if kind == "(":
            node = parse_alt()
            if peek() != ")":
                raise ValueError("missing )")
            take()
            return node
        if kind == "ID":
            if val not in rules:
                raise ValueError("unknown rule: " + val)
            return rules[val]
        raise ValueError("unexpected token: " + kind)

    # split rules by "ID ::=" headers
    segments = []
    i = 0
    while i < len(toks):
        if toks[i][0] != "ID":
            raise ValueError("rule name expected")
        name = toks[i][1]
        if i + 1 >= len(toks) or toks[i + 1][0] != "::=":
            raise ValueError("expected ::= after rule name " + name)
        i += 2
        rtoks = []
        while i < len(toks) and not (toks[i][0] == "ID" and i + 1 < len(toks) and toks[i + 1][0] == "::="):
            rtoks.append(toks[i]); i += 1
        if not rtoks:
            raise ValueError("empty rule " + name)
        segments.append((name, rtoks))
    def parse_rule_tokens(rtoks):
        nonlocal pos
        old = toks
        # use closure over rtoks by temporarily wrapping
        class T:
            pass
        idx = 0
        def peek_r():
            return rtoks[idx][0] if idx < len(rtoks) else None
        def take_r():
            nonlocal idx
            t = rtoks[idx]; idx += 1; return t
        # Rules may reference earlier rules only for simplicity; do iterative resolution using raw rules AST with refs
        # We'll handle ID refs via unresolved marker ("ref", name)
        return None
    # simpler parser with refs resolved in second pass
    def parse_tokens(rtoks):
        nonlocal pos, toks
        saved_toks = toks
        toks = rtoks; pos = 0
        def p_alt():
            items = [p_seq()]
            while peek() == "|":
                take(); items.append(p_seq())
            return _alt(items)
        def p_seq():
            items = []
            while pos < len(toks) and peek() not in ("|", ")"):
                items.append(p_post())
            return _seq(items)
        def p_post():
            node = p_atom()
            while peek() in ("*", "+", "?"):
                op = take()[0]
                node = ({"*": "star", "+": "plus", "?": "opt"}[op], node)
            return node
        def p_atom():
            nonlocal pos
            if pos >= len(toks):
                raise ValueError("unexpected end of rule")
            kind, val = take()
            if kind == "STR": return _lit(val)
            if kind == "CLASS": return ("class", val)
            if kind == "ID": return ("ref", val)
            if kind == "(":
                node = p_alt()
                if peek() != ")": raise ValueError("missing )")
                take(); return node
            raise ValueError("unexpected token in rule: " + kind)
        ast = p_alt()
        if pos != len(toks):
            raise ValueError("unexpected trailing grammar tokens")
        toks = saved_toks
        return ast
    raw = {}
    for name, rtoks in segments:
        raw[name] = parse_tokens(rtoks)
    if "root" not in raw:
        raise ValueError("grammar must define root rule")
    def resolve(node, stack=()):
        k = node[0]
        if k == "ref":
            nm = node[1]
            if nm in stack: raise ValueError("recursive rule refs not supported: " + nm)
            if nm not in raw: raise ValueError("unknown rule: " + nm)
            return resolve(raw[nm], stack + (nm,))
        if k in ("lit", "class", "empty"): return node
        if k in ("seq", "alt"): return (k, [resolve(x, stack) for x in node[1]])
        if k in ("star", "plus", "opt"): return (k, resolve(node[1], stack))
        raise ValueError("bad ast node")
    resolved = {nm: resolve(ast, (nm,)) for nm, ast in raw.items()}
    return resolved["root"]


def compile_nfa(ast):
    trans = []
    def new():
        trans.append([]); return len(trans) - 1
    def build(node, start, end):
        k = node[0]
        if k == "empty":
            trans[start].append((None, end))
        elif k == "lit":
            cur = start
            for b in node[1]:
                nxt = new(); trans[cur].append((frozenset([b]), nxt)); cur = nxt
            trans[cur].append((None, end))
        elif k == "class":
            trans[start].append((node[1], end))
        elif k == "seq":
            cur = start; items = node[1]
            if not items:
                trans[start].append((None, end)); return
            for idx, it in enumerate(items):
                nxt = end if idx == len(items) - 1 else new()
                build(it, cur, nxt); cur = nxt
        elif k == "alt":
            for it in node[1]:
                build(it, start, end)
        elif k == "star":
            s2, e2 = new(), new()
            trans[start].append((None, end)); trans[start].append((None, s2))
            build(node[1], s2, e2)
            trans[e2].append((None, s2)); trans[e2].append((None, end))
        elif k == "plus":
            s2, e2 = new(), new()
            build(node[1], s2, e2)
            trans[start].append((None, s2))
            trans[e2].append((None, s2)); trans[e2].append((None, end))
        elif k == "opt":
            trans[start].append((None, end))
            build(node[1], start, end)
        else:
            raise ValueError("bad ast: " + k)
    start = new(); end = new()
    build(ast, start, end)
    return trans, start, end


def eps_closure(trans, states):
    seen = set(states); stack = list(states)
    while stack:
        s = stack.pop()
        for bs, t in trans[s]:
            if bs is None and t not in seen:
                seen.add(t); stack.append(t)
    return frozenset(seen)


def nfa_step(trans, states, b):
    nxt = set()
    for s in states:
        for bs, t in trans[s]:
            if bs is not None and b in bs:
                nxt.add(t)
    return eps_closure(trans, nxt) if nxt else frozenset()


def allowed_byte_transitions(trans, states):
    out = set()
    for s in states:
        for bs, t in trans[s]:
            if bs is not None:
                out |= set(bs)
    return out


def decode_constrained(sess, ids, ast, max_tokens=64, max_len=128):
    trans, start, accept = compile_nfa(ast)
    states = eps_closure(trans, {start})
    out = bytearray(); trace = []
    cur_ids = [int(x) for x in ids]
    for step_i in range(max_tokens):
        if len(cur_ids) >= max_len:
            break
        logits = sess.run(None, {"ids": np.array(cur_ids, dtype=np.int64)})[0][-1]
        allowed = allowed_byte_transitions(trans, states)
        best_id = -1; best_val = -1e30
        if accept in states and float(logits[257]) > best_val:
            best_id = 257; best_val = float(logits[257])
        for b in sorted(allowed):
            v = float(logits[b])
            if v > best_val:
                best_val = v; best_id = b
        if best_id < 0 or best_id == 257:
            if best_id == 257:
                trace.append({"step": step_i, "id": 257, "chosen": "eos"})
            break
        out.append(best_id)
        trace.append({"step": step_i, "id": best_id, "value": round(best_val, 5)})
        states = nfa_step(trans, states, best_id)
        cur_ids.append(best_id)
    return bytes(out), trace, accept in states


def schema_to_ast(schema: dict):
    if not isinstance(schema, dict):
        raise ValueError("schema must be an object")
    if "const" in schema:
        return _lit(json.dumps(schema["const"], separators=(",", ":")).encode())
    if "enum" in schema and isinstance(schema["enum"], list) and schema["enum"]:
        return _alt([_lit(json.dumps(v, separators=(",", ":")).encode()) for v in schema["enum"]])
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), t[0] if t else None)
    if t == "object" or (t is None and "properties" in schema):
        props = schema.get("properties") or {}
        order = list(props.keys())
        items = []
        for idx, k in enumerate(order):
            if idx > 0:
                items.append(_lit(b","))
            items.append(_lit(json.dumps(k).encode()))
            items.append(_lit(b":"))
            items.append(schema_to_ast(props[k]))
        return _seq([_lit(b"{")] + items + [_lit(b"}")])
    if t == "array":
        items_schema = schema.get("items") or {"type": "string"}
        min_i = int(schema.get("minItems", 0 if schema.get("maxItems") == 0 else 1))
        max_i = int(schema.get("maxItems", min_i))
        count = max(min_i, min(max_i, 1)) if max_i >= 1 else 0
        elems = []
        for i in range(count):
            if i > 0:
                elems.append(_lit(b","))
            elems.append(schema_to_ast(items_schema))
        return _seq([_lit(b"[")] + elems + [_lit(b"]")])
    if t == "string":
        mn = int(schema.get("minLength", 1)); mx = int(schema.get("maxLength", max(mn, 1)))
        count = max(mn, min(mx, 1)) if mx >= 1 else 0
        chars = schema.get("pattern")
        if isinstance(chars, str) and chars.startswith("^[") and chars.endswith("]+$"):
            inner = chars[2:-3]
            chars_set = set()
            j = 0
            while j < len(inner):
                if j + 2 < len(inner) and inner[j + 1] == "-":
                    for x in range(ord(inner[j]), ord(inner[j + 2]) + 1):
                        chars_set.add(x)
                    j += 3
                else:
                    chars_set.add(ord(inner[j])); j += 1
            atom = ("class", frozenset(chars_set))
        else:
            atom = ("class", frozenset(b"abcdefghijklmnopqrstuvwxyz0123456789_-"))
        body = _seq([atom] * count) if count else ("empty",)
        return _seq([_lit(b'"'), body, _lit(b'"')])
    if t in ("integer", "number"):
        mn = schema.get("minimum"); mx = schema.get("maximum")
        if mn is not None or mx is not None:
            lo = int(mn) if mn is not None else 0
            hi = int(mx) if mx is not None else lo + 100
            if 0 <= hi - lo <= 200:
                return _alt([_lit(str(x).encode()) for x in range(lo, hi + 1)])
            v = max(lo, min(hi, 0 if lo <= 0 <= hi else lo))
            return _lit(str(v).encode())
        return _alt([_lit(b"0"), _lit(b"1"), _lit(b"2"), _lit(b"3"), _lit(b"4"), _lit(b"5"), _lit(b"6"), _lit(b"7"), _lit(b"8"), _lit(b"9")])
    if t == "boolean":
        return _alt([_lit(b"true"), _lit(b"false")])
    if t == "null":
        return _lit(b"null")
    raise ValueError("unsupported JSON schema: " + str(t))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def _send(self, status: int, body: bytes, extra: dict | None = None, content_type: str = "application/json; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Expose-Headers", "X-Holo-Receipt, X-Holoio-Adapter")
        for k, v in (extra or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def do_OPTIONS(self):
        return self._send(204, b"")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/holoio/v1/onnx/health":
            obj = {"ok": True, "service": "holoio-onnx/1", "model": "HoloIO-1", "format": "onnx", "opset": 18,
                   "onnxruntime": ort.__version__, "providers": SESS.get_providers()}
            body = json.dumps(obj, separators=(",", ":")).encode()
            return self._send(200, body, sign_headers(path, body))
        if path == "/holoio/v1/onnx/manifest":
            obj = dict(MANIFEST)
            obj["runtime_live"] = {"onnxruntime": ort.__version__, "providers": SESS.get_providers()}
            body = json.dumps(obj, separators=(",", ":")).encode()
            return self._send(200, body, sign_headers(path, body))
        return self._send(404, json.dumps({"error": {"message": "not found", "type": "not_found"}}).encode())

    def _constrained_common(self, path: str, ast, req: dict, extra_meta: dict):
        prompt_ids = req.get("prompt_ids")
        if not isinstance(prompt_ids, list) or not prompt_ids:
            prompt_ids = [259]
        if len(prompt_ids) > 128 or not all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x < 272 for x in prompt_ids):
            raise ValueError("prompt_ids must be ints 0..271 and length <=128")
        max_tokens = int(req.get("max_tokens") or 64)
        max_tokens = max(1, min(max_tokens, 128 - len(prompt_ids)))
        t0 = time.time()
        out, trace, valid = decode_constrained(SESS, prompt_ids, ast, max_tokens=max_tokens)
        ms = round((time.time() - t0) * 1000, 3)
        out_sha = adapter.sha256_hex(out)
        trace_sha = adapter.sha256_hex(json.dumps(trace, separators=(",", ":")))
        obj = {"ok": True, "model": "HoloIO-1", "format": "onnx", "opset": 18, "mode": "grammar_constrained_greedy",
               "prompt_ids": prompt_ids, "bytes": len(out), "byte_hex": out.hex(), "text": out.decode("utf-8", "replace"),
               "valid": bool(valid), "output_sha256": out_sha, "trace": trace, "trace_sha256": trace_sha, "run_ms": ms}
        obj.update(extra_meta)
        body = json.dumps(obj, separators=(",", ":")).encode()
        return self._send(200, body, sign_headers(path, body))

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path == "/holoio/v1/onnx/constrained":
            try:
                n = int(self.headers.get("Content-Length") or 0)
                req = json.loads(self.rfile.read(n)) if 0 < n <= 200_000 else {}
                gram = req.get("grammar")
                if not isinstance(gram, str) or not gram.strip():
                    raise ValueError("grammar string required")
                ast = parse_gbnf(gram)
                return self._constrained_common(path, ast, req, {"grammar_sha256": adapter.sha256_hex(gram.strip())})
            except Exception as e:
                return self._send(400, json.dumps({"error": {"message": "grammar error: " + str(e)[:240], "type": "invalid_request_error"}}).encode())
        if path == "/holoio/v1/onnx/json_schema":
            try:
                n = int(self.headers.get("Content-Length") or 0)
                req = json.loads(self.rfile.read(n)) if 0 < n <= 200_000 else {}
                schema = req.get("schema")
                ast = schema_to_ast(schema)
                schema_sha = adapter.sha256_hex(adapter.canonical_json(schema))
                return self._constrained_common(path, ast, req, {"schema_sha256": schema_sha})
            except Exception as e:
                return self._send(400, json.dumps({"error": {"message": "schema error: " + str(e)[:240], "type": "invalid_request_error"}}).encode())
        if path == "/holoio/v1/onnx/challenge":
            try:
                n = int(self.headers.get("Content-Length") or 0)
                req = json.loads(self.rfile.read(n)) if 0 < n <= 10_000 else {}
                slot = req.get("slot")
                core = run_weight_challenge(int(slot) if slot is not None else None)
            except Exception as e:
                return self._send(400, json.dumps({"error": {"message": "challenge failed: " + str(e)[:240], "type": "challenge_error"}}).encode())
            obj = dict(core); obj["ok"] = True
            body = json.dumps(obj, separators=(",", ":")).encode()
            return self._send(200, body, sign_headers(path, body))
        if path == "/holoio/v1/onnx/challenge/verify":
            try:
                n = int(self.headers.get("Content-Length") or 0)
                req = json.loads(self.rfile.read(n)) if 0 < n <= 500_000 else {}
                ch = req.get("challenge") if isinstance(req.get("challenge"), dict) else req
                sub_hash = ch.get("challenge_hash")
                sub_slot = ch.get("slot")
                if not sub_hash or sub_slot is None:
                    raise ValueError("challenge object with slot and challenge_hash required")
                ref = run_weight_challenge(int(sub_slot), steps=len(ch.get("steps") or []) or 4)
                match = bool(sub_hash == ref["challenge_hash"] and ch.get("prompt_ids") == ref["prompt_ids"] and ch.get("blockhash") == ref["blockhash"] and ch.get("steps") == ref["steps"] and ch.get("artifact_sha256") == ref["artifact_sha256"])
                obj = {"ok": True, "match": match, "slot": ref["slot"], "blockhash": ref["blockhash"], "expected_hash": ref["challenge_hash"], "submitted_hash": sub_hash,
                       "artifact_sha256": ref["artifact_sha256"], "fixed_layers": ref["fixed_layers"], "top_k": ref["top_k"], "reference_node": platform.node(), "reference": ref}
            except Exception as e:
                return self._send(400, json.dumps({"error": {"message": "verify failed: " + str(e)[:240], "type": "verify_error"}}).encode())
            body = json.dumps(obj, separators=(",", ":")).encode()
            return self._send(200, body, sign_headers(path, body))
        if path != "/holoio/v1/onnx/run":
            return self._send(404, json.dumps({"error": {"message": "not found", "type": "not_found"}}).encode())
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 100_000:
                raise ValueError("invalid content length")
            req = json.loads(self.rfile.read(n))
            ids = req.get("ids")
            if not isinstance(ids, list) or not (1 <= len(ids) <= 128):
                raise ValueError("ids must be a list of 1..128 ints")
            if not all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x < 272 for x in ids):
                raise ValueError("ids must be ints in 0..271")
        except Exception as e:
            return self._send(400, json.dumps({"error": {"message": str(e)[:200], "type": "invalid_request_error"}}).encode())
        t0 = time.time()
        arr = np.array(ids, dtype=np.int64)
        logits = SESS.run(None, {"ids": arr})[0]
        ms = round((time.time() - t0) * 1000, 3)
        last = logits[-1].astype(np.float64)
        last_rounded = [round(float(v), 5) for v in last]
        top_idx = np.argsort(-last)[:5]
        logits_hash = adapter.sha256_hex(json.dumps(last_rounded, separators=(",", ":")).encode())
        obj = {
            "ok": True, "model": "HoloIO-1", "format": "onnx", "opset": 18, "runtime": "onnxruntime " + ort.__version__,
            "input_len": len(ids), "logits_shape": [int(logits.shape[0]), int(logits.shape[1])],
            "argmax_last": int(np.argmax(last)),
            "top5_last": [{"id": int(i), "value": round(float(last[i]), 5)} for i in top_idx],
            "last_logits": last_rounded,
            "logits_sha256": logits_hash,
            "run_ms": ms,
        }
        body = json.dumps(obj, separators=(",", ":")).encode()
        return self._send(200, body, sign_headers(path, body))


def main():
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print(json.dumps({"service": "holoio-onnx/1", "host": HOST, "port": PORT, "model": str(MODEL_PATH), "onnxruntime": ort.__version__}), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
