"""Pack a trained byte-level base together with in-weight circuits, hologram
tensors and the DeltaRAM tensor into one HOLOIO-1 safetensors checkpoint."""
from __future__ import annotations

import argparse
import json
import os
import numpy as np
from .st import load_file, load_metadata, save_file

from .circuit_constants import make_circuit_tensors
from .hologram import make_hologram_tensors, HOLO_DIM, HOLO_SLOTS
from .deltaram import make_ram_tensor, RAM_SLOTS, RAM_WIDTH


def pack_checkpoint(trained_path: str, out_path: str, extra_meta: dict | None = None):
    tensors = dict(load_file(trained_path))
    meta = load_metadata(trained_path)
    # In-weight compiled circuits
    for k, v in make_circuit_tensors().items():
        tensors.setdefault(k, v)
    # Hologram vectors
    for k, v in make_hologram_tensors().items():
        tensors.setdefault(k, v)
    # DeltaRAM weight (temporary/persistent in-weight memory rows)
    tensors.setdefault("delta_ram.weight", make_ram_tensor())
    meta.update({
        "format": "holoio-1",
        "holo_dim": str(HOLO_DIM),
        "holo_slots": str(HOLO_SLOTS),
        "delta_ram_slots": str(RAM_SLOTS),
        "delta_ram_width": str(RAM_WIDTH),
        "circuits": "sha256,sha512,sha1,sha3_256,base32,ed25519,tor_v3,inet_checksum",
    })
    if extra_meta:
        meta.update({str(k): str(v) for k, v in extra_meta.items()})
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    tmp = out_path + ".tmp"
    save_file(tensors, tmp, metadata=meta)
    os.replace(tmp, out_path)
    return len(tensors), meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trained", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--meta", default=None, help="JSON dict of extra metadata")
    args = ap.parse_args()
    extra = json.loads(args.meta) if args.meta else None
    n, meta = pack_checkpoint(args.trained, args.out, extra)
    print(json.dumps({"out": args.out, "tensors": n, "format": meta.get("format"),
                      "size_bytes": os.path.getsize(args.out)}))


if __name__ == "__main__":
    main()
