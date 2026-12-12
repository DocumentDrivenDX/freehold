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


LIGHT_MODEL = "qwen3.5-9b"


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
        if self.server.delay:
            time.sleep(self.server.delay)
            return
        self.send_response(200)
        if not payload.get("stream"):
            self.end_headers()
            payload["usage"] = {"prompt_tokens": 6, "completion_tokens": 3, "total_tokens": 9}
            if self.server.model == "upstream-second":
                payload["usage"]["prompt_tokens_details"] = {"cached_tokens": 0}
            self.wfile.write(json.dumps(payload).encode())
            return

        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b'data: {"choices":[{"delta":{"reasoning_content":"think"}}]}\n\n')
        self.wfile.flush()
        self.server.unblock.wait(10)
        self.wfile.write(
            b'data: {"choices":[{"delta":{"tool_calls":[{"function":{"name":"lookup"}}]}}]}\n\n'
            b'data: {"choices":[],"usage":{"prompt_tokens":12,"completion_tokens":5,"total_tokens":17,"prompt_tokens_details":{"cached_tokens":7}}}\n\n'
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
            for name, limit in (("first", 1), ("second", 2), ("light", 2)):
                server = ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
                self.addCleanup(server.server_close)
                self.addCleanup(server.shutdown)
                server.model = f"upstream-{name}"
                server.healthy = True
                server.model_missing = False
                server.fail_next = False
                server.delay = 0
                server.unblock = threading.Event()
                self.addCleanup(server.unblock.set)
                threading.Thread(target=server.serve_forever, daemon=True).start()
                backends.append(server)
                entries.append(dict(name=name, limit=limit, enabled=True, model=server.model,
                                    keyFile=str(root / "upstream"),
                                    url=f"http://127.0.0.1:{server.server_port}/v1"))
                entries[-1]["route"] = LIGHT_MODEL if name == "light" else "qwen4-35b-a3b"
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                self.port = sock.getsockname()[1]
            cfg = root / "config.json"
            cfg.write_text(json.dumps(dict(listen=f"127.0.0.1:{self.port}",
                                           keyFile=str(root / "client"), backends=entries,
                                           queueLimit=2, queueTimeoutMS=750,
                                           models={LIGHT_MODEL: dict(queueLimit=1, queueTimeoutMS=150,
                                                                     requestTimeoutSeconds=1, contextWindow=65536,
                                                                     maxOutputTokens=8192)})))
            binary = root / "router"
            subprocess.run(["go", "build", "-race", "-o", binary, "router.go"],
                           cwd=Path(__file__).parent, check=True)
            log_path = root / "router.log"
            with log_path.open("wb") as log:
                proc = subprocess.Popen([binary, cfg], stderr=log)
                try:
                    self.wait_for(lambda: log_path.read_text().count("healthy=true") == 3)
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

    def request(self, session="", *, model="qwen4-35b-a3b", stream=False, authenticate=True, **options):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        conn.request(
            "POST", "/v1/chat/completions",
            json.dumps({"model": model, "stream": stream, **options,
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

    def normal(self, session, model="qwen4-35b-a3b", **options):
        response = self.request(session, model=model, **options)
        self.assertEqual(200, response.status)
        payload = json.loads(response.read())
        self.assertEqual("call_a", payload["messages"][0]["tool_call_id"])
        self.assertEqual("lookup", payload["tools"][0]["function"]["name"])
        self.assertEqual("upstream-" + response.getheader("X-Qwen-Backend"), payload["model"])
        if model == LIGHT_MODEL:
            self.assertEqual(min(options.get("max_tokens", 8192), options.get("max_completion_tokens", 8192)),
                             payload["max_tokens"])
        return response.getheader("X-Qwen-Backend")

    def exercise(self, backends, log_path):
        self.status(authenticate=False)
        initial_status = self.status()
        self.assertEqual(401, self.request(authenticate=False).status)
        self.assertEqual("first", self.normal("pinned"))
        self.assertEqual("second", self.normal("other"))
        self.assertEqual("first", self.normal("pinned"))
        self.assertEqual("light", self.normal("pinned", LIGHT_MODEL))
        self.assertEqual("first", self.normal("pinned"))
        self.assertEqual("light", self.normal("pinned", LIGHT_MODEL, max_tokens=12))
        self.assertEqual("light", self.normal("pinned", LIGHT_MODEL, max_completion_tokens=24))

        before = self.status()["backends"]
        unknown = self.request("pinned", model="not-a-model")
        self.assertEqual(404, unknown.status)
        self.assertIn(b"unknown model", unknown.read())
        self.assertEqual(400, self.request("pinned", model=LIGHT_MODEL, max_tokens=8193).status)
        self.assertEqual([b["chat_attempts"] for b in before],
                         [b["chat_attempts"] for b in self.status()["backends"]])

        with contextlib.closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)) as conn:
            conn.request("GET", "/v1/models", headers={"Authorization": "Bearer fake-client-key"})
            models = json.loads(conn.getresponse().read())
            self.assertEqual([LIGHT_MODEL, "qwen4-35b-a3b"], [m["id"] for m in models["data"]])
            self.assertEqual(65536, models["data"][0]["context_window"])
            self.assertEqual(8192, models["data"][0]["max_output_tokens"])

        light = backends[2]
        active_light = [self.request("pinned", model=LIGHT_MODEL, stream=True) for _ in range(2)]
        for response in active_light:
            self.assertEqual("light", response.getheader("X-Qwen-Backend"))
            self.assertIn(b"reasoning_content", response.readline())
        self.assertEqual(429, self.request("pinned", model=LIGHT_MODEL).status)
        self.assertEqual("first", self.normal("pinned"))
        light.unblock.set()
        for response in active_light:
            self.assertIn(b"[DONE]", response.read())

        light.delay = 2
        self.assertEqual(504, self.request("pinned", model=LIGHT_MODEL).status)
        light.delay = 0
        self.assertEqual("first", self.normal("pinned"))
        self.assertEqual(1, self.status()["backends"][2]["chat_attempts"]["timeout"])
        self.assertTrue(self.status()["backends"][2]["up"])
        light.healthy = False
        light.fail_next = True
        self.assertEqual(503, self.request("pinned", model=LIGHT_MODEL).status)
        self.assertEqual("first", self.normal("pinned"))
        self.wait_for(lambda: "light healthy=false" in log_path.read_text())
        light.healthy = True
        self.wait_for(lambda: log_path.read_text().count("light healthy=true") == 2)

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
        self.assertEqual("light", self.normal("pinned", LIGHT_MODEL))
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
        self.wait_for(lambda: "first healthy=false" in log_path.read_text())
        self.assertEqual("second", self.normal("pinned"))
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

        self.assertEqual("light", self.normal("available", LIGHT_MODEL))
        status = self.status()
        self.assertEqual(initial_status["started_at"], status["started_at"])
        self.assertGreater(status["observed_at"], status["started_at"])
        first, second, light_stats = status["backends"]
        self.assertEqual(LIGHT_MODEL, light_stats["model"])
        self.assertEqual("qwen4-35b-a3b", first["model"])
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
        self.assertEqual(7, first["usage"]["cached_tokens"])
        self.assertEqual(1, first["usage"]["cached_token_samples"])
        self.assertEqual(first["chat_attempts"]["success"] - 1, first["usage"]["cached_tokens_unknown"])
        self.assertEqual(0, initial_status["backends"][0]["usage"]["cached_token_samples"])
        self.assertIsNone(initial_status["backends"][0]["usage"]["cached_tokens"])
        self.assertEqual(0, second["usage"]["cached_tokens_unknown"])
        self.assertNotIn("fake-upstream-key", json.dumps(status))


if __name__ == "__main__":
    unittest.main()
