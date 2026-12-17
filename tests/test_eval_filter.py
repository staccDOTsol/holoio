import unittest
from holoio.eval_filter import EvalOverlapFilter, ngrams_bytes
from holoio.corpus import fixed_eval_set
from holoio.vocab import CORPORA, T_ECHO

class TestEvalFilter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = EvalOverlapFilter(seeds=(8008,), n=13, per_task=4)

    def test_detects_exact_and_13gram_overlap(self):
        items = fixed_eval_set(8008, per_task=4, tasks=list(CORPORA["v2"].values()))
        t, s, g = next((t, s, g) for t, s, g in items if len(s) >= 20)
        self.assertFalse(self.f.is_clean(t, s, g))
        # mutate outside a 13-gram window: still overlap when we embed a protected 13-gram
        src2 = s + b"extra" + bytes([1, 2, 3])
        self.assertFalse(self.f.is_clean(t, src2, g))
        self.assertTrue(self.f.is_clean(T_ECHO, b"a" * 20, b"a" * 20))

    def test_sample_filtered_has_zero_overlap(self):
        import numpy as np
        from holoio.corpus import make_example
        from holoio.vocab import T_ECHO, T_FRAME, T_CTX, T_DNS_Q
        rng = np.random.default_rng(1)
        kept = []; rejected = 0
        for _ in range(300):
            task = int(rng.choice([T_ECHO, T_FRAME, T_CTX, T_DNS_Q]))
            for _try in range(50):
                src, tgt = make_example(rng, task)
                if self.f.is_clean(task, src, tgt): kept.append((task, src, tgt)); break
                rejected += 1
        self.assertEqual(self.f.overlap(kept), 0)
        self.assertGreater(len(kept), 250)
    def test_all_tasks_some_clean_examples(self):
        import numpy as np
        from holoio.corpus import make_example
        from holoio.vocab import TASKS_V2
        rng = np.random.default_rng(99)
        for name, task in TASKS_V2.items():
            ok = 0
            for _ in range(60):
                src, tgt = make_example(rng, task)
                if self.f.is_clean(task, src, tgt): ok += 1
            self.assertGreater(ok, 20, f"task {name} mostly rejected: {ok}/60")


if __name__ == "__main__": unittest.main()
