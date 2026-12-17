import unittest
from scripts.select_specialist_family import load_benchmark, score_families, pick_weakest
class TestFamilySelection(unittest.TestCase):
    def test_pick_lowest_score_not_coverage(self):
        rows=load_benchmark('benchmarks/public_exact_v1.jsonl')
        self.assertGreaterEqual(len({r['family'] for r in rows}),3)
        # mock model that answers citation + math perfectly, structured wrong -> structured_output weakest
        answers={r['prompt']:r['answer'] for r in rows}
        def fake(prompt):
            return answers[prompt] if 'JSON' not in prompt else 'wrong'
        scores=score_families(rows, fake)
        self.assertEqual(pick_weakest(scores),'structured_output')
        self.assertLess(scores['structured_output']['accuracy'],1.0)
    def test_requires_two_families(self):
        self.assertRaises(ValueError, pick_weakest, {'one':{'accuracy':0.0,'n':1}})
if __name__=='__main__': unittest.main()
