"""HOLOIO unit + organ + runtime verification suite (run on mac1 with MLX).

Writes machine-readable evidence to results/unit_tests.json and prints a summary.
Reference implementations (hashlib, base64, cryptography, scapy, real tor) are
used ONLY in this test harness, never in the model runtime.
"""
from __future__ import annotations

import ast
import base64
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from holoio.st import load_file, load_metadata
from holoio.circuit_constants import make_circuit_tensors
from holoio.circuits import (
    CircuitBank, sha256, sha512, sha1, sha3_256, base32_encode,
    ed25519_pubkey, ed25519_expand, ed25519_pubkey_from_expanded,
    tor_v3_identity, tor_v3_onion_from_pubkey, internet_checksum,
)
from holoio.wire import (
    ip4_to_bytes, build_ipv4, build_tcp, build_udp, parse_tcp, parse_udp,
    tcp_synack_from_syn, udp_echo_wire, TCP_SYN, TCP_ACK, TCP_PSH,
)
from holoio.framing import wrap_blob, parse_blob, crc32_ieee
from holoio.hologram import HoloCodec, HoloStore, HOLO_DIM, HOLO_SLOTS
from holoio.deltaram import DeltaRAM, update_checkpoint_tensor
from holoio.protocol import *
from holoio.runtime import HoloIO

RESULTS = {}
CKPT = os.environ.get("HOLOIO_CKPT", str(ROOT / "results" / "holoio_phase1_packed.safetensors"))


def section(name, fn):
    t0 = time.time()
    try:
        info = fn() or {}
        RESULTS[name] = {"pass": True, "elapsed_s": round(time.time() - t0, 2), **info}
        print(f"PASS {name} ({RESULTS[name]['elapsed_s']}s)")
    except Exception as e:  # noqa: BLE001
        import traceback
        RESULTS[name] = {"pass": False, "error": f"{type(e).__name__}: {e}", "elapsed_s": round(time.time() - t0, 2)}
        print(f"FAIL {name}: {e}")
        traceback.print_exc()


def ref_tor_hostname(pub: bytes) -> bytes:
    chk = hashlib.sha3_256(b".onion checksum" + pub + b"\x03").digest()[:2]
    return base64.b32encode(pub + chk + b"\x03").lower().rstrip(b"=") + b".onion"


def test_hash_circuits():
    cb = CircuitBank(make_circuit_tensors())
    rng = np.random.default_rng(1)
    lens = [0, 1, 2, 55, 56, 57, 63, 64, 65, 111, 112, 127, 128, 129, 200, 1000]
    n = 0
    for L in lens:
        for _ in range(3):
            msg = rng.integers(0, 256, L, dtype=np.uint8).tobytes()
            assert sha256(cb, msg) == hashlib.sha256(msg).digest(), ("sha256", L)
            assert sha512(cb, msg) == hashlib.sha512(msg).digest(), ("sha512", L)
            assert sha1(cb, msg) == hashlib.sha1(msg).digest(), ("sha1", L)
            assert sha3_256(cb, msg) == hashlib.sha3_256(msg).digest(), ("sha3", L)
            n += 1
    for L in [0, 1, 2, 3, 4, 5, 10, 31, 32, 33, 57, 64, 100]:
        d = rng.integers(0, 256, L, dtype=np.uint8).tobytes()
        assert base32_encode(cb, d) == base64.b32encode(d).lower().rstrip(b"=")
    # RFC 1071 vectors
    assert internet_checksum(bytes.fromhex("0001f203f4f5f6f7")) == 0x220D
    assert internet_checksum(bytes.fromhex("450000730000400040110000c0a80001c0a800c7")) == 0xB861
    return {"hash_vectors": n, "base32_lengths": 13, "checksum_vectors": 2}


