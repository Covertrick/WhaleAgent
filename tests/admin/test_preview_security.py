"""Preview 安全边界：只允许回环、错误不回显、响应头、只读。"""

from __future__ import annotations

import json
import threading
import unittest
import urllib.error
import urllib.request

from agent.admin import preview


class PreviewSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = preview.serve(port=0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def test_rejects_non_loopback_bind(self) -> None:
        with self.assertRaises(ValueError):
            preview.serve(port=0, bind="0.0.0.0")
        with self.assertRaises(ValueError):
            preview.serve(port=0, bind="192.168.1.10")

    def test_security_headers(self) -> None:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=10) as r:
            self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertIn("default-src 'self'", r.headers.get("Content-Security-Policy", ""))
            self.assertEqual(r.headers.get("X-Frame-Options"), "DENY")

    def test_dashboard_headers(self) -> None:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/dash", timeout=10) as r:
            self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(r.headers.get("Referrer-Policy"), "no-referrer")

    def test_500_does_not_leak_exception(self) -> None:
        old = preview._store

        def boom():
            raise RuntimeError("C:\\secret\\path\\vault.db")

        preview._store = boom
        try:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{self.port}/api/runs", timeout=10
                )
            body = ctx.exception.read().decode("utf-8")
        finally:
            preview._store = old
        self.assertEqual(ctx.exception.code, 500)
        self.assertIn("internal error", body)
        self.assertNotIn("secret", body)
        self.assertNotIn("RuntimeError", body)

    def test_post_is_not_allowed(self) -> None:
        last: Exception | None = None
        for _ in range(3):  # Windows 上偶发连接中止，重试
            request = urllib.request.Request(
                f"http://127.0.0.1:{self.port}/api/runs", data=b"{}", method="POST"
            )
            try:
                urllib.request.urlopen(request, timeout=10)
            except urllib.error.HTTPError as exc:
                self.assertEqual(exc.code, 501)
                return
            except urllib.error.URLError as exc:
                last = exc
        self.fail(f"POST 未被拒绝: {last}")

    def test_unknown_path_json_404(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(f"http://127.0.0.1:{self.port}/etc/passwd", timeout=10)
        self.assertEqual(ctx.exception.code, 404)
        payload = json.loads(ctx.exception.read().decode("utf-8"))
        self.assertEqual(payload["error"], "not found")


if __name__ == "__main__":
    unittest.main()
