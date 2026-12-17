import json, unittest
from swarm.ladder import load_config, param_count, validate_fresh_seed, beats_previous, replay_verdict, budget_cap, enforce_budget, publish_ok

class TestHoloio3Pipeline(unittest.TestCase):
    def setUp(self): self.cfg=load_config()
    def test_config_params_about_50m(self):
        n=param_count(self.cfg["config"]); self.assertEqual(n, self.cfg["expected_params"]); self.assertTrue(45_000_000 <= n <= 55_000_000)
        self.assertEqual(self.cfg["rung"], "holoio-3")
    def test_fresh_seed_rule_rejects_used_and_accepts_8008(self):
        for bad in (3003,7007,1101,2002): self.assertRaises(ValueError, validate_fresh_seed, bad, self.cfg)
        validate_fresh_seed(8008, self.cfg)
    def test_beats_previous(self):
        self.assertTrue(beats_previous(0.91, 0.9037)); self.assertFalse(beats_previous(0.90, 0.9037)); self.assertFalse(beats_previous(0.9037, 0.9037))
    def test_replay_exact_two_families(self):
        runs=[{"case":"ack","family":"apple_metal","member":"mac","event":"ok","sha256":"aa"},
              {"case":"ack","family":"amd_vulkan","member":"amd","event":"ok","sha256":"aa"}]
        self.assertTrue(replay_verdict(runs)["ok"])
        bad=[{"case":"ack","family":"apple_metal","member":"mac","event":"ok","sha256":"aa"},
             {"case":"ack","family":"amd_vulkan","member":"amd","event":"ok","sha256":"bb"}]
        self.assertFalse(replay_verdict(bad)["ok"])
    def test_replay_timeout_retry_same_bytes_ok(self):
        runs=[{"case":"ack","family":"apple_metal","member":"mac","event":"ok","sha256":"aa"},
              {"case":"ack","family":"amd_vulkan","member":"amd","event":"timeout","sha256":None},
              {"case":"ack","family":"amd_vulkan","member":"amd","event":"ok","sha256":"aa"}]
        self.assertTrue(replay_verdict(runs)["ok"])
        runs2=[{"case":"ack","family":"apple_metal","member":"mac","event":"ok","sha256":"aa"},
               {"case":"ack","family":"amd_vulkan","member":"amd","event":"timeout","sha256":None},
               {"case":"ack","family":"amd_vulkan","member":"amd","event":"ok","sha256":"bb"}]
        self.assertFalse(replay_verdict(runs2)["ok"])
    def test_budget_cap_v029(self):
        b=budget_cap(649.84, 0.5916); self.assertEqual(b["live_reserve_eur"],425.95); self.assertEqual(b["cap_eur"],223.89)
        self.assertTrue(enforce_budget(0, 10, 10.0, 649.84, 0.5916)["allowed"])  # 100 <= 223.89
        d=enforce_budget(200, 10, 10.0, 649.84, 0.5916); self.assertFalse(d["allowed"]); self.assertIn("would pass cap", d["reason"])
    def test_publish_requires_all(self):
        ev={"fresh_seed":8008,"overall":0.92,"replay":{"ok":True},"served_receipt_model_sha":True,"listed_new_manifest_slot":True,"pinned_two_witnesses":True,"hf_pushed":True,"github_pushed":True}
        self.assertTrue(publish_ok(ev,self.cfg)["ok"])
        ev2=dict(ev); ev2["replay"]={"ok":False}; self.assertFalse(publish_ok(ev2,self.cfg)["ok"])

if __name__=="__main__": unittest.main()
