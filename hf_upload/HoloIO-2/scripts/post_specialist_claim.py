#!/usr/bin/env python3
"""Post first signed specialist claim cairn for AMD from hfindex top base + weakest specialized family."""
from __future__ import annotations
import argparse, hashlib, json, pathlib, sys, time, urllib.request, urllib.error
ROOT=pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from swarm.holo_cairn import canonical, cairn_hash
from swarm.specialist_claims import make_specialist_claim, verify_specialist_claim, is_duplicate, claim_triple
OUT=ROOT/"results"/"specialist_claims.json"; BASE_URL="https://rpc.holosol.xyz/hfindex"; TRANSPORT="https://rpc.holosol.xyz/cairn/v1"

def get_json(url):
    with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"holoio-specialist-claim/1"}),timeout=15) as r: return json.load(r)
def post_json(url, raw):
    req=urllib.request.Request(url,data=raw,method="POST",headers={"Content-Type":"application/json","User-Agent":"holoio-specialist-claim/1"})
    try:
        with urllib.request.urlopen(req,timeout=15) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read())
        except Exception: return e.code, {}

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--base", default="Qwen/Qwen3.5-0.8B", help="base that fits the machine (AMD box fits 0.8B/0.5B)"); ap.add_argument("--seed", type=int, default=8101); ap.add_argument("--machine", default="amd-win1"); ap.add_argument("--out", default=str(OUT)); a=ap.parse_args()
    bases=get_json(BASE_URL+"/bases"); top=next((b for b in bases if b.get("base")==a.base), max(bases,key=lambda b:b.get("n",0)))
    base=top["base"]
    counts=get_json(BASE_URL+"/counts?base="+urllib.parse.quote(base,safe="/"))
    cats=counts.get("specialized_by_category",{}); family=min(cats,key=lambda k:cats[k])
    seed=a.seed; machine=a.machine
    # finalized slot dual witness via public RPC
    slot=json.loads(urllib.request.urlopen(urllib.request.Request("https://solana-rpc.publicnode.com",data=json.dumps({"jsonrpc":"2.0","id":1,"method":"getSlot","params":[{"commitment":"finalized"}]}).encode(),headers={"Content-Type":"application/json"}),timeout=15).read())["result"]
    key=Ed25519PrivateKey.from_private_bytes(hashlib.sha256(b"holoio-amd-specialist-key-v1").digest())
    # fetch existing cairns from transport; drop if duplicate triple
    st_ex, body_ex = (lambda: (lambda r: (r.status, json.loads(r.read())))(urllib.request.urlopen(urllib.request.Request(TRANSPORT,headers={"User-Agent":"holoio-specialist-claim/1"}),timeout=15)))()
    existing=body_ex.get("cairns",[])
    dup=is_duplicate(existing,base,family,seed)
    claim=make_specialist_claim(base,family,seed,machine,key,slot,extra={"hfindex_base_n":top.get("n"),"hfindex_base_specialized":top.get("specialized"),"hfindex_weakest_family_count":cats[family],"hfindex_counts_checked_at_unix":int(time.time())})
    valid=verify_specialist_claim(claim,base,family,seed)
    post_st, post_resp = (None, {"skipped_duplicate":True}) if dup else post_json(TRANSPORT, canonical(claim))
    # re-fetch to verify presence
    body_after=(lambda r: json.loads(r.read()))(urllib.request.urlopen(urllib.request.Request(TRANSPORT,headers={"User-Agent":"holoio-specialist-claim/1"}),timeout=15))
    stored=any(cairn_hash(c)==cairn_hash(claim) for c in body_after.get("cairns",[]))
    checks={"base_fits_amd_box_and_present_in_hfindex_bases":base in {b["base"] for b in bases} and base in {"Qwen/Qwen3.5-0.8B","Qwen/Qwen2.5-0.5B"},"weakest_family_from_hfindex_counts":family==min(cats,key=lambda k:cats[k]),
            "claim_signed_and_valid":valid,"no_duplicate_triple":not dup,"posted_200":post_st==200 and bool(post_resp.get("ok")),
            "stored_on_transport":stored,"claim_hash_matches_response":post_resp.get("hash")==cairn_hash(claim)}
    out={"schema":"holoio/specialist_claims/1","generated_at_unix":int(time.time()),"machine":machine,"slot":slot,
         "hfindex_top_base":top,"hfindex_counts":{"total":counts.get("n"),"specialized_by_category":cats},
         "claim":{"base":base,"family":family,"seed":seed,"task":claim_triple(base,family,seed),"hash":cairn_hash(claim),"cairn":claim},
         "post_status":post_st,"post_response":post_resp,"checks":checks,"all_checks_true":all(checks.values())}
    out["note"]="previous first claim Qwen/Qwen3.5-9B dialogue-care seed 8101 is superseded for AMD because 9B fits the 4090 after HoloIO-3; AMD box fits Qwen3.5-0.8B / Qwen2.5-0.5B"
    pathlib.Path(a.out).write_text(json.dumps(out,indent=2)); print(json.dumps({"all_checks_true":out["all_checks_true"],"base":base,"family":family,"seed":seed,"claim_hash":out["claim"]["hash"],"post":post_resp,"checks":checks},indent=2))
    return 0 if out["all_checks_true"] else 1
if __name__=="__main__": sys.exit(main())
