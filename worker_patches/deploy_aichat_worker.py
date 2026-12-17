#!/usr/bin/env python3
"""Deploy the aichat-edge-compat Cloudflare Worker from the saved patched bundle."""
import pathlib, urllib.request, re, json, uuid, sys
TOK = re.search(r'oauth_token\s*=\s*"([^"]+)"', (pathlib.Path.home()/'.wrangler/config/default.toml').read_text()).group(1)
ACCT = '219c461ac92a7787231e227e02b4578e'
SRC = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else '/Users/stacc/holoio/worker_patches/aichat_edge_compat_holoio_chat.js')
js = SRC.read_bytes()
meta = {"main_module":"worker.js","compatibility_date":"2026-12-01","compatibility_flags":[],"bindings":[
 {"type":"ai","name":"AI"},
 {"type":"durable_object_namespace","name":"COMMUNITY_ORIGIN","class_name":"CommunityOrigin","namespace_id":"91887578d0ed4be8bf46bea0dd6bad4d"},
 {"type":"durable_object_namespace","name":"EDGE_QUOTA","class_name":"EdgeQuota","namespace_id":"37948ec1fa1541609d019708688253c4"},
 {"type":"durable_object_namespace","name":"FUNNEL_DO","class_name":"FunnelCounterDO","namespace_id":"a17445e1ea894ed88bada872c2dc1c69"},
 {"type":"service","name":"HOLOSOL_BILLING","service":"holosol-xyz","entrypoint":"ChatBilling","environment":"production"}],
 "keep_bindings":["secret_text"]}
b = '----holo' + uuid.uuid4().hex
body = (f'--{b}\r\nContent-Disposition: form-data; name="metadata"\r\nContent-Type: application/json\r\n\r\n'.encode()+json.dumps(meta).encode()+b'\r\n'
        +f'--{b}\r\nContent-Disposition: form-data; name="worker.js"; filename="worker.js"\r\nContent-Type: application/javascript+module\r\n\r\n'.encode()+js+b'\r\n'
        +f'--{b}--\r\n'.encode())
req = urllib.request.Request(f'https://api.cloudflare.com/client/v4/accounts/{ACCT}/workers/scripts/aichat-edge-compat',
    data=body, method='PUT', headers={'Authorization':'Bearer '+TOK,'Content-Type':'multipart/form-data; boundary='+b})
r = urllib.request.urlopen(req, timeout=60)
d = json.loads(r.read())
print('deploy', r.status, d.get('success'), d.get('result', {}).get('modified_on'), 'bytes', len(js))
if not d.get('success'): raise SystemExit(1)
