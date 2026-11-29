"""Preview 只读接口 smoke：全部返回 JSON、不 500、不泄漏异常。"""

from __future__ import annotations

import json
import threading
import unittest
import urllib.error
import urllib.request

from agent.admin import preview

ENDPOINTS = (
    "/health",
    "/api/runs",
    "/api/evaluations",
    "/api/system/doctor",
    "/api/playground/compare",
    "/api/metrics/runtime",
    "/api/policies",
    "/api/memory/overview",
    "/api/memory/notes",
    "/api/memory/transcripts",
    "/api/memory/dreams",
    "/api/memory/injected",
    "/api/memory/versions",
    "/api/memory/representations",
    "/api/memory/conflicts",
)


class PreviewEndpointTests(unittest.TestCase):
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

    def _get(self, path: str) -> tuple[int, dict, str]:
        url = f"http://127.0.0.1:{self.port}{path}"
        with urllib.request.urlopen(url, timeout=30) as response:
            body = response.read().decode("utf-8")
            return response.status, json.loads(body), body

    def test_all_endpoints_return_json(self) -> None:
        for path in ENDPOINTS:
            status, payload, body = self._get(path)
            self.assertEqual(status, 200, path)
            self.assertIsInstance(payload, dict, path)
            self.assertNotIn("Traceback", body, path)

    def test_unknown_path_is_json_404(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/does-not-exist")
        self.assertEqual(ctx.exception.code, 404)
        payload = json.loads(ctx.exception.read().decode("utf-8"))
        self.assertIn(payload["error"], ("not found", "unknown endpoint"))

    def test_missing_run_is_404(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/runs/run_does_not_exist")
        self.assertEqual(ctx.exception.code, 404)
        payload = json.loads(ctx.exception.read().decode("utf-8"))
        self.assertIn("不存在", payload["error"])


if __name__ == "__main__":
    unittest.main()
