#!/usr/bin/env python3
"""Build sharded bit-torrent release mirror on a node (lt-1).

- Downloads every asset of the GitHub release tag.
- Stores originals under /var/www/holoio-downloads/files.
- Splits files > 16 MiB into 16 MiB shards with SHA-256 manifests under shards/<name>/
  and single-shard manifests for smaller files (all artifacts get a shard manifest).
- Builds single-file .torrent (GitHub web seed) and sharded multi-file .torrent per artifact.
- Writes downloads_manifest.json with infohash, magnet links, torrent paths, shard manifests.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone

ROOT = pathlib.Path("/var/www/holoio-downloads")
FILES = ROOT / "files"
SHARDS = ROOT / "shards"
TORRENTS = ROOT / "torrents"
MANIFESTS = ROOT / "manifests"
RELEASE_TAG = sys.argv[1] if len(sys.argv) > 1 else "holoio-ladder-20261217"
REPO = "staccDOTsol/holoio"
RELEASE_URL = f"https://github.com/{REPO}/releases/tag/{RELEASE_TAG}"
DOWNLOAD_BASE = f"https://github.com/{REPO}/releases/download/{RELEASE_TAG}"
SHARD_SIZE = 16 * 1024 * 1024
TRACKERS = [
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.tracker.cl:1337/announce",
    "udp://tracker.openbittorrent.com:6969/announce",
    "https://tracker.openwebtorrent.com/announce",
]


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def bdecode(data: bytes):
    def parse(i):
        c = data[i:i + 1]
        if c == b"i":
            j = data.index(b"e", i + 1)
            return int(data[i + 1:j]), j + 1
        if c == b"l":
            i += 1
            out = []
            while data[i:i + 1] != b"e":
                v, i = parse(i)
                out.append(v)
            return out, i + 1
        if c == b"d":
            i += 1
            out = {}
            while data[i:i + 1] != b"e":
                k, i = parse(i)
                v, i = parse(i)
                out[k] = v
            return out, i + 1
        j = data.index(b":", i)
        n = int(data[i:j])
        s = data[j + 1:j + 1 + n]
        return s, j + 1 + n
    v, _ = parse(0)
    return v


def torrent_info_hash(data: bytes) -> str:
    # find raw bencoded value of top-level key b'info'
    def skip(i):
        c = data[i:i + 1]
        if c == b"i":
            return data.index(b"e", i + 1) + 1
        if c == b"l":
            i += 1
            while data[i:i + 1] != b"e":
                i = skip(i)
            return i + 1
        if c == b"d":
            i += 1
            while data[i:i + 1] != b"e":
                i = skip(i)
                i = skip(i)
            return i + 1
        j = data.index(b":", i)
        n = int(data[i:j])
        return j + 1 + n

    assert data[0:1] == b"d"
    i = 1
    while data[i:i + 1] != b"e":
        kstart = i
        k = skip(i)
        key = bdecode(data[kstart:k])[0] if False else None
        # parse key properly
        j = data.index(b":", kstart)
        n = int(data[kstart:j])
        key = data[j + 1:j + 1 + n]
        vstart = k
        vend = skip(vstart)
        if key == b"info":
            return hashlib.sha1(data[vstart:vend]).hexdigest()
        i = vend
    raise RuntimeError("no info dict")


def urllib_quote(s: str) -> str:
    from urllib.parse import quote
    return quote(s, safe="")


def magnet_for(name: str, infohash: str, webseed: str | None = None) -> str:
    parts = [f"xt=urn:btih:{infohash}", f"dn={urllib_quote(name)}"]
    for tr in TRACKERS:
        parts.append(f"tr={urllib_quote(tr)}")
    if webseed:
        parts.append(f"ws={urllib_quote(webseed)}")
    return "magnet:?" + "&".join(parts)


def make_torrent(target: pathlib.Path, out: pathlib.Path, webseed: str | None = None, piece_pow2: int = 18):
    if out.exists():
        out.unlink()
    cmd = ["mktorrent", "-l", str(piece_pow2)]
    for tr in TRACKERS:
        cmd += ["-a", tr]
    if webseed:
        cmd += ["-w", webseed]
    cmd += ["-o", str(out), str(target)]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    data = out.read_bytes()
    ih = torrent_info_hash(data)
    size = out.stat().st_size
    return {"path": out, "infohash": ih, "size": size, "magnet": magnet_for(target.name, ih, webseed), "name": target.name}


def fetch_release_assets() -> list[dict]:
    url = f"https://api.github.com/repos/{REPO}/releases/tags/{RELEASE_TAG}"
    req = urllib.request.Request(url, headers={"User-Agent": "holoio-torrent-release/1", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        j = json.load(r)
    return j.get("assets") or []


def download(url: str, dst: pathlib.Path):
    if dst.exists() and dst.stat().st_size > 0:
        return
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 holoio-torrent-release/1"})
    with urllib.request.urlopen(req, timeout=180) as r, open(tmp, "wb") as f:
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)
    os.replace(tmp, dst)


def main() -> int:
    for d in (FILES, SHARDS, TORRENTS, MANIFESTS):
        d.mkdir(parents=True, exist_ok=True)
    assets = fetch_release_assets()
    names = [a["name"] for a in assets]
    print(json.dumps({"phase": "assets", "count": len(names)}), flush=True)
    for a in assets:
        dst = FILES / a["name"]
        download(a["browser_download_url"], dst)
        print(json.dumps({"phase": "downloaded", "name": a["name"], "size": dst.stat().st_size}), flush=True)

    artifacts = []
    for idx, a in enumerate(assets):
        name = a["name"]
        src = FILES / name
        size = src.stat().st_size
        sha = sha256_file(src)
        gh_url = a["browser_download_url"]
        # shards
        sdir = SHARDS / name
        if sdir.exists():
            shutil.rmtree(sdir)
        sdir.mkdir(parents=True)
        parts = []
        if size <= SHARD_SIZE:
            part_names = [name + ".part-000"]
            shutil.copyfile(src, sdir / part_names[0])
        else:
            part_names = []
            with open(src, "rb") as f:
                part_i = 0
                while True:
                    chunk = f.read(SHARD_SIZE)
                    if not chunk:
                        break
                    pn = f"{name}.part-{part_i:03d}"
                    (sdir / pn).write_bytes(chunk)
                    part_names.append(pn)
                    part_i += 1
        for pn in part_names:
            p = sdir / pn
            parts.append({"name": pn, "size": p.stat().st_size, "sha256": sha256_file(p)})
        manifest = {
            "schema": "holoio/shard-manifest/1", "name": name, "size": size, "sha256": sha,
            "shard_size": SHARD_SIZE, "part_count": len(parts), "parts": parts,
            "reassemble": f"cat {' '.join(p['name'] for p in parts)} > {name}",
            "verify": f"sha256sum {name}  # expected {sha}",
            "torrent": f"{name}.shards.torrent",
        }
        (MANIFESTS / (name + ".shards.json")).write_text(json.dumps(manifest, indent=2) + "\n")
        shutil.copyfile(MANIFESTS / (name + ".shards.json"), sdir / "manifest.json")
        # single-file torrent
        single = make_torrent(src, TORRENTS / (name + ".torrent"), webseed=gh_url, piece_pow2=18 if size > 4 * 1024 * 1024 else 16)
        # sharded multi-file torrent
        shard_t = make_torrent(sdir, TORRENTS / (name + ".shards.torrent"), webseed=None, piece_pow2=18 if size > 4 * 1024 * 1024 else 16)
        artifacts.append({
            "name": name, "size": size, "sha256": sha, "github_url": gh_url,
            "torrent_file": single["path"].name, "torrent_url": f"{DOWNLOAD_BASE}/{single['path'].name}",
            "torrent_infohash": single["infohash"], "magnet": single["magnet"],
            "shards": {
                "count": len(parts), "shard_size": SHARD_SIZE,
                "manifest_path": f"manifests/{name}.shards.json", "manifest_url": f"{DOWNLOAD_BASE}/{name}.shards.json",
                "torrent_file": shard_t["path"].name, "torrent_url": f"{DOWNLOAD_BASE}/{shard_t['path'].name}",
                "torrent_infohash": shard_t["infohash"], "magnet": shard_t["magnet"],
                "onion_manifest": f"http://<onion>/shards/{name}/manifest.json",
            },
        })
        print(json.dumps({"phase": "sharded", "i": idx + 1, "n": len(assets), "name": name, "parts": len(parts), "infohash": single["infohash"]}), flush=True)

    # checksum file
    (ROOT / "SHA256SUMS").write_text("".join(f"{a['sha256']}  files/{a['name']}\n" for a in artifacts))
    out = {
        "schema": "holoio/downloads/1", "release_tag": RELEASE_TAG, "release_url": RELEASE_URL,
        "generated_unix": int(time.time()), "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "shard_size": SHARD_SIZE, "trackers": TRACKERS, "onion_base": "",
        "torrent_first_policy": "torrent and tor links are primary; GitHub release is fallback",
        "artifacts": artifacts,
    }
    (ROOT / "downloads_manifest.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps({"phase": "done", "artifacts": len(artifacts)}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
