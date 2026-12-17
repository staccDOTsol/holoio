import unittest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from swarm.holo_cairn import sign_cairn, verify_cairn, cairn_hash, merkle_root, manifest_from_cairns

class TestHoloCairn(unittest.TestCase):
    def setUp(self):
        self.w = Ed25519PrivateKey.from_private_bytes(bytes([1])*32)
        self.v = Ed25519PrivateKey.from_private_bytes(bytes([2])*32)
        self.task = sign_cairn({"kind":"claim","task":"t"*64,"prev":"0"*64,"slot":1,"body":"a"*64,"lease":150}, self.w)
        self.res = sign_cairn({"kind":"result","task":"t"*64,"prev":cairn_hash(self.task),"slot":2,"body":"b"*64,"score":0.95,"eval_set":"e"*64}, self.w)
        self.ver = sign_cairn({"kind":"verify","task":"t"*64,"prev":cairn_hash(self.res),"slot":3,"body":"c"*64,"score":0.95,"eval_set":"e"*64}, self.v)
    def test_sign_verify_and_tamper(self):
        for c in (self.task, self.res, self.ver): self.assertTrue(verify_cairn(c))
        bad = dict(self.ver); bad["score"] = 0.1
        self.assertFalse(verify_cairn(bad))
    def test_merkle_root_sorted_dedup(self):
        hs = [cairn_hash(c) for c in (self.task, self.res, self.ver)]
        self.assertEqual(merkle_root(hs), merkle_root(list(reversed(hs))))
        self.assertEqual(merkle_root(hs + hs), merkle_root(hs))
    def test_manifest_same_from_any_leaf_list_and_union(self):
        cs = [self.task, self.res, self.ver]
        m = manifest_from_cairns(cs)
        self.assertTrue(m["results"][cairn_hash(self.res)]["trusted"])
        self.assertEqual(m, manifest_from_cairns(list(reversed(cs))))
        union = {cairn_hash(c): c for c in cs}
        self.assertEqual(m, manifest_from_cairns(list(union.values())))
    def test_size_limit(self):
        with self.assertRaises(ValueError):
            sign_cairn({"kind":"claim","task":"t"*64,"prev":"0"*64,"slot":1,"body":"a"*64,"lease":150,"rule":"x"*2200}, self.w)

if __name__ == "__main__": unittest.main()
