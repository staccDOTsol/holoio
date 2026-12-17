# Public hfindex read-only proxy (holo-gw)

Public door: `https://rpc.holosol.xyz/hfindex/` (HTTPS + holo-gw rate limiting/CORS/domain).
Raw service on `holosol-lt-1` is bound to `127.0.0.1:8787` (`HFINDEX_HOST=127.0.0.1`) and is not publicly reachable.

Implementation: `deploy/holo-gw/hfindex_proxy.rs`, routes `/hfindex/{*rest}` + `/hfindex` in holo-gw (lt-1 and chi-1):
- `GET`/`HEAD` only; any other method returns **405** with `Allow: GET, HEAD`.
- Strips `/hfindex` prefix and proxies to `http://127.0.0.1:8787/<rest>?<query>`.
- Never forwards `Authorization`, `Cookie`, `x-api-key`, session, or other auth headers (only harmless `Accept`).
- Caches `/bases` and `/counts` responses for **60 s**.
- **No `X-Holo-Receipt`** or hr1 signature on `/hfindex/*` (index read is not a model answer; wares middleware skips signing for `/hfindex`).
- chi-1 has no local index and returns 404 for `/hfindex/*`; lt-1 answers (DNS rpc.holosol.xyz → lt-1).
- Deployed with `.bak-*-hfindex2` backup on both boxes; hfindex service restarted with `HFINDEX_HOST=127.0.0.1`.

Live checks captured 2026-12-17:
- `GET /hfindex/health` → 200 JSON (`ok: true`, bases list, endpoints).
- `GET /hfindex/bases` → 200 JSON list with counts.
- `GET /hfindex/models?base=Qwen/Qwen3-4B&limit=5` → 200 `{"total":0,...,"rows":[]}` (no rows for that base in current index).
- `GET /hfindex/new?since_hours=24` → 200 JSON (`total: 15396`).
- `POST /hfindex/health` → 405 `{"error":"method not allowed; GET and HEAD only"}`.
- No `x-holo-receipt` header on any of the above.
