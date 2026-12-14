"""Exercise the installed CLI against an ephemeral localhost upstream; no real credentials."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time

import httpx


def main() -> int:
    seen = []

    class Upstream(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, self.headers.get("authorization"), body))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"model": body["model"], "choices": [{"message": {"role": "assistant", "content": "pong"}}]}).encode())

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    thread.start()
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    try:
        with tempfile.TemporaryDirectory(prefix="model-gateway-smoke-") as temp:
            path = Path(temp) / "gateway.toml"
            path.write_text(f'''[server]
port = {port}
api_key_env = "SMOKE_LOCAL_KEY"
[providers.mock]
adapter = "openai"
base_url = "http://127.0.0.1:{upstream.server_port}/v1"
api_key_env = "SMOKE_UPSTREAM_KEY"
[models.smoke]
provider = "mock"
model = "actual-model"
''')
            env = {**os.environ, "SMOKE_LOCAL_KEY": "local-test-key", "SMOKE_UPSTREAM_KEY": "upstream-test-key"}
            for command in ("check", "models", "inspect"):
                subprocess.run([sys.executable, "-m", "codex_api_proxy.gateway.cli", command, "--config", str(path)], check=True, env=env, capture_output=True)
            with (Path(temp) / "server.log").open("w+") as log:
                process = subprocess.Popen([sys.executable, "-m", "codex_api_proxy.gateway.cli", "serve", "--config", str(path)], env=env, stdout=log, stderr=log)
                try:
                    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=1, trust_env=False) as client:
                        for _ in range(100):
                            if process.poll() is not None:
                                log.seek(0)
                                raise RuntimeError("Gateway exited: " + log.read())
                            try:
                                if client.get("/health").status_code == 200:
                                    break
                            except httpx.HTTPError:
                                pass
                            time.sleep(0.05)
                        else:
                            raise RuntimeError("Gateway did not start")
                        assert client.get("/ready").status_code == 401
                        headers = {"authorization": "Bearer local-test-key"}
                        assert client.get("/ready", headers=headers).json()["ok"]
                        assert client.get("/v1/models", headers=headers).json()["data"][0]["id"] == "smoke"
                        response = client.post("/v1/chat/completions", headers=headers, json={"model": "smoke", "messages": [{"role": "user", "content": "ping"}]})
                        assert response.status_code == 200, response.text
                        assert response.json()["choices"][0]["message"]["content"] == "pong"
                        assert seen[0][1] == "Bearer upstream-test-key"
                        assert seen[0][2]["model"] == "actual-model"
                finally:
                    process.terminate()
                    process.wait(timeout=10)
    finally:
        upstream.shutdown()
        upstream.server_close()
    print("CLI smoke passed: check/models/inspect, process startup, auth, model routing, upstream round-trip, clean shutdown")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
