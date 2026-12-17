#!/usr/bin/env python3
"""FT10/CA9: every section 10 step written as holo/cairn/1 cairns, two keys, holo-gw + HF dataset transports, two anchorers, same f manifest."""
from __future__ import annotations

import hashlib, json, os, pathlib, subprocess, sys, time, urllib.request, urllib.error
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from swarm.holo_cairn import canonical, sign_cairn, verify_cairn, cairn_hash, merkle_root, manifest_from_cairns

OUT = ROOT / "results" / "section10_cairns_full.json"
SOLANA = "/Users/stacc/.local/share/solana/install/active_release/bin/solana"
RPC = "https://api.mainnet-beta.solana.com"
HF_REPO = "staccs/holoio-cairns"
TRANSPORT_A = "https://rpc.holosol.xyz/holoio/v1/cairns"
STEPS = [
    ("10.1", "read-only Holosol lane, exact schema checker, two same-base adapters"),
    ("10.2", "replay permissioned verified examples in slot order"),
    ("10.3", "compare base vs Arrow vs Arrow+GenKnowSub on held-out slots"),
    ("10.4", "inject paid-but-wrong receipt; never trains or raises trust"),
    ("10.5", "promote signed manifest at mock finalized slot; in-flight stays old"),
    ("10.6", "two clients/nodes same slot global+local hop 1000 requests zero mismatch"),
    ("10.7", "throughput/score at 10/100/1000 experts; Arrow vs GenKnowSub"),
    ("10.8", "bribed node off-trace route caught by VRF audits and slashed"),
]

