#!/usr/bin/env python3
"""CW1/CN7 live weight-challenge conformance: slot-hash-derived prompts, temp 0, top-k logits at fixed layers 2/4/6, local reference replay and reference-node verification."""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import pathlib
import time
import urllib.error
import urllib.request

import numpy as np
import onnxruntime as ort
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = "https://rpc.holosol.xyz"
MODEL = ROOT / "artifacts" / "holoio1_challenge.onnx"
PUB = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))


def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def raw(path: str, body):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"User-Agent": "holoio-weight-challenge-conformance/1", "Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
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


def local_reference(sess, names, slot, blockhash, prompt_ids, steps_count, top_k=5):
    fixed_layers = [2, 4, 6]
    ids = list(prompt_ids)
    step_list = []
    for step_i in range(steps_count):
        outs = sess.run(None, {"ids": np.array(ids, dtype=np.int64)})
        by_name = dict(zip(names, outs))
        vecs = {2: by_name[names[1]][-1], 4: by_name[names[2]][-1], 6: by_name[names[0]][-1]}
        layers = {}; layer_hashes = {}
        for layer in fixed_layers:
            vec = vecs[layer].astype(np.float64)
            order = np.lexsort((np.arange(len(vec)), -vec))[:top_k]
            entries = [{"id": int(i), "value": round(float(vec[i]), 2)} for i in order]
            layers[str(layer)] = entries
            layer_hashes[str(layer)] = hashlib.sha256(canon(entries)).hexdigest()
        next_tok = int(np.argmax(vecs[6]))
        step_list.append({"step": step_i, "input_len": len(ids), "layers": layers, "layer_hashes": layer_hashes, "next_token": next_tok})
        if next_tok == 257:
            break
        ids.append(next_tok)
    return step_list


def main() -> int:
    ev = {"schema": "holoio/weight-challenge-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]

    st, h, rawb = raw("/holoio/v1/onnx/challenge", {})
    j = json.loads(rawb) if st == 200 else {}
    ev["details"]["challenge"] = {"status": st, "slot": j.get("slot"), "blockhash": j.get("blockhash"), "challenge_hash": j.get("challenge_hash"), "artifact_sha256": j.get("artifact_sha256"), "receipt": verify(h.get("x-holo-receipt"), rawb), "steps": len(j.get("steps") or [])}
    c["challenge_http_ok_and_receipt"] = st == 200 and verify(h.get("x-holo-receipt"), rawb) and j.get("ok") is True and j.get("schema") == "holoio/weight-challenge/1"
    expected_prompt = [259] + list(hashlib.sha256(f"holoio-challenge:{j.get('slot')}:{j.get('blockhash')}".encode()).digest()[:16])
    ev["details"]["prompt_derivation"] = {"expected": expected_prompt, "got": j.get("prompt_ids"), "match": expected_prompt == j.get("prompt_ids")}
    c["prompt_derived_from_slot_hash"] = bool(j.get("blockhash")) and expected_prompt == j.get("prompt_ids") and j.get("fixed_layers") == [2, 4, 6] and j.get("top_k") == 5 and j.get("temp") == 0.0
    # challenge_hash recompute from core fields
    core = {k: v for k, v in j.items() if k not in ("ok", "challenge_hash")}
    calc_hash = hashlib.sha256(canon(core)).hexdigest()
    c["challenge_hash_recomputes"] = calc_hash == j.get("challenge_hash")
    steps = j.get("steps") or []
    c["steps_temp0_argmax_and_layer_hashes"] = len(steps) >= 1 and all(s.get("next_token") == s["layers"]["6"][0]["id"] and all(s["layer_hashes"][str(L)] == hashlib.sha256(canon(s["layers"][str(L)])).hexdigest() for L in (2, 4, 6)) for s in steps)

    # local independent reference replay using same challenge ONNX artifact
    sess = ort.InferenceSession(str(MODEL), providers=["CPUExecutionProvider"])
    names = [o.name for o in sess.get_outputs()]
    local_steps = local_reference(sess, names, j["slot"], j["blockhash"], j["prompt_ids"], len(steps), 5)
    ev["details"]["local_reference"] = {"steps": len(local_steps), "match_all_layers": local_steps == steps, "local_step0_layer6": local_steps[0]["layers"]["6"] if local_steps else None, "live_step0_layer6": steps[0]["layers"]["6"] if steps else None}
    c["local_reference_replay_matches"] = local_steps == steps

    # reference-node verify endpoint
    st_v, h_v, raw_v = raw("/holoio/v1/onnx/challenge/verify", {"challenge": j})
    jv = json.loads(raw_v) if st_v == 200 else {}
    ev["details"]["verify_ok"] = {"status": st_v, "match": jv.get("match"), "expected_hash": jv.get("expected_hash"), "receipt": verify(h_v.get("x-holo-receipt"), raw_v)}
    c["reference_verify_matches"] = st_v == 200 and jv.get("match") is True and jv.get("expected_hash") == j.get("challenge_hash") and verify(h_v.get("x-holo-receipt"), raw_v)

    # tampered response must fail verification
    tampered = copy.deepcopy(j)
    tampered["steps"][0]["layers"]["2"][0]["value"] = round(float(tampered["steps"][0]["layers"]["2"][0]["value"]) + 0.5, 5)
    st_t, h_t, raw_t = raw("/holoio/v1/onnx/challenge/verify", {"challenge": tampered})
    jt = json.loads(raw_t) if st_t == 200 else {}
    ev["details"]["verify_tampered"] = {"status": st_t, "match": jt.get("match"), "receipt": verify(h_t.get("x-holo-receipt"), raw_t)}
    c["tampered_challenge_rejected"] = st_t == 200 and jt.get("match") is False and verify(h_t.get("x-holo-receipt"), raw_t)

    # determinism for explicit slot
    st2, h2, rawb2 = raw("/holoio/v1/onnx/challenge", {"slot": j["slot"]})
    j2 = json.loads(rawb2) if st2 == 200 else {}
    ev["details"]["determinism"] = {"same_blockhash": j2.get("blockhash") == j.get("blockhash"), "same_prompt": j2.get("prompt_ids") == j.get("prompt_ids"), "same_hash": j2.get("challenge_hash") == j.get("challenge_hash"), "same_steps": j2.get("steps") == j.get("steps"), "receipt": verify(h2.get("x-holo-receipt"), rawb2)}
    c["challenge_deterministic_same_slot"] = st2 == 200 and j2.get("challenge_hash") == j.get("challenge_hash") and j2.get("steps") == j.get("steps") and j2.get("prompt_ids") == j.get("prompt_ids") and verify(h2.get("x-holo-receipt"), rawb2)

    st_b, _, _ = raw("/holoio/v1/onnx/challenge/verify", {})
    c["verify_missing_400"] = st_b == 400

    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "weight_challenge_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all": ev["all_checks_true"], "passed": sum(1 for v in c.values() if v), "total": len(c)}, indent=2))
    print(json.dumps(ev["details"], indent=1)[:1500])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
