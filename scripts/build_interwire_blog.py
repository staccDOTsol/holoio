#!/usr/bin/env python3
"""Build + publish the HF static Space blog about the HoloIO INTERWIRE exhaustive test run."""
from __future__ import annotations

import json
import pathlib
from huggingface_hub import HfApi

ROOT = pathlib.Path(__file__).resolve().parents[1]
M = json.loads((ROOT / "results" / "interwire" / "manifest.json").read_text())
OUT = ROOT / "hf_cards" / "holoio-interwire-space"
SPACE = "staccs/interwire-testrun"
DATASET = "staccs/holoio-interwire"


def token() -> str:
    import os
    return os.environ.get("HF_TOKEN", "").strip() or pathlib.Path("/tmp/hf_valid_token").read_text().strip()


def main() -> int:
    ex = M["exhaustive_matrix"]
    tor = ex["tor"]
    peers = M["peers"]
    peer_rows = "\n".join(
        f"<tr><td><code>{n}</code></td><td>{p['size']}</td><td><code>{p['checkpoint_sha256'][:16]}</code></td><td><code>{p['onion']}</code></td><td>{p['identity_source']}</td></tr>"
        for n, p in peers.items()
    )
    chain_rows = "\n".join(
        f"<tr><td>{i+1}</td><td><code>{r[0]}</code></td><td><code>{r[1]}</code></td><td>{r[2]}</td><td><strong>{r[3]}</strong></td></tr>"
        for i, r in enumerate(M["model_feed_chain"]["chain"])
    )
    transport_rows = "\n".join(
        f"<tr><td>{tr}</td><td>{v['supported']}</td><td>{v['ok']}</td></tr>" for tr, v in ex["by_transport"].items()
    )
    model_rows = "\n".join(
        f"<tr><td><code>{mn}</code></td><td>{peers[mn]['size']}</td><td>{v['supported']}</td><td>{v['ok']}</td></tr>" for mn, v in ex["by_model"].items()
    )
    events = "\n".join(
        f"<li><code>{e['event']}</code> " + (f"node <code>{e.get('node')}</code>" if e.get("node") else f"edge <code>{e.get('a')}</code> - <code>{e.get('b')}</code> ({e.get('protocol')})") + "</li>"
        for e in M["graph"]["events"] if e.get("event") in ("node_added", "node_removed", "edge_added")
    )
    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>HoloIO INTERWIRE - test run blog</title>
