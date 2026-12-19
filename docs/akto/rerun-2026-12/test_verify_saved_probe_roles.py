"""Signature checks used before classifying protected Akto probe responses."""
import base64
import hmac
import json
import unittest

try:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from verify_saved_probe_roles import verified_subject
except ImportError:  # The archive-only tests do not require cryptography.
    InvalidSignature = None
    verified_subject = None


def encoded(value):
    return base64.urlsafe_b64encode(json.dumps(value, separators=(",", ":")).encode()).rstrip(b"=").decode()


@unittest.skipIf(verified_subject is None, "cryptography is unavailable")
class SavedProbeSignatures(unittest.TestCase):
    def test_hs256_claim_must_have_a_valid_signature(self):
        secret = b"test-only-secret"
        signed = encoded({"alg": "HS256"}) + "." + encoded({"userId": 24})
        signature = base64.urlsafe_b64encode(hmac.digest(secret, signed.encode(), "sha256")).rstrip(b"=").decode()
        token = "Bearer " + signed + "." + signature
        self.assertEqual(verified_subject(token, "vulnshop", secret, None), 24)
        changed = token.replace(encoded({"userId": 24}), encoded({"userId": 25}))
        with self.assertRaises(InvalidSignature):
            verified_subject(changed, "vulnshop", secret, None)

    def test_rs256_claim_must_have_a_valid_signature(self):
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        signed = encoded({"alg": "RS256"}) + "." + encoded({"sub": "role@example.test"})
        signature = private.sign(signed.encode(), padding.PKCS1v15(), hashes.SHA256())
        token = "Bearer " + signed + "." + base64.urlsafe_b64encode(signature).rstrip(b"=").decode()
        self.assertEqual(verified_subject(token, "crapi", None, private.public_key()),
                         "role@example.test")
        changed = token.replace(encoded({"sub": "role@example.test"}),
                                encoded({"sub": "owner@example.test"}))
        with self.assertRaises(InvalidSignature):
            verified_subject(changed, "crapi", None, private.public_key())


if __name__ == "__main__":
    unittest.main()
