"""hfindex candidate intake for the HoloIO swarm (REBUILD step 7).

Pipeline
--------
1. Read a mock/local hfindex snapshot (JSON file or dict).  A read-only
   Hugging Face API query helper (``fetch_hfindex_snapshot``) is available for
   public ``staccs/*`` models; it never authenticates or writes.
2. For candidates that point at a local adapter directory, read
   ``adapter_config.json`` + the safetensors adapter and compute Arrow
   prototypes: per layer the top right singular vector of ``B @ A``.
3. Compute repo/commit hash identity: ``expert_hash == HF commit sha``.
   Parse lineage parent hashes from model cards / tags.
4. Reject quantized repos and base_hash mismatches, dedupe by expert hash.
5. Sign one ``qwg/cairn/1`` claim cairn per unique accepted expert
   (kind claim, task content hash, prev 0, slot, payload body hash, lease)
   in deterministic order, ready for a mock relay queue where only a paid
   node drains posts into the inscribed set.

Nothing here marks an expert canonical or moves trust: a result + verify from
a distinct f-assigned verifier is still required by SPEC 12/13.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Iterable

import numpy as np

from .holo_cairn import cairn_hash, canonical, sign_cairn, verify_cairn

# Local constants so this module also imports cleanly against the project's
# full swarm.holo_cairn (which may not export internal constant names).
CAIRN_SCHEMA = "qwg/cairn/1"
MAX_CAIRN_BYTES = 2000

# ---------------------------------------------------------------------------
# Swarm bases (HoloIO-1 / HoloIO-2).  Latest public HF commits observed
# read-only while building this worker; tests pass these as opaque pool
# members.  A snapshot may add/override bases via its "bases" mapping.
# ---------------------------------------------------------------------------
HOLOIO1_SHA = "cc00d0dbe2d7341cfd3d7357cfe49e3866234d0d"
HOLOIO2_SHA = "f8bd97357525207115e1d1c93be62ba3fe534458"
SWARM_BASE_REPOS = {
    "staccs/HoloIO-1": HOLOIO1_SHA,
    "staccs/HoloIO-2": HOLOIO2_SHA,
}
SWARM_BASE_HASHES = frozenset(SWARM_BASE_REPOS.values())

# Historical short prefixes from folded specs (used only for documentation /
# optional alias resolution; full commit shas are the manifest identity).
SPEC_PINNED_PREFIXES = {
    "staccs/HoloIO-1": "819b6c0",
    "staccs/HoloIO-2": "e2f5edb",
}

DEFAULT_LEASE_SLOTS = 150  # matches first-test W=150 challenge window
DEFAULT_EVAL_SET = "holoio/hfindex-heldout/1"
ALLOWED_CAIRN_SCHEMAS = (CAIRN_SCHEMA, "holo/cairn/1")

_COMMIT_RE = re.compile(r"(?i)^[0-9a-f]{7,64}$")
_HEX40_RE = re.compile(r"(?i)\b([0-9a-f]{7,64})\b")

# ---------------------------------------------------------------------------
# Arrow fingerprints
# ---------------------------------------------------------------------------


def _canonicalize_vector(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float64).reshape(-1)
    if v.size == 0:
        return v.astype(np.float32)
    n = float(np.linalg.norm(v))
    if not np.isfinite(n) or n < 1e-12:
        # Degenerate B@A (e.g. zero-initialised B): deterministic unit vector.
        out = np.zeros(v.size, dtype=np.float32)
        out[0] = 1.0
        return out
    v = v / n
    # Deterministic sign: largest-magnitude coordinate positive.
    idx = int(np.argmax(np.abs(v)))
    if v[idx] < 0:
        v = -v
    return v.astype(np.float32)


def lora_fingerprint(A, B) -> np.ndarray:
    """Arrow prototype = top right singular vector of B @ A.

    ``A`` is (r, d_in), ``B`` is (d_out, r).  Uses the reduced QR trick from
    SPEC 2 so a tall skinny LoRA pair never materialises the full d_out x d_in
    product.  Returns a unit float32 vector of length d_in.
    """
    A = np.asarray(A, dtype=np.float64)
    B = np.asarray(B, dtype=np.float64)
    if A.ndim != 2 or B.ndim != 2:
        raise ValueError("lora A and B must be 2-D")
    if A.shape[0] != B.shape[1]:
        if A.shape[1] == B.shape[0]:
            A, B = A.T, B.T
        else:
            raise ValueError(f"incompatible lora shapes A={A.shape} B={B.shape}")
    r, d_in = A.shape
    if r == 0 or d_in == 0 or B.shape[0] == 0:
        raise ValueError("empty lora tensors")

    v = None
    try:
        Qa, Ra = np.linalg.qr(A.T, mode="reduced")  # Qa: d_in x r, Ra: r x r
        Qb, Rb = np.linalg.qr(B, mode="reduced")    # Qb: d_out x r, Rb: r x r
        if Ra.shape == (r, r) and Rb.shape[1] == r and Qa.shape[1] == r:
            M = Rb @ Ra.T  # r x r
            _U, _S, Vh = np.linalg.svd(M, full_matrices=False)
            if Vh.shape[0] >= 1 and Qa.shape[1] == Vh.shape[1]:
                v = Qa @ Vh[0]
    except np.linalg.LinAlgError:
        v = None
    if v is None or not np.all(np.isfinite(v)):
        _U, _S, Vh = np.linalg.svd(B @ A, full_matrices=False)
        if Vh.shape[0] == 0:
            raise ValueError("empty SVD")
        v = Vh[0]
    return _canonicalize_vector(v)


_LORA_KEY_PATTERNS = (
    (re.compile(r"^(.*)\.lora_[aA]\.default\.weight$"), "A"),
    (re.compile(r"^(.*)\.lora_[bB]\.default\.weight$"), "B"),
    (re.compile(r"^(.*)\.lora_[aA]\.weight$"), "A"),
    (re.compile(r"^(.*)\.lora_[bB]\.weight$"), "B"),
    (re.compile(r"^(.*)\.lora_[aA]$"), "A"),
    (re.compile(r"^(.*)\.lora_[bB]$"), "B"),
)


def _split_lora_key(name: str):
    for pattern, side in _LORA_KEY_PATTERNS:
        m = pattern.match(name)
        if m:
            return m.group(1), side
    return None


def adapter_fingerprints(tensors: dict) -> dict:
    """Compute per-layer Arrow prototypes from a LoRA/PEFT safetensors dict.

    Key style accepted: ``layer.lora_a`` / ``layer.lora_b`` and PEFT
    ``layer.lora_A.weight`` / ``layer.lora_B.weight`` (also ``.default.``).
    Returns ``{layer_base_key: unit_vector}`` sorted deterministically.
    """
    pair_map: dict[str, dict[str, Any]] = {}
    for name in sorted(tensors.keys()):
        split = _split_lora_key(str(name))
        if split is None:
            continue
        base, side = split
        entry = pair_map.setdefault(base, {})
        if side not in entry:  # first sorted key wins on duplicate aliases
            entry[side] = tensors[name]
    fps: dict[str, np.ndarray] = {}
    for base in sorted(pair_map):
        entry = pair_map[base]
        if "A" in entry and "B" in entry:
            fps[base] = lora_fingerprint(entry["A"], entry["B"])
    return fps


def fingerprint_digest(fps: dict) -> str:
    """Stable sha256 digest over sorted layer names + float32 vectors."""
    h = hashlib.sha256()
    h.update(b"holoio/arrow_fp/1\n")
    for name in sorted(fps):
        arr = np.asarray(fps[name], dtype="<f4").reshape(-1)
        h.update(name.encode("utf-8"))
        h.update(b"\x00")
        h.update(str(arr.shape[0]).encode("ascii"))
        h.update(b"\x00")
        h.update(arr.tobytes())
    return h.hexdigest()


def arrow_scores(fps: dict, X) -> dict:
    """Fixed-point int16 cosine scores per layer (SPEC 2.3).

    ``X`` is (n_queries, d) or a single (d,) vector.  Each output layer maps
    to a list of n int16 values in [-32767, 32767].
    """
    X = np.asarray(X, dtype=np.float64)
    if X.ndim == 1:
        X = X.reshape(1, -1)
    if X.ndim != 2:
        raise ValueError("X must be 1-D or 2-D")
    norms = np.linalg.norm(X, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    Xn = X / norms
    out: dict[str, list[int]] = {}
    for name in sorted(fps):
        v = np.asarray(fps[name], dtype=np.float64).reshape(-1)
        if v.shape[0] != Xn.shape[1]:
            raise ValueError(
                f"dimension mismatch for {name}: fp={v.shape[0]} X={Xn.shape[1]}"
            )
        vn = float(np.linalg.norm(v))
        if vn > 0:
            v = v / vn
        dots = np.clip(Xn @ v, -1.0, 1.0)
        vals = np.rint(dots * 32767.0).astype(np.int64)
        vals = np.clip(vals, -32767, 32767)
        out[name] = [int(z) for z in vals.tolist()]
    return out


# ---------------------------------------------------------------------------
# Hashing / card + lineage parsing
# ---------------------------------------------------------------------------


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_json(obj) -> bytes:
    raw = canonical(obj)
    return raw.encode("utf-8") if isinstance(raw, str) else raw


def _sha256_json(obj) -> str:
    return _sha256_bytes(_canonical_json(obj))


def _find_hex(value: Any):
    if value is None:
        return None
    m = _HEX40_RE.search(str(value))
    return m.group(1).lower() if m else None


def _clean_parent(raw: Any):
    if raw is None:
        return None
    s = str(raw).strip().strip("\"'`").strip()
    if not s or s.lower() in ("none", "null", "n/a", "na", "-"):
        return None
    m = _HEX40_RE.search(s)
    if m:
        return m.group(1).lower()
    if "@" in s:
        tail = s.rsplit("@", 1)[1].strip()
        if _COMMIT_RE.match(tail):
            return tail.lower()
    return s if len(s) <= 120 else None


def _clean_repo(raw: Any):
    if raw is None:
        return None
    s = str(raw).strip().strip("\"'`").strip()
    for pref in (
        "base_model:adapter:",
        "base_model:finetune:",
        "base_model:quantized:",
        "base_model:",
    ):
        if s.startswith(pref):
            s = s[len(pref):]
    if _COMMIT_RE.match(s):
        return None  # a raw hash, not a repo id
    m = re.search(r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", s)
    return m.group(1) if m else None


def parse_lineage_parent(card_or_meta) -> str | None:
    """Extract the lineage parent expert hash from a model card or metadata.

    Handles YAML frontmatter, markdown lists/tables, JSON objects, dict/tag
    metadata (``parent:``, ``parent_hash:``, ``lineage_parent:``,
    ``expert_parent:``, and ``lineage: {parent: ...}``).  Returns None when no
    parent is declared.
    """
    if isinstance(card_or_meta, dict):
        for key in ("parent", "parent_hash", "lineage_parent", "expert_parent", "derived_from"):
            if key in card_or_meta:
                p = _clean_parent(card_or_meta.get(key))
                if p:
                    return p
        lineage = card_or_meta.get("lineage")
        if isinstance(lineage, dict):
            for key in ("parent", "parent_hash", "from", "parent_expert"):
                if key in lineage:
                    p = _clean_parent(lineage.get(key))
                    if p:
                        return p
        elif isinstance(lineage, str):
            p = _clean_parent(lineage)
            if p:
                return p
        for t in card_or_meta.get("tags") or []:
            if not isinstance(t, str):
                continue
            m = re.match(
                r"(?i)^(?:parent|parent[_-]?hash|lineage[_-]?parent|expert[_-]?parent)\s*[:=]\s*(.+)$",
                t.strip(),
            )
            if m:
                p = _clean_parent(m.group(1))
                if p:
                    return p
        for key in ("card", "card_text", "readme", "metadata"):
            if card_or_meta.get(key):
                p = parse_lineage_parent(card_or_meta[key])
                if p:
                    return p
        return None
    if not isinstance(card_or_meta, str):
        return None
    text = card_or_meta.replace("\r\n", "\n")
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return parse_lineage_parent(obj)
    except Exception:
        pass
    # Line-oriented key: value / markdown table / frontmatter / list item.
    line_pat = re.compile(
        r"(?im)^\s*(?:[-*]\s*)?(?:\|\s*)?"
        r"(?:parent(?:\s+|_)?(?:hash|expert)?|lineage[_\s-]?parent|expert[_\s-]?parent|derived_from)"
        r"\s*(?:[:=]|\|)\s*([^\n|]+)"
    )
    for m in line_pat.finditer(text):
        p = _clean_parent(m.group(1))
        if p:
            return p
    inline_pat = re.compile(
        r"(?i)[\"']?(?:parent(?:\s+|_)?(?:hash|expert)?|lineage[_\s-]?parent|expert[_\s-]?parent)"
        r"[\"']?\s*[:=]\s*[\"']?([^\s,\"'}\]]+)"
    )
    for m in inline_pat.finditer(text):
        p = _clean_parent(m.group(1))
        if p:
            return p
    return None


def parse_model_card(card) -> dict:
    """Parse lineage/base metadata out of a model card string or dict."""
    out: dict[str, Any] = {}
    if isinstance(card, dict):
        parent = parse_lineage_parent(card)
        if parent:
            out["parent"] = parent
        for key in ("base_model", "base_hash", "domain", "owner"):
            if card.get(key) is not None:
                value = card[key]
                if key == "base_hash":
                    h = _find_hex(value)
                    if h:
                        out[key] = h
                elif key == "base_model":
                    repo = _clean_repo(value)
                    if repo:
                        out[key] = repo
                    else:
                        h = _find_hex(value)
                        if h:
                            out["base_hash"] = h
                else:
                    out[key] = str(value).strip()
        for t in card.get("tags") or []:
            if isinstance(t, str) and t.startswith("base_model:"):
                repo = _clean_repo(t)
                if repo and "base_model" not in out:
                    out["base_model"] = repo
        return out
    if not isinstance(card, str):
        return out
    text = card.replace("\r\n", "\n")
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return parse_model_card(obj)
    except Exception:
        pass
    parent = parse_lineage_parent(text)
    if parent:
        out["parent"] = parent

    def _grab(keys):
        pat = re.compile(
            r"(?im)^\s*(?:[-*]\s*)?(?:\|\s*)?(?:" + "|".join(keys) + r")\s*(?:[:=]|\|)\s*([^\n|]+)"
        )
        m = pat.search(text)
        if not m:
            pat2 = re.compile(
                r"(?i)(?:" + "|".join(keys) + r")\s*[:=]\s*[\"']?([^\s,\"'}\]]+)"
            )
            m = pat2.search(text)
        return m.group(1).strip() if m else None

    bm = _grab((r"base[_\s]?model", "base"))
    if bm:
        repo = _clean_repo(bm)
        if repo:
            out["base_model"] = repo
        else:
            h = _find_hex(bm)
            if h:
                out["base_hash"] = h
    bh = _grab((r"base[_\s]?hash",))
    if bh:
        h = _find_hex(bh)
        if h:
            out["base_hash"] = h
    for field, keys in (("domain", ("domain", "category")), ("owner", ("owner", "author"))):
        val = _grab(keys)
        if val:
            out[field] = val.strip()
    return out


def extract_base_model_repo(meta: dict) -> str | None:
    """Best-effort base repo id from direct fields, config, card, or tags."""
    candidates = []
    for key in ("base_model", "base_model_name_or_path", "base_repo"):
        if meta.get(key):
            candidates.append(meta[key])
    cfg = meta.get("config")
    if isinstance(cfg, dict):
        for key in ("base_model_name_or_path", "base_model", "_name_or_path"):
            if cfg.get(key):
                candidates.append(cfg[key])
    for value in candidates:
        repo = _clean_repo(value)
        if repo:
            return repo
    card = meta.get("card") or meta.get("card_text")
    if card:
        parsed = parse_model_card(card)
        if parsed.get("base_model"):
            return parsed["base_model"]
    for t in meta.get("tags") or []:
        if isinstance(t, str) and t.startswith("base_model:"):
            repo = _clean_repo(t)
            if repo:
                return repo
    return None


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

_QUANT_EXACT_TAGS = {
    "gguf",
    "awq",
    "gptq",
    "quantized",
    "quantization",
    "int4",
    "int8",
    "4bit",
    "8bit",
    "4-bit",
    "8-bit",
    "3-bit",
    "q4_0",
    "q8_0",
    "iq4",
    "nf4",
    "bnb",
    "fp8",
    "mxfp4",
    "mxfp8",
    "vector-quantization",
    "compressed-tensors",
}
_QUANT_RE = re.compile(
    r"(?i)(?:^|[-_/ .])(?:gguf|awq|gptq|int4|int8|4bit|8bit|4-bit|8-bit|3-bit|"
    r"q4_0|q4_k|q8_0|iq4|nf4|bnb|fp8|mxfp4|mxfp8|quantized|quantization)(?:$|[-_/ .])"
)
_QUANT_FORMATS = {
    "gguf",
    "awq",
    "gptq",
    "bnb",
    "int4",
    "int8",
    "nf4",
    "fp8",
    "q4",
    "q8",
    "mlx-3bit",
    "mlx-4bit",
}
_ADAPTER_FORMATS = {"lora", "peft", "adapter", "lora_adapter"}


def is_quantized(meta: dict) -> bool:
    """True if the candidate looks quantized (repo id, tags, files, config)."""
    fields = []
    for key in ("model_id", "id", "format", "source"):
        if meta.get(key) is not None:
            fields.append(str(meta[key]).lower())
    for t in meta.get("tags") or []:
        if isinstance(t, str):
            t_low = t.strip().lower()
            if t_low in _QUANT_EXACT_TAGS:
                return True
            if t_low.startswith("base_model:quantized:"):
                return True
            fields.append(t_low)
    for f in meta.get("files") or []:
        if isinstance(f, str):
            f_low = f.lower()
            if f_low.endswith(".gguf") or f_low.endswith(".ggml"):
                return True
            fields.append(f_low)
    config = meta.get("config")
    if isinstance(config, dict):
        q = config.get("quantization_config")
        if q:
            return True
        for flag in (
            "load_in_4bit",
            "load_in_8bit",
            "bnb_4bit_quant_type",
            "bitsandbytes",
        ):
            if config.get(flag):
                return True
        for key in ("dtype", "torch_dtype", "quantization", "quant_method"):
            val = config.get(key)
            if val and any(tok in str(val).lower() for tok in ("int4", "int8", "4bit", "8bit", "gguf", "awq", "gptq", "nf4", "fp8")):
                return True
    return any(_QUANT_RE.search(f) for f in fields)


def validate_candidate(meta: dict, pool: Iterable[str] | None = None) -> list[str]:
    """Return sorted rejection reasons ([] means candidate is admissible)."""
    reasons: list[str] = []
    if not isinstance(meta, dict):
        return ["invalid_candidate"]

    model_id = meta.get("model_id") or meta.get("id")
    if not isinstance(model_id, str) or not model_id.strip():
        reasons.append("missing_model_id")

    commit = meta.get("commit") or meta.get("sha") or meta.get("expert_hash")
    if not commit:
        reasons.append("missing_commit")
    elif not isinstance(commit, str) or not _COMMIT_RE.match(commit.strip()):
        reasons.append("invalid_commit_sha")

    base_hash = meta.get("base_hash")
    pool_set = {str(p).lower() for p in (pool if pool is not None else SWARM_BASE_HASHES)}
    if not base_hash or not isinstance(base_hash, str):
        reasons.append("missing_base_hash")
    elif base_hash.strip().lower() not in pool_set:
        reasons.append("base_hash_not_in_pool")

    # Config / card base hash must agree with the declared base hash.
    cfg = meta.get("config")
    if isinstance(cfg, dict):
        cfg_bh = cfg.get("base_hash")
        if cfg_bh and base_hash and str(cfg_bh).lower() != str(base_hash).lower():
            reasons.append("base_hash_mismatch")
    card_bh = meta.get("card_base_hash")
    if card_bh and base_hash and str(card_bh).lower() != str(base_hash).lower():
        reasons.append("base_hash_mismatch")
    # If the base_model repo is a known swarm base, its pinned sha must match.
    repo = extract_base_model_repo(meta)
    if repo and repo in SWARM_BASE_REPOS and base_hash:
        if SWARM_BASE_REPOS[repo].lower() != str(base_hash).lower():
            reasons.append("base_hash_mismatch")

    if is_quantized(meta):
        reasons.append("quantized_weights_rejected")

    fmt = str(meta.get("format") or "").strip().lower()
    if fmt and fmt in _QUANT_FORMATS:
        if "quantized_weights_rejected" not in reasons:
            reasons.append("quantized_weights_rejected")
    elif fmt and fmt not in _ADAPTER_FORMATS:
        if "quantized_weights_rejected" not in reasons:
            reasons.append("unsupported_format")

    # Adapter rank config vs tensor shape (when both are known).
    declared_r = meta.get("r")
    tensor_r = meta.get("tensor_r")
    if declared_r and tensor_r and int(declared_r) != int(tensor_r):
        reasons.append("adapter_rank_mismatch")
    return sorted(set(reasons))


# ---------------------------------------------------------------------------
# Local adapter files, snapshots, read-only HF query
# ---------------------------------------------------------------------------


def _load_safetensors(path: pathlib.Path) -> dict:
    try:
        from safetensors.numpy import load_file as _st_load
        return dict(_st_load(str(path)))
    except Exception:
        pass
    try:
        from holoio.st import load_file as _holo_load
        return dict(_holo_load(str(path)))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"cannot read safetensors {path}: {exc}") from exc


def _resolve_path(p, root=None) -> pathlib.Path:
    path = pathlib.Path(p)
    if not path.is_absolute() and root is not None:
        path = pathlib.Path(root) / path
    return path


def _find_adapter_file(directory: pathlib.Path, meta: dict):
    explicit = meta.get("adapter_file")
    if explicit:
        p = directory / explicit if not pathlib.Path(explicit).is_absolute() else pathlib.Path(explicit)
        if p.exists():
            return p
    files = meta.get("files")
    if isinstance(files, list):
        for f in files:
            if isinstance(f, str) and f.lower().endswith(".safetensors"):
                p = directory / f
                if p.exists():
                    return p
    for name in ("adapter_model.safetensors", "adapter.safetensors", "model.safetensors"):
        p = directory / name
        if p.exists():
            return p
    if directory.is_dir():
        cands = sorted(directory.glob("*.safetensors"))
        if cands:
            return cands[0]
    return None


def enrich_candidate(cand: dict, root=None, bases: dict | None = None) -> dict:
    """Read local adapter/config/card files and fill derived identity fields."""
    c = dict(cand or {})
    if "model_id" not in c and c.get("id") is not None:
        c["model_id"] = c["id"]
    if "commit" not in c and c.get("sha") is not None:
        c["commit"] = c["sha"]
    if isinstance(c.get("commit"), str):
        c["commit"] = c["commit"].strip().lower()

    local = c.get("local_dir") or c.get("adapter_dir") or c.get("path")
    if local:
        directory = _resolve_path(local, root)
        c["_local_dir"] = str(directory)
        if directory.is_dir():
            for cfg_name in ("adapter_config.json", "config.json"):
                cfg_path = directory / cfg_name
                if cfg_path.exists():
                    try:
                        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                        if isinstance(cfg, dict):
                            c["config"] = cfg
                    except Exception:
                        c["_config_error"] = True
                    break
            # Model card (lineage parent / base model) if present.
            if not (c.get("card") or c.get("card_text")):
                for card_name in ("README.md", "MODEL_CARD.md", "card.md"):
                    cp = directory / card_name
                    if cp.exists():
                        try:
                            c["card"] = cp.read_text(encoding="utf-8", errors="replace")
                        except Exception:
                            pass
                        break
            # Config may declare a different base hash; keep as base_hash_mismatch input.
            cfg = c.get("config")
            if isinstance(cfg, dict):
                if cfg.get("r") is not None and c.get("r") is None:
                    c["r"] = cfg.get("r")
                if not c.get("format"):
                    peft_type = str(cfg.get("peft_type") or "").upper()
                    if peft_type in ("LORA", "ADALORA", "IA3") or "lora_alpha" in cfg:
                        c["format"] = "lora"
                if not c.get("base_model"):
                    for key in ("base_model_name_or_path", "base_model", "_name_or_path"):
                        if cfg.get(key):
                            c["base_model"] = cfg[key]
                            break
            st_path = _find_adapter_file(directory, c)
            if st_path is not None and st_path.exists():
                c["_adapter_path"] = str(st_path)
                try:
                    raw = st_path.read_bytes()
                    if not c.get("adapter_sha256"):
                        c["adapter_sha256"] = _sha256_bytes(raw)
                except Exception:
                    pass
                if not c.get("format"):
                    c["format"] = "lora"
                try:
                    tensors = _load_safetensors(st_path)
                    fps = adapter_fingerprints(tensors)
                    if fps:
                        c["_fingerprints"] = fps
                        c["n_pairs"] = len(fps)
                        c["layers"] = sorted(fps)
                        if not c.get("fingerprint_digest"):
                            c["fingerprint_digest"] = fingerprint_digest(fps)
                        # tensor rank from first A pair
                        if c.get("tensor_r") is None:
                            try:
                                first = sorted(fps)[0]
                                a_raw = None
                                for name in sorted(tensors):
                                    sp = _split_lora_key(str(name))
                                    if sp and sp[0] == first and sp[1] == "A":
                                        a_raw = np.asarray(tensors[name], dtype=np.float64)
                                        break
                                if a_raw is not None and a_raw.ndim == 2:
                                    # PEFT stores A as (r, d_in); tolerate transposed
                                    c["tensor_r"] = int(min(a_raw.shape))
                            except Exception:
                                pass
                except ValueError:
                    c["_adapter_error"] = "unreadable_safetensors"
            else:
                if c.get("format") in _ADAPTER_FORMATS and not c.get("fingerprint_digest"):
                    c["_adapter_error"] = "missing_safetensors"
        else:
            c["_adapter_error"] = "missing_local_dir"

    # Parse card for parent / base metadata.
    card = c.get("card") or c.get("card_text")
    if card:
        parsed = parse_model_card(card)
        if parsed.get("parent") and not c.get("parent"):
            c["parent"] = parsed["parent"]
        if parsed.get("base_model") and not c.get("base_model"):
            c["base_model"] = parsed["base_model"]
        if parsed.get("base_hash"):
            if not c.get("base_hash"):
                c["base_hash"] = parsed["base_hash"]
            elif str(parsed["base_hash"]).lower() != str(c["base_hash"]).lower():
                c["card_base_hash"] = parsed["base_hash"]
    if not c.get("parent"):
        p = parse_lineage_parent(c)
        if p:
            c["parent"] = p

    # Resolve base repo id -> pinned commit sha when possible.
    repo = extract_base_model_repo(c)
    if not c.get("base_hash"):
        if c.get("base_model") and _COMMIT_RE.match(str(c.get("base_model")).strip()):
            c["base_hash"] = str(c["base_model"]).strip().lower()
        elif repo:
            bmap = dict(SWARM_BASE_REPOS)
            if isinstance(bases, dict):
                for k, v in bases.items():
                    bmap[str(k)] = str(v).lower()
            if repo in bmap:
                c["base_hash"] = bmap[repo]
    elif isinstance(c.get("base_hash"), str):
        c["base_hash"] = c["base_hash"].strip().lower()

    if c.get("fingerprint_digest") is not None:
        c["fingerprint_digest"] = str(c["fingerprint_digest"]).lower()
    if c.get("adapter_sha256") is not None:
        c["adapter_sha256"] = str(c["adapter_sha256"]).lower()
    return c


def load_hfindex_snapshot(path) -> dict:
    """Load a mock/local hfindex snapshot JSON file (or directory with one)."""
    p = pathlib.Path(path)
    if p.is_dir():
        for name in ("snapshot.json", "hfindex_snapshot.json", "index.json"):
            q = p / name
            if q.exists():
                p = q
                break
    obj = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(obj, list):
        obj = {"schema": "holoio/hfindex_snapshot/1", "models": obj}
    if not isinstance(obj, dict) or "models" not in obj:
        raise ValueError("hfindex snapshot must be a list or object with 'models'")
    return obj


def normalize_bases(snapshot: dict) -> dict:
    """Map base repo id -> commit sha from snapshot 'bases' (dict or list)."""
    out = dict(SWARM_BASE_REPOS)
    bases = snapshot.get("bases") if isinstance(snapshot, dict) else None
    if isinstance(bases, dict):
        for k, v in bases.items():
            if isinstance(v, dict):
                v = v.get("commit") or v.get("sha") or v.get("hash")
            if v:
                out[str(k)] = str(v).lower()
    elif isinstance(bases, list):
        for b in bases:
            if isinstance(b, dict):
                k = b.get("repo") or b.get("id") or b.get("base_model")
                v = b.get("commit") or b.get("sha") or b.get("hash")
                if k and v:
                    out[str(k)] = str(v).lower()
    return out


def fetch_hfindex_snapshot(author: str = "staccs", limit: int = 100, timeout: float = 10.0) -> dict:
    """Optional read-only HF API query for public models (no auth, no writes)."""
    url = "https://huggingface.co/api/models?" + urllib.parse.urlencode(
        {"author": author, "limit": int(limit)}
    )
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "holoio-hfindex-intake/1 (read-only)"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = json.loads(r.read().decode("utf-8"))
    models = []
    bases: dict[str, str] = {}
    for m in raw if isinstance(raw, list) else []:
        if not isinstance(m, dict):
            continue
        mid = m.get("id") or m.get("modelId")
        sha = m.get("sha")
        tags = list(m.get("tags") or [])
        entry = {
            "model_id": mid,
            "commit": sha,
            "tags": tags,
            "source": "huggingface_api_readonly",
        }
        models.append(entry)
        if mid in ("staccs/HoloIO-1", "staccs/HoloIO-2") and sha:
            bases[mid] = str(sha).lower()
    return {
        "schema": "holoio/hfindex_snapshot/1",
        "source": "huggingface_api_readonly",
        "author": author,
        "queried_at_unix": int(time.time()),
        "bases": bases,
        "models": models,
    }


# ---------------------------------------------------------------------------
# Claim cairns + queue
# ---------------------------------------------------------------------------


_PAYLOAD_KEYS = (
    "model_id",
    "commit",
    "expert_hash",
    "base_hash",
    "format",
    "adapter_sha256",
    "fingerprint_digest",
    "parent",
    "base_model",
    "repo",
    "r",
    "n_pairs",
    "layers",
    "tags",
    "files",
    "owner",
    "domain",
)


def _payload_for(cand: dict) -> dict:
    payload: dict[str, Any] = {}
    for key in _PAYLOAD_KEYS:
        val = cand.get(key)
        if val is None:
            continue
        if isinstance(val, np.generic):
            val = val.item()
        if isinstance(val, (str, int, float, bool, list, dict)):
            payload[key] = val
    if "expert_hash" not in payload:
        commit = cand.get("commit") or cand.get("sha")
        if commit:
            payload["expert_hash"] = str(commit).lower()
    payload.setdefault("model_id", cand.get("model_id") or cand.get("id"))
    return payload


def eval_task_spec(cand: dict, payload_sha256: str | None = None, eval_set: str = DEFAULT_EVAL_SET) -> dict:
    """Deterministic content-addressed eval task spec (thread root)."""
    payload = _payload_for(cand)
    if payload_sha256 is None:
        payload_sha256 = _sha256_json(payload)
    expert = str(payload.get("expert_hash") or cand.get("commit") or cand.get("sha") or "").lower()
    return {
        "schema": "holoio/hfindex_eval_task/1",
        "kind": "eval_candidate",
        "expert_hash": expert,
        "repo": payload.get("model_id"),
        "base_hash": payload.get("base_hash"),
        "adapter_sha256": payload.get("adapter_sha256"),
        "fingerprint_digest": payload.get("fingerprint_digest"),
        "payload_sha256": payload_sha256,
        "eval_set": eval_set,
    }


def build_claim_cairn(cand: dict, key, slot: int, lease: int = DEFAULT_LEASE_SLOTS,
                      eval_set: str = DEFAULT_EVAL_SET) -> dict:
    """Sign a qwg/cairn/1 claim cairn for one candidate expert.

    Fields: kind="claim", task=sha256(eval task spec), prev=0*64, finalized
    slot, body=sha256(off-chain candidate payload), lease slots.
    """
    payload = _payload_for(cand)
    body = _sha256_json(payload)
    task = _sha256_json(eval_task_spec(cand, payload_sha256=body, eval_set=eval_set))
    fields = {
        "kind": "claim",
        "task": task,
        "prev": "0" * 64,
        "slot": int(slot),
        "body": body,
        "lease": int(lease),
    }
    cairn = sign_cairn(fields, key)
    if len(canonical(cairn)) > MAX_CAIRN_BYTES:
        raise ValueError("claim cairn exceeds 2000 bytes")
    return cairn


class ClaimQueue:
    """Deterministic claim queue deduped by expert hash (HF commit sha)."""

    def __init__(self):
        self._items: dict[str, dict] = {}

    def add(self, item: dict) -> bool:
        expert = str(item.get("expert_hash") or item.get("commit") or "").lower()
        if not expert:
            raise ValueError("queue item requires expert_hash/commit")
        if expert in self._items:
            return False
        self._items[expert] = item
        return True

    def add_result(self, result: dict) -> int:
        added = 0
        for item in result.get("accepted", []):
            if self.add(item):
                added += 1
        return added

    def ordered(self) -> list[dict]:
        return [
            self._items[k]
            for k in sorted(self._items, key=lambda e: (e, str(self._items[e].get("model_id") or "")))
        ]

    def claim_cairns(self) -> list[dict]:
        return [e["claim_cairn"] for e in self.ordered() if e.get("claim_cairn")]

    def claim_hashes(self) -> list[str]:
        return [e["claim_hash"] for e in self.ordered() if e.get("claim_hash")]

    def expert_hashes(self) -> list[str]:
        return sorted(self._items)

    def __len__(self) -> int:
        return len(self._items)


class MockRelayNode:
    """A mock relay node: only relays + QWG_RELAY_PAY + coins can inscribe."""

    def __init__(self, name: str = "node", relays: bool = True, relay_pay: bool = False,
                 coins: int = 0):
        self.name = name
        self.relays = bool(relays)
        self.relay_pay = bool(relay_pay)
        self.coins = int(coins)

    @property
    def can_inscribe(self) -> bool:
        return bool(self.relays and self.relay_pay and self.coins > 0)

    @classmethod
    def from_env(cls, env: dict | None = None, name: str = "node") -> "MockRelayNode":
        env = os.environ if env is None else env

        def truthy(v):
            return str(v).strip().lower() in ("1", "true", "yes", "on")

        return cls(
            name=name,
            relays=truthy(env.get("QWG_RELAY", "0")),
            relay_pay=truthy(env.get("QWG_RELAY_PAY", "0")),
            coins=int(env.get("QWG_COINS", "0") or 0),
        )


class MockCairnRelay:
    """Mock graph relay queue: posts wait until a paid node drains them."""

    def __init__(self):
        self.queue: list[dict] = []
        self.inscribed: list[dict] = []
        self._queued_hashes: set[str] = set()
        self._inscribed_hashes: set[str] = set()

    def post(self, cairn: dict) -> dict:
        if not isinstance(cairn, dict):
            raise ValueError("cairn must be an object")
        schema = cairn.get("schema")
        if schema not in ALLOWED_CAIRN_SCHEMAS:
            raise ValueError(f"bad cairn schema {schema!r}")
        if not verify_cairn(cairn):
            raise ValueError("invalid cairn signature or size")
        h = cairn_hash(cairn)
        if h in self._queued_hashes or h in self._inscribed_hashes:
            return {"status": "duplicate", "hash": h, "queued": False}
        self.queue.append(cairn)
        self._queued_hashes.add(h)
        return {"status": "queued", "hash": h, "queued": True}

    def post_claims(self, claims: Iterable[dict]) -> list[dict]:
        return [self.post(c) for c in claims]

    def drain(self, node: MockRelayNode) -> list[dict]:
        if not node.can_inscribe:
            return []
        moved = list(self.queue)
        self.queue = []
        for c in moved:
            self.inscribed.append(c)
            self._inscribed_hashes.add(cairn_hash(c))
        self._queued_hashes = set()
        return moved

    def inscribed_hashes(self) -> list[str]:
        return [cairn_hash(c) for c in self.inscribed]


# ---------------------------------------------------------------------------
# Intake
# ---------------------------------------------------------------------------


def _rejection(idx: int, c: dict, reasons: list[str]) -> tuple[int, dict]:
    return idx, {
        "model_id": c.get("model_id") or c.get("id"),
        "commit": c.get("commit") or c.get("sha"),
        "base_hash": c.get("base_hash"),
        "reasons": sorted(set(reasons)),
        "candidate": _payload_for(c),
    }


def intake(candidates: Iterable[dict], key, slot: int, lease: int = DEFAULT_LEASE_SLOTS,
           pool: Iterable[str] | None = None, root=None, bases: dict | None = None,
           existing_expert_hashes: Iterable[str] | None = None,
           eval_set: str = DEFAULT_EVAL_SET, queue: ClaimQueue | None = None,
           return_fingerprints: bool = False) -> dict:
    """Validate + fingerprint + dedupe candidates and sign claim cairns.

    Accepted entries are deterministic: for each expert hash (HF commit sha)
    the canonical repo is the lexicographically smallest identity and accepted
    entries are sorted by (expert_hash, model_id, claim_hash); rejected entries
    preserve input order.  ``all_claims_valid`` is True only if every accepted
    claim verifies.
    """
    pool_set = {str(p).lower() for p in (pool if pool is not None else SWARM_BASE_HASHES)}
    candidates = list(candidates or [])
    existing = {str(e).lower() for e in (existing_expert_hashes or [])}
    prepared: list[dict] = []
    rejected: list[tuple[int, dict]] = []

    for idx, cand in enumerate(candidates):
        c = enrich_candidate(cand, root=root, bases=bases) if isinstance(cand, dict) else {}
        if not isinstance(cand, dict):
            rejected.append(_rejection(idx, {}, ["invalid_candidate"]))
            continue
        reasons = validate_candidate(c, pool=pool_set)
        if c.get("_adapter_error"):
            reasons = sorted(set(reasons + [str(c["_adapter_error"])]))
        if c.get("_config_error"):
            reasons = sorted(set(reasons + ["adapter_config_unreadable"]))
        if reasons:
            rejected.append(_rejection(idx, c, reasons))
            continue
        expert = str(c.get("commit") or c.get("sha")).lower()
        payload = _payload_for(c)
        if expert in existing:
            rejected.append(_rejection(idx, c, ["duplicate_expert_hash"]))
            continue
        identity = (
            str(c.get("model_id") or c.get("id") or ""),
            expert,
            str(payload.get("fingerprint_digest") or ""),
            str(payload.get("adapter_sha256") or ""),
        )
        prepared.append({
            "idx": idx, "c": c, "expert": expert, "payload": payload,
            "identity": identity,
        })

    groups: dict[str, list[dict]] = {}
    for rec in prepared:
        groups.setdefault(rec["expert"], []).append(rec)

    accepted: list[dict] = []
    for expert in sorted(groups):
        recs = groups[expert]
        # Canonical representative independent of snapshot order.
        recs_sorted = sorted(
            recs, key=lambda r: (r["identity"], canonical(r["payload"]))
        )
        canon = recs_sorted[0]
        for rec in recs:
            if rec is canon:
                continue
            reason = (
                "duplicate_candidate"
                if rec["identity"] == canon["identity"]
                else "duplicate_expert_hash"
            )
            rejected.append(_rejection(rec["idx"], rec["c"], [reason]))
        c = canon["c"]
        claim = build_claim_cairn(c, key, slot, lease=lease, eval_set=eval_set)
        entry = {
            "model_id": c.get("model_id") or c.get("id"),
            "repo": c.get("model_id") or c.get("id"),
            "commit": expert,
            "expert_hash": expert,
            "base_hash": c.get("base_hash"),
            "base_model": c.get("base_model"),
            "format": c.get("format"),
            "parent": c.get("parent"),
            "adapter_sha256": c.get("adapter_sha256"),
            "fingerprint_digest": c.get("fingerprint_digest"),
            "r": c.get("r"),
            "n_pairs": c.get("n_pairs"),
            "layers": c.get("layers"),
            "task": claim["task"],
            "body": claim["body"],
            "slot": int(slot),
            "lease": int(lease),
            "claim_cairn": claim,
            "claim_hash": cairn_hash(claim),
            "claim_valid": verify_cairn(claim),
            "_fingerprints": c.get("_fingerprints"),
        }
        accepted.append(entry)

    accepted.sort(key=lambda e: (e["expert_hash"], str(e.get("model_id") or ""), e["claim_hash"]))
    rejected_entries = [r for _, r in sorted(rejected, key=lambda t: t[0])]
    queued_claims = []
    for entry in accepted:
        claim = entry["claim_cairn"]
        queued_claims.append({
            "expert_hash": entry["expert_hash"],
            "model_id": entry["model_id"],
            "task": entry["task"],
            "claim_hash": entry["claim_hash"],
            "cairn": claim,
        })
        if queue is not None:
            queue.add(entry)

    if not return_fingerprints:
        for entry in accepted:
            entry.pop("_fingerprints", None)
    all_valid = all(
        entry.get("claim_valid") and verify_cairn(entry["claim_cairn"])
        and entry["claim_hash"] == cairn_hash(entry["claim_cairn"])
        for entry in accepted
    )
    return {
        "schema": "holoio/hfindex_intake/1",
        "slot": int(slot),
        "lease": int(lease),
        "accepted": accepted,
        "rejected": rejected_entries,
        "queued_claims": queued_claims,
        "order": [e["expert_hash"] for e in accepted],
        "all_claims_valid": bool(all_valid),
        "counts": {
            "input": len(candidates),
            "accepted": len(accepted),
            "rejected": len(rejected_entries),
        },
        "pool": sorted(pool_set),
    }


def intake_snapshot(snapshot, key, slot: int, lease: int = DEFAULT_LEASE_SLOTS,
                    root=None, pool: Iterable[str] | None = None,
                    existing_expert_hashes: Iterable[str] | None = None,
                    eval_set: str = DEFAULT_EVAL_SET, queue: ClaimQueue | None = None,
                    return_fingerprints: bool = False) -> dict:
    """Intake all candidates from a loaded snapshot dict or JSON path."""
    if isinstance(snapshot, (str, pathlib.Path)):
        snap_path = pathlib.Path(snapshot)
        snap = load_hfindex_snapshot(snap_path)
        if root is None:
            root = snap_path.parent
    elif isinstance(snapshot, dict):
        snap = snapshot
    else:
        raise TypeError("snapshot must be a path or dict")
    bases = normalize_bases(snap)
    pool_set = set(SWARM_BASE_HASHES)
    if pool is not None:
        pool_set = {str(p).lower() for p in pool}
    pool_set |= set(bases.values())
    models = snap.get("models") or []
    result = intake(
        models,
        key,
        slot,
        lease=lease,
        pool=pool_set,
        root=root,
        bases=bases,
        existing_expert_hashes=existing_expert_hashes,
        eval_set=eval_set,
        queue=queue,
        return_fingerprints=return_fingerprints,
    )
    result["snapshot"] = {
        "schema": snap.get("schema"),
        "source": snap.get("source"),
        "bases": bases,
        "n_models": len(models),
    }
    return result


# Convenience aliases / public surface
extract_lineage_parent = parse_lineage_parent
fingerprint_lora_pair = lora_fingerprint
__all__ = [
    "HOLOIO1_SHA",
    "HOLOIO2_SHA",
    "SWARM_BASE_REPOS",
    "SWARM_BASE_HASHES",
    "DEFAULT_LEASE_SLOTS",
    "ClaimQueue",
    "MockRelayNode",
    "MockCairnRelay",
    "lora_fingerprint",
    "adapter_fingerprints",
    "fingerprint_digest",
    "arrow_scores",
    "parse_lineage_parent",
    "parse_model_card",
    "extract_lineage_parent",
    "extract_base_model_repo",
    "is_quantized",
    "validate_candidate",
    "enrich_candidate",
    "load_hfindex_snapshot",
    "normalize_bases",
    "fetch_hfindex_snapshot",
    "eval_task_spec",
    "build_claim_cairn",
    "intake",
    "intake_snapshot",
]
