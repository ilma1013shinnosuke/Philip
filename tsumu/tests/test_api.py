from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from local_workbench.api import Handler, MAX_REQUEST_BYTES, run_command
from local_workbench.indexer import index
from local_workbench.store import add_project
from local_workbench.tasks import TaskCoordinator


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def request(self, path, data=None):
        body = None if data is None else json.dumps(data).encode()
        request = urllib.request.Request(self.base + path, data=body, headers={"Content-Type": "application/json"})
        try:
            response = urllib.request.urlopen(request)
        except urllib.error.HTTPError as exc:
            response = exc
        return response.status, json.loads(response.read())

    def test_health(self):
        status, payload = self.request("/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["data"]["mode"], "read-only")

    def test_mutating_command_is_rejected(self):
        status, payload = self.request("/v1/command", {"argv": ["project", "add", "/tmp/example", "--name", "bad"]})
        self.assertEqual(status, 403)
        self.assertEqual(payload["error"]["type"], "command_not_allowed")

    def test_extra_request_fields_are_rejected(self):
        status, _ = self.request("/v1/command", {"argv": ["project", "status"], "extra": True})
        self.assertEqual(status, 400)

    def test_body_size_limit(self):
        request = urllib.request.Request(
            self.base + "/v1/command",
            data=b"x" * (MAX_REQUEST_BYTES + 1),
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request)
        self.assertEqual(caught.exception.code, 413)

    def test_argv_validation_and_approval_rejection(self):
        status, _ = run_command(["test", "--approve-local-generation"])
        self.assertEqual(status, 403)
        status, _ = run_command("project status")
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()


class TaskApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {"WORKBENCH_HOME": str(root / "state")})
        self.env.start()
        repo = root / "repo"
        repo.mkdir()
        (repo / "code.py").write_text("def sensor_timeout():\n    pass\n", encoding="utf-8")
        add_project("demo", repo)
        index("demo", repo)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.coordinator = TaskCoordinator(max_workers=2)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server.coordinator.close()
        self.thread.join()
        self.env.stop()
        self.temp.cleanup()

    def request(self, path, data=None):
        body = None if data is None else json.dumps(data).encode()
        request = urllib.request.Request(
            self.base + path, data=body, headers={"Content-Type": "application/json"}
        )
        try:
            response = urllib.request.urlopen(request)
        except urllib.error.HTTPError as exc:
            response = exc
        return response.status, json.loads(response.read())

    def test_submit_poll_and_result(self):
        status, submitted = self.request(
            "/v1/tasks",
            {"argv": ["search", "sensor_timeout"], "project": "demo"},
        )
        self.assertEqual(status, 202)
        task_id = submitted["data"]["task_id"]
        for _ in range(100):
            _, state = self.request(f"/v1/tasks/{task_id}/result")
            if state["data"]["state"] in {"succeeded", "failed"}:
                break
            time.sleep(0.01)
        self.assertEqual(state["data"]["state"], "succeeded")
        self.assertTrue(state["data"]["result"]["ok"])

    def test_read_only_test_plan_is_available_without_execution(self):
        status, payload = self.request(
            "/v1/command",
            {"argv": ["test", "--project", "demo", "--task", "sensor_timeout"]},
        )
        self.assertEqual(status, 200)
        result = payload["data"]
        self.assertFalse(result["executed"])
        self.assertIn("selection", result)