def test_tor_circuits():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    cb = CircuitBank(make_circuit_tensors())
    rng = np.random.default_rng(2)
    for _ in range(20):
        seed = rng.integers(0, 256, 32, dtype=np.uint8).tobytes()
        ref_pub = Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        got = ed25519_pubkey(cb, seed)
        assert got == ref_pub
        ident = tor_v3_identity(cb, seed)
        assert ident["hostname"] == ref_tor_hostname(ref_pub)
        assert ident["pubkey"] == ref_pub
        assert ed25519_pubkey_from_expanded(cb, ed25519_expand(cb, seed)) == ref_pub
        assert tor_v3_onion_from_pubkey(cb, ref_pub) == ident["hostname"]
        # tor file format: 64-byte header + expanded/public key
        assert ident["secret_file"][:32] == b"== ed25519v1-secret: type0 ==\x00\x00\x00"
        assert ident["public_file"][:32] == b"== ed25519v1-public: type0 ==\x00\x00\x00"
    # Real tor accepts circuit-generated v3 hidden-service key files
    seed = bytes.fromhex("00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff")
    ident = tor_v3_identity(cb, seed)
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="holoio_hs_"))
    hsdir = tmp / "hs"; hsdir.mkdir(mode=0o700); os.chmod(hsdir, 0o700)
    (hsdir / "hs_ed25519_secret_key").write_bytes(ident["secret_file"]); os.chmod(hsdir / "hs_ed25519_secret_key", 0o600)
    (hsdir / "hs_ed25519_public_key").write_bytes(ident["public_file"]); os.chmod(hsdir / "hs_ed25519_public_key", 0o600)
    rc = tmp / "torrc"
    rc.write_text(f"SocksPort 0\nDisableNetwork 1\nDataDirectory {tmp/'data'}\nHiddenServiceDir {hsdir}\nHiddenServicePort 80 127.0.0.1:17401\nLog notice stdout\n")
    tor_bin = shutil.which("tor")
    if tor_bin is None:
        return {"tor_bin": None, "note": "tor not installed; skipped real tor validation"}
    p = subprocess.Popen([tor_bin, "-f", str(rc)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    deadline = time.time() + 8
    ok = False
    while time.time() < deadline:
        if (hsdir / "hostname").exists():
            ok = (hsdir / "hostname").read_text().strip().encode() == ident["hostname"]
            break
        time.sleep(0.25)
    p.terminate()
    try:
        out, _ = p.communicate(timeout=4)
    except Exception:
        p.kill(); out, _ = p.communicate()
    assert ok, f"tor hostname mismatch; out={out[-800:]}"
    return {"tor_bin": tor_bin, "circuit_hostname": ident["hostname"].decode(),
            "tor_written_hostname": (hsdir / "hostname").read_text().strip(), "accepted_by_tor": True}


def test_framing_modalities():
    assets = sorted((ROOT / "assets").glob("*"))
    assert len(assets) >= 5
    res = {}
    for p in assets:
        raw = p.read_bytes()
        kind = {"txt": 1, "png": 2, "wav": 3, "mp4": 4}.get(p.suffix[1:], 0)
        blob = wrap_blob(kind, raw)
        k2, raw2 = parse_blob(blob)
        assert k2 == kind and raw2 == raw
        bad = bytearray(blob); bad[-1] ^= 0xFF
        try:
            parse_blob(bytes(bad)); raise AssertionError("crc not checked")
        except ValueError:
            pass
        res[p.name] = {"bytes": len(raw), "blob_bytes": len(blob), "kind": kind,
                       "sha256_prefix": sha256(CircuitBank(make_circuit_tensors()), raw).hex()[:16]}
    return {"modalities_roundtrip_exact": res}


def test_wire_scapy():
    from scapy.all import IP, TCP, UDP, raw as scapy_raw
    cb = CircuitBank(make_circuit_tensors())
    rng = np.random.default_rng(3)
    n = 0
    for _ in range(15):
        src = bytes(int(x) for x in rng.integers(1, 255, 4)); dst = bytes(int(x) for x in rng.integers(1, 255, 4))
        if src == dst: dst = bytes([dst[0] ^ 1]) + dst[1:]
        sport = int(rng.integers(1024, 65000)); dport = int(rng.integers(1, 65000))
        seq = int(rng.integers(0, 2**32))
        payload = rng.integers(0, 256, int(rng.integers(0, 40)), dtype=np.uint8).tobytes()
        # build raw SYN packet
        seg = build_tcp(src, dst, sport, dport, seq, 0, TCP_SYN, 64240)
        syn = build_ipv4(src, dst, 6, seg, ident=int(rng.integers(0, 65535)))
        # scapy parses and validates checksums
        p = IP(syn)
        assert p[TCP].flags == "S" and p[TCP].seq == seq and p[TCP].sport == sport and p[TCP].dport == dport
        p_copy = IP(syn)
        del p_copy.chksum; del p_copy[TCP].chksum
        assert bytes(p_copy) == syn, "scapy checksum re-serialization mismatch for SYN"
        # model circuit SYN-ACK
        isn = int.from_bytes(sha256(cb, syn)[:4], "big")
        synack = tcp_synack_from_syn(syn, isn, window=65535)
        a = IP(synack)
        assert a.src == p.dst and a.dst == p.src and a[TCP].flags == "SA"
        assert a[TCP].sport == dport and a[TCP].dport == sport
        assert a[TCP].seq == isn and a[TCP].ack == ((seq + 1) % 2**32)
        a_copy = IP(synack); del a_copy.chksum; del a_copy[TCP].chksum
        assert bytes(a_copy) == synack, "scapy checksum re-serialization mismatch for SYN-ACK"
        # UDP wire + echo
        dg = build_udp(src, dst, sport, dport, payload or b"x")
        u = IP(dg)
        assert bytes(u[UDP].payload) == (payload or b"x") and u[UDP].sport == sport and u[UDP].dport == dport
        u_copy = IP(dg); del u_copy.chksum; del u_copy[UDP].chksum
        assert bytes(u_copy) == dg, "scapy checksum mismatch for UDP"
        ech = udp_echo_wire(dg)
        e = IP(ech)
        assert e.src == u.dst and e.dst == u.src and e[UDP].sport == dport and e[UDP].dport == sport
        assert bytes(e[UDP].payload) == bytes(u[UDP].payload)
        e_copy = IP(ech); del e_copy.chksum; del e_copy[UDP].chksum
        assert bytes(e_copy) == ech, "scapy checksum mismatch for UDP echo"
        n += 1
    return {"scapy_verified_packets": n * 2, "scapy_version": __import__("scapy").__version__}


def test_hologram():
    tensors = load_file(CKPT)
    codec = HoloCodec(tensors)
    assert codec.dim == HOLO_DIM and codec.slots == HOLO_SLOTS
    rng = np.random.default_rng(4)
    # exact round-trip across payload sizes
    exact = {}
    for L in [1, 8, 16, 32, 48, 64]:
        ok = 0; N = 40
        for _ in range(N):
            d = rng.integers(0, 256, L, dtype=np.uint8).tobytes()
            rec, sc, H = codec.roundtrip(d)
            ok += (rec == d)
        exact[str(L)] = f"{ok}/{N}"
        assert ok == N, f"exact hologram failed at L={L}"
    # dimensional capacity curve with fresh random slot keys (same FHRR math, D=2048)
    cap = {}
    for L in [32, 64, 96, 128, 192]:
        ok = 0; N = 50
        for _ in range(N):
            r2 = np.random.default_rng(1000 + L * 100 + _)
            B = np.exp(2j * np.pi * r2.random((256, HOLO_DIM))).astype(np.complex64)
            P = np.exp(2j * np.pi * r2.random((L, HOLO_DIM))).astype(np.complex64)
            d = rng.integers(0, 256, L, dtype=np.uint8)
            H = np.zeros(HOLO_DIM, dtype=np.complex64)
            for i, b in enumerate(d):
                H += P[i] * B[b]
            rec = []
            for i in range(L):
                v = H * np.conj(P[i])
                rec.append(int(np.argmax((np.conj(v) @ B.T).real)))
            ok += (np.array(rec) == d).all()
        cap[str(L)] = round(ok / N, 3)
    assert cap["64"] >= 0.95
    # graceful degradation under slot damage (20 payloads; report BOTH byte accuracy and cosine)
    payloads = [rng.integers(0, 256, 64, dtype=np.uint8).tobytes() for _ in range(20)]
    Hs = [codec.encode_exact(p) for p in payloads]
    damage = {}; damage_cos = {}
    for frac in [0.0, 0.1, 0.2, 0.4, 0.6, 0.8, 0.9]:
        accs = []; coss = []
        for p, H in zip(payloads, Hs):
            mask = np.ones(codec.dim, dtype=np.float32)
            idx = rng.choice(codec.dim, int(codec.dim * frac), replace=False); mask[idx] = 0
            Hd = (H * mask).astype(np.complex64)
            rec, _ = codec.decode_exact(Hd, len(p))
            accs.append(sum(a == b for a, b in zip(rec, p)) / len(p))
            coss.append(codec.cosine(Hd, H))
        damage[str(frac)] = round(float(np.mean(accs)), 4)
        damage_cos[str(frac)] = round(float(np.mean(coss)), 4)
    assert damage["0.0"] == 1.0 and damage["0.6"] >= 0.95 and damage["0.8"] >= 0.70
    # cross-modal associative store on real text/image/audio/video/binary bytes
    objs = {}
    for name in ["text.txt", "frame.png", "tone.wav", "clip.mp4", "random.bin"]:
        objs[name] = (ROOT / "assets" / name).read_bytes()
    objs["text2.txt"] = objs["text.txt"].replace(b"fox", b"cat") + b"extra line\n"
    objs["bin2.bin"] = objs["random.bin"][::-1]
    store = HoloStore(codec)
    for k, v in objs.items():
        store.add(k, v)
    exact_ret = {}
    for k, v in objs.items():
        q, s = store.query(v)
        exact_ret[k] = {"retrieved": q, "cosine": round(s, 4)}
        assert q == k and s > 0.99
    # truncated probes (first half bytes) retrieve the parent object for unique objects
    trunc = {}
    for k in ["frame.png", "tone.wav", "clip.mp4", "random.bin", "bin2.bin"]:
        v = objs[k]
        q, s = store.query(v[:len(v) // 2])
        trunc[k] = {"probe": "first_half_bytes", "retrieved": q, "cosine": round(s, 4)}
        assert q == k, f"truncated probe failed for {k}: got {q}"
    # 25% byte-flip probe
    flip = {}
    for k in ["text.txt", "frame.png", "tone.wav", "clip.mp4", "random.bin"]:
        vv = bytearray(objs[k])
        for i in range(0, len(vv), 4):
            vv[i] ^= 0xFF
        q, s = store.query(bytes(vv))
        flip[k] = {"retrieved": q, "cosine": round(s, 4)}
        assert q == k, f"flipped probe failed for {k}: got {q}"
    return {"exact_roundtrip": exact, "capacity_curve_synthetic_fresh_keys_50_trials": cap,
            "damage_byte_accuracy_mean_20_payloads": damage,
            "damage_cosine_mean_20_payloads": damage_cos,
            "store_exact": exact_ret, "store_half_probe": trunc, "store_25pct_flip": flip}


def test_deltaram():
    ram = DeltaRAM(slots=64, width=32)
    rng = np.random.default_rng(5)
    vals = {}
    for k in range(0, 64, 2):
        v = rng.integers(0, 256, 32, dtype=np.uint8).tobytes()
        vals[k] = v
        prev = ram.write(k, v)
        assert prev == b"\x00" * 32
    for k, v in vals.items():
        assert ram.read(k) == v
    # exact row overwrite: one-hot delta rule leaves neighbors untouched
    nv = b"OVERWRITTEN-" + bytes(range(20))
    prev = ram.write(4, nv)
    assert prev == vals[4]
    assert ram.read(4) == nv
    for k, v in vals.items():
        assert ram.read(k) == (nv if k == 4 else v)
    # one-hot read really is q^T M
    q = np.zeros(64, dtype=np.float32); q[4] = 1.0
    np.testing.assert_allclose(q @ ram.M, np.frombuffer(nv, dtype=np.uint8).astype(np.float32))
    # causal ablation: zero rows -> missing values
    ram.M[:] = 0
    assert ram.read(4) == b"\x00" * 32
    # persistent checkpoint roundtrip using a temp copy
    tmp = pathlib.Path(tempfile.mkdtemp()) / "ckpt.safetensors"
    shutil.copy(CKPT, tmp)
    rt = HoloIO(str(tmp), persist_path=str(tmp))
    key = 1234 % rt.ram.slots
    val = b"persisted-across-reload-000001"
    rt.handle(CMD_MEM_WP, key.to_bytes(2, "big") + val)
    rt2 = HoloIO(str(tmp), persist_path=str(tmp))
    got = rt2.handle(CMD_MEM_RP, key.to_bytes(2, "big"))
    assert got[:len(val)] == val
    # temporary write does not survive reload
    key2 = (key + 1) % rt2.ram.slots
    rt2.handle(CMD_MEM_W, key2.to_bytes(2, "big") + b"temporary-only-value-000000000")
    rt3 = HoloIO(str(tmp), persist_path=str(tmp))
    assert rt3.handle(CMD_MEM_RP, key2.to_bytes(2, "big")) == b"\x00" * rt3.ram.width
    return {"slots_exercised": 32, "overwrite_isolated": True, "delta_rule_read_qTM": True,
            "persistent_survives_reload": True, "temporary_does_not_survive_reload": True}


def test_runtime_commands():
    rt = HoloIO(CKPT)
    rng = np.random.default_rng(6)
    out = {}
    # learned tasks over random held-out draws
    for cmd, gen, check, N in [
        (CMD_ECHO, lambda: rng.integers(0, 256, 24, dtype=np.uint8).tobytes(), lambda p, r: r == p, 40),
        (CMD_FRAME, lambda: rng.integers(0, 256, int(rng.integers(1, 33)), dtype=np.uint8).tobytes(), lambda p, r: r == bytes([len(p)]) + p, 40),
        (CMD_BT_HS, lambda: rng.integers(0, 256, 40, dtype=np.uint8).tobytes(), lambda p, r: r == b"\x13BitTorrent protocol" + b"\x00" * 8 + p, 40),
        (CMD_TRACKER, lambda: rng.integers(0, 256, 6, dtype=np.uint8).tobytes(), lambda p, r: r == b"d8:intervali1800e5:peers6:" + p + b"e", 40),
    ]:
        ok = 0
        for _ in range(N):
            p = gen(); r = rt.handle(cmd, p)
            ok += check(p, r)
        out[CMD_NAMES[cmd]] = f"{ok}/{N}"
        assert ok == N, f"{CMD_NAMES[cmd]} {ok}/{N}"
    # bt_msg all types
    ok = 0; N = 0
    for t in range(9):
        argn = {0: 0, 1: 0, 2: 0, 3: 0, 4: 4, 5: 8, 6: 12, 7: 16, 8: 12}[t]
        for _ in range(5):
            args = rng.integers(0, 256, argn, dtype=np.uint8).tobytes()
            r = rt.handle(CMD_BT_MSG, bytes([t]) + args)
            want = (1 + argn).to_bytes(4, "big") + bytes([t]) + args
            ok += (r == want); N += 1
    out["bt_msg"] = f"{ok}/{N}"
    assert ok == N
    # in-context temporary recall (attention) task
    ok = 0; N = 40
    for _ in range(N):
        k1 = int(rng.integers(0, 256)); k2 = (k1 + int(rng.integers(1, 256))) % 256
        v1 = rng.integers(0, 256, 4, dtype=np.uint8).tobytes(); v2 = rng.integers(0, 256, 4, dtype=np.uint8).tobytes()
        q = k1 if rng.integers(0, 2) == 0 else k2
        r = rt.handle(CMD_CTX, bytes([k1]) + v1 + bytes([k2]) + v2 + bytes([q]))
        ok += (r == (v1 if q == k1 else v2))
    out["ctx"] = f"{ok}/{N}"
    assert ok >= N - 1
    # raw wire SYN -> SYN-ACK through runtime
    from scapy.all import IP, UDP, TCP
    ok = 0
    for _ in range(10):
        src_ip = "192.168.2.25"; dst_ip = "192.168.2.41"
        src = ip4_to_bytes(src_ip); dst = ip4_to_bytes(dst_ip)
        seq = int(rng.integers(0, 2**32)); sp = int(rng.integers(1024, 60000)); dp = 80
        seg = build_tcp(src, dst, sp, dp, seq, 0, TCP_SYN, 64240)
        syn = build_ipv4(src, dst, 6, seg)
        ans = rt.handle(CMD_TCP_SYNACK, syn)
        a = IP(ans)
        ok += (a[TCP].flags == "SA" and a[TCP].ack == seq + 1 and a.src == dst_ip and a.dst == src_ip and len(ans) == 40)
    out["tcp_synack_scapy"] = f"{ok}/10"
    assert ok == 10
    ok = 0
    for _ in range(10):
        p = rng.integers(0, 256, int(rng.integers(1, 200)), dtype=np.uint8).tobytes()
        dg = build_udp(ip4_to_bytes("192.168.2.41"), ip4_to_bytes("192.168.2.25"), 17400, 50000 + int(rng.integers(0, 100)), p)
        ans = rt.handle(CMD_UDP_ECHO, dg)
        u = IP(ans)
        ok += (bytes(u[UDP].payload) == p)
    out["udp_echo_scapy"] = f"{ok}/10"
    assert ok == 10
    # onion through runtime + reference cryptography
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    seed = rng.integers(0, 256, 32, dtype=np.uint8).tobytes()
    res = rt.handle(CMD_ONION, seed)
    host, rest = res.split(b"\x00", 1)
    ref_pub = Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    assert host == ref_tor_hostname(ref_pub)
    assert rest[:32] == ref_pub and len(rest) == 96
    assert rt.handle(CMD_ONION_PUB, ref_pub) == host
    assert host.endswith(b".onion") and len(host) == 62
    out["onion_matches_reference"] = True
    # hologram roundtrip command
    ok = 0
    for L in [1, 16, 32, 48, 64]:
        for _ in range(4):
            d = rng.integers(0, 256, L, dtype=np.uint8).tobytes()
            r = rt.handle(CMD_HOLO_RT, d)
            ok += (r[:-4] == d)
    out["holo_rt"] = f"{ok}/20"
    assert ok == 20
    # cross-backend parity (MLX vs NumPy)
    np_rt = HoloIO(CKPT, backend="numpy")
    parity = 0; pn = 0
    for cmd, pl in [
        (CMD_ECHO, b"cross backend parity \x00\xff!"),
        (CMD_FRAME, b"abc123"),
        (CMD_BT_HS, bytes(range(40))),
        (CMD_BT_MSG, b"\x07" + bytes(range(16))),
        (CMD_TRACKER, bytes([1, 2, 3, 4, 0x1a, 0xe1])),
        (CMD_CTX, bytes([0xaa, 1, 2, 3, 4, 0xbb, 5, 6, 7, 8, 0xaa])),
        (CMD_TCP_SYNACK, build_ipv4(ip4_to_bytes("192.168.2.41"), ip4_to_bytes("192.168.2.25"), 6,
                                    build_tcp(ip4_to_bytes("192.168.2.41"), ip4_to_bytes("192.168.2.25"), 40000, 17401, 777, 0, TCP_SYN, 65535))),
        (CMD_ONION, seed),
    ]:
        a = rt.handle(cmd, pl); b = np_rt.handle(cmd, pl)
        parity += int(a == b); pn += 1
    out["backend_parity_mlx_vs_numpy"] = f"{parity}/{pn}"
    assert parity == pn
    return out


def test_hygiene():
    inference_modules = [
        "circuits.py", "circuit_constants.py", "wire.py", "framing.py", "hologram.py",
        "deltaram.py", "model.py", "model_np.py", "runtime.py", "st.py", "protocol.py", "vocab.py",
    ]
    forbidden = {
        "hashlib", "hmac", "base64", "ipaddress", "scapy", "cryptography", "nacl",
        "zlib", "binascii", "ssl", "http", "urllib", "requests", "socket",
    }
    found = {}
    for fn in inference_modules:
        tree = ast.parse((ROOT / "holoio" / fn).read_text())
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names: imports.add(a.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split(".")[0])
        bad = sorted(imports & forbidden)
        if bad:
            found[fn] = bad
        assert not bad, f"forbidden imports in {fn}: {bad}"
    return {"inference_modules_scanned": len(inference_modules), "forbidden_imports_found": found,
            "expected_allowed": {"daemon.py": ["socket"], "client.py": ["socket"]}}


def main():
    section("hash_circuits", test_hash_circuits)
    section("tor_circuits_and_real_tor", test_tor_circuits)
    section("framing_modalities", test_framing_modalities)
    section("wire_scapy", test_wire_scapy)
    section("hologram", test_hologram)
    section("deltaram", test_deltaram)
    section("runtime_commands", test_runtime_commands)
    section("hygiene", test_hygiene)
    passed = sum(1 for v in RESULTS.values() if v["pass"])
    summary = {"checkpoint": CKPT, "passed": passed, "total": len(RESULTS), "sections": RESULTS}
    outp = ROOT / "results" / "unit_tests.json"
    outp.write_text(json.dumps(summary, indent=2))
    print(f"\nSUMMARY {passed}/{len(RESULTS)} sections passed -> {outp}")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
