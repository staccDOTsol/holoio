"""Small offline controls. The CLI separately requires real pinned weights."""
import base64
import re
import unittest
from unittest.mock import patch

import numpy as np
from holoio.vocab import BOS, EOS, SEP, T_ECHO, T_CTX

from proof import GOLD, BLIND, adjacency, check_raw
from reader import Reader, SIZE, PIN, check_checkpoint, crop, greedy, offset, sha
from scene import CALIBRATION, H, HELD_OUT, PINS, W, fit, locate, scene
from viewer import render


class Tokens:
    """Only for decoder failure injection. Not used by the CLI."""
    def __init__(self, tokens):
        self.tokens = iter(tokens)
        self.calls = []

    def forward(self, ids):
        self.calls.append(ids.tolist())
        logits = np.zeros((1, 272))
        logits[0, next(self.tokens)] = 1
        return logits


class Checks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a = scene(101, [(123, 107)])
        cls.raw = cls.a.tobytes()

    def test_raster(self):
        self.assertEqual((H, W, 3), self.a.shape)
        self.assertEqual(172032, len(self.raw))
        check_raw(self.raw)
        self.assertEqual(sha(self.raw), GOLD)
        for (x, y), expected in PINS.items():
            self.assertEqual(crop(self.raw, x, y, 1, 1), bytes(expected))
        self.assertEqual(offset(21, 0), 63)
        self.assertEqual(offset(255, 223), SIZE - 3)

    def test_crossings(self):
        for x, y, w, h in ((21, 0, 2, 2), (123, 107, 8, 8), (247, 215, 9, 9),
                           (0, 0, W, H), (85, 13, 8, 8)):
            self.assertEqual(crop(self.raw, x, y, w, h), self.a[y:y+h, x:x+w].tobytes())
        self.assertEqual(adjacency(self.raw, self.a),
                         dict(right=57120, down=57088, pixels=57344))

    def test_invalid(self):
        for params in ((-1, 0, 1, 1), (255, 0, 2, 1), (0, 223, 1, 2), (0, 0, 0, 1),
                       (0, 0, 1, -1), (False, 0, 1, 1), (0.5, 1, 2, 2)):
            with self.assertRaises(ValueError):
                crop(self.raw, *params)
        for bad in (self.raw[1:], self.raw+b'\0', self.a[:, :, ::-1].tobytes(),
                    self.a.transpose(1, 0, 2).tobytes(), self.raw[2:]+self.raw[:2],
                    self.raw[:64]+b'\xff'+self.raw[65:]):
            with self.assertRaises(ValueError):
                check_raw(bad)
            with self.assertRaises(ValueError):
                adjacency(bad, self.a)

    def test_no_alias_no_teacher_forcing(self):
        model = Tokens([1, 0, EOS])
        self.assertEqual(greedy(model, T_ECHO, b'AB', 2), b'\x01\x00')
        self.assertEqual(model.calls[-1], [BOS, T_ECHO, 65, 66, SEP, 1, 0])
        for output in ([EOS], [BOS], [0, SEP], [7, 8, 0]):
            with self.assertRaises(ValueError):
                greedy(Tokens(output), T_ECHO, b'AB', 2)

    def test_wrong_bytes_never_repaired(self):
        reader = Reader.__new__(Reader)
        reader.cache = {}
        reader.model = Tokens([0, 0, EOS])
        with self.assertRaisesRegex(ValueError, 'echo mismatch'):
            reader.frame(self.raw)
        self.assertFalse(reader.cache)
        reader.cache = {self.raw[i:i+2]: b'00' for i in range(0, SIZE, 2)}
        with self.assertRaisesRegex(ValueError, 'reassembled'):
            reader.frame(self.raw)

    def test_reject_unknown_checkpoint(self):
        with self.assertRaisesRegex(ValueError, 'checkpoint'):
            check_checkpoint(__file__)

    def test_query_protocol(self):
        r = Reader.__new__(Reader)
        a, b = (1, b'abcd'), (2, b'1234')
        for records in [(a, a, 1), (a, b, 3), (a, (2, b'12'), 2)]:
            with self.assertRaises(ValueError):
                r.select(*records)
        with patch.object(r, 'select', return_value=b'\0'*4):
            r.queries = 0
            _, out, missed = r.probe(self.raw, [(21, 0)], 123, 107)
            self.assertTrue(missed)
            self.assertEqual(out, bytes(192))
            self.assertNotEqual(out, crop(self.raw, 123, 107, 8, 8))

    def test_spatial_controls(self):
        # Unit-test geometry without attributing this helper pass to the model.
        fitted = fit(lambda b: np.frombuffer(b, dtype=np.uint8).reshape(H, W, 3))
        self.assertFalse(set(CALIBRATION) & set(HELD_OUT))
        for seed, x, y in BLIND:
            self.assertEqual(locate(scene(seed, [(x, y)]), fitted), [(x, y)])
        for pts in ([], [(42, 74), (170, 166)]):
            self.assertEqual(locate(scene(445, pts), fitted), pts)
        self.assertEqual(locate(self.a, (np.zeros((8, 8)), 1.0)), [])

    def test_rotation_ignores_expected_value(self):
        import hashlib
        r = Reader.__new__(Reader)
        r.byte_queries = r.byte_contrasts = 0
        r.trace = hashlib.sha256()
        r.model = Tokens([6, 7, 8, 9])
        self.assertEqual(r.first_bytes((1, b'abcd'), (2, b'1234'), 2), bytes([6, 7, 8, 9]))
        self.assertEqual(r.model.calls[1], [BOS, T_CTX, 1, *b'bcda', 2, *b'2341', 2, SEP])
        self.assertEqual((r.byte_queries, r.byte_contrasts), (4, 4))

    def test_artifact(self):
        report = dict(sha256=GOLD, checkpoint=PIN, queries=144, unique_pairs=118,
                      hits=16, trials=16, box=[123, 107, 8, 8], mlx_uncached_sha256=None,
                      adjacent_next_byte=dict(exact=576, crop_sha256=GOLD), query_crop_sha256=GOLD,
                      stress=dict(adjacent_exact=132, adjacent_total=144, adjacent_crop_exact=False))
        html = render(self.raw, report)
        self.assertEqual(base64.b64decode(re.search(r'base64,([^"]+)', html)[1], validate=True),
                         self.raw)
        self.assertIn('132/144', html)
        for change in (dict(hits=0), dict(checkpoint='bad'), dict(sha256='0'*64),
                       dict(box=[249, 0, 8, 8])):
            with self.assertRaises(ValueError):
                render(self.raw, {**report, **change})


if __name__ == '__main__':
    unittest.main()
