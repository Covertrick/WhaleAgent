"""正式服务路由测试：仅在安装 fastapi/httpx 时运行（CI 必须安装）。"""

from __future__ import annotations

import unittest

try:
    import fastapi  # noqa: F401
    from fastapi.testclient import TestClient

    HAS_FASTAPI = True
except Exception:  # ImportError 或依赖缺失
    HAS_FASTAPI = False


@unittest.skipUnless(HAS_FASTAPI, "需要 fastapi + httpx（CI 安装后运行）")
class AdminRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from agent.admin import auth
        from agent.admin.server import build_app

        cls._old = auth.ADMIN_SECRET
        auth.ADMIN_SECRET = "route-test-secret"
        cls.client = TestClient(build_app(port=0))
        cls.token = auth.issue_magic_token(user_qq="owner", role="admin")

    @classmethod
    def tearDownClass(cls) -> None:
        from agent.admin import auth

        auth.ADMIN_SECRET = cls._old

    def test_health_public(self) -> None:
        self.assertEqual(self.client.get("/health").status_code, 200)

    def test_runs_requires_auth(self) -> None:
        self.assertEqual(self.client.get("/api/runs").status_code, 401)

    def test_runs_rejects_bad_token(self) -> None:
        self.assertEqual(self.client.get("/api/runs?token=bad").status_code, 401)

    def test_runs_accepts_operator(self) -> None:
        response = self.client.get(f"/api/runs?token={self.token}")
        self.assertEqual(response.status_code, 200)
        self.assertIn("runs", response.json())

    def test_dash_has_security_headers(self) -> None:
        response = self.client.get("/dash")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("x-content-type-options"), "nosniff")
        self.assertIn("frame-ancestors 'none'", response.headers.get("content-security-policy", ""))

    def test_dash_bad_token_is_fixed_text(self) -> None:
        response = self.client.get("/dash?token=bad")
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("Signature", response.text)


if __name__ == "__main__":
    unittest.main()
