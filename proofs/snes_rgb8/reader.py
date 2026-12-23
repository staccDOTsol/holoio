"""In-process HoloIO readback. No file format conversion, service, or oracle fallback."""
import hashlib
from pathlib import Path

import numpy as np
from holoio.corpus import prompt_for
from holoio.model_np import NumpyByteLlama
from holoio.vocab import T_ECHO, T_CTX, EOS

from scene import W, H

SIZE = W * H * 3
PIN = '4cad764072a70523573cc0e312b7be039fb86ebbe98624ae59b049de2b5f5b9f'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_checkpoint(path):
    with Path(path).open('rb') as f:
        require(sha(f.read(26417386 + 1)) == PIN, 'wrong HoloIO-1 checkpoint')


def predict(model, ids):
    logits = model.forward(np.array(ids, dtype=np.int64))[-1]
    require(np.isfinite(logits).all(), 'nonfinite logits')
    return int(logits.argmax())


def greedy(model, task, src, n):
    """Inspect unmasked tokens so no control token can alias a byte."""
    ids = prompt_for(task, src)
    start = len(ids)
    for step in range(n + 1):
        token = predict(model, ids)
        if step == n:
            require(token == EOS, 'missing EOS')
        else:
            require(token < 256, 'unexpected control token or short output')
            ids.append(token)
    return bytes(ids[start:])


def offset(x, y):
    require(type(x) is int and type(y) is int and 0 <= x < W and 0 <= y < H,
            'invalid pixel coordinate')
    return 3 * (W * y + x)


def crop(raw, x, y, w, h):
    require(len(raw) == SIZE, 'wrong RGB8 length')
    require(type(w) is int and type(h) is int and min(w, h) > 0, 'bad crop size')
    offset(x, y)
    offset(x + w - 1, y + h - 1)
    return b''.join(raw[i:i+3*w] for i in (offset(x, r) for r in range(y, y+h)))


class Reader:
    def __init__(self, checkpoint):
        check_checkpoint(checkpoint)
        self.model, _ = NumpyByteLlama.from_checkpoint(str(checkpoint))
        check_checkpoint(checkpoint)
        self.cache = {}
        self.queries = 0
        self.distinct = 0
        self.byte_queries = 0
        self.byte_contrasts = 0
        self.trace = hashlib.sha256()

    def frame(self, raw):
        require(type(raw) is bytes and len(raw) == SIZE, 'expected packed RGB8 256x224')
        # Each cache value must be a prediction. Never replace errors with source bytes.
        out = bytearray()
        for i in range(0, SIZE, 2):
            pair = raw[i:i+2]
            if pair not in self.cache:
                reply = greedy(self.model, T_ECHO, pair, 2)
                require(reply == pair, f'echo mismatch at {i}')
                self.cache[pair] = reply
                self.trace.update(b'E' + pair + reply)
            out.extend(self.cache[pair])
        require(out == raw, 'reassembled frame mismatch')
        return np.frombuffer(bytes(out), dtype=np.uint8).reshape(H, W, 3)

    def select(self, a, b, key):
        """Two (byte address, four-byte value) records. Query one using T_CTX."""
        require(0 <= a[0] <= 255 and 0 <= b[0] <= 255 and a[0] != b[0]
                and key in (a[0], b[0]) and len(a[1]) == len(b[1]) == 4, 'bad records')
        src = bytes([a[0]]) + a[1] + bytes([b[0]]) + b[1] + bytes([key])
        got = greedy(self.model, T_CTX, src, 4)
        self.trace.update(b'C' + src + got)
        self.queries += 1
        self.distinct += int(a[1] != b[1])
        return got

    def first_bytes(self, a, b, key):
        """Four fresh T_CTX predictions. Move the same lane of both records first.

        Neither the requested key nor an expected output determines the rotation.
        This tests one next token per prompt, not four-token generation or EOS.
        """
        out = bytearray()
        for j in range(4):
            left = a[1][j:] + a[1][:j]
            right = b[1][j:] + b[1][:j]
            src = bytes([a[0]]) + left + bytes([b[0]]) + right + bytes([key])
            token = predict(self.model, prompt_for(T_CTX, src))
            require(token < 256, 'non-byte next token')
            out.append(token)
            self.trace.update(b'R' + src + bytes([token]))
            self.byte_queries += 1
            self.byte_contrasts += int(left[0] != right[0])
        return bytes(out)

    def probe(self, raw, points, x, y, adjacent=False, rotate=False):
        """Measure two address contrasts. No retries, voting, repair or source substitution."""
        require(len(raw) == SIZE, 'wrong RGB8 length')
        crop(raw, x, y, 8, 8)
        misses = []
        count = 0
        select = self.first_bytes if rotate else self.select

        def query(a, b, key):
            nonlocal count
            got = select(a, b, key)
            if got != dict([a, b])[key]:
                misses.append(count)
            count += 1
            return got

        def foil(k, length):
            return k ^ 1 if adjacent else (k + H // 2) % length

        pixels = []
        for px, py in points:
            for axis in (0, 1):
                def record(u, v):
                    i = offset(u, v) - (u == W - 1)
                    return (u, v)[axis], raw[i:i+4]

                a = record(px, py)
                b = record(foil(px, W), py) if axis == 0 else record(px, foil(py, H))
                # Change only the key, then reverse the records and query both again.
                value = query(a, b, a[0])
                query(a, b, b[0])
                query(b, a, a[0])
                query(b, a, b[0])
                pixels.append(value[-3:] if px == W - 1 else value[:3])

        # Retrieve 48 four-byte words from a crop, by row key. Adjacent row
        # pairs here are relative to the crop (which can start on an odd row).
        out = bytearray()
        for dy in range(8):
            row = y + dy
            other = y + (dy ^ 1) if adjacent else foil(row, H)
            for col in range(0, 24, 4):
                i, j = offset(x, row) + col, offset(x, other) + col
                a, b = (row, raw[i:i+4]), (other, raw[j:j+4])
                if adjacent and dy % 2 == 0:
                    a, b = b, a
                out.extend(query(a, b, row))
        return pixels, bytes(out), misses


def sweep(checkpoint, raw):
    """Additional MLX verification with one prompt per occurrence, no memoization."""
    from holoio.model import load_checkpoint
    from holoio.train import generate_batched
    check_checkpoint(checkpoint)
    require(len(raw) == SIZE, 'wrong frame size')
    model, _, _ = load_checkpoint(str(checkpoint))
    check_checkpoint(checkpoint)
    out = bytearray()
    for start in range(0, SIZE, 512):
        block = raw[start:start+512]
        prompts = [prompt_for(T_ECHO, block[i:i+2]) for i in range(0, len(block), 2)]
        # 2 literal predictions followed by EOS. A third literal fails the length test.
        replies = generate_batched(model, prompts, max_new=3)
        require(len(replies) == len(prompts) and all(len(r) == 2 for r in replies),
                'invalid MLX reply length')
        out.extend(b''.join(replies))
    require(out == raw, 'uncached MLX mismatch')
    return bytes(out)
