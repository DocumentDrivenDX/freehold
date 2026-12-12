"""End-to-end checks against two OpenAI-compatible stand-ins."""

import concurrent.futures
import contextlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import unittest


class StandIn(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        if self.headers["Authorization"] != "Bearer fake-upstream-key":
            self.send_error(401)
            return
        self.send_response(200 if self.server.healthy else 503)
        self.end_headers()
        model = "absent" if self.server.model_missing else self.server.model
        self.wfile.write(json.dumps({"data": [{"id": model}]}).encode())

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if (self.headers["Authorization"] != "Bearer fake-upstream-key"
                or payload["model"] != self.server.model):
            self.send_error(400)
            return
        if self.server.fail_next:
            self.server.fail_next = False
            self.send_error(503)
            return
        self.send_response(200)
        if not payload.get("stream"):
            self.end_headers()
            payload["usage"] = {"prompt_tokens": 6, "completion_tokens": 3, "total_tokens": 9}
            self.wfile.write(json.dumps(payload).encode())
            return

        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b'data: {"choices":[{"delta":{"reasoning_content":"think"}}]}\n\n')
        self.wfile.flush()
        self.server.unblock.wait(10)
        self.wfile.write(
            b'data: {"choices":[{"delta":{"tool_calls":[{"function":{"name":"lookup"}}]}}]}\n\n'
            b'data: {"choices":[],"usage":{"prompt_tokens":12,"completion_tokens":5,"total_tokens":17}}\n\n'
            b'data: [DONE]\n\n'
        )


