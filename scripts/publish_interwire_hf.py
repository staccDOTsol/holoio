#!/usr/bin/env python3
"""Publish HoloIO INTERWIRE results as an HF dataset card + artifacts, and mirror evidence to HoloIO model repos."""
from __future__ import annotations

import json
import os
import pathlib
import time

from huggingface_hub import HfApi

ROOT = pathlib.Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results" / "interwire"
CARD_DIR = ROOT / "hf_cards" / "holoio-interwire"
DATASET_REPO = "staccs/holoio-interwire"
COLLECTION = "staccs/holoio-lab-6b23317ef521ad6f1d8c5e5e"


def token() -> str:
    t = os.environ.get("HF_TOKEN", "").strip()
    if not t:
        t = pathlib.Path("/tmp/hf_valid_token").read_text().strip()
    return t


def build_card(m: dict) -> str:
    ex = m["exhaustive_matrix"]
    peers = m["peers"]
    tor_info = ex.get("tor", {})
    chain = m["model_feed_chain"].get("chain", [])
    chain_str = " -> ".join(f"`{x[0]}`:{x[1]}[{x[2]}]/{x[3]}" for x in chain)
    peer_rows = []
    for name, p in peers.items():
        peer_rows.append(f"| {name} | {p['size']} | `{p['checkpoint_sha256'][:12]}` | `{p['onion']}` | {p['identity_source']} |")
    ev = m.get("graph", {}).get("events", [])
    add_remove = [e for e in ev if e.get("event") in ("node_added", "node_removed", "edge_added")]
    event_lines = "\n".join(
        f"- `{e['event']}` " + (f"node `{e.get('node')}`" if e.get("node") else f"edge `{e.get('a')}` - `{e.get('b')}` ({e.get('protocol')})")
        for e in add_remove[:40]
    )
    tor_line = (
        f"Tor hidden service accepted in-weight keys and carried all {tor_info.get('sent')} payloads: "
        f"bootstrap {tor_info.get('bootstrap_s')}s, received {tor_info.get('received')}, all_exact={tor_info.get('all_exact')}"
        if tor_info.get("ok")
        else f"Tor transport failed: {tor_info.get('error')}"
    )
    return f"""---
license: mit
tags: [holoio, interwire, p2p, in-weight, network-stack, protocols, transports, tor, ed25519, byte-model]
pretty_name: HoloIO INTERWIRE - model-native wire graph
---

# HoloIO INTERWIRE - models are the nodes

Two-checkpoint and multi-checkpoint model-to-model transport graph using only bytes generated inside HoloIO checkpoints over direct sockets and Tor. No gateway, no operator daemon, no billing layer, no external network calls.

**Result: `all_ok = {str(bool(m.get('all_ok'))).lower()}`**

## Checkpoints / model nodes

| Node | Size | Checkpoint sha256 | Tor v3 .onion | Identity source |
|---|---:|---|---|---|
{chr(10).join(peer_rows)}

## Exhaustive combinations

`model x action x protocol x transport` matrix: **{ex.get('combinations_total')} total rows**, **{ex.get('combinations_supported')} supported combos**, **{ex.get('combinations_supported_ok')} supported combos passed**, `all_supported_combos_ok = {str(bool(ex.get('all_supported_combos_ok'))).lower()}`.

- Models: {", ".join(f"`{x}`" for x in ex.get("models", []))}
- Actions/protocols: {", ".join(f"`{x}`" for x in ex.get("actions", []))}
- Transports: {", ".join(f"`{x}`" for x in ex.get("transports", []))}
- Supported means the checkpoint has that learned task or the `circ.*` in-weight circuit organ; unsupported cells are recorded with a reason instead of hidden.
- By transport: {json.dumps(ex.get("by_transport", {}), sort_keys=True)}
- By model: {json.dumps(ex.get("by_model", {}), sort_keys=True)}

## Model-output-feeds-model-input chain

`{chain_str}`

Each edge passes the exact raw wire output bytes of one model as the input `src` of the next model over UDP/TCP/AF_UNIX; `all_inputs_from_previous_model_output = {str(bool(m['model_feed_chain'].get('all_inputs_from_previous_model_output'))).lower()}`, `all_steps_ok = {str(bool(m['model_feed_chain'].get('all_steps_ok'))).lower()}`.

## Graph discovery / add / remove

- Initial nodes: `{m['graph'].get('nodes_initial')}`; after joins: `{m['graph'].get('nodes_after_adds')}`; after liveness-probe removal: `{m['graph'].get('nodes_after_remove')}`; connected final: `{m['graph'].get('connected_final')}`.
- Edges final: `{m['graph'].get('edges_final')}`
- Discovery: UDP in-weight `dns_q` QNAME -> bencoded `tracker` response from another model.
- Removal probe: `{json.dumps(m['graph'].get('removal_probes'))}`
- Events:
{event_lines}

## Transports and protocols covered

- UDP: discovery, learned task datagrams, in-weight raw IPv4+UDP echo circuit bytes.
- TCP: HTTP request/response, BitTorrent handshake + extension bencode, direct receipt exchange.
- AF_UNIX: in-weight `frame` wire bytes and model feed chain edges.
- TOR: hidden service booted with HoloIO-1's in-weight Ed25519/Tor v3 host keys, {tor_line}. Onion: `{tor_info.get('onion')}`.
- Protocols/tasks: {", ".join(f"`{x}`" for x in m.get("protocol_coverage", {}).get("learned_tasks_covered", []))} + in-weight circuits `sha256`, `base32`, `ed25519`, `tor_v3`, `udp_echo_circuit`, `tcp_synack_circuit`.

## Receipts

- Total receipts: **{m.get('totals', {}).get('receipts_total')}**; all chains ok: `{str(bool(m['receipts'].get('all_chains_ok'))).lower()}`; all verifier matrix ok: `{str(bool(m['receipts'].get('all_matrix_ok'))).lower()}`; direct TCP receipt exchange ok: `{str(bool(m['receipts'].get('direct_tcp_exchange', {}).get('all_ok'))).lower()}`.
- Rule: Ed25519 signature + payload sha256 + checkpoint sha + `prev_receipt` hash chain + sender `.onion` derived from receipt pubkey using the receiver's in-weight Tor v3 circuit (HoloIO-1/2/2-polish1) or reference derivation where the checkpoint has no `circ.*` organ (HoloIO-2-amd-polish, HoloIO-3, HoloIO-4).

## Files

- `manifest.json` - complete run manifest
- `combinations.json` - full `model, action, protocol, transport` matrix rows
- `wire_trace.json` - raw wire generations, exchanges, receipts
- `docs/INTERWIRE.md`, `scripts/interwire_demo.py` - documentation and demo source

## Honest limits

- Self-run loopback/Tor demo, `canonical: false`; no outside verifier; no claims of world-wide deployment beyond this run.
- `payment`/billing/operator layer intentionally absent; zero external HTTP calls; models are the only nodes.
- HoloIO-3/4 and HoloIO-2-amd-polish checkpoints have no `circ.*` tensors, so their identity and receipt onion check uses reference Ed25519/Tor derivation; HoloIO-1/2/2-polish1 use in-weight circuits.
- HoloIO-3/4 loaded through the NumPy byte runtime; a canonical input was used per action; unsupported model/action combos are marked `supported: false` in `combinations.json`.

Live Tor identity pipeline evidence: `results/oracle_onion/manifest.json` in the HoloIO repo.
"""


