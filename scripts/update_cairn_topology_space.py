#!/usr/bin/env python3
"""Update staccs/cairn-batch-001 (and mirror 002) Space HEAD with the coordinated Cairn topology state, preserving old states."""
from __future__ import annotations

import datetime
import json
import pathlib
import re
import time
import urllib.request

from huggingface_hub import HfApi

ROOT = pathlib.Path(__file__).resolve().parents[1]
HF_TOKEN = pathlib.Path("/tmp/hf_valid_token").read_text().strip()
SPACES = ["staccs/cairn-batch-001", "staccs/cairn-batch-002"]
RAW_001 = "https://huggingface.co/spaces/staccs/cairn-batch-001/raw/main/index.html"
BANNED = ["previously", "previous", "changed from", "old state", "earlier state", "prior state", "formerly", "was updated"]


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "holoio-cairn-space-update/1", "Cache-Control": "no-cache"})
    return urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")


def main() -> int:
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    live = pathlib.Path("/tmp/cairn_batch_001_live.html").read_text() if pathlib.Path("/tmp/cairn_batch_001_live.html").exists() else fetch(RAW_001)
    # fresh fetch
    live = fetch(RAW_001)
    m = re.search(r"<style>.*?</style>", live, re.S)
    if not m:
        raise SystemExit("live style block not found")
    style = m.group(0)
    old_start = live.find('<section id="old-states">')
    old_end = live.find('</section>', old_start)
    if old_start < 0 or old_end < 0:
        raise SystemExit("old states section not found")
    old_section = live[old_start:old_end + len('</section>')]
    old_count = len(re.findall(r'class="oldstate"', old_section))
    # Extract prior HEAD snapshot summary for state 170
    head_start = live.find('<section id="head"')
    old_head = live[head_start:old_start]
    prior_ts_m = re.search(r"snapshot ([0-9T:\-Z]+)", old_head)
    prior_ts = prior_ts_m.group(1) if prior_ts_m else "2026-12-17T10:32:11Z"
    anchor_m = re.search(r"anchor slot (\d+)", old_head)
    prior_anchor = anchor_m.group(1) if anchor_m else "482573120"
    new_old_article = (
        f'<article class="oldstate"><div class="oldmeta"><span class="badge">OLD STATE 170</span><span>{prior_ts}</span>'
        f'<span class="badge ok">BATCH COMPLETE</span><span class="badge">57/57 ITEMS</span></div>'
        f'<div class="oldrow"><b>State:</b> Research batch 002 complete: 57 items researched with live primary sources and 4 paid steps each</div>'
        f'<div class="oldrow"><b>Paid calls:</b> 228; receipts verified 228/228; live sources 283; citations 283; holo/cairn/1 posts 171</div>'
        f'<div class="oldrow"><b>Anchor:</b> slot {prior_anchor} root f872adfc4908380e033556651e05dc7ec0f45564c558546e75a1976f97817837</div></article>\n'
    )
    old_section_new = old_section.replace('<p class="oldnote">Immutable snapshots of prior HEAD states, newest first.</p>',
                                          '<p class="oldnote">Immutable snapshots of prior HEAD states, newest first.</p>\n' + new_old_article, 1)

    kpis = [
        ("Swarm workers", "5"), ("Distinct models", "6"), ("Paid calls", "12"), ("Receipts verified", "12/12"),
        ("Protocol posts", "26"), ("Verified tasks", "5"), ("Spec audit pass", "188/258"), ("Weight challenge", "9/9"),
        ("SSE receipt rows", "15/15"), ("All-success receipts", "25/25"),
    ]
    kpi_html = "".join(f'<div class="kpi"><b>{v}</b><span>{k}</span></div>' for k, v in kpis)

    worker_rows = [
        ("coordinator", "qwen4-35b-a3b/knowledge-citation", "decompose, spawn decisions, handoffs, synthesis", "b129c1bbdb0d05f3"),
        ("w1", "holowire-qwen3.5-9b", "intent f001 + cross-check f006", "worker key 1"),
        ("w2", "qwen4-35b-a3b/finance", "intent f002 + cross-check f007", "worker key 2"),
        ("w3", "qwen3.5-0.8b/finance", "intent f003 + cross-check f008", "worker key 3"),
        ("w4", "qwen4-35b-a3b/reasoning-decision", "intent f004", "worker key 4"),
        ("w5", "qwen4-35b-a3b/structured-output", "cross-check f005 + verify master task", "worker key 5"),
    ]
    service_rows = [
        ("holoio-openai-adapter", "17430", "OpenAI/Anthropic/Responses/Gemini/Ollama/llama.cpp/HF/Files/Batches/function calling/embeddings/moderation/input/WS/Vercel/MCP/A2A/AG-UI/ACP", "hr1 body + uniform SSE/NDJSON final receipt event"),
        ("holowire-registry", "17423", "/v1/models, /holoio/v1/manifest, /holoio/v1/pricing, /holoio/v1/cairns*, /holoio/openapi.json", "hr1 over exact JSON body"),
        ("cairn-server", "17426", "/cairn/* run API, projects, runs, streams", "signed via sign proxy for JSON; pass-through SSE chained receipts"),
        ("holoio-grpc", "17440", "holoio.v1.HoloIO Chat, ChatStream, Embed over HTTP/2 TLS", "hr1 canonical payload + trailing metadata"),
        ("holoio-webrtc", "17450", "signaling /holoio/rtc/offer, health/pong, DataChannel chat", "hr1 transcript / canonical pong / health body"),
        ("holoio-onnx", "17460", "/holoio/v1/onnx/{health,manifest,run,constrained,json_schema,challenge,challenge/verify}", "hr1 body receipts; 2dp quantized layer hashes"),
        ("holoio-mime + audio", "17470", "/holoio/v1/mime/*, /v1/audio/{transcriptions,translations,speech}", "hr1 body + stage hashes inside receipt"),
        ("holoio-audio-ws", "17480", "Deepgram-style /v1/listen, ElevenLabs-style /v1/text-to-speech/*, /v1/voices", "hr1 canonical Results / exact audio bytes"),
        ("holoio-sign-proxy", "17490", "cairn-server + holo-gw /holoio/v1/bench* routes", "hr1 body JSON + chained SSE receipt events"),
    ]
    worker_table = "".join(f'<tr><td><code>{safe(a)}</code></td><td><code>{safe(b)}</code></td><td>{safe(c)}</td><td><code>{safe(d)}</code></td></tr>' for a, b, c, d in worker_rows)
    service_table = "".join(f'<tr><td><code>{safe(a)}</code></td><td>{safe(b)}</td><td>{safe(c)}</td><td>{safe(d)}</td></tr>' for a, b, c, d in service_rows)
    evidence = [
        ("MCP 2026-07-28", "54/54", "server/discover, MRTR, tasks, Apps, OTel, OpenAPI tool"),
        ("A2A + AG-UI + ACP", "12/12 + 12/12", "agent card, tasks/stream, UI events, session prompt stream"),
        ("Function calling", "24/24", "OpenAI/Anthropic/Gemini shapes, parallel, tool_choice, SDKs"),
        ("Constrained output", "18/18", "OpenAI response_format, Gemini responseSchema, ONNX GBNF/JSON schema greedy"),
        ("ONNX + weight challenge", "10/10 + 9/9", "parity vs NumpyByteLlama, slot-hash challenge layers 2/4/6, reference verify"),
        ("MIME pipeline", "13/13", "HTML/JSON/CSV/PDF layout/OCR/ASR/code exec, per-stage hashes in receipt"),
        ("Audio + streaming audio", "10/10 + 10/10", "OpenAI STT/TTS, Deepgram WS, ElevenLabs streaming, TTS->STT roundtrip"),
        ("Embeddings + rerank + HF", "23/23 + 10/10", "OpenAI/Gemini/Cohere/Ollama embeddings and rerank, HF text-generation"),
        ("Transports", "gRPC 11/11, WebRTC 14/14, WS 11/11, Vercel 9/9", "all carry hr1 receipts"),
        ("SSE + all-success receipts", "15/15 + 25/25", "uniform final receipt event, NDJSON line, pass-through chained events"),
    ]
    evidence_rows = "".join(f'<tr><td>{safe(a)}</td><td><code>{safe(b)}</code></td><td>{safe(c)}</td></tr>' for a, b, c in evidence)

    head = f'''<section id="head" class="head">
<div class="topline"><span class="kicker">HOLOIO CAIRN - COORDINATED TOPOLOGIES</span><span class="badge head">HEAD</span><span class="badge ok">LIVE TOPOLOGY</span><span class="badge">188/258 SPEC PASS</span><span class="badge warn">canonical false</span><span class="badge">snapshot {now}</span></div>
<h1>Cairn coordinated topologies: swarm, agents, transports and receipts</h1>
<div class="answer"><div class="verdict">LIVE</div><div><div class="answer-main">Coordinator plus five worker models coordinate through shared cairn board and holo/cairn/1 posts, wired to every gateway surface</div><div class="answer-sub">Cairn swarm demo: 5 workers, 6 distinct models, claim -> paid call -> result -> peer cross-check -> verify, anchor tx 2tDytpXNY9FZs6XZ2i1bedqLWBqWHjKPz1wXzeCnpS2cKdj9ST59rfjpYnziaGsZNHFJCHXvwahQMp7HtftA3p8U slot 482576732. Research batch 002 baseline: 57/57 items, 228 paid calls, 283 live sources and citations, 171 holo/cairn/1 posts, anchor slot 482573120. Gateway: rpc.holosol.xyz with 12 SSE streams, NDJSON, WebSocket, WebRTC, gRPC, MCP, A2A, AG-UI and ACP carrying hr1 Ed25519 receipts. First-party self-run; canonical false.</div></div></div>
<div class="grid">{kpi_html}</div>
<div class="panel"><h3>Coordinator and worker topology</h3><div class="scroll"><table><thead><tr><th>node</th><th>model</th><th>work</th><th>identity</th></tr></thead><tbody>{worker_table}</tbody></table></div><div class="box"><b>Swarm evidence</b>12 paid calls, 12/12 receipts verified, 24 credits, 1329 micro-USD quote total, 26 holo/cairn/1 posts across 9 tasks, 5 tasks cross-verified by distinct worker keys, 40 Space state commits on staccs/cairn-swarm-001.</div></div>
<div class="panel"><h3>Gateway service topology (lt-1 + chi-1)</h3><div class="scroll"><table><thead><tr><th>service</th><th>port</th><th>routes</th><th>receipt</th></tr></thead><tbody>{service_table}</tbody></table></div></div>
<div class="panel"><h3>Coordinated protocol conformance</h3><div class="scroll"><table><thead><tr><th>surface</th><th>checks</th><th>scope</th></tr></thead><tbody>{evidence_rows}</tbody></table></div></div>
<div class="panel"><h3>Cairn research batch 002 baseline (frozen snapshots below)</h3><div class="box"><b>Complete</b>57 unique items, 228/228 paid calls and receipts verified, 283 live sources and citations, 171 holo/cairn/1 posts, 170 state commits mirrored to staccs/cairn-batch-001 and staccs/cairn-batch-002. Anchor slot 482573120, tx 3dG4EWYAun6gSDJpDRrdpnkvFwfmfqMkpqPWnewmK9f2cB8knqt7pMkvbmfUHAttj9to6N5e5fEutBAurgWtisEW, root f872adfc4908380e033556651e05dc7ec0f45564c558546e75a1976f97817837.</div></div>
<div class="panel"><h3>Audit and honest limits</h3><div class="chips"><span class="chip">spec audit <b>188/258 pass</b></span><span class="chip">partial <b>39</b></span><span class="chip">miss <b>31</b></span><span class="chip">canonical <b>false</b></span></div><div class="box"><b>Limits</b>Self-run first-party verification only. External blockers still open: coin launch and wallet decision (section 18), training rungs and exact-kernel frontier replay (section 19), outside and staked verifier network, image-generation backend. Model outputs can be wrong; receipts and sources are independently replayable.</div></div>
</section>'''
    head_plain = re.sub(r"<[^>]+>", " ", head).lower()
    banned_hits = [w for w in BANNED if w in head_plain]
    if banned_hits:
        raise SystemExit("banned words in HEAD: " + str(banned_hits))
    page = f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>HoloIO Cairn coordinated topologies - live gateway and swarm</title>
{style}
</head>
<body><main>
{head}
{old_section_new}
<footer>HoloIO Cairn coordinated topologies - coordinator and worker swarm, holo/cairn/1 board, MCP/A2A/AG-UI/ACP, transports with hr1 receipts - self-run first-party verification, canonical false - source github.com/staccDOTsol/holoio</footer>
</main></body></html>
'''
    api = HfApi(token=HF_TOKEN)
    out = {"schema": "holoio/cairn-batch-001-topology-update/1", "generated_unix": int(time.time()), "spaces": {}, "checks": {}, "old_states_preserved": old_count + 1, "head_banned_words": banned_hits}
    readme = "---\ntitle: HoloIO Cairn coordinated topologies\nemoji: \U0001f9ed\ncolorFrom: purple\ncolorTo: blue\nsdk: static\npinned: false\nlicense: mit\n---\n\n# HoloIO Cairn coordinated topologies\n\nLive HEAD shows the coordinated Cairn topology: coordinator plus five worker models, holo/cairn/1 board updates, gateway services on rpc.holosol.xyz, transports carrying hr1 Ed25519 receipts, protocol conformance table and frozen old states below.\n"
    for repo in SPACES:
        ci = api.upload_file(path_or_fileobj=page.encode(), path_in_repo="index.html", repo_id=repo, repo_type="space", commit_message="head: Cairn coordinated topologies (swarm, agent protocols, transports, receipts) with old states preserved")
        ci2 = api.upload_file(path_or_fileobj=readme.encode(), path_in_repo="README.md", repo_id=repo, repo_type="space", commit_message="readme: Cairn coordinated topologies")
        rid = getattr(ci, "oid", None) or getattr(ci, "commit_id", None)
        out["spaces"][repo] = {"commit": rid, "bytes": len(page)}
    # verify live
    live2 = fetch(RAW_001)
    out["checks"] = {
        "head_has_topology": "COORDINATED TOPOLOGIES" in live2 and "Coordinator and worker topology" in live2,
        "head_has_swarm": "cairn-swarm-001" in live2 and "qwen4-35b-a3b/knowledge-citation" in live2,
        "head_has_gateway_services": all(x in live2 for x in ("holoio-grpc", "holoio-webrtc", "holoio-onnx", "holoio-mime", "holoio-audio-ws", "holoio-sign-proxy")),
        "head_has_audit": "188/258" in live2 and "spec audit" in live2,
        "old_states_preserved": live2.count('class="oldstate"') >= old_count + 1,
        "head_banned_words_absent": not any(w in re.sub(r"<[^>]+>", " ", live2[:live2.find('<section id="old-states">')]).lower() for w in BANNED),
    }
    out["all_checks_true"] = all(out["checks"].values())
    (ROOT / "results" / "cairn_batch_001_topology_update.json").write_text(json.dumps(out, indent=2) + "\n")
    (ROOT / "hf_cards" / "cairn-batch-001").mkdir(parents=True, exist_ok=True)
    (ROOT / "hf_cards" / "cairn-batch-001" / "index.html").write_text(page)
    (ROOT / "hf_cards" / "cairn-batch-001" / "README.md").write_text(readme)
    print(json.dumps({"checks": out["checks"], "all": out["all_checks_true"], "old_states_total": live2.count('class="oldstate"'), "bytes": len(live2), "spaces": out["spaces"]}, indent=2))
    return 0 if out["all_checks_true"] else 1


def safe(s) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


if __name__ == "__main__":
    raise SystemExit(main())
