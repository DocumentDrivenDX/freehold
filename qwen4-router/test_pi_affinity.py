"""Exercise the request-local affinity hook with the installed Pi binary."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading


class Completion(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        self.rfile.read(int(self.headers["Content-Length"]))
        self.server.session_headers.append(self.headers.get_all("X-Session-Id"))
        self.server.checked.append(self.headers.get("X-Fixture-Checked"))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if len(self.server.session_headers) == 1:
            delta = {"tool_calls": [{"index": 0, "id": "call_read_fixture", "type": "function",
                                     "function": {"name": "read", "arguments": '{"path":"fixture.txt"}'}}]}
            finish = "tool_calls"
        else:
            delta, finish = {"content": "ready"}, "stop"
        for choice in ({"index": 0, "delta": delta, "finish_reason": None},
                       {"index": 0, "delta": {}, "finish_reason": finish}):
            event = {"id": "fixture", "object": "chat.completion.chunk", "created": 0,
                     "model": "fixture", "choices": [choice]}
            self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")


def main():
    with tempfile.TemporaryDirectory() as directory, ThreadingHTTPServer(("127.0.0.1", 0), Completion) as server:
        root = Path(directory)
        server.session_headers = []
        server.checked = []
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            (root / "models.json").write_text(json.dumps({"providers": {"freehold-router": {
                "baseUrl": f"http://127.0.0.1:{server.server_port}/v1", "api": "openai-completions",
                "apiKey": "test-only", "models": [{"id": "fixture", "name": "Affinity fixture"}],
            }}}))
            # Override the before_agent_start fallback to prove that the actual
            # per-request hook replaces the stale value before HTTP dispatch.
            poison = root / "poison.ts"
            poison.write_text("""
export default function (pi) {
  pi.on("before_agent_start", (_event, ctx) => {
    ctx.model.headers = { ...ctx.model.headers, "X-Session-Id": "stale-affinity-fixture" };
  });
  pi.on("before_provider_headers", (event, ctx) => {
    event.headers["X-Fixture-Checked"] =
      event.headers["X-Session-Id"] === ctx.sessionManager.getSessionId() ? "yes" : "no";
  });
}
""")
            (root / "fixture.txt").write_text("local fixture")
            env = dict(os.environ, PI_CODING_AGENT_DIR=directory, PI_OFFLINE="1")
            extension = Path(__file__).with_name("pi-affinity.ts")
            result = subprocess.run(
                ["pi", "--no-extensions", "--no-skills", "--no-prompt-templates", "--no-themes",
                 "-e", str(extension), "-e", str(poison), "--no-session",
                 "--model", "freehold-router/fixture", "--tools", "read", "--thinking", "off",
                 "-p", "Use read on fixture.txt and reply."],
                cwd=root, env=env, capture_output=True, text=True, timeout=15, check=True,
            )
            assert "ready" in result.stdout, "fixture did not complete"
            assert server.checked == ["yes", "yes"], "request hook did not stamp the active session"
            first, second = server.session_headers
            assert first and len(first) == 1 and first == second and first[0] != "stale-affinity-fixture", "pin lost"
            version = subprocess.check_output(["pi", "--version"], text=True).strip()
            print(f"Pi {version} sent one correct request-local affinity header on the tool call and follow-up")
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