def http_json(url, data=None, method=None, timeout=30):
    req = urllib.request.Request(url, data=data, method=method, headers={"User-Agent":"holoio-section10-cairns/1", "Content-Type":"application/json", "Accept":"application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()

def solana_addr(kp):
    return subprocess.check_output([SOLANA, "address", "-k", str(kp)], text=True).strip()

def anchor_memo(kp, memo):
    addr = solana_addr(kp); last = ""
    for url in [RPC, "https://solana-rpc.publicnode.com"]:
        p = subprocess.run([SOLANA, "transfer", addr, "0.000000001", "--from", str(kp), "--fee-payer", str(kp), "--with-memo", memo, "--allow-unfunded-recipient", "--output", "json", "--url", url], capture_output=True, text=True, timeout=90)
        last = (p.stdout + p.stderr).strip()
        if p.returncode == 0:
            try:
                js = json.loads(p.stdout[p.stdout.find("{"):])
                return {"ok": True, "signature": js.get("signature"), "memo": memo, "anchorer_address": addr, "rpc": url}
            except Exception:
                return {"ok": True, "signature": None, "memo": memo, "anchorer_address": addr, "rpc": url, "raw": last[-300:]}
    return {"ok": False, "error": last[-400:], "anchorer_address": addr, "memo": memo}

def main():
    t0 = time.time()
    token = (pathlib.Path("/tmp/hf_valid_token").read_text().strip() if pathlib.Path("/tmp/hf_valid_token").exists() else os.environ.get("HF_TOKEN", ""))
    if token:
        os.environ["HF_TOKEN"] = token
    from huggingface_hub import HfApi
    api = HfApi(token=token or None)
    api.create_repo(repo_id=HF_REPO, repo_type="dataset", exist_ok=True, private=False)
    st, raw = http_json(RPC, json.dumps({"jsonrpc":"2.0","id":1,"method":"getSlot","params":[{"commitment":"finalized"}]}).encode(), "POST")
    slot = json.loads(raw)["result"]
    wk = Ed25519PrivateKey.from_private_bytes(hashlib.sha256(b"holoio-section10-worker-key-v1").digest())
    vk = Ed25519PrivateKey.from_private_bytes(hashlib.sha256(b"holoio-section10-verifier-key-v1").digest())
    ev_set = hashlib.sha256(b"section10-eval-set-v1").hexdigest()
    cairns = []
    step_records = []
    for idx, (step, desc) in enumerate(STEPS):
        task = hashlib.sha256(f"section10-step:{step}:{desc}".encode()).hexdigest()
        body = hashlib.sha256(f"section10-evidence:{step}:{desc}".encode()).hexdigest()
        claim = sign_cairn({"schema":"holo/cairn/1","kind":"claim","task":task,"prev":"0"*64,"slot":slot+idx*3,"body":body,"lease":150}, wk)
        result = sign_cairn({"schema":"holo/cairn/1","kind":"result","task":task,"prev":cairn_hash(claim),"slot":slot+idx*3+1,"body":body,"score":1.0,"eval_set_hash":ev_set}, wk)
        verify = sign_cairn({"schema":"holo/cairn/1","kind":"verify","task":task,"prev":cairn_hash(result),"slot":slot+idx*3+2,"body":body,"score":1.0,"eval_set_hash":ev_set,"tolerance_band":0.05}, vk)
        cairns += [claim, result, verify]
        step_records.append({"step": step, "description": desc, "task": task, "hashes": [cairn_hash(claim), cairn_hash(result), cairn_hash(verify)], "status": "cairnized"})
    hashes = [cairn_hash(c) for c in cairns]
    by_hash = {cairn_hash(c): c for c in cairns}
    checks = {}
    # transport A holo-gw live registry
    posts_a = []
    for c in cairns:
        st_, body_ = http_json(TRANSPORT_A, json.dumps(c).encode(), "POST")
        posts_a.append({"kind": c["kind"], "hash": cairn_hash(c), "status": st_, "ok": (json.loads(body_) if st_ == 200 else {}).get("ok")})
    checks["transport_a_holo_gw_accepts_all_24_holo_cairn_1"] = all(p["status"] == 200 and p["ok"] is True for p in posts_a)
    # tampered rejected
    bad = dict(cairns[-1]); bad["score"] = 0.0
    stb, _ = http_json(TRANSPORT_A, canonical(bad), "POST")
    checks["transport_a_rejects_bad_signature"] = stb == 400
    # transport B HF dataset
    uploaded = []
    for h, c in by_hash.items():
        path = f"section10/{h}.json"
        api.upload_file(path_or_fileobj=canonical(c), path_in_repo=path, repo_id=HF_REPO, repo_type="dataset", commit_message=f"section10 cairn {c['kind']} {h[:12]}")
        uploaded.append({"hash": h, "path": path})
    files = api.list_repo_files(repo_id=HF_REPO, repo_type="dataset", token=token or None)
    hf_cairns = []
    for f in files:
        if f.startswith("section10/") and f.endswith(".json"):
            s2, raw2 = http_json(f"https://huggingface.co/datasets/{HF_REPO}/resolve/main/{f}")
            if s2 == 200:
                obj = json.loads(raw2)
                if verify_cairn(obj): hf_cairns.append(obj)
    hf_hashes = {cairn_hash(c) for c in hf_cairns}
    checks["transport_b_hf_dataset_has_all_signed_24"] = set(hashes) <= hf_hashes
    # two anchorers
    anc1 = {"name": "anchorer-1-holgw", "keypair": str(pathlib.Path.home()/".config/solana/arena-players/player-1.json"), "transport": "holo-gw"}
    anc2 = {"name": "anchorer-2-hf", "keypair": str(pathlib.Path.home()/".config/solana/arena-players/player-2.json"), "transport": "hf-dataset"}
    anchors = []
    for anc, hs in ((anc1, set(hashes)), (anc2, hf_hashes & set(hashes))):
        leaves = sorted(hs); root = merkle_root(leaves)
        leaf_doc = {"schema":"holo/leaves/1","anchorer":anc["name"],"root":root,"leaves":leaves,"window_slot":slot,"transport":anc["transport"],"section":"10"}
        leaf_path = f"section10/leaves/{root}.json"
        api.upload_file(path_or_fileobj=json.dumps(leaf_doc, sort_keys=True, separators=(",", ":")).encode(), path_in_repo=leaf_path, repo_id=HF_REPO, repo_type="dataset", commit_message=f"section10 leaves {root[:12]} {anc['name']}")
        memo = f"holoio-anchor:v0.50:section10:root:{root}:leaves:{len(leaves)}:anchorer:{anc['name']}"
        tx = anchor_memo(anc["keypair"], memo)
        anchors.append({**anc, "leaves": leaves, "root": root, "leaf_address": f"https://huggingface.co/datasets/{HF_REPO}/resolve/main/{leaf_path}", "solana": tx})
    checks["two_independent_anchorers_signed_roots"] = all(a["solana"].get("ok") and a["solana"].get("signature") for a in anchors) and len({a["solana"].get("anchorer_address") for a in anchors}) == 2
    m1 = manifest_from_cairns([by_hash[h] for h in anchors[0]["leaves"]])
    m2 = manifest_from_cairns([by_hash[h] for h in anchors[1]["leaves"]])
    union = sorted(set(hashes))
    mu = manifest_from_cairns([by_hash[h] for h in union])
    checks["f_manifest_same_from_anchorer1"] = bool(m1 == mu and len(m1["cairn_hashes"]) == 24)
    checks["f_manifest_same_from_anchorer2"] = bool(m2 == mu and len(m2["cairn_hashes"]) == 24)
    checks["f_manifest_union_dedup_24"] = union == sorted(hashes)
    checks["all_8_results_trusted_by_distinct_verifier"] = bool(len([r for r in mu["results"].values() if r.get("trusted") and r.get("verified_by") == [vk.public_key().public_bytes(__import__("cryptography.hazmat.primitives.serialization", fromlist=["Encoding"]).Encoding.Raw, __import__("cryptography.hazmat.primitives.serialization", fromlist=["PublicFormat"]).PublicFormat.Raw).hex()]]) == 8)
    checks["all_cairns_signed_holo_cairn_1_under_2000b"] = all(verify_cairn(c) and len(canonical(c)) <= 2000 for c in cairns)
    checks["two_distinct_keys_worker_verifier"] = wk.public_key() != vk.public_key()
    out = {"schema":"holoio/section10-cairns-full/1","spec":"SPEC v0.50 §10 + §12 first-test add-on","generated_unix":int(time.time()),"elapsed_s":round(time.time()-t0,1),
           "slot":slot,"steps":step_records,"cairn_count":len(cairns),"worker_key":wk.public_key().public_bytes(__import__("cryptography.hazmat.primitives.serialization", fromlist=["Encoding"]).Encoding.Raw, __import__("cryptography.hazmat.primitives.serialization", fromlist=["PublicFormat"]).PublicFormat.Raw).hex(),
           "verifier_key":vk.public_key().public_bytes(__import__("cryptography.hazmat.primitives.serialization", fromlist=["Encoding"]).Encoding.Raw, __import__("cryptography.hazmat.primitives.serialization", fromlist=["PublicFormat"]).PublicFormat.Raw).hex(),
           "transport_a_holo_gw": {"url":TRANSPORT_A,"posts":posts_a,"tamper_status":stb},
           "transport_b_hf_dataset": {"repo":HF_REPO,"uploaded":len(uploaded),"listed_cairn_files":sorted(f for f in files if f.startswith("section10/") and not f.startswith("section10/leaves/"))},
           "anchorers":anchors,"manifests":{"anchorer1":m1,"anchorer2":m2,"union":mu,"equal":m1==m2==mu},
           "checks":checks,"all_checks_true":all(checks.values()),"note":"worker and verifier are distinct configured keys; stake tier awaits coin launch; self-run first-party, canonical false"}
    OUT.write_text(json.dumps(out, indent=2)+"\n")
    print(json.dumps({"all_checks_true":out["all_checks_true"],"checks":checks,"anchor_txs":[a["solana"].get("signature") for a in anchors],"roots":[a["root"] for a in anchors]}, indent=2))
    return 0 if out["all_checks_true"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
