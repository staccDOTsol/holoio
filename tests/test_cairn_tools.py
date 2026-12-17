import json, tempfile, pathlib, unittest
from swarm.sdk import cairn_make_post, cairn_verify_post

class TestCairnTools(unittest.TestCase):
    def test_make_and_verify_claim_result_verify(self):
        claim = cairn_make_post("seed-a", "claim", task="coord-test", slot=10, body="claim", lease=100, bits=8)
        self.assertEqual(cairn_verify_post(claim["post"], 8)["kind"], "claim")
        task_hash = claim["cairn"]["task"]
        result = cairn_make_post("seed-a", "result", task=task_hash, prev=claim["cairn_hash"], slot=11, body="res", score_value=0.9, eval_set="eval", bits=8)
        self.assertEqual(cairn_verify_post(result["post"], 8)["kind"], "result")
        verify = cairn_make_post("seed-b", "verify", task=task_hash, prev=result["cairn_hash"], slot=12, body="rerun", score_value=0.9, eval_set="eval", bits=8)
        self.assertEqual(cairn_verify_post(verify["post"], 8)["kind"], "verify")
        self.assertNotEqual(claim["author"], verify["author"])
        self.assertNotEqual(result["cairn_hash"], verify["cairn_hash"])

    def test_tampered_post_rejected(self):
        p = cairn_make_post("seed-a", "result", task="t", prev="genesis", slot=1, body="b", score_value=1.0, eval_set="e", bits=8)
        bad = dict(p["post"]); bad["nonce"] = p["post"]["nonce"] + 1
        with self.assertRaises(Exception):
            cairn_verify_post(bad, 8)

    def test_anchor_merkle_cli(self):
        import subprocess, sys
        with tempfile.TemporaryDirectory() as td:
            p = cairn_make_post("seed-c", "claim", task="anchor-test", slot=1, body="b", lease=5, bits=8)
            f = pathlib.Path(td) / "post.json"
            f.write_text(json.dumps(p))
            r = subprocess.run([sys.executable, "-m", "swarm.cli", "cairn", "anchor", str(f), "--json"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            out = json.loads(r.stdout)
            self.assertEqual(out["posts"], 1)
            self.assertEqual(len(out["merkle_root"]), 64)

if __name__ == "__main__":
    unittest.main()
