"""Export a HOLOIO safetensors checkpoint to GGUF (llama architecture) for llama.cpp.

All HOLOIO weights are written as F32:
  token_embd.weight, output_norm.weight, output.weight,
  blk.i.{attn_norm,attn_q,attn_k,attn_v,attn_output,ffn_norm,ffn_gate,ffn_up,ffn_down}.weight

Tokenizer is GPT-2 byte-level with 256 single-byte tokens + control tokens
(empty merges), enough for llama-server/llama-cli to load the vocab; callers
can send raw token-ID arrays (prompt: [ids...]) to bypass text tokenization.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
import gguf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from holoio.st import load_file, load_metadata
from holoio.vocab import CONTROL_NAMES, VOCAB_SIZE, BOS, EOS, PAD


def bytes_to_unicode():
    bs = list(range(ord("!"), ord("~") + 1)) + list(range(ord("¡"), ord("¬") + 1)) + list(range(ord("®"), ord("ÿ") + 1))
    cs = bs[:]
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return {b: chr(c) for b, c in zip(bs, cs)}


def make_tokens():
    b2u = bytes_to_unicode()
    tokens = [b2u[i] for i in range(256)]
    names = {
        256: "<|BOS|>", 257: "<|EOS|>", 258: "<|SEP|>", 259: "<|T_ECHO|>",
        260: "<|T_FRAME|>", 261: "<|T_BT_HS|>", 262: "<|T_BT_MSG|>", 263: "<|T_TRACKER|>",
        264: "<|T_CTX|>", 265: "<|T_ACK|>", 266: "<|PAD|>", 267: "<|T_DNS_Q|>",
        268: "<|T_HTTP_REQ|>", 269: "<|T_HTTP_RESP|>", 270: "<|T_BT_EXT|>", 271: "<|UNUSED|>",
    }
    for i in range(256, VOCAB_SIZE):
        tokens.append(names.get(i, f"<|C{i}|>"))
    types = [int(gguf.TokenType.NORMAL) if i < 256 else int(gguf.TokenType.CONTROL) for i in range(VOCAB_SIZE)]
    return tokens, types


def export(checkpoint: str, out_path: str, name: str | None = None, arch: str = "qwen2"):
    tensors = load_file(checkpoint)
    meta = load_metadata(checkpoint)
    cfg = json.loads(meta["config"])
    V = cfg["vocab_size"]; D = cfg["dim"]; L = cfg["n_layers"]
    H = cfg["n_heads"]; KV = cfg["n_kv_heads"]; FF = cfg["ff_dim"]; max_len = cfg["max_len"]
    assert V == VOCAB_SIZE, (V, VOCAB_SIZE)
    name = name or os.path.basename(checkpoint)
    w = gguf.GGUFWriter(out_path, arch)
    w.add_name(name)
    w.add_file_type(0)
    w.add_context_length(int(max_len))
    w.add_embedding_length(int(D))
    w.add_block_count(int(L))
    w.add_feed_forward_length(int(FF))
    w.add_head_count(int(H))
    w.add_head_count_kv(int(KV))
    w.add_layer_norm_rms_eps(1e-5)
    w.add_rope_dimension_count(int(D // H))
    w.add_rope_freq_base(float(cfg.get("rope_base", 10000.0)))
    tokens, types = make_tokens()
    # SPM vocab strings: use printable placeholder tokens for byte IDs 0..255
    tokens = [(f"<0x{i:02X}>" if i < 256 else tokens[i]) for i in range(len(tokens))]
    # SPM ("llama") tokenizer needs no merges (empty gpt2 merge arrays are skipped by gguf writer)
    w.add_tokenizer_model("llama")
    w.add_token_list(tokens)
    w.add_token_types(types)
    w.add_token_scores([0.0] * V)
    w.add_bos_token_id(BOS)
    w.add_eos_token_id(EOS)
    w.add_pad_token_id(PAD)
    w.add_add_bos_token(False)
    w.add_add_eos_token(False)
    # tensor mapping (HF/MLX linear weights are [out,in], GGUF expects that order for add_tensor)
    mapping = {
        "token_embd.weight": "embed.weight",
        "output_norm.weight": "final_norm.weight",
        "output.weight": "lm_head.weight",
    }
    for i in range(L):
        for gg, src in [
            ("attn_norm.weight", "attn_norm.weight"),
            ("attn_q.weight", "attn.q_proj.weight"),
            ("attn_k.weight", "attn.k_proj.weight"),
            ("attn_v.weight", "attn.v_proj.weight"),
            ("attn_output.weight", "attn.o_proj.weight"),
            ("ffn_norm.weight", "ff_norm.weight"),
            ("ffn_gate.weight", "w_gate.weight"),
            ("ffn_up.weight", "w_up.weight"),
            ("ffn_down.weight", "w_down.weight"),
        ]:
            mapping[f"blk.{i}.{gg}"] = f"blocks.{i}.{src}"
    for out_name, src_name in mapping.items():
        if src_name not in tensors:
            raise KeyError(f"missing tensor {src_name}")
        arr = np.ascontiguousarray(np.asarray(tensors[src_name], dtype=np.float32))
        w.add_tensor(out_name, arr)
    w.write_header_to_file()
    w.write_kv_data_to_file()
    w.write_tensors_to_file()
    w.close()
    return {"out": out_path, "arch": arch, "size_bytes": os.path.getsize(out_path), "tensors": len(mapping),
            "cfg": cfg, "name": name}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--checkpoint", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--name", default=None)
    ap.add_argument("--arch", default="qwen2")
    args = ap.parse_args()
    info = export(args.checkpoint, args.out, args.name, args.arch)
    print(json.dumps(info, indent=1))


if __name__ == "__main__":
    main()
