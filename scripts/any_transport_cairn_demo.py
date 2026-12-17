#!/usr/bin/env python3
"""SPEC v0.22 §12 Gate 2: holo/cairn/1 signed JSON cairns over holo-gw + HF dataset transport,
two independent anchorers, real Solana memo roots, pure f manifest equality."""
from __future__ import annotations
import hashlib, json, os, pathlib, subprocess, sys, time, urllib.request, urllib.error
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from swarm.holo_cairn import canonical, sign_cairn, verify_cairn, cairn_hash, merkle_root, manifest_from_cairns

OUT = ROOT / "results" / "any_transport_cairns.json"
SOLANA = "/Users/stacc/.local/share/solana/install/active_release/bin/solana"
RPC = "https://api.mainnet-beta.solana.com"
HF_REPO = "staccs/holoio-cairns"
TRANSPORT_A = "https://rpc.holosol.xyz/cairn/v1"

def http_json(url, data=None, method=None):
    req = urllib.request.Request(url, data=data, method=method, headers={"User-Agent":"holoio-cairn-demo/1", "Content-Type":"application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()

def solana_addr(kp):
    return subprocess.check_output([SOLANA, "address", "-k", str(kp)], text=True).strip()

def anchor_memo(kp, memo):
    addr = solana_addr(kp)
    last = ""
    for url in [RPC, "https://solana-rpc.publicnode.com"]:
        p = subprocess.run([SOLANA, "transfer", addr, "0.000000001", "--from", str(kp), "--with-memo", memo,
                            "--allow-unfunded-recipient", "--output", "json", "--url", url],
                           capture_output=True, text=True, timeout=90)
        last = (p.stdout + p.stderr).strip()
        if p.returncode == 0:
            try:
                js = json.loads(p.stdout[p.stdout.find("{"):])
                return {"ok": True, "signature": js.get("signature"), "memo": memo, "anchorer_address": addr, "rpc": url, "raw": js}
            except Exception:
                return {"ok": True, "signature": None, "memo": memo, "anchorer_address": addr, "rpc": url, "raw": last[-400:]}
    return {"ok": False, "error": last[-400:], "anchorer_address": addr, "memo": memo}

def main():
    t0 = time.time()
    slot = json.load(urllib.request.urlopen(urllib.request.Request(RPC, data=json.dumps({"jsonrpc":"2.0","id":1,"method":"getSlot","params":[{"commitment":"finalized"}]}).encode(), headers={"Content-Type":"application/json"}), timeout=15))["result"]
    task_hash = hashlib.sha256(b"holoio gate2 any-transport cairn demo task v1").hexdigest()
    wk = Ed25519PrivateKey.from_private_bytes(hashlib.sha256(b"holoio-demo-worker-key-1").digest())
    vk = Ed25519PrivateKey.from_private_bytes(hashlib.sha256(b"holoio-demo-verifier-key-1").digest())
    payload_body = hashlib.sha256(b"demo eval payload").hexdigest()
    eval_set = hashlib.sha256(b"demo e40p eval set").hexdigest()
    claim = sign_cairn({"kind":"claim","task":task_hash,"prev":"0"*64,"slot":slot,"body":payload_body,"lease":150}, wk)
    result = sign_cairn({"kind":"result","task":task_hash,"prev":cairn_hash(claim),"slot":slot+1,"body":payload_body,"score":0.99,"eval_set":eval_set}, wk)
    verify = sign_cairn({"kind":"verify","task":task_hash,"prev":cairn_hash(result),"slot":slot+2,"body":payload_body,"score":0.99,"eval_set":eval_set}, vk)
    cairns = [claim, result, verify]
    hashes = [cairn_hash(c) for c in cairns]
    by_hash = {cairn_hash(c): c for c in cairns}
    checks = {}
    transport_a = {"url": TRANSPORT_A, "posts": [], "tamper": {}}
    for c in cairns:
        st, body = http_json(TRANSPORT_A, canonical(c), "POST")
        transport_a["posts"].append({"kind": c["kind"], "hash": cairn_hash(c), "status": st, "response": body.decode("utf-8", "replace")[:200]})
    st, body = http_json(TRANSPORT_A)
    got_a = json.loads(body)
    a_hashes = {cairn_hash(c) for c in got_a.get("cairns", [])}
    checks["transport_a_holo_gw_accepts_all_signed"] = all(p["status"] == 200 for p in transport_a["posts"]) and set(hashes) <= a_hashes
    # tampered cairn rejected
    bad = dict(verify); bad["score"] = 0.01
    stb, bodyb = http_json(TRANSPORT_A, canonical(bad), "POST")
    transport_a["tamper"] = {"status": stb, "response": bodyb.decode("utf-8", "replace")[:160]}
    checks["transport_a_rejects_bad_signature"] = stb == 400

    # Transport B: HF dataset content-addressed files
    from huggingface_hub import HfApi
    api = HfApi()
    api.create_repo(repo_id=HF_REPO, repo_type="dataset", exist_ok=True, private=False)
    transport_b = {"repo": HF_REPO, "base_url": f"https://huggingface.co/datasets/{HF_REPO}/resolve/main", "uploaded": []}
    for h, c in by_hash.items():
        path = f"cairns/{h}.json"
        api.upload_file(path_or_fileobj=canonical(c), path_in_repo=path, repo_id=HF_REPO, repo_type="dataset", commit_message=f"cairn {c['kind']} {h[:12]}")
        transport_b["uploaded"].append({"kind": c["kind"], "hash": h, "path": path})
    # anchorer 2 discovers via HF repo listing + resolve URL
    files = api.list_repo_files(repo_id=HF_REPO, repo_type="dataset")
    hf_cairns = []
    for f in files:
        if f.startswith("cairns/") and f.endswith(".json"):
            st, raw = http_json(f"{transport_b['base_url']}/{f}")
            if st == 200:
                obj = json.loads(raw)
                if verify_cairn(obj): hf_cairns.append(obj)
    b_hashes = {cairn_hash(c) for c in hf_cairns}
    transport_b["listed_cairn_files"] = sorted(f for f in files if f.startswith("cairns/"))
    checks["transport_b_hf_accepts_all_signed"] = set(hashes) <= b_hashes

    # Two independent anchorers: anchorer1 reads transport A; anchorer2 reads transport B
    anc1 = {"name": "anchorer-1-holgw", "keypair": str(pathlib.Path.home()/".config/solana/arena-players/player-1.json"), "transport": "holo-gw"}
    anc2 = {"name": "anchorer-2-hf", "keypair": str(pathlib.Path.home()/".config/solana/arena-players/player-2.json"), "transport": "hf-dataset"}
    sets = {"anchorer-1-holgw": [by_hash[h] for h in sorted(a_hashes & set(hashes))], "anchorer-2-hf": [by_hash[h] for h in sorted(b_hashes & set(hashes))]}
    anchors = []
    for anc in (anc1, anc2):
        cs = sets[anc["name"]]
        leaves = sorted(cairn_hash(c) for c in cs)
        root = merkle_root(leaves)
        leaf_doc = {"schema":"holo/leaves/1","anchorer":anc["name"],"root":root,"leaves":leaves,"window_slot":slot,"transport":anc["transport"]}
        leaf_bytes = json.dumps(leaf_doc, sort_keys=True, separators=(",", ":"))
        leaf_path = f"leaves/{root}.json"
        api.upload_file(path_or_fileobj=leaf_bytes.encode(), path_in_repo=leaf_path, repo_id=HF_REPO, repo_type="dataset", commit_message=f"leaves {root[:12]} {anc['name']}")
        memo = f"holoio-anchor:v0.22:root:{root}:leaves:{len(leaves)}:anchorer:{anc['name']}"
        tx = anchor_memo(anc["keypair"], memo)
        anc_rec = dict(anc); anc_rec.update({"leaves": leaves, "root": root, "leaf_address": f"{transport_b['base_url']}/{leaf_path}", "leaf_file": leaf_path, "solana": tx})
        anchors.append(anc_rec)
        checks[f"anchorer_{anc['name']}_signed_root"] = bool(tx.get("ok") and tx.get("signature"))
    # f recomputation: same manifest from each anchorer's leaf list and from union
    m1 = manifest_from_cairns(sets["anchorer-1-holgw"])
    m2 = manifest_from_cairns(sets["anchorer-2-hf"])
    union_hashes = sorted({h for a in anchors for h in a["leaves"]})
    m_union = manifest_from_cairns([by_hash[h] for h in union_hashes])
    checks["f_manifest_same_from_anchorer1_leaves"] = (m1 == m_union and len(m1["cairn_hashes"]) == 3)
    checks["f_manifest_same_from_anchorer2_leaves"] = (m2 == m_union and len(m2["cairn_hashes"]) == 3)
    checks["f_manifest_union_dedup"] = (union_hashes == sorted(hashes))
    checks["result_verified_by_distinct_key"] = bool(m_union["results"].get(cairn_hash(result), {}).get("trusted"))
    checks["all_cairns_signed_holo_cairn_1"] = all(verify_cairn(c) for c in cairns) and all(len(canonical(c)) <= 2000 for c in cairns)
    checks["two_independent_anchorers"] = len({a["keypair"] for a in anchors}) == 2 and len({a["solana"].get("anchorer_address") for a in anchors}) == 2
    out = {"schema":"holoio/any_transport_cairns/1", "spec":"SPEC v0.22 §12 + Gate 2", "generated_at_unix":int(time.time()), "elapsed_s":round(time.time()-t0,1),
           "cairns": [{"kind":c["kind"],"hash":cairn_hash(c),"bytes":len(canonical(c)),"key":c["key"]} for c in cairns],
           "task_hash":task_hash, "transport_a_holo_gw":transport_a, "transport_b_hf_dataset":transport_b,
           "anchorers":anchors, "manifests": {"anchorer1":m1,"anchorer2":m2,"union":m_union,"equal":m1==m2==m_union},
           "checks":checks, "all_checks_true": all(checks.values())}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=2))
    print(json.dumps({"all_checks_true":out["all_checks_true"],"checks":checks,"roots":[a["root"] for a in anchors],"txs":[a["solana"].get("signature") for a in anchors]}, indent=2))
    return 0 if out["all_checks_true"] else 1

if __name__ == "__main__":
    sys.exit(main())
