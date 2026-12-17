#!/usr/bin/env python3
"""HoloIO Desktop - small dependency-free Tkinter client for the HoloIO receipt gateway.

Works on macOS, Linux and Windows with Python 3.10+ (tkinter included in python.org builds).
Questions go to https://rpc.holosol.xyz/v1/chat/completions and the signed X-Holo-Receipt
is shown and verified against the pinned holo-gw Ed25519 key when cryptography is installed.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import pathlib
import threading
import time
import urllib.error
import urllib.request

HOLOGW_PUBKEY_HEX = "f73172f01e65e259429d7c1044731d9e7202f1f2365b71175dd14a5b401cc087"
DEFAULT_ENDPOINT = "https://rpc.holosol.xyz/v1/chat/completions"
DEFAULT_MODELS = [
    "Qwen/Qwen3.5-0.8B-abliteration-v3",
    "Qwen/Qwen3.5-0.8B",
    "qwen4-35b-a3b/coding",
    "qwen4-35b-a3b/reasoning-decision",
]
CONFIG_PATH = pathlib.Path(os.environ.get("HOLOIO_DESKTOP_CONFIG", pathlib.Path.home() / ".config" / "holoio" / "desktop.json"))


def load_config() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text())
    except Exception:
        return {}


def save_config(cfg: dict) -> None:
    try:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(json.dumps(cfg, indent=2) + "\n")
        try:
            CONFIG_PATH.chmod(0o600)
        except Exception:
            pass
    except Exception:
        pass


def verify_receipt(hdr: str, body: bytes) -> str:
    if not hdr or not hdr.startswith("hr1."):
        return "no valid hr1 receipt header"
    try:
        _, kid, pb64, sb64 = hdr.split(".")
        pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
        payload = json.loads(base64.urlsafe_b64decode(pad(pb64)))
        if payload.get("body") != hashlib.sha256(body).hexdigest():
            return "receipt body hash does not match response bytes"
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(HOLOGW_PUBKEY_HEX))
            pub.verify(base64.urlsafe_b64decode(pad(sb64)), f"hr1.{kid}.{pb64}".encode("ascii"))
            return f"verified Ed25519 hr1 receipt kid={kid} slot={payload.get('slot')} adapter={payload.get('adapter') or payload.get('router_trace_root') or ''}"
        except ImportError:
            return f"receipt decoded (install cryptography to verify Ed25519) kid={kid} slot={payload.get('slot')}"
        except Exception as e:
            return f"receipt signature INVALID: {type(e).__name__}"
    except Exception as e:
        return f"receipt parse error: {type(e).__name__}: {str(e)[:100]}"


def send_chat(endpoint: str, key: str, model: str, prompt: str, timeout: int = 120) -> tuple[str, str, str]:
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 512,
    }).encode()
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key, "User-Agent": "holoio-desktop/0.1.0"}
    req = urllib.request.Request(endpoint, data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            hdrs = {k.lower(): v for k, v in r.headers.items()}
    except urllib.error.HTTPError as e:
        raw = e.read()
        return "", "", f"HTTP {e.code}: {raw.decode('utf-8', 'replace')[:500]}"
    except Exception as e:
        return "", "", f"network error: {type(e).__name__}: {str(e)[:200]}"
    try:
        j = json.loads(raw)
        text = (((j.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        if not text:
            text = raw.decode("utf-8", "replace")[:2000]
    except Exception:
        text = raw.decode("utf-8", "replace")[:2000]
    hdr = hdrs.get("x-holo-receipt", "")
    return text, hdr, verify_receipt(hdr, raw)


def run_gui() -> None:
    import tkinter as tk
    from tkinter import messagebox, scrolledtext, ttk

    cfg = load_config()
    root = tk.Tk()
    root.title("HoloIO Desktop")
    root.geometry("860x680")
    root.configure(bg="#0d0f14")

    style = ttk.Style()
    try:
        style.theme_use("clam")
    except Exception:
        pass
    style.configure("TFrame", background="#0d0f14")
    style.configure("TLabel", background="#0d0f14", foreground="#d1d5db")
    style.configure("TButton", background="#22d3ee", foreground="#07080d", padding=6)
    style.map("TButton", background=[("active", "#67e8f9")])

    top = ttk.Frame(root, padding=8)
    top.pack(fill="x")
    ttk.Label(top, text="Endpoint").grid(row=0, column=0, sticky="w")
    endpoint_var = tk.StringVar(value=cfg.get("endpoint") or DEFAULT_ENDPOINT)
    ttk.Entry(top, textvariable=endpoint_var, width=72).grid(row=0, column=1, sticky="ew", padx=6, columnspan=3)
    ttk.Label(top, text="HoloSol key (hs_...)").grid(row=1, column=0, sticky="w", pady=(6, 0))
    key_var = tk.StringVar(value=cfg.get("key") or "")
    key_entry = ttk.Entry(top, textvariable=key_var, width=50, show="*")
    key_entry.grid(row=1, column=1, sticky="ew", padx=6, pady=(6, 0))
    show_key = tk.BooleanVar(value=False)
    ttk.Checkbutton(top, text="show", variable=show_key, command=lambda: key_entry.configure(show="" if show_key.get() else "*")).grid(row=1, column=2, pady=(6, 0))
    ttk.Label(top, text="Model").grid(row=2, column=0, sticky="w", pady=(6, 0))
    model_var = tk.StringVar(value=cfg.get("model") or DEFAULT_MODELS[0])
    model_box = ttk.Combobox(top, textvariable=model_var, values=DEFAULT_MODELS, width=42)
    model_box.grid(row=2, column=1, sticky="w", padx=6, pady=(6, 0))
    top.columnconfigure(1, weight=1)

    ttk.Label(root, text="Prompt", padding=(8, 4)).pack(anchor="w")
    prompt_box = scrolledtext.ScrolledText(root, height=7, bg="#11141c", fg="#f3f4f6", insertbackground="#ffffff", relief="flat")
    prompt_box.pack(fill="x", padx=8)
    prompt_box.insert("1.0", "Reply with one word: hello")

    btn_row = ttk.Frame(root, padding=8)
    btn_row.pack(fill="x")
    send_btn = ttk.Button(btn_row, text="Send")
    send_btn.pack(side="left")
    status_var = tk.StringVar(value="Ready")
    ttk.Label(btn_row, textvariable=status_var).pack(side="left", padx=12)

    ttk.Label(root, text="Answer", padding=(8, 4)).pack(anchor="w")
    answer_box = scrolledtext.ScrolledText(root, height=12, bg="#11141c", fg="#f3f4f6", relief="flat")
    answer_box.pack(fill="both", expand=True, padx=8)

    ttk.Label(root, text="Signed receipt (X-Holo-Receipt)", padding=(8, 4)).pack(anchor="w")
    receipt_var = tk.StringVar(value="")
    receipt_entry = ttk.Entry(root, textvariable=receipt_var, width=110)
    receipt_entry.pack(fill="x", padx=8, pady=(0, 4))
    verify_var = tk.StringVar(value="")
    ttk.Label(root, textvariable=verify_var, foreground="#34d399").pack(anchor="w", padx=8, pady=(0, 8))

    def do_send() -> None:
        prompt = prompt_box.get("1.0", "end").strip()
        key = key_var.get().strip()
        model = model_var.get().strip()
        endpoint = endpoint_var.get().strip() or DEFAULT_ENDPOINT
        if not prompt:
            messagebox.showinfo("HoloIO Desktop", "Enter a prompt first.")
            return
        if not key.startswith("hs_"):
            messagebox.showinfo("HoloIO Desktop", "Enter a HoloSol prepaid key (hs_...) from https://holosol.xyz/pricing")
            return
        save_config({"endpoint": endpoint, "key": key, "model": model})
        send_btn.configure(state="disabled")
        status_var.set("Sending...")
        answer_box.delete("1.0", "end")
        receipt_var.set("")
        verify_var.set("")

        def worker() -> None:
            text, hdr, verify = send_chat(endpoint, key, model, prompt)
            root.after(0, lambda: finish(text, hdr, verify))

        def finish(text: str, hdr: str, verify: str) -> None:
            send_btn.configure(state="normal")
            status_var.set("Done" if text else "Error")
            answer_box.insert("1.0", text or verify)
            receipt_var.set(hdr)
            verify_var.set(verify)

        threading.Thread(target=worker, daemon=True).start()

    send_btn.configure(command=do_send)
    root.bind("<Control-Return>", lambda _e: do_send())
    root.bind("<Command-Return>", lambda _e: do_send())
    root.mainloop()


def main() -> None:
    import sys
    if "--cli" in sys.argv:
        cfg = load_config()
        endpoint = os.environ.get("HOLOIO_ENDPOINT") or cfg.get("endpoint") or DEFAULT_ENDPOINT
        key = os.environ.get("HOLOIO_KEY") or cfg.get("key") or ""
        model = os.environ.get("HOLOIO_MODEL") or cfg.get("model") or DEFAULT_MODELS[0]
        prompt = " ".join(sys.argv[sys.argv.index("--cli") + 1:]).strip() or sys.stdin.read().strip()
        text, hdr, verify = send_chat(endpoint, key, model, prompt)
        print(text or verify)
        if hdr:
            print("\nX-Holo-Receipt:", hdr)
        print("\nReceipt:", verify)
        return
    run_gui()


if __name__ == "__main__":
    main()