class RouterTest(unittest.TestCase):
    def test_routing_and_streaming(self):
        backends = []
        entries = []
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for filename, value in (("client", "fake-client-key"), ("upstream", "fake-upstream-key")):
                path = root / filename
                path.touch(mode=0o600)
                path.write_text(value)
            for name, limit in (("first", 1), ("second", 2)):
                server = ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
                self.addCleanup(server.server_close)
                self.addCleanup(server.shutdown)
                server.model = f"upstream-{name}"
                server.healthy = True
                server.model_missing = False
                server.fail_next = False
                server.unblock = threading.Event()
                self.addCleanup(server.unblock.set)
                threading.Thread(target=server.serve_forever, daemon=True).start()
                backends.append(server)
                entries.append(dict(name=name, limit=limit, enabled=True, model=server.model,
                                    keyFile=str(root / "upstream"),
                                    url=f"http://127.0.0.1:{server.server_port}/v1"))
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                self.port = sock.getsockname()[1]
            cfg = root / "config.json"
            cfg.write_text(json.dumps(dict(listen=f"127.0.0.1:{self.port}",
                                           keyFile=str(root / "client"), backends=entries,
                                           queueLimit=2, queueTimeoutMS=750)))
            binary = root / "router"
            subprocess.run(["go", "build", "-race", "-o", binary, "router.go"],
                           cwd=Path(__file__).parent, check=True)
            log_path = root / "router.log"
            with log_path.open("wb") as log:
                proc = subprocess.Popen([binary, cfg], stderr=log)
                try:
                    self.wait_for(lambda: log_path.read_text().count("healthy=true") == 2)
                    self.exercise(backends, log_path)
                finally:
                    proc.terminate()
                    proc.wait(timeout=5)
            self.assertNotIn("DATA RACE", log_path.read_text())

    def wait_for(self, check):
        end = time.monotonic() + 12
        while time.monotonic() < end:
            if check():
                return
            time.sleep(0.03)
        self.fail("condition did not become true")

    def request(self, session="", *, stream=False, authenticate=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        conn.request(
            "POST", "/v1/chat/completions",
            json.dumps({"model": "qwen4-35b-a3b", "stream": stream,
                        "messages": [{"role": "tool", "tool_call_id": "call_a", "content": "result"}],
                        "tools": [{"type": "function", "function": {"name": "lookup"}}]}),
            {"X-Session-Id": session, "Authorization": "Bearer fake-client-key" if authenticate else ""},
        )
        return conn.getresponse()

    def status(self, authenticate=True):
        with contextlib.closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)) as conn:
            headers = {"Authorization": "Bearer fake-client-key"} if authenticate else {}
            conn.request("GET", "/v1/status", headers=headers)
            response = conn.getresponse()
            payload = response.read()
            if not authenticate:
                self.assertEqual(401, response.status)
                self.assertNotIn(b"backends", payload)
                return None
            self.assertEqual(200, response.status)
            self.assertEqual("no-store", response.getheader("Cache-Control"))
            return json.loads(payload)

    def normal(self, session):
        response = self.request(session)
        self.assertEqual(200, response.status)
        payload = json.loads(response.read())
        self.assertEqual("call_a", payload["messages"][0]["tool_call_id"])
        self.assertEqual("lookup", payload["tools"][0]["function"]["name"])
        self.assertEqual("upstream-" + response.getheader("X-Qwen-Backend"), payload["model"])
        return response.getheader("X-Qwen-Backend")

    def exercise(self, backends, log_path):
        self.status(authenticate=False)
        initial_status = self.status()
        self.assertEqual(401, self.request(authenticate=False).status)
        self.assertEqual("first", self.normal("pinned"))
        self.assertEqual("second", self.normal("other"))
        self.assertEqual("first", self.normal("pinned"))
        holding = self.request("pinned", stream=True)
        self.assertIn(b"reasoning_content", holding.readline())
        expired = self.request("pinned")
        self.assertEqual(429, expired.status)
        self.assertEqual("1", expired.getheader("Retry-After"))
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            two = list(pool.map(lambda s: self.request(s, stream=True), ("fresh", "other")))
        for stream in two:
            self.assertEqual("second", stream.getheader("X-Qwen-Backend"))
            self.assertIn(b"reasoning_content", stream.readline())
        self.assertEqual(429, self.request("saturated").status)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            queued = [pool.submit(self.normal, "pinned") for _ in range(2)]
            for future in queued:
                with self.assertRaises(concurrent.futures.TimeoutError):
                    future.result(timeout=0.10)
            start = time.monotonic()
            excess = self.request("pinned")
            self.assertEqual(429, excess.status)
            self.assertLess(time.monotonic() - start, 0.50)
            for backend in backends:
                backend.unblock.set()
            self.assertEqual(["first", "first"], [future.result(timeout=5) for future in queued])
        for stream in [holding, *two]:
            rest = stream.read()
            self.assertIn(b"tool_calls", rest)
            self.assertTrue(rest.endswith(b"data: [DONE]\n\n"))

        backends[0].healthy = False
        backends[0].fail_next = True
        self.assertEqual("second", self.normal("pinned"))
        self.assertEqual("second", self.normal("pinned"))
        self.assertIn("first healthy=false", log_path.read_text())
        backends[0].healthy = True
        self.wait_for(lambda: log_path.read_text().count("first healthy=true") == 2)
        self.assertEqual("first", self.normal("recovered"))
        self.assertEqual("second", self.normal("pinned"))

        backends[0].model_missing = True
        self.wait_for(lambda: log_path.read_text().count("first healthy=false") == 2)
        self.assertEqual("second", self.normal("recovered"))
        backends[1].healthy = False
        self.wait_for(lambda: "second healthy=false" in log_path.read_text())
        self.assertEqual(503, self.request("unavailable").status)

        status = self.status()
        self.assertEqual(initial_status["started_at"], status["started_at"])
        self.assertGreater(status["observed_at"], status["started_at"])
        first, second = status["backends"]
        self.assertFalse(first["up"])
        self.assertIsNotNone(first["last_successful_probe"])
        self.assertIsNotNone(first["down_since"])
        self.assertGreater(first["unavailable_ms"], 0)
        self.assertGreater(first["probes"]["model_missing"], 0)
        self.assertGreater(second["probes"]["other_failure"], 0)
        self.assertEqual(1, first["chat_attempts"]["upstream_502_504"])
        self.assertEqual(first["chat_attempts"]["success"], first["first_response_byte"]["samples"])
        self.assertEqual(sum(first["chat_attempts"].values()), first["total_duration"]["samples"])
        self.assertGreater(first["total_duration"]["max_ms"], 100)
        self.assertEqual(first["chat_attempts"]["success"], first["usage"]["samples"])
        self.assertEqual(3 * first["usage"]["samples"] + 2, first["usage"]["output_tokens"])
        self.assertGreater(first["usage"]["output_tokens_per_second"], 0)
        self.assertNotIn("fake-upstream-key", json.dumps(status))


if __name__ == "__main__":
    unittest.main()
