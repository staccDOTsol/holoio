#!/usr/bin/env python3
import hashlib,json,pathlib,time,urllib.request,urllib.error,urllib.parse
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from swarm.holo_cairn import canonical, cairn_hash
from swarm.specialist_claims import make_specialist_claim, verify_specialist_claim, is_duplicate, claim_triple
BASE='Qwen/Qwen3.5-0.8B'; SEED=8301; MACHINE='holoio-cherry-chi1'; BASE_URL='https://rpc.holosol.xyz/hfindex'; TRANSPORT='https://rpc.holosol.xyz/cairn/v1'
def get(url):
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'holoio-specialist-fleet/1'}),timeout=20) as r: return json.load(r)
def post(url,raw):
    req=urllib.request.Request(url,data=raw,method='POST',headers={'Content-Type':'application/json','User-Agent':'holoio-specialist-fleet/1'})
    try:
        with urllib.request.urlopen(req,timeout=20) as r: return r.status,json.loads(r.read())
    except urllib.error.HTTPError as e:
        try: return e.code,json.loads(e.read())
        except Exception: return e.code,{}
counts=get(BASE_URL+'/counts?base='+urllib.parse.quote(BASE,safe='/')); cats=counts.get('specialized_by_category',{})
slot=json.loads(urllib.request.urlopen(urllib.request.Request('https://solana-rpc.publicnode.com',data=json.dumps({'jsonrpc':'2.0','id':1,'method':'getSlot','params':[{'commitment':'finalized'}]}).encode(),headers={'Content-Type':'application/json'}),timeout=20).read())['result']
key=Ed25519PrivateKey.from_private_bytes(hashlib.sha256(b'holoio-amd-specialist-key-v1').digest())
existing=get(TRANSPORT).get('cairns',[]); claims=[]
for fam,cnt in sorted(cats.items()):
    dup=is_duplicate(existing,BASE,fam,SEED)
    extra={'hfindex_base':BASE,'hfindex_category':fam,'hfindex_category_specialized':cnt,'hfindex_total_specialized':counts.get('specialized'),'fleet':'all_hfindex_categories','seed':SEED}
    claim=make_specialist_claim(BASE,fam,SEED,MACHINE,key,slot,extra=extra)
    valid=verify_specialist_claim(claim,BASE,fam,SEED)
    st,resp=(None,{'skipped_duplicate':True}) if dup else post(TRANSPORT,canonical(claim))
    claims.append({'family':fam,'hfindex_count':cnt,'hash':cairn_hash(claim),'duplicate':dup,'post_status':st,'stored':bool(resp.get('ok')) if isinstance(resp,dict) else False,'valid':valid,'task':claim_triple(BASE,fam,SEED)})
    print(fam,cnt,'dup' if dup else st, cairn_hash(claim)[:12],flush=True)
after=get(TRANSPORT).get('cairns',[]); hashes={cairn_hash(c) for c in after}
for c in claims: c['stored_on_transport']=c['hash'] in hashes
out={'schema':'holoio/specialist_fleet_claims/1','generated_at_unix':int(time.time()),'base':BASE,'seed':SEED,'machine':MACHINE,'slot':slot,'categories_total':len(cats),'claim_count':len(claims),'stored_count':sum(1 for c in claims if c['stored_on_transport']),'claims':claims,'note':'every hfindex specialization category claimed for Qwen/Qwen3.5-0.8B seed 8301; listing still requires fresh-seed base-vs-specialist proof and non-trainer replay'}
pathlib.Path('/opt/holoio-bench/results/specialist_fleet_claims.json').write_text(json.dumps(out,indent=2)+'\n')
print('TOTAL',len(claims),'stored',out['stored_count'],'of',out['categories_total'],flush=True)
