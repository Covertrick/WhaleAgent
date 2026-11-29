"""预览服务器的真实 HTTP 测试：起线程、发请求、读 SSE。"""

from __future__ import annotations

import json
import threading
import unittest
import urllib.request
from urllib.parse import urlencode

import agent.config as cfg
from agent.admin.preview import serve


class PreviewServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = serve(port=0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def _get(self, path: str, timeout: float = 10.0) -> tuple[int, dict]:
        url = f"http://127.0.0.1:{self.port}{path}"
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def test_health(self) -> None:
        status, payload = self._get("/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])

    def test_dash_served(self) -> None:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/dash", timeout=10) as r:
            body = r.read().decode("utf-8")
        self.assertIn("WhaleAgent", body)

    def test_runs_endpoint(self) -> None:
        status, payload = self._get("/api/runs?limit=5")
        self.assertEqual(status, 200)
        self.assertIn("runs", payload)

    def test_memory_endpoints(self) -> None:
        for path in ("/api/memory/overview", "/api/memory/notes", "/api/memory/dreams"):
            status, payload = self._get(path)
            self.assertEqual(status, 200, path)
            self.assertIn("recorded", payload, path)

    def test_unknown_endpoint_404(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/nope")
        self.assertEqual(ctx.exception.code, 404)

    def test_sse_snapshot_and_resume(self) -> None:
        _, runs = self._get("/api/runs?limit=5")
        items = runs.get("runs") or []
        if not items:
            self.skipTest("没有 Run 可测")
        run_id = items[0]["run_id"]
        url = f"http://127.0.0.1:{self.port}/api/runs/{run_id}/events?after=0"
        with urllib.request.urlopen(url, timeout=10) as response:
            lines = [response.readline().decode("utf-8").strip() for _ in range(4)]
        self.assertTrue(any(line.startswith("event: snapshot") for line in lines), lines)

    def test_sse_disconnect_keeps_server_alive(self) -> None:
        _, runs = self._get("/api/runs?limit=5")
        items = runs.get("runs") or []
        if not items:
            self.skipTest("没有 Run 可测")
        run_id = items[0]["run_id"]
        url = f"http://127.0.0.1:{self.port}/api/runs/{run_id}/events?after=0"
        response = urllib.request.urlopen(url, timeout=10)
        response.readline()  # 读到快照后立刻断开
        response.close()
        status, payload = self._get("/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])


if __name__ == "__main__":
    unittest.main()
