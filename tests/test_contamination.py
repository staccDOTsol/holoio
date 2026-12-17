import unittest
from swarm.contamination import ngrams, overlap_count, dedup_train
class TestContamination(unittest.TestCase):
    def test_13gram(self):
        t=" ".join(str(i) for i in range(20))
        self.assertEqual(len(ngrams(t,13)), 8)
        self.assertEqual(ngrams("short text here",13), set())
    def test_dedup_drops_overlap(self):
        suite=["the quick brown fox jumps over the lazy dog again and again and again today yes"]
        train=[suite[0], "completely different training example with no shared long phrase at all here now friend"]
        kept, rep = dedup_train(train, suite, 13)
        self.assertEqual(len(kept), 1); self.assertEqual(rep["dropped"], 1)
if __name__=="__main__": unittest.main()
