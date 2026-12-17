#!/usr/bin/env python3
"""Export HoloIO-1 byte transformer (NumpyByteLlama, 5.25M params) to ONNX and verify parity.

Builds an opset 18 ONNX graph mirroring hf_upload/HoloIO-1/code/holoio/model_np.py:
Gather embed -> 6 x (RMSNorm, QKV projections, half-split RoPE, causal softmax
attention, O proj, RMSNorm, SwiGLU FFN) -> RMSNorm -> lm_head logits.
Input ids int64 [T] (T dynamic), output logits float32 [T, 272].
Verifies onnx.checker, then onnxruntime parity vs NumpyByteLlama on multiple
sequence lengths including greedy decode token agreement.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import sys
import time

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper

ROOT = pathlib.Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "hf_upload" / "HoloIO-1"
CKPT = MODEL_DIR / "model.safetensors"
OUT_DIR = ROOT / "artifacts"
OUT_ONNX = OUT_DIR / "holoio1.onnx"
EOS = 257
T_ECHO = 259


class GraphBuilder:
    def __init__(self, cfg: dict, tensors: dict):
        self.cfg = cfg
        self.t = {k: np.asarray(v, dtype=np.float32) for k, v in tensors.items()}
        self.nodes = []
        self.inits = []
        self._n = 0
        self.D = cfg["dim"]
        self.H = cfg["n_heads"]
        self.KV = cfg["n_kv_heads"]
        self.L = cfg["n_layers"]
        self.hd = self.D // self.H
        self.V = cfg["vocab_size"]
        self.base = float(cfg.get("rope_base", 10000.0))

    def const(self, name: str, arr) -> str:
        self.inits.append(numpy_helper.from_array(np.asarray(arr), name))
        return name

    def op(self, op_type: str, inputs: list[str], **attrs) -> str:
        self._n += 1
        out = f"v{self._n}"
        self.nodes.append(helper.make_node(op_type, inputs, [out], name=f"n{self._n}_{op_type}", **attrs))
        return out

    def rmsnorm(self, x: str, weight_name: str, prefix: str) -> str:
        eps = self.const(prefix + "_eps", np.array([1e-5], dtype=np.float32))
        axes = self.const(prefix + "_axes", np.array([-1], dtype=np.int64))
        w = self.const(prefix + "_w", self.t[weight_name].astype(np.float32))
        sq = self.op("Mul", [x, x])
        mean = self.op("ReduceMean", [sq, axes], keepdims=1)
        add = self.op("Add", [mean, eps])
        sqr = self.op("Sqrt", [add])
        rec = self.op("Reciprocal", [sqr])
        scale = self.op("Mul", [rec, w])
        return self.op("Mul", [x, scale])

    def linear(self, x: str, weight_name: str, prefix: str) -> str:
        # numpy does x @ W.T
        w = self.const(prefix + "_wt", np.ascontiguousarray(self.t[weight_name].T.astype(np.float32)))
        return self.op("MatMul", [x, w])

    def rope(self, x: str, pos_col: str, mask_half: int, cos_name: str, sin_name: str, prefix: str) -> str:
        starts1 = self.const(prefix + "_s1", np.array([0], dtype=np.int64))
        ends1 = self.const(prefix + "_e1", np.array([mask_half], dtype=np.int64))
        starts2 = self.const(prefix + "_s2", np.array([mask_half], dtype=np.int64))
        ends2 = self.const(prefix + "_e2", np.array([self.hd], dtype=np.int64))
        axes = self.const(prefix + "_ax", np.array([2], dtype=np.int64))
        x1 = self.op("Slice", [x, starts1, ends1, axes])
        x2 = self.op("Slice", [x, starts2, ends2, axes])
        a = self.op("Mul", [x1, cos_name])
        b = self.op("Mul", [x2, sin_name])
        out1 = self.op("Sub", [a, b])
        c = self.op("Mul", [x1, sin_name])
        d = self.op("Mul", [x2, cos_name])
        out2 = self.op("Add", [c, d])
        return self.op("Concat", [out1, out2], axis=2)

    def build(self, challenge: bool = False):
        D, H, KV, hd, L = self.D, self.H, self.KV, self.hd, self.L
        assert KV == H, "graph assumes MHA (n_kv_heads == n_heads) for HoloIO-1"
        embed = self.const("embed_weight", self.t["embed.weight"].astype(np.float32))
        h0 = self.op("Gather", [embed, "ids"], axis=0)  # [T, D]
        shape = self.op("Shape", ["ids"])  # [1]
        zero_i = self.const("zero_i", np.array(0, dtype=np.int64))
        one_i = self.const("one_i", np.array(1, dtype=np.int64))
        T_scalar = self.op("Gather", [shape, zero_i], axis=0)  # scalar int64
        pos = self.op("Range", [zero_i, T_scalar, one_i])  # [T] int64
        pos_f = self.op("Cast", [pos], to=TensorProto.FLOAT)  # [T]
        pos_col = self.op("Unsqueeze", [pos_f, self.const("ax1", np.array([1], dtype=np.int64))])  # [T,1]
        pos_row = self.op("Unsqueeze", [pos_f, self.const("ax0", np.array([0], dtype=np.int64))])  # [1,T]
        half = hd // 2
        inv = (self.base ** (-np.arange(0, hd, 2, dtype=np.float64) / hd)).astype(np.float32).reshape(1, half)
        inv_c = self.const("rope_inv", inv)
        ang = self.op("MatMul", [pos_col, inv_c])  # [T, half]
        cos = self.op("Unsqueeze", [self.op("Cos", [ang]), self.const("ax0b", np.array([0], dtype=np.int64))])  # [1,T,half]
        sin = self.op("Unsqueeze", [self.op("Sin", [ang]), self.const("ax0c", np.array([0], dtype=np.int64))])
        # causal mask: allowed j <= i -> j < i+1
        pos_i_plus1 = self.op("Add", [pos_col, self.const("one_f", np.array([1.0], dtype=np.float32))])
        cond = self.op("Less", [pos_row, pos_i_plus1])  # [T,T]
        zero_f = self.const("zero_f", np.array(0.0, dtype=np.float32))
        neg_f = self.const("neg_f", np.array(-1e9, dtype=np.float32))
        mask2 = self.op("Where", [cond, zero_f, neg_f])  # [T,T]
        mask = self.op("Unsqueeze", [mask2, self.const("ax0m", np.array([0], dtype=np.int64))])  # [1,T,T]
        scale = self.const("attn_scale", np.array(1.0 / np.sqrt(hd), dtype=np.float32))
        reshape_th = self.const("shape_thd", np.array([-1, H, hd], dtype=np.int64))
        reshape_td = self.const("shape_td", np.array([-1, D], dtype=np.int64))
        h = h0
        layer_logits = {}
        lm_ch = None
        if challenge:
            lm_ch = self.const("lm_head_wt_challenge", np.ascontiguousarray(self.t["lm_head.weight"].T.astype(np.float32)))
        for i in range(L):
            p = f"blocks.{i}."
            hn = self.rmsnorm(h, p + "attn_norm.weight", f"l{i}_an")
            q = self.linear(hn, p + "attn.q_proj.weight", f"l{i}_q")
            k = self.linear(hn, p + "attn.k_proj.weight", f"l{i}_k")
            v = self.linear(hn, p + "attn.v_proj.weight", f"l{i}_v")
            q = self.op("Transpose", [self.op("Reshape", [q, reshape_th])], perm=[1, 0, 2])
            k = self.op("Transpose", [self.op("Reshape", [k, reshape_th])], perm=[1, 0, 2])
            v = self.op("Transpose", [self.op("Reshape", [v, reshape_th])], perm=[1, 0, 2])
            q = self.rope(q, pos_col, half, cos, sin, f"rope_q{i}")
            k = self.rope(k, pos_col, half, cos, sin, f"rope_k{i}")
            kt = self.op("Transpose", [k], perm=[0, 2, 1])
            scores = self.op("MatMul", [q, kt])
            scores = self.op("Mul", [scores, scale])
            scores = self.op("Add", [scores, mask])
            w = self.op("Softmax", [scores], axis=-1)
            out = self.op("MatMul", [w, v])
            out = self.op("Transpose", [out], perm=[1, 0, 2])
            out = self.op("Reshape", [out, reshape_td])
            out = self.linear(out, p + "attn.o_proj.weight", f"l{i}_o")
            h = self.op("Add", [h, out])
            hf = self.rmsnorm(h, p + "ff_norm.weight", f"l{i}_fn")
            g = self.linear(hf, p + "w_gate.weight", f"l{i}_g")
            u = self.linear(hf, p + "w_up.weight", f"l{i}_u")
            silu = self.op("Mul", [g, self.op("Sigmoid", [g])])
            f = self.op("Mul", [silu, u])
            down = self.linear(f, p + "w_down.weight", f"l{i}_d")
            h = self.op("Add", [h, down])
            if challenge and (i + 1) in (2, 4):
                hni = self.rmsnorm(h, "final_norm.weight", f"ch_layer{i+1}_norm")
                layer_logits[f"layer_{i+1}_logits"] = self.op("MatMul", [hni, lm_ch])
        hn = self.rmsnorm(h, "final_norm.weight", "final_n")
        lm = self.const("lm_head_wt", np.ascontiguousarray(self.t["lm_head.weight"].T.astype(np.float32)))
        logits = self.op("MatMul", [hn, lm])
        outputs = [helper.make_tensor_value_info(logits, TensorProto.FLOAT, ["T", self.V])]
        if challenge:
            for name in ("layer_2_logits", "layer_4_logits"):
                outputs.append(helper.make_tensor_value_info(layer_logits[name], TensorProto.FLOAT, ["T", self.V]))
        graph = helper.make_graph(
            self.nodes, "holoio1_byte_llama",
            [helper.make_tensor_value_info("ids", TensorProto.INT64, ["T"])],
            outputs,
            initializer=self.inits,
        )
        model = helper.make_model(graph, producer_name="holoio-onnx-export", opset_imports=[helper.make_opsetid("", 18)])
        model.ir_version = 9
        onnx.checker.check_model(model)
        return model


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    sys.path.insert(0, str(MODEL_DIR / "code"))
    from holoio.model_np import NumpyByteLlama  # noqa: E402
    from holoio.st import load_file, load_metadata  # noqa: E402

    cfg = json.loads((MODEL_DIR / "config.json").read_text())
    tensors = load_file(str(CKPT))
    meta = load_metadata(str(CKPT))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    gb = GraphBuilder(cfg, tensors)
    model = gb.build()
    onnx.save(model, str(OUT_ONNX))
    gbc = GraphBuilder(cfg, tensors)
    cmodel = gbc.build(challenge=True)
    onnx.checker.check_model(cmodel)
    OUT_CH = OUT_DIR / "holoio1_challenge.onnx"
    onnx.save(cmodel, str(OUT_CH))
    export_s = round(time.time() - t0, 2)
    # verify with onnxruntime vs NumpyByteLlama
    import onnxruntime as ort
    sess = ort.InferenceSession(str(OUT_ONNX), providers=["CPUExecutionProvider"])
    np_model, _ = NumpyByteLlama.from_checkpoint(str(CKPT))
    rng = np.random.default_rng(20261217)
    parity = []
    ok_all = True
    for length in (5, 16, 32, 64, 128):
        ids = rng.integers(0, 256, size=length, dtype=np.int64)
        ref = np_model.forward(ids)
        got = sess.run(None, {"ids": ids})[0]
        max_abs = float(np.max(np.abs(ref - got)))
        mean_abs = float(np.mean(np.abs(ref - got)))
        argmax_match = bool(np.array_equal(ref.argmax(axis=-1), got.argmax(axis=-1)))
        ok = max_abs < 1e-3 and argmax_match
        ok_all = ok_all and ok
        parity.append({"length": length, "max_abs_diff": max_abs, "mean_abs_diff": mean_abs, "argmax_match_all": argmax_match, "ok": ok, "logits_sha256": hashlib.sha256(np.round(got, 5).astype(np.float32).tobytes()).hexdigest()})
    # determinism: same input twice identical
    ids = np.array([T_ECHO] + list(b"holoio"), dtype=np.int64)
    a = sess.run(None, {"ids": ids})[0]
    b = sess.run(None, {"ids": ids})[0]
    deterministic = bool(np.array_equal(a, b))
    # greedy decode parity for 12 new bytes
    def onnx_gen(ids0, max_new=12):
        ids_cur = list(map(int, ids0))
        out = []
        for _ in range(max_new):
            lg = sess.run(None, {"ids": np.array(ids_cur, dtype=np.int64)})[0]
            nxt = int(lg[-1].argmax())
            if nxt == EOS:
                break
            out.append(nxt & 0xFF)
            ids_cur.append(nxt)
        return bytes(out)
    prompt = [T_ECHO] + list(b"holoio")
    onnx_bytes = onnx_gen(prompt, 12)
    np_bytes = np_model.generate(prompt, max_new=12, eos=EOS)
    greedy_match = onnx_bytes == np_bytes
    ok_all = ok_all and deterministic and greedy_match
    # challenge ONNX validation: outputs logits + layer_2_logits + layer_4_logits, deterministic
    csess = ort.InferenceSession(str(OUT_CH), providers=["CPUExecutionProvider"])
    cout_names = [o.name for o in csess.get_outputs()]
    cout_shapes = [o.shape for o in csess.get_outputs()]
    cids = np.array([T_ECHO] + list(b"holoio"), dtype=np.int64)
    c1 = csess.run(None, {"ids": cids})
    c2 = csess.run(None, {"ids": cids})
    challenge_det = all(np.array_equal(x, y) for x, y in zip(c1, c2))
    ch_final_diff = float(np.max(np.abs(c1[0] - a))) if a.shape == c1[0].shape else 999.0
    ch_ok = cout_names == ["v" + str(int(n.split("v")[1])) for n in cout_names] if False else (len(cout_names) == 3 and cout_shapes == [["T", 272], ["T", 272], ["T", 272]] and challenge_det and ch_final_diff < 1e-4)
    ok_all = ok_all and ch_ok
    manifest = {
        "schema": "holoio/onnx-export-manifest/1",
        "model": "HoloIO-1",
        "format": "onnx",
        "source_checkpoint": str(CKPT.relative_to(ROOT)),
        "source_checkpoint_sha256": sha256_file(CKPT),
        "onnx_path": str(OUT_ONNX.relative_to(ROOT)),
        "onnx_sha256": sha256_file(OUT_ONNX),
        "onnx_bytes": OUT_ONNX.stat().st_size,
        "opset": 18,
        "ir_version": model.ir_version,
        "inputs": [{"name": "ids", "dtype": "int64", "shape": ["T"]}],
        "outputs": [{"name": "logits", "dtype": "float32", "shape": ["T", cfg["vocab_size"]]}],
        "params_learned": cfg.get("params_learned"),
        "config": {k: cfg.get(k) for k in ("vocab_size", "dim", "n_layers", "n_heads", "n_kv_heads", "ff_dim", "max_len", "rope_base")},
        "export_seconds": export_s,
        "runtime": {"onnx": onnx.__version__, "onnxruntime": ort.__version__, "numpy": np.__version__},
        "parity": parity,
        "deterministic_same_input": deterministic,
        "greedy_decode_prompt_bytes": len(prompt),
        "greedy_decode_onnx_hex": onnx_bytes.hex(),
        "greedy_decode_numpy_hex": np_bytes.hex(),
        "greedy_decode_match": greedy_match,
        "challenge_onnx": {
            "path": str(OUT_CH.relative_to(ROOT)),
            "sha256": sha256_file(OUT_CH),
            "bytes": OUT_CH.stat().st_size,
            "outputs": [{"name": n, "shape": sh} for n, sh in zip(cout_names, cout_shapes)],
            "fixed_layers": [2, 4, 6],
            "top_k": 5,
            "deterministic_same_input": challenge_det,
            "final_logits_match_normal_model_max_abs_diff": ch_final_diff,
            "ok": ch_ok,
        },
        "all_checks_true": bool(ok_all and ch_ok),
    }
    (ROOT / "results" / "holoio1_onnx_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps({k: manifest[k] for k in ("onnx_sha256", "onnx_bytes", "opset", "export_seconds", "deterministic_same_input", "greedy_decode_match", "greedy_decode_onnx_hex", "all_checks_true")}, indent=2))
    for p in parity:
        print(p)
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
