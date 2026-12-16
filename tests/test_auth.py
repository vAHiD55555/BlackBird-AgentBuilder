import time
import unittest

from guardian.auth import (ROLE_ADMIN, ROLE_USER, authenticate, hash_password,
                           issue_token, parse_users, verify_password, verify_token)

SECRET = "s" * 40


class PasswordTests(unittest.TestCase):
    def test_hash_and_verify(self):
        encoded = hash_password("correct horse battery")
        self.assertTrue(encoded.startswith("scrypt$"))
        self.assertTrue(verify_password("correct horse battery", encoded))
        self.assertFalse(verify_password("wrong", encoded))

    def test_hash_is_salted(self):
        self.assertNotEqual(hash_password("same"), hash_password("same"))

    def test_garbage_hash_is_rejected(self):
        self.assertFalse(verify_password("x", "not-a-hash"))
        self.assertFalse(verify_password("x", ""))


class TokenTests(unittest.TestCase):
    def test_round_trip(self):
        principal = verify_token(SECRET, issue_token(SECRET, "a@b.c", ROLE_ADMIN))
        self.assertIsNotNone(principal)
        self.assertEqual(principal.role, ROLE_ADMIN)
        self.assertFalse(principal.is_agent)

    def test_wrong_secret_rejected(self):
        token = issue_token(SECRET, "a@b.c", ROLE_USER)
        self.assertIsNone(verify_token("x" * 40, token))

    def test_tampered_payload_rejected(self):
        token = issue_token(SECRET, "a@b.c", ROLE_USER)
        version, body, sig = token.split(".")
        forged = issue_token(SECRET, "a@b.c", ROLE_ADMIN).split(".")[1]
        self.assertIsNone(verify_token(SECRET, f"{version}.{forged}.{sig}"))

    def test_expired_token_rejected(self):
        self.assertIsNone(verify_token(SECRET, issue_token(SECRET, "a@b.c", ROLE_USER, ttl_s=-1)))

    def test_invalid_role_rejected(self):
        with self.assertRaises(ValueError):
            issue_token(SECRET, "a@b.c", "SUPERUSER")


class UserTableTests(unittest.TestCase):
    def test_parse_and_authenticate(self):
        raw = f"admin@x.io:{hash_password('pw1')}:ADMIN,user@x.io:{hash_password('pw2')}:USER"
        users = parse_users(raw)
        self.assertEqual(set(users), {"admin@x.io", "user@x.io"})
        self.assertEqual(authenticate(raw, "admin@x.io", "pw1").role, ROLE_ADMIN)
        self.assertIsNone(authenticate(raw, "admin@x.io", "nope"))
        self.assertIsNone(authenticate(raw, "ghost@x.io", "pw1"))

    def test_bad_entries_are_ignored(self):
        self.assertEqual(parse_users("nonsense,also:bad"), {})
        self.assertEqual(parse_users(""), {})


if __name__ == "__main__":
    unittest.main()
