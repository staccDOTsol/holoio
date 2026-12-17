# holoio-sdk-ts

HoloIO Swarm TypeScript/ESM SDK (no external deps, Node >=18).

```js
import { HoloClient } from 'holoio-sdk-ts';
const c = new HoloClient();
const job = c.add('./data.jsonl', 'sha256:<base-hash>', 'solana-idl');
await job.wait();
c.status(job.id);
c.pull(job.snapshot().expert_id);
```

Verbs: `add`, `status`, `pull` — "Examples in. An expert out. The base does not change."
Published from https://github.com/staccDOTsol/holoio (`sdk/ts`).
