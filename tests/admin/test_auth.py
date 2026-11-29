"""鉴权矩阵：签发、篡改、过期、缺失、角色。"""

from __future__ import annotations

import unittest

from agent.admin import auth


class AuthTests(unittest.TestCase):
    def setUp(self) -> None:
        self._old = auth.ADMIN_SECRET
        auth.ADMIN_SECRET = "unit-test-secret"

    def tearDown(self) -> None:
        auth.ADMIN_SECRET = self._old

    def test_roundtrip(self) -> None:
        token = auth.issue_magic_token(user_qq="u1", role="admin")
        user = auth.verify_magic_token(token)
        self.assertEqual(user["qq"], "u1")
        self.assertEqual(user["role"], "admin")

    def test_tampered_token_is_rejected_without_details(self) -> None:
        token = auth.issue_magic_token(user_qq="u1")
        with self.assertRaises(auth.AuthError) as ctx:
            auth.resolve_user(token + "x")
        self.assertEqual(ctx.exception.status, 401)
        message = str(ctx.exception)
        self.assertNotIn("Signature", message)
        self.assertNotIn("itsdangerous", message)

    def test_expired_token_is_rejected(self) -> None:
        token = auth.issue_magic_token(user_qq="u1")
        with self.assertRaises(Exception):
            auth.verify_magic_token(token, max_age=-1)

    def test_missing_token(self) -> None:
        with self.assertRaises(auth.AuthError) as ctx:
            auth.resolve_user(None)
        self.assertEqual(ctx.exception.status, 401)

    def test_empty_user_rejected(self) -> None:
        with self.assertRaises(ValueError):
            auth.issue_magic_token(user_qq="   ")

    def test_missing_secret_fails_closed(self) -> None:
        auth.ADMIN_SECRET = ""
        with self.assertRaises(RuntimeError):
            auth.issue_magic_token(user_qq="u1")


if __name__ == "__main__":
    unittest.main()
