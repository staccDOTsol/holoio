"""HOLOIO network daemon: raw bytes in over TCP/UDP -> model -> raw bytes out.

The daemon is transport only (sockets + framing). All protocol logic and
memory/crypto circuits live inside HoloIO (weights in model.safetensors).

Request framing:
  UDP: b"HIO1" + cmd(1) + payload
  TCP: b"HIO1" + cmd(1) + len(4 BE) + payload   (multiple requests per conn)
Response framing:
  UDP: b"HIO1" + status(1) + body               (status 0=ok, 1=error text)
  TCP: b"HIO1" + status(1) + len(4 BE) + body
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import struct
import threading
import time

from .protocol import MAGIC, CMD_NAMES, CMD_INFO
from .circuits import sha256
from .runtime import HoloIO


class HoloDaemon:
    def __init__(self, rt: HoloIO, name: str, udp_port: int = 17400, tcp_port: int = 17401, log_path: str | None = None):
        self.rt = rt
        self.name = name
        self.udp_port = udp_port
        self.tcp_port = tcp_port
        self.log_path = log_path
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        if log_path:
            os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
            self.logf = open(log_path, "a")
        else:
            self.logf = None
        self.log_lock = threading.Lock()

    def _hash(self, data: bytes) -> bytes:
        """Hash bytes for request logs; works on learned-only checkpoints."""
        if self.rt.cb is not None:
            return sha256(self.rt.cb, data)
        return hashlib.sha256(data).digest()

    def _log(self, rec: dict):
        if not self.logf:
            return
        with self.log_lock:
            self.logf.write(json.dumps(rec) + "\n")
            self.logf.flush()

    def process(self, cmd: int, payload: bytes):
        t0 = time.time()
        try:
            with self.lock:
                out = self.rt.handle(cmd, payload)
            status = 0
            err = None
        except Exception as e:  # noqa: BLE001 - daemon reports error bytes
            out = f"error: {type(e).__name__}: {e}".encode()
            status = 1
            err = str(e)
        ms = round((time.time() - t0) * 1000.0, 2)
        return status, out, ms, err

    def serve_udp(self, host="0.0.0.0"):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((host, self.udp_port))
        s.settimeout(0.5)
        print(f"[{self.name}] UDP listening {host}:{self.udp_port}", flush=True)
        while not self.stop_event.is_set():
            try:
                data, peer = s.recvfrom(65535)
            except socket.timeout:
                continue
            if len(data) < 5 or data[:4] != MAGIC:
                continue
            cmd = data[4]
            payload = data[5:]
            status, out, ms, err = self.process(cmd, payload)
            resp = MAGIC + bytes([status]) + out
            if len(resp) > 65000:
                resp = MAGIC + b"\x01" + b"error: response too large for udp"
                status = 1
            s.sendto(resp, peer)
            self._log({
                "ts": time.time(), "node": self.name, "proto": "udp", "peer": f"{peer[0]}:{peer[1]}",
                "cmd": CMD_NAMES.get(cmd, hex(cmd)), "in_len": len(payload),
                "in_sha": self._hash(payload).hex()[:16],
                "out_len": len(out), "out_sha": self._hash(out).hex()[:16],
                "status": status, "ms": ms, "err": err,
            })

    def _handle_tcp_conn(self, conn, peer):
        conn.settimeout(20.0)
        try:
            buf = b""
            first_read = True
            while not self.stop_event.is_set():
                # header: MAGIC(4) + cmd(1) + len(4 BE) = 9 bytes
                while len(buf) < 9:
                    chunk = conn.recv(65536)
                    if not chunk:
                        return
                    buf += chunk
                    if first_read and (buf.startswith(b"GET ") or buf.startswith(b"HEAD ") or buf.startswith(b"POST ")):
                        # Minimal HTTP greeting so a Tor v3 hidden service can be fetched with curl
                        if b"\r\n\r\n" not in buf and len(buf) < 8192:
                            try:
                                buf += conn.recv(4096)
                            except Exception:
                                pass
                        info = json.loads(self.rt.handle(CMD_INFO, b""))
                        body = json.dumps({"holoio": "onion-http-greeting", "node": info,
                                           "message": "bits n bytes over tor v3"}).encode()
                        resp = (b"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n"
                                b"Content-Length: " + str(len(body)).encode() +
                                b"\r\nConnection: close\r\n\r\n" + body)
                        conn.sendall(resp)
                        self._log({
                            "ts": time.time(), "node": self.name, "proto": "tcp-http", "peer": f"{peer[0]}:{peer[1]}",
                            "cmd": "http_greeting", "in_len": len(buf), "in_sha": self._hash(buf).hex()[:16],
                            "out_len": len(resp), "out_sha": self._hash(resp).hex()[:16],
                            "status": 0, "ms": 0.0, "err": None,
                        })
                        return
                first_read = False
                if buf[:4] != MAGIC:
                    return
                cmd = buf[4]
                ln = int.from_bytes(buf[5:9], "big")
                total = 9 + ln
                while len(buf) < total:
                    chunk = conn.recv(65536)
                    if not chunk:
                        return
                    buf += chunk
                payload = buf[9:total]
                buf = buf[total:]
                status, out, ms, err = self.process(cmd, payload)
                resp = MAGIC + bytes([status]) + len(out).to_bytes(4, "big") + out
                conn.sendall(resp)
                self._log({
                    "ts": time.time(), "node": self.name, "proto": "tcp", "peer": f"{peer[0]}:{peer[1]}",
                    "cmd": CMD_NAMES.get(cmd, hex(cmd)), "in_len": len(payload),
                    "in_sha": self._hash(payload).hex()[:16],
                    "out_len": len(out), "out_sha": self._hash(out).hex()[:16],
                    "status": status, "ms": ms, "err": err,
                })
        except Exception:
            return
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def serve_tcp(self, host="0.0.0.0"):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((host, self.tcp_port))
        s.listen(32)
        s.settimeout(0.5)
        print(f"[{self.name}] TCP listening {host}:{self.tcp_port}", flush=True)
        while not self.stop_event.is_set():
            try:
                conn, peer = s.accept()
            except socket.timeout:
                continue
            t = threading.Thread(target=self._handle_tcp_conn, args=(conn, peer), daemon=True)
            t.start()
        s.close()

    def serve_forever(self):
        t1 = threading.Thread(target=self.serve_udp, daemon=True)
        t2 = threading.Thread(target=self.serve_tcp, daemon=True)
        t1.start(); t2.start()
        try:
            while True:
                time.sleep(0.5)
        except KeyboardInterrupt:
            self.stop_event.set()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--checkpoint", required=True)
    ap.add_argument("--persist", default=None, help="checkpoint file for persistent DeltaRAM writes (defaults to --checkpoint)")
    ap.add_argument("--udp-port", type=int, default=17400)
    ap.add_argument("--tcp-port", type=int, default=17401)
    ap.add_argument("--name", default=socket.gethostname())
    ap.add_argument("--log", default=None)
    args = ap.parse_args()
    rt = HoloIO(args.checkpoint, persist_path=args.persist, name=args.name)
    d = HoloDaemon(rt, name=args.name, udp_port=args.udp_port, tcp_port=args.tcp_port, log_path=args.log)
    print(f"[{args.name}] model params={rt.model.nparams():,} step={rt.meta.get('step')} "
          f"corpus={rt.meta.get('corpus', 'v1')} holo_dim={rt.holo.dim if rt.holo is not None else None} "
          f"has_circuits={rt.cb is not None} ram={rt.ram.slots}x{rt.ram.width} checkpoint={args.checkpoint}", flush=True)
    d.serve_forever()


if __name__ == "__main__":
    main()
