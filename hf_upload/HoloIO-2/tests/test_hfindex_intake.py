import unittest, numpy as np
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from swarm.hfindex_intake import (lora_fingerprint, adapter_fingerprints, fingerprint_digest, arrow_scores,
                                  validate_candidate, build_claim_cairn, intake, HOLOIO1_SHA, HOLOIO2_SHA)
from swarm.holo_cairn import verify_cairn, cairn_hash

class TestHfindexIntake(unittest.TestCase):
    def setUp(self):
        rng=np.random.default_rng(7)
        self.A=rng.normal(size=(8,128)).astype(np.float32); self.B=rng.normal(size=(256,8)).astype(np.float32)
        self.key=Ed25519PrivateKey.from_private_bytes(bytes([9])*32)
        self.meta={"model_id":"org/new-adapter","commit":"a"*40,"base_hash":HOLOIO1_SHA,"format":"lora"}
    def test_lora_fingerprint_matches_svd_and_normalized(self):
        v=lora_fingerprint(self.A,self.B)
        self.assertEqual(v.shape,(128,)); self.assertAlmostEqual(float(np.linalg.norm(v)),1.0,places=5)
        # right singular vector of B@A, sign-insensitive
        _U,_S,Vh=np.linalg.svd(self.B@self.A,full_matrices=False); ref=Vh[0]
        self.assertGreater(abs(float(v@ref)),0.9999)
        self.assertTrue(np.allclose(v,lora_fingerprint(self.A,self.B)))
    def test_adapter_fingerprint_digest_and_scores(self):
        tensors={"blocks.0.attn.q_proj.lora_a":self.A,"blocks.0.attn.q_proj.lora_b":self.B}
        fps=adapter_fingerprints(tensors); dg=fingerprint_digest(fps)
        self.assertEqual(dg, fingerprint_digest(adapter_fingerprints(tensors)))
        sc=arrow_scores(fps, np.stack([fps["blocks.0.attn.q_proj"].copy(), -fps["blocks.0.attn.q_proj"].copy()]))
        s=sc["blocks.0.attn.q_proj"]; self.assertEqual(s,[32767,-32767])
    def test_candidate_validation_rejects_quant_and_base_mismatch(self):
        self.assertEqual(validate_candidate(self.meta),[])
        self.assertIn("quantized_weights_rejected", validate_candidate({**self.meta,"model_id":"org/x-GGUF"}))
        self.assertIn("quantized_weights_rejected", validate_candidate({**self.meta,"tags":["awq"]}))
        self.assertIn("base_hash_not_in_pool", validate_candidate({**self.meta,"base_hash":"0"*64}))
        self.assertIn("missing_base_hash", validate_candidate({"model_id":"x","commit":"c"}))
    def test_claim_cairn_signed_and_tamper_fails(self):
        cand={"model_id":"org/new-adapter","commit":"a"*40,"base_hash":HOLOIO1_SHA,"adapter_sha256":"b"*64,"fingerprint_digest":"c"*64}
        c=build_claim_cairn(cand,self.key,12345)
        self.assertTrue(verify_cairn(c)); self.assertEqual(c["kind"],"claim"); self.assertEqual(c["prev"],"0"*64); self.assertEqual(c["slot"],12345); self.assertEqual(c["lease"],150)
        bad=dict(c); bad["slot"]=1; self.assertFalse(verify_cairn(bad))
    def test_intake_accepts_valid_rejects_bad_and_duplicate(self):
        cand={"model_id":"org/new-adapter","commit":"a"*40,"base_hash":HOLOIO1_SHA,"adapter_sha256":"b"*64,"fingerprint_digest":"c"*64}
        res=intake([cand,cand,{"model_id":"org/quant-GGUF","commit":"d"*40,"base_hash":HOLOIO1_SHA,"fingerprint_digest":"e"*64},{"model_id":"m","commit":"f"*40,"base_hash":"0"*64,"fingerprint_digest":"g"*64}],self.key,100)
        self.assertEqual(len(res["accepted"]),1); self.assertTrue(res["all_claims_valid"]); self.assertEqual(len(res["rejected"]),3)
        self.assertIn("duplicate_candidate",res["rejected"][0]["reasons"]); self.assertIn("quantized_weights_rejected",res["rejected"][1]["reasons"])
        self.assertEqual(res["accepted"][0]["claim_hash"], cairn_hash(res["accepted"][0]["claim_cairn"]))

if __name__=="__main__": unittest.main()
