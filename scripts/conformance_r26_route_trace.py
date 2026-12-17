#!/usr/bin/env python3
"""R26/L06 live production 2.9 route trace conformance: chat receipts carry router Merkle root + audit and trace lookup verifies."""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import sys
import time
import urllib.error
import urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
KEY = pathlib.Path("/tmp/recovered_key.txt").read_text().strip()
BASE = "https://rpc.holosol.xyz"
PAD = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731


def raw(method, path, body=None, headers=None, timeout=120):
    h = {"User-Agent": "holoio-r26-route-trace-conformance/1", "Accept": "application/json"}
    if body is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    req = urllib.request.Request(BASE + path if path.startswith("/") else path, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()
    except Exception as e:
        return 0, {}, str(e).encode()


def verify(hdr, body, pub):
    out = {"ok": False}
    if not hdr or not hdr.startswith("hr1."):
        out["reason"] = "missing or not hr1"
        return out
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        payload = json.loads(base64.urlsafe_b64decode(PAD(pb64)))
        sig = base64.urlsafe_b64decode(PAD(sb64))
        pub.verify(sig, f"hr1.{kid}.{pb64}".encode("ascii"))
        out.update({"ok": True, "kid": kid, "sig_len": len(sig), "sig_ok": True,
                    "body_ok": payload.get("body") == hashlib.sha256(body).hexdigest(),
                    "slot": payload.get("slot"), "f_version": payload.get("f_version") or payload.get("f"),
                    "manifest_slot": payload.get("manifest_slot"), "payload": payload})
    except Exception as e:
        out["reason"] = f"{type(e).__name__}: {str(e)[:120]}"
    return out


def trace_root_ok(payload):
    try:
        canon = json.dumps({
            "f": payload["f_version"], "input_sha": payload["input_sha"],
            "manifest_slot": payload["manifest_slot"], "model_sha": payload["model_sha"],
            "output_sha": payload["output_sha"], "seed": payload["seed"], "slot": payload["slot"],
        }, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        return hashlib.sha256(canon).hexdigest() == payload.get("trace_root")
    except Exception:
        return False


def main() -> int:
    ev = {"schema": "holoio/r26-route-trace-conformance/1", "generated_unix": int(time.time()), "checks": {}, "details": {}}
    c = ev["checks"]
    pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(json.loads((ROOT / "docs" / "HOLOIO1_PUBKEY.json").read_text())["public_key_hex"]))
    body = json.dumps({"model": "Qwen/Qwen3.5-0.8B", "messages": [{"role": "user", "content": "Explain in one sentence what a route trace is."}], "max_tokens": 12}).encode()
    st, h, b = raw("POST", "/v1/chat/completions", body, {"Authorization": "Bearer " + KEY})
    rr = verify(h.get("x-holo-receipt"), b, pub)
    payload = rr.get("payload") or {}
    holo_ok = bool(st == 200 and rr.get("ok") and rr.get("body_ok") and int(rr.get("slot") or 0) > 0
                   and rr.get("f_version") == "holo-f/1" and int(rr.get("manifest_slot") or 0) > 0 and trace_root_ok(payload))
    c["chat_response_200_holo_gw_receipt_valid"] = holo_ok
    root = str(payload.get("router_trace_root") or "")
    thash = str(payload.get("router_trace_hash") or "")
    nodes = payload.get("router_nodes") or []
    fields_ok = bool(
        len(root) == 64 and all(ch in "0123456789abcdef" for ch in root)
        and len(thash) == 64 and all(ch in "0123456789abcdef" for ch in thash)
        and str(payload.get("router_trace_merkle_root") or "") == root
        and int(payload.get("router_manifest_slot") or 0) == int(payload.get("manifest_slot") or -1)
        and isinstance(nodes, list) and len(nodes) >= 1 and set(nodes).issubset({"lt-1", "chi-1"})
        and int(payload.get("router_chunks") or 0) >= 1
        and len(str(payload.get("router_audit_seed") or "")) == 64
        and len(str(payload.get("router_audit_ticket") or "")) == 64
        and isinstance(payload.get("router_audited"), bool)
        and float(payload.get("router_audit_p_audit") or 0) > 0
        and str(payload.get("router_trace_record") or "") == f"/holoio/v1/route/traces/{root}"
    )
    c["receipt_carries_router_29_trace_merkle_root_and_audit_fields"] = fields_ok
    c["response_headers_match_receipt_trace_fields"] = bool(
        h.get("x-holoio-router-trace-root") == root and h.get("x-holoio-router-trace-hash") == thash
        and h.get("x-holoio-router-audited") in ("0", "1")
    )
    ev["details"]["chat_receipt"] = {"status": st, "receipt": {k: rr.get(k) for k in ("ok", "kid", "body_ok", "slot", "f_version", "manifest_slot")},
                                     "router_trace_root": root, "router_trace_hash": thash, "router_nodes": nodes,
                                     "router_chunks": payload.get("router_chunks"), "router_audit_seed": payload.get("router_audit_seed"),
                                     "router_audit_p_audit": payload.get("router_audit_p_audit"), "router_audited": payload.get("router_audited"),
                                     "router_trace_record": payload.get("router_trace_record")}

    # Fetch and verify the live trace record
    tst, th, tb = raw("GET", f"/holoio/v1/route/traces/{root}")
    tr = verify(th.get("x-holo-receipt"), tb, pub)
    c["trace_lookup_200_signed_holo_gw_receipt"] = bool(tst == 200 and tr.get("ok") and tr.get("body_ok") and int(tr.get("slot") or 0) > 0 and tr.get("f_version") == "holo-f/1")
    try:
        rec = json.loads(tb) if tst == 200 else {}
    except Exception:
        rec = {}
    from swarm import router_wan as rw
    from swarm import global_hop_trace as ght
    from swarm import bribe_v09 as b09
    rec_ok = False
    merkle_ok = False
    proof_ok = False
    thash_ok = False
    audit_ok = False
    try:
        leaves = [bytes.fromhex(x) for x in (rec.get("leaf_hex") or [])]
        tree = ght.TraceMerkleTree(leaves)
        merkle_ok = bool(tree.root == root == rec.get("trace_root") and len(leaves) == int(rec.get("n_leaves") or -1))
        p0 = rec.get("leaf0_proof") or {}
        proof_obj = {"leaf_index": p0.get("leaf_index"), "n_leaves": p0.get("n_leaves"),
                     "leaf": bytes.fromhex(str(p0.get("leaf_hex") or "")), "path": p0.get("path"), "root": p0.get("root")}
        proof_ok = bool(ght.verify_merkle_proof(root, proof_obj) and proof_obj["leaf"] == leaves[0])
        # Recompute router_wan trace hash from chunk choices
        chunks = []
        for ch in rec.get("chunks") or []:
            choices = tuple(rw.TokenLayerChoice(token=int(x[0]), layer=int(x[1]), experts=tuple(x[2]), weights_i16=tuple(int(w) for w in x[3])) for x in (ch.get("choices") or []))
            chunks.append(rw.ChunkTrace(index=int(ch["index"]), token_start=int(ch["tokens"][0]), token_end=int(ch["tokens"][1]), node=str(ch["node"]),
                                        node_scores=tuple(tuple(y) for y in ch.get("node_scores") or []), migrated=bool(ch.get("migrated")),
                                        re_prefill=bool(ch.get("re_prefill")), candidates_scored=int(ch.get("candidates_scored")), choices=choices))
        recomputed_thash = rw.router_trace_hash(chunks)
        thash_ok = bool(recomputed_thash == thash == rec.get("router_trace_hash"))
        audit = rec.get("audit") or {}
        beacon = audit.get("beacon") or {}
        slot_hash_hex = hashlib.sha256(str(beacon.get("blockhash") or "").encode()).hexdigest()
        seed = b09.slot_hash_seed(slot_hash_hex)
        ticket = b09.audit_ticket(str(rec.get("receipt_id") or ""), seed)
        audited = b09.is_audited(str(rec.get("receipt_id") or ""), seed, float(audit.get("p_audit") or 0.01))
        audit_ok = bool(
            seed == audit.get("seed") == payload.get("router_audit_seed") and slot_hash_hex == audit.get("slot_hash_sha256")
            and ticket == audit.get("ticket") == payload.get("router_audit_ticket") and bool(audited) == bool(audit.get("audited")) == bool(payload.get("router_audited"))
        )
        ver = rec.get("verification") or {}
        rec_ok = bool(
            rec.get("schema") == "holoio/router-trace/1" and rec.get("trace_root") == root and rec.get("router_trace_hash") == thash
            and str(rec.get("receipt_id") or "") == str(payload.get("id") or "") and int(rec.get("slot") or 0) == int(payload.get("manifest_slot") or -1)
            and rec.get("f_version") == "holo-f/1" and set(rec.get("nodes_considered") or []) >= {"lt-1", "chi-1"}
            and bool(ver.get("trace_replay_ok")) and bool(ver.get("spot_check_ok")) and bool((ver.get("trace_consistency") or {}).get("ok")) and bool(ver.get("merkle_proof0_ok"))
        )
    except Exception as e:
        ev["details"]["trace_error"] = f"{type(e).__name__}: {str(e)[:200]}"
    c["trace_record_recomputes_merkle_root_and_leaf_proof"] = bool(merkle_ok and proof_ok)
    c["trace_record_recomputes_router_wan_trace_hash"] = bool(thash_ok)
    c["trace_record_audit_beacon_recomputes"] = bool(audit_ok)
    c["trace_record_verification_flags_consistent"] = bool(rec_ok)
    ev["details"]["trace_record"] = {
        "status": tst, "receipt": {k: tr.get(k) for k in ("ok", "kid", "body_ok", "slot", "f_version")},
        "trace_root": rec.get("trace_root"), "router_trace_hash": rec.get("router_trace_hash"),
        "nodes": rec.get("nodes"), "nodes_considered": rec.get("nodes_considered"), "n_leaves": rec.get("n_leaves"),
        "merkle_ok": merkle_ok, "proof_ok": proof_ok, "trace_hash_recomputed_ok": thash_ok, "audit_recomputed_ok": audit_ok,
        "audit": [{"audited": (rec.get("audit") or {}).get("audited"), "p_audit": (rec.get("audit") or {}).get("p_audit"),
                   "beacon_slot": ((rec.get("audit") or {}).get("beacon") or {}).get("slot")}],
        "verification": rec.get("verification"), "proto_source": rec.get("proto_source"),
    }
    ev["all_checks_true"] = all(c.values())
    (ROOT / "results" / "r26_route_trace_conformance.json").write_text(json.dumps(ev, indent=2) + "\n")
    print(json.dumps({"checks": c, "all_checks_true": ev["all_checks_true"]}, indent=2))
    print(json.dumps(ev["details"], indent=1)[:2000])
    return 0 if ev["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
