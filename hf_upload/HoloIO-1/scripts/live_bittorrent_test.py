"""Live BitTorrent swarm test: model-generated handshake sent to real peers.

Uses the legal Ubuntu ISO torrent (releases.ubuntu.com). Discovers peers from
UDP/HTTP trackers, fetches a 68-byte handshake from the HOLOIO daemon
(CMD_BT_HS), sends it over real TCP to public peers, and verifies their
68-byte handshake + initial bencoded peer-wire messages.
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import pathlib
import random
import socket
import struct
import sys
import time
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from holoio.client import tcp_request
from holoio.protocol import CMD_BT_HS, CMD_BT_MSG

TORRENT_URL = "https://releases.ubuntu.com/24.04/ubuntu-24.04.5-live-server-amd64.iso.torrent"
TORRENT_PATH = "/tmp/ubuntu-24.04.5-live-server-amd64.iso.torrent"
HOLOIO_HOST = "100.116.59.23"
HOLOIO_PORT = 17401


def bdecode(b: bytes, i: int = 0):
    c = b[i:i + 1]
    if c == b"d":
        i += 1; d = {}
        while b[i:i + 1] != b"e":
            k, i = bdecode(b, i); v, i = bdecode(b, i); d[k] = v
        return d, i + 1
    if c == b"l":
        i += 1; l = []
        while b[i:i + 1] != b"e":
            v, i = bdecode(b, i); l.append(v)
        return l, i + 1
    if c == b"i":
        j = b.index(b"e", i); return int(b[i + 1:j]), j + 1
    j = b.index(b":", i); n = int(b[i:j]); i = j + 1
    return b[i:i + n], i + n


def find_info_span(raw: bytes):
    assert raw[:1] == b"d"
    i = 1
    while raw[i:i + 1] != b"e":
        k, i = bdecode(raw, i)
        start = i
        v, i = bdecode(raw, i)
        if k == b"info":
            return start, i, v
    raise ValueError("no info")


def decode_peers(compact: bytes):
    out = []
    for i in range(0, len(compact) - 5, 6):
        ip = ".".join(str(x) for x in compact[i:i + 4])
        port = int.from_bytes(compact[i + 4:i + 6], "big")
        if 0 < port < 65536 and not ip.startswith("0."):
            out.append((ip, port))
    return out


def http_announce(url: str, info_hash: bytes, peer_id: bytes):
    q = ("info_hash=" + urllib.parse.quote_from_bytes(info_hash) +
         "&peer_id=" + urllib.parse.quote_from_bytes(peer_id) +
         "&port=6881&uploaded=0&downloaded=0&left=2000000000&compact=1&event=started")
    sep = "&" if "?" in url else "?"
    req = urllib.request.Request(url + sep + q, headers={"User-Agent": "Transmission/4.0.5"})
    with urllib.request.urlopen(req, timeout=8) as r:
        raw = r.read()
    d, _ = bdecode(raw, 0)
    peers = []
    if isinstance(d.get(b"peers"), bytes):
        peers = decode_peers(d[b"peers"])
    elif isinstance(d.get(b"peers"), list):
        for p in d[b"peers"]:
            peers.append((p[b"ip"].decode(), int(p[b"port"])))
    return peers, raw[:200].decode("latin1", errors="replace")


def udp_announce(url: str, info_hash: bytes, peer_id: bytes):
    u = urllib.parse.urlparse(url)
    host, port = u.hostname, u.port
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(4.0)
    tx = random.randrange(1, 2**31)
    try:
        s.sendto(struct.pack(">QII", 0x41727101980, 0, tx), (host, port))
        data, _ = s.recvfrom(2048)
        if len(data) < 16:
            return []
        action, rtx, conn_id = struct.unpack(">IIQ", data[:16])
        if action != 0 or rtx != tx:
            return []
        tx2 = random.randrange(1, 2**31)
        pkt = struct.pack(">QII20s20sQQQIIIiH", conn_id, 1, tx2, info_hash, peer_id,
                          0, 2_000_000_000, 0, 2, 0, random.randrange(1, 2**31), -1, 6881)
        s.sendto(pkt, (host, port))
        data, _ = s.recvfrom(4096)
        if len(data) < 20:
            return []
        action, rtx, interval, leechers, seeders = struct.unpack(">IIIII", data[:20])
        if action != 1 or rtx != tx2:
            return []
        return decode_peers(data[20:])
    finally:
        s.close()


def read_exact(sock, n, timeout=4.0):
    sock.settimeout(timeout); buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            break
        buf += chunk
    return buf


def try_peer(addr, handshake_model: bytes, info_hash: bytes):
    ip, port = addr
    rec = {"peer": f"{ip}:{port}"}
    t0 = time.time()
    try:
        s = socket.create_connection((ip, port), timeout=4.0)
        t1 = time.time()
        s.sendall(handshake_model)
        resp = read_exact(s, 68, timeout=4.0)
        rec["connect_ms"] = round((t1 - t0) * 1000, 1)
        rec["handshake_len"] = len(resp)
        if len(resp) == 68 and resp[:20] == b"\x13BitTorrent protocol":
            rec["handshake_ok"] = True
            rec["peer_reserved_hex"] = resp[20:28].hex()
            rec["peer_id_hex"] = resp[48:68].hex()
            rec["infohash_echo_ok"] = resp[28:48] == info_hash
            # send model-generated "interested" wire message (type 2)
            st, interested = tcp_request(HOLOIO_HOST, HOLOIO_PORT, CMD_BT_MSG, b"\x02")
            rec["model_interested_hex"] = interested.hex()
            if st == 0 and interested == b"\x00\x00\x00\x01\x02":
                s.sendall(interested)
            msgs = []
            deadline = time.time() + 3.0
            while time.time() < deadline and len(msgs) < 6:
                hdr = read_exact(s, 4, timeout=1.5)
                if len(hdr) < 4:
                    break
                ln = int.from_bytes(hdr, "big")
                if ln == 0:
                    msgs.append({"len": 0, "type": "keepalive"}); continue
                if ln > 32768:
                    break
                body = read_exact(s, ln, timeout=1.5)
                if len(body) < ln:
                    break
                m = {"len": ln, "type": body[0]}
                if body[0] == 20 and len(body) > 2:
                    m["ext_type"] = body[1]
                    if body[1] == 0:
                        try:
                            ext, _ = bdecode(body[2:], 0)
                            m["ext_keys"] = [k.decode("latin1", errors="replace") if isinstance(k, bytes) else str(k) for k in ext.keys()]
                            m["ext_m"] = {k.decode("latin1", errors="replace") if isinstance(k, bytes) else str(k): v for k, v in ext.get(b"m", {}).items()}
                        except Exception as e:  # noqa: BLE001
                            m["ext_decode_error"] = str(e)
                elif body[0] == 5:
                    m["bitfield_bytes"] = len(body) - 1
                elif body[0] == 0:
                    m["name"] = "choke"
                elif body[0] == 1:
                    m["name"] = "unchoke"
                elif body[0] == 4 and len(body) >= 5:
                    m["have_piece"] = int.from_bytes(body[1:5], "big")
                msgs.append(m)
            rec["messages"] = msgs
        else:
            rec["handshake_ok"] = False
        s.close()
    except Exception as e:  # noqa: BLE001
        rec["error"] = f"{type(e).__name__}: {e}"
    rec["elapsed_ms"] = round((time.time() - t0) * 1000, 1)
    return rec


def run_torrent(url: str, path: str, max_peers: int = 24):
    if not os.path.exists(path) or pathlib.Path(path).stat().st_size < 1000:
        urllib.request.urlretrieve(url, path)
    raw = pathlib.Path(path).read_bytes()
    meta, _ = bdecode(raw, 0)
    info_start, info_end, info_dict = find_info_span(raw)
    info_bytes = raw[info_start:info_end]
    import hashlib
    info_hash = hashlib.sha1(info_bytes).digest()
    trackers = []
    for tier in meta.get(b"announce-list", []):
        for u in tier:
            trackers.append(u.decode())
    if not trackers and b"announce" in meta:
        trackers = [meta[b"announce"].decode()]
    peer_id = b"-HO1000-" + bytes(random.randrange(256) for _ in range(12))
    st, handshake = tcp_request(HOLOIO_HOST, HOLOIO_PORT, CMD_BT_HS, info_hash + peer_id)
    handshake_ok = (st == 0 and len(handshake) == 68 and handshake[:20] == b"\x13BitTorrent protocol"
                    and handshake[28:48] == info_hash and handshake[48:68] == peer_id)
    tracker_results = {}
    peers = set()
    for u in trackers[:8]:
        try:
            if u.startswith("udp://"):
                ps = udp_announce(u, info_hash, peer_id)
            elif u.startswith("http://") or u.startswith("https://"):
                ps, _ = http_announce(u, info_hash, peer_id)
            else:
                continue
            tracker_results[u] = {"peers": len(ps)}
            peers.update(ps)
        except Exception as e:  # noqa: BLE001
            tracker_results[u] = {"error": f"{type(e).__name__}: {e}"}
    # sample peers across trackers (shuffle deterministically)
    plist = sorted(peers)
    random.Random(7).shuffle(plist)
    peer_list = plist[:max_peers]
    results = []
    if peer_list:
        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
            futs = [ex.submit(try_peer, p, handshake, info_hash) for p in peer_list]
            for f in concurrent.futures.as_completed(futs):
                results.append(f.result())
    ok_results = [r for r in results if r.get("handshake_ok")]
    return {
        "torrent": url, "torrent_name": info_dict[b"name"].decode(errors="replace"),
        "info_hash_hex": info_hash.hex(),
        "model_handshake_source": f"daemon {HOLOIO_HOST}:{HOLOIO_PORT} CMD_BT_HS (amd/numpy)",
        "model_handshake_hex": handshake.hex(), "model_handshake_valid": handshake_ok,
        "trackers": tracker_results, "peers_discovered": len(peer_list),
        "peers_tried": len(results), "live_handshakes_ok": len(ok_results),
        "results": sorted(results, key=lambda r: (not r.get("handshake_ok"), r.get("elapsed_ms", 0))),
    }


def main():
    specs = [
        (TORRENT_URL, TORRENT_PATH, 12),
        ("https://webtorrent.io/torrents/sintel.torrent", "/tmp/sintel.torrent", 24),
    ]
    torrents = []
    for url, path, mp in specs:
        try:
            torrents.append(run_torrent(url, path, mp))
        except Exception as e:  # noqa: BLE001
            torrents.append({"torrent": url, "fatal_error": f"{type(e).__name__}: {e}"})
    out = {
        "ts": time.time(), "torrents": torrents,
        "live_handshakes_ok_total": sum(t.get("live_handshakes_ok", 0) for t in torrents),
        "peers_tried_total": sum(t.get("peers_tried", 0) for t in torrents),
        "all_model_handshakes_valid": all(t.get("model_handshake_valid", False) for t in torrents if "fatal_error" not in t),
    }
    outp = ROOT / "results" / "e2e" / "live_bittorrent_swarm.json"
    outp.parent.mkdir(parents=True, exist_ok=True)
    outp.write_text(json.dumps(out, indent=2))
    for t in torrents:
        print("TORRENT", t.get("torrent_name"), "valid_hs", t.get("model_handshake_valid"),
              "trackers", {k.split("//")[-1][:25]: v.get("peers", v.get("error", "")[:25]) for k, v in t.get("trackers", {}).items()},
              "discovered", t.get("peers_discovered"), "tried", t.get("peers_tried"),
              "live_ok", t.get("live_handshakes_ok"), t.get("fatal_error", ""))
        for r in t.get("results", [])[:5]:
            print("  ", r.get("peer"), "ok=", r.get("handshake_ok"), "ms=", r.get("elapsed_ms"),
                  "msgs=", [m.get("name", m.get("type")) for m in r.get("messages", [])][:6], r.get("error", ""))
    print("TOTAL live handshakes:", out["live_handshakes_ok_total"], "->", outp)


if __name__ == "__main__":
    main()
