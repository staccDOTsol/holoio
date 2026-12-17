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

`add` trains a real rank-4 LoRA adapter (Adam) on a tiny byte LM over verified examples only, evaluates held-out/canary/reference losses, signs an Ed25519 manifest, and serves completions from the trained adapter.
Published from https://github.com/staccDOTsol/holoio (`sdk/ts`).


## Live graph helpers (graph.mjs)

```js
import { fetchGraphModels, selectChatModel, chatGraph, routePrompt, fetchPricing, bondingPriceMicroUsd } from 'holoio-sdk-ts';
const g = await fetchGraphModels();                 // dynamic registry models (incl. specialists)
const chat = selectChatModel(g);                    // graph-discovered chat entry
const quote = await fetchPricing();                 // live scoped bonding-curve quotes
const r = await routePrompt('https://n3vx92vid6irhx-19123.proxy.runpod.net', 'Convert hex 0xff to decimal. Answer with the integer only.');
const reply = await chatGraph({ prompt: 'say ok', model: 'holowire-qwen4-35b-a3b', key: process.env.HOLOSOL_KEY });
```


## Live HoloIO gateway helpers (v0.3.0)

```js
import { fetchGraphModels, routePromptLive, specialistCall, decisionRoute, decisionAsk, realtimeUrls } from 'holoio-sdk-ts';
const g = await fetchGraphModels(); // live rpc.holosol.xyz/v1/models (availability-discovered)
const route = await routePromptLive('Fix the spelling of recieve'); // live Arrow router
const out = await specialistCall({ specialist: 'language-fix', prompt: 'Fix: recieve' });
const pick = await decisionRoute({ state: 'send an email to the team', candidates: { 'agent-harness': 'tools', coding: 'code' }, key: process.env.HOLOSOL_KEY });
const { websocket, webrtcCalls } = realtimeUrls(); // full-duplex OpenAI Realtime WS + WebRTC endpoints
```

Live: `https://rpc.holosol.xyz` (158 models / 149 specialists as of 2026-12-17), HF `staccs/HoloIO-1-ONNX`, `staccs/Qwen4-35B-A3B-HoloIO-Specialists`, `staccs/Qwen3.5-0.8B-HoloIO-Specialists-v3`/`v4`, bench `https://holoio.app/bench`.