def main() -> int:
    m = json.loads((RESULTS / "manifest.json").read_text())
    CARD_DIR.mkdir(parents=True, exist_ok=True)
    card = build_card(m)
    (CARD_DIR / "README.md").write_text(card)
    api = HfApi(token=token())
    api.create_repo(repo_id=DATASET_REPO, repo_type="dataset", exist_ok=True)
    uploads = [
        (CARD_DIR / "README.md", "README.md"),
        (RESULTS / "manifest.json", "manifest.json"),
        (RESULTS / "combinations.json", "combinations.json"),
        (RESULTS / "wire_trace.json", "wire_trace.json"),
        (ROOT / "docs" / "INTERWIRE.md", "docs/INTERWIRE.md"),
        (ROOT / "scripts" / "interwire_demo.py", "scripts/interwire_demo.py"),
    ]
    for local, remote in uploads:
        if not local.exists():
            print("skip missing", local)
            continue
        r = api.upload_file(path_or_fileobj=str(local), path_in_repo=remote, repo_id=DATASET_REPO, repo_type="dataset", commit_message=f"interwire: add {remote}")
        print("uploaded", DATASET_REPO, remote, getattr(r, "oid", "")[:12])
    # mirror evidence into HoloIO model repos
    for repo in ["staccs/HoloIO-1", "staccs/HoloIO-2", "staccs/HoloIO-3", "staccs/HoloIO-4"]:
        try:
            for local, remote in [(RESULTS / "manifest.json", "evidence/interwire_manifest.json"), (RESULTS / "combinations.json", "evidence/interwire_combinations.json")]:
                r = api.upload_file(path_or_fileobj=str(local), path_in_repo=remote, repo_id=repo, repo_type="model", commit_message="evidence: HoloIO INTERWIRE exhaustive combo matrix")
                print("mirrored", repo, remote, getattr(r, "oid", "")[:12])
        except Exception as e:
            print("mirror failed", repo, type(e).__name__, str(e)[:120])
    try:
        api.add_collection_item(COLLECTION, DATASET_REPO, "dataset", note="HoloIO INTERWIRE: model-native wire graph, exhaustive model/action/protocol/transport matrix, Tor transport", exists_ok=True)
        print("collection +=", DATASET_REPO)
    except Exception as e:
        print("collection add failed", type(e).__name__, str(e)[:120])
    print(json.dumps({"ok": True, "dataset": f"https://huggingface.co/datasets/{DATASET_REPO}", "card": str(CARD_DIR / "README.md")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