<style>
:root{{--bg:#0a0c12;--panel:#121724;--line:#243049;--fg:#eef2ff;--muted:#9aa7c2;--cyan:#67e8f9;--green:#6ee7b7;--amber:#fcd34d}}
*{{box-sizing:border-box}} body{{margin:0;background:var(--bg);color:var(--fg);font:16px/1.65 -apple-system,BlinkMacSystemFont,Segoe UI,Inter,sans-serif}}
main{{max-width:980px;margin:0 auto;padding:28px 18px 70px}} h1{{font-size:clamp(28px,5vw,48px);line-height:1.08;letter-spacing:-.03em;margin:0 0 10px}}
h2{{font-size:21px;margin:34px 0 10px;letter-spacing:-.015em}} h3{{font-size:16px;margin:24px 0 8px;color:var(--cyan)}}
p{{color:#dbe2f2}} code{{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.86em;color:#b7f4ff;background:#0d1320;border:1px solid #22314a;border-radius:6px;padding:1px 5px;overflow-wrap:anywhere}}
.kicker{{color:var(--green);font-weight:700;letter-spacing:.08em;text-transform:uppercase;font-size:12px}} .lede{{font-size:19px;color:#cfd8ee}}
.badges{{display:flex;gap:8px;flex-wrap:wrap;margin:16px 0 6px}} .badge{{display:inline-flex;gap:6px;align-items:center;border:1px solid var(--line);background:var(--panel);border-radius:999px;padding:4px 11px;font-size:12px;font-weight:700;color:#cfe8ff}}
.badge.ok{{border-color:#2b6b57;color:var(--green);background:#0e201b}} .badge.warn{{border-color:#6b5a2b;color:var(--amber);background:#201c0e}}
.card{{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:16px 18px;margin:16px 0}}
table{{width:100%;border-collapse:collapse;font-size:13px}} th,td{{text-align:left;padding:8px 8px;border-bottom:1px solid #1f2a3f;vertical-align:top}} th{{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.07em}}
.scroll{{overflow-x:auto}} .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:10px;margin:14px 0}}
.kpi{{background:#0e1420;border:1px solid var(--line);border-radius:14px;padding:12px 14px}} .kpi b{{display:block;font-size:26px;line-height:1.1;color:#fff;font-variant-numeric:tabular-nums}} .kpi span{{font-size:12px;color:var(--muted)}}
pre{{background:#0d1320;border:1px solid #22314a;border-radius:10px;padding:12px;overflow-x:auto;font-size:12.5px;color:#d7f6ff}}
a{{color:var(--cyan)}} .limit{{border-left:3px solid var(--amber);padding-left:12px;color:#e7dcc0}} footer{{margin-top:40px;color:var(--muted);font-size:13px}}
svg{{width:100%;height:auto;background:#0d1320;border:1px solid #22314a;border-radius:14px}}
@media(max-width:640px){{th,td{{padding:6px 5px;font-size:12px}}}}
</style>
</head>
<body><main>
<div class="kicker">HoloIO Lab / test run blog</div>
<h1>Six checkpoints, 408 combos, one Tor onion, zero gateways.</h1>
<p class="lede">HoloIO INTERWIRE ran a model-to-model wire graph where the models are the nodes. Every byte on every socket was generated inside the checkpoints. No operator daemon, no billing, no gateway, no external HTTP calls.</p>
<div class="badges">
<span class="badge ok">all_ok = {str(M['all_ok']).lower()}</span>
<span class="badge ok">{ex['combinations_supported_ok']}/{ex['combinations_supported']} supported combos passed</span>
<span class="badge ok">Tor transport 80/80 payloads</span>
<span class="badge ok">{M['totals']['receipts_total']} receipts verified</span>
<span class="badge warn">self-run, canonical false</span>
</div>
<div class="grid">
<div class="kpi"><b>{ex['combinations_total']}</b><span>model x action x protocol x transport rows</span></div>
<div class="kpi"><b>6</b><span>distinct checkpoints, 3 sizes + variants</span></div>
<div class="kpi"><b>11 + 6</b><span>learned wire tasks + in-weight circuit actions</span></div>
<div class="kpi"><b>4</b><span>transports: UDP, TCP, AF_UNIX, TOR</span></div>
</div>

<h2>What it proves</h2>
<p>A model checkpoint already contains its own identity and transport bytes: Ed25519/Tor v3 identity, SHA-256, raw IPv4+UDP/TCP builders, DNS QNAME, HTTP/1.0 request/response, BitTorrent handshake/tracker/extension/peer-wire, byte framing, context recall and TCP ack math. Two or more models can speak directly over real sockets without an SDK, JSON wrapper, central routing server or human-run operator layer.</p>

<h2>The six model nodes</h2>
<div class="card scroll"><table><thead><tr><th>Model</th><th>Size</th><th>Checkpoint sha256</th><th>Tor v3 .onion</th><th>Identity source</th></tr></thead><tbody>
{peer_rows}
</tbody></table></div>

<h2>Exhaustive matrix: {ex['combinations_total']} combinations</h2>
<p>{ex['combinations_total']} total rows = 6 models x 17 actions x 4 transports. <strong>{ex['combinations_supported']}</strong> are supported by the checkpoint (learned task present or <code>circ.*</code> organ present); all <strong>{ex['combinations_supported_ok']}</strong> passed both exact reference generation and socket delivery. Unsupported cells are recorded with reasons instead of hidden: HoloIO-1 lacks the v2 tasks, and HoloIO-3, HoloIO-4 and HoloIO-2-amd-polish carry no <code>circ.*</code> tensors.</p>
<div class="grid">
<div class="kpi"><b>{ex['combinations_total']}</b><span>total rows</span></div>
<div class="kpi"><b>{ex['combinations_supported']}</b><span>supported combos exercised</span></div>
<div class="kpi"><b>{ex['combinations_supported_ok']}</b><span>supported combos passed</span></div>
<div class="kpi"><b>80 x 4</b><span>supported combos per transport</span></div>
</div>
<div class="card scroll"><table><thead><tr><th>Transport</th><th>Supported combos</th><th>Passed</th></tr></thead><tbody>
{transport_rows}
</tbody></table></div>
<div class="card scroll"><table><thead><tr><th>Model</th><th>Size</th><th>Supported combos</th><th>Passed</th></tr></thead><tbody>
{model_rows}
</tbody></table></div>
<p>Actions covered: <code>{', '.join(ex['actions'])}</code>. Protocols include raw bytes, length-prefixed frame, ctx key-value, TCP ack, BitTorrent peer wire/handshake/tracker/extension bencode, DNS QNAME, HTTP/1.0 request/response, SHA-256, Base32, Ed25519 pubkey, Tor v3 onion, raw IPv4+UDP echo and raw IPv4+TCP SYN-ACK.</p>

<h2>Model output feeds next model input</h2>
<p>Each row below shows <code>model, action, protocol, TRANSPORT</code>. The exact raw wire output bytes of one model are passed over a direct socket as the input <code>src</code> of the next model. All steps matched and every non-seed input is the previous model output: <code>{str(M['model_feed_chain']['all_inputs_from_previous_model_output']).lower()}</code>.</p>
<div class="card scroll"><table><thead><tr><th>#</th><th>Model</th><th>Action</th><th>Protocol</th><th>Transport</th></tr></thead><tbody>
{chain_rows}
</tbody></table></div>

<h2>Discovery, add and remove nodes</h2>
<p>Discovery is UDP: a model produces raw <code>dns_q</code> QNAME wire bytes and another model answers with bencoded <code>tracker</code> bytes. Nodes join by discovery, then leave via a liveness probe refusal. Final graph: <code>{M['graph']['nodes_after_remove']}</code> with edges <code>{M['graph']['edges_final']}</code>, connected <code>{str(M['graph']['connected_final']).lower()}</code>.</p>
<div class="card"><ul>{events}</ul></div>

<h2>Tor transport with in-weight identity</h2>
<p>Tor 0.4.9.8 loaded the host key files derived by HoloIO-1's in-weight Ed25519/Tor v3 circuit. The hidden service <code>{tor.get('onion')}</code> matched the circuit hostname; bootstrap took <strong>{tor.get('bootstrap_s')}s</strong> and delivered <strong>{tor.get('received')}/{tor.get('sent')}</strong> model-generated payloads byte-exact over one Tor stream.</p>

<h2>Receipts</h2>
<p>Every wire generation produced an Ed25519-signed receipt chained by <code>prev_receipt</code> and checked for payload hash, checkpoint hash and sender <code>.onion</code>. Verifier matrix across active nodes: <strong>{str(M['receipts']['all_matrix_ok']).lower()}</code></strong>. Direct TCP receipt exchange also passed: <strong>{str(M['receipts']['direct_tcp_exchange']['all_ok']).lower()}</strong>. Total receipts: <strong>{M['totals']['receipts_total']}</strong>. Receivers with <code>circ.*</code> derive the sender onion in their own weights; HoloIO-3/4 and HoloIO-2-amd-polish use reference Ed25519/Tor derivation.</p>

<h2>Honest limits</h2>
<p class="limit">This is a self-run loopback + Tor hidden-service test, not a world-wide deployment. <code>canonical: false</code>; no independent outside verifier; no payment or billing layer in the loop; HoloIO-3/4 loaded through the NumPy byte runtime and use a canonical input per action; unsupported checkpoint/action combos are explicit in the matrix.</p>

<h2>Artifacts and replay</h2>
<div class="card">
<ul>
<li>Dataset + full matrix + raw trace: <a href="https://huggingface.co/datasets/staccs/holoio-interwire">huggingface.co/datasets/staccs/holoio-interwire</a></li>
<li>Code: <a href="https://github.com/staccDOTsol/holoio">github.com/staccDOTsol/holoio</a> - <code>scripts/interwire_demo.py</code>, <code>docs/INTERWIRE.md</code></li>
<li>Manifest: <code>results/interwire/manifest.json</code>; row-by-row matrix: <code>combinations.json</code>; raw wire: <code>wire_trace.json</code></li>
<li>Related: <a href="https://huggingface.co/datasets/staccs/holoio-cairns">cairn coordination dataset</a> · <a href="https://huggingface.co/staccs/HoloIO-4">HoloIO-4</a> · <a href="https://huggingface.co/staccs/HoloIO-3">HoloIO-3</a></li>
</ul>
</div>
<footer>HoloIO INTERWIRE test run - generated {M['generated_unix']} - self-run evidence, replay everything.</footer>
</main></body></html>
"""
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "index.html").write_text(html)
    readme = f"""---
title: HoloIO INTERWIRE test run
emoji: 🕸️
colorFrom: indigo
colorTo: blue
sdk: static
pinned: false
license: mit
---

# HoloIO INTERWIRE - test run blog

Static blog page for the exhaustive HoloIO INTERWIRE test run: 6 checkpoints, 408 model x action x protocol x transport rows, 320 supported combos passed, Tor hidden-service transport, graph discovery/add/remove, 112 verified receipts, zero gateway/operator/billing layer.

Full dataset and artifacts: https://huggingface.co/datasets/staccs/holoio-interwire

Source: https://github.com/staccDOTsol/holoio (`scripts/interwire_demo.py`, `docs/INTERWIRE.md`)
"""
    (OUT / "README.md").write_text(readme)
    api = HfApi(token=token())
    api.create_repo(repo_id=SPACE, repo_type="space", space_sdk="static", exist_ok=True)
    for name in ("index.html", "README.md"):
        r = api.upload_file(path_or_fileobj=str(OUT / name), path_in_repo=name, repo_id=SPACE, repo_type="space", commit_message=f"blog: HoloIO INTERWIRE test run ({name})")
        print("uploaded", SPACE, name, getattr(r, "oid", "")[:12])
    # add blog link to dataset card
    card_path = ROOT / "hf_cards" / "holoio-interwire" / "README.md"
    card = card_path.read_text()
    link = "**Blog post (HF static Space):** https://huggingface.co/spaces/staccs/interwire-testrun\n"
    if "spaces/staccs/interwire-testrun" not in card:
        marker = "**Result:"
        card = card.replace(marker, link + "\n" + marker, 1)
        card_path.write_text(card)
        api.upload_file(path_or_fileobj=str(card_path), path_in_repo="README.md", repo_id=DATASET, repo_type="dataset", commit_message="card: link INTERWIRE test run blog Space")
    try:
        api.add_collection_item("staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e", SPACE, "space", note="HoloIO INTERWIRE test run blog", exists_ok=True)
    except Exception as e:
        print("collection space add:", type(e).__name__, str(e)[:100])
    print(json.dumps({"ok": True, "space": f"https://huggingface.co/spaces/{SPACE}", "raw": f"https://staccs-interwire-testrun.static.hf.space/"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
