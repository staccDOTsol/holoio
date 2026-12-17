import unittest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from swarm.specialist_claims import claim_triple, make_specialist_claim, verify_specialist_claim, is_duplicate
class TestSpecialistClaims(unittest.TestCase):
    def setUp(self):
        self.k=Ed25519PrivateKey.from_private_bytes(bytes([3])*32)
        self.c=make_specialist_claim("Qwen/Qwen3.5-9B","dialogue-care",8101,"amd-win1",self.k,123)
    def test_signed_and_bound_to_triple(self):
        self.assertTrue(verify_specialist_claim(self.c,"Qwen/Qwen3.5-9B","dialogue-care",8101))
        self.assertFalse(verify_specialist_claim(self.c,"Qwen/Qwen3.5-9B","dialogue-care",8102))
        bad=dict(self.c); bad["slot"]=1; self.assertFalse(verify_specialist_claim(bad,"Qwen/Qwen3.5-9B","dialogue-care",8101))
    def test_duplicate_triple_dropped(self):
        self.assertTrue(is_duplicate([self.c],"Qwen/Qwen3.5-9B","dialogue-care",8101))
        self.assertFalse(is_duplicate([self.c],"Qwen/Qwen3.5-9B","coding",8101))
        self.assertFalse(is_duplicate([self.c],"Qwen/Qwen3.5-9B","dialogue-care",8102))
if __name__=="__main__": unittest.main()
