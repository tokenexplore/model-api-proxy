import asyncio
import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from urllib.request import ProxyHandler, Request, build_opener

import httpx

from codex_api_proxy.auth import ProxyAuth, AuthError
from codex_api_proxy.desktop.controller import ProxyController, validate_port
from codex_api_proxy.desktop.server import create_simple_app


class SimpleProxyTests(unittest.IsolatedAsyncioTestCase):
    async def test_anthropic_model_discovery_accepts_api_key_header(self):
        app = create_simple_app(password="local-password", model="bound-model")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://proxy") as client:
            for path in ["/models", "/v1/models"]:
                for key, status in [("wrong-password", 401), ("local-password", 200)]:
                    response = await client.get(path, headers={"x-api-key": key})
                    self.assertEqual(response.status_code, status)
                    if status == 200:
                        self.assertEqual(response.json()["data"][0]["id"], "bound-model")

    async def test_bound_model_overrides_client_or_missing_model_for_all_protocols(self):
        for bound in ["model-a", "organization/model-b"]:
            seen = []
            def upstream(request):
                seen.append(json.loads(request.content))
                return httpx.Response(200, json={"ok": True})
            app = create_simple_app(model=bound, client_factory=lambda provider: httpx.AsyncClient(transport=httpx.MockTransport(upstream)))
            auth = ProxyAuth("apiKey", "https://upstream.test/v1", {}, Path("/unused"))
            with patch("codex_api_proxy.main.load_proxy_auth_auto_refresh", AsyncMock(return_value=auth)):
                async with app.router.lifespan_context(app):
                    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bound-port") as client:
                        for endpoint in ["/v1/chat/completions", "/responses", "/v1/responses"]:
                            for extra in [{}, {"model": "wrong-client-default"}]:
                                result = await client.post(endpoint, json={"messages": [{"role": "user", "content": "hello"}], "input": "hello", **extra})
                                self.assertEqual(result.status_code, 200, result.text)
                        # Messages conversion consumes Responses SSE; verify the upstream request model too.
                        await client.post("/v1/messages", json={"max_tokens": 10, "messages": [{"role": "user", "content": "hello"}]})
                        catalog = (await client.get("/v1/models")).json()
                        self.assertEqual([m["id"] for m in catalog["data"]], [bound])
            self.assertTrue(seen)
            self.assertTrue(all(body["model"] == bound for body in seen))

    async def test_one_port_handles_concurrent_models_without_mapping(self):
        seen = []
        def upstream(request):
            payload = json.loads(request.content)
            seen.append(payload["model"])
            return httpx.Response(200, json={"model": payload["model"], "choices": [{"message": {"content": "ok"}}]})
        app = create_simple_app(client_factory=lambda provider: httpx.AsyncClient(transport=httpx.MockTransport(upstream)))
        auth = ProxyAuth("apiKey", "https://upstream.test/v1", {"authorization": "Bearer upstream-secret"}, Path("/unused"))
        with patch("codex_api_proxy.main.load_proxy_auth_auto_refresh", AsyncMock(return_value=auth)):
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://one-port") as client:
                    names = ["model-a", "model-b", "organization/model-c"]
                    responses = await asyncio.gather(*[client.post("/v1/chat/completions", json={"model": name, "messages": [{"role": "user", "content": "hi"}]}) for name in names])
                    self.assertTrue(all(response.status_code == 200 for response in responses))
                    self.assertEqual([r.json()["model"] for r in responses], names)
        self.assertCountEqual(seen, names)

    async def test_optional_password_is_explicit_not_inherited(self):
        with patch.dict(os.environ, {"MODEL_PROXY_API_KEY": "inherited-key"}):
            app = create_simple_app()
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://one-port") as client:
                self.assertEqual((await client.post("/v1/chat/completions", json={})).status_code, 400)
        app = create_simple_app(password="local-password", instance_id="own-instance")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://one-port") as client:
            self.assertEqual((await client.get("/v1/models")).status_code, 401)
            self.assertEqual((await client.post("/v1/messages", json={}, headers={"x-api-key": "local-password"})).status_code, 400)
            health = (await client.get("/health")).json()
            self.assertEqual(health["instance_id"], "own-instance")
            self.assertNotIn("local-password", json.dumps(health))

    async def test_model_list_comes_from_upstream_without_aliases(self):
        app = create_simple_app(password="password")
        upstream = {"object": "list", "data": [{"id": "first"}, {"id": "second"}]}
        with patch("codex_api_proxy.gateway.adapters.codex_models", AsyncMock(return_value=upstream)):
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://one-port") as client:
                    response = await client.get("/v1/models", headers={"authorization": "Bearer password"})
                    self.assertEqual(response.json(), upstream)

    async def test_model_list_reports_missing_login(self):
        app = create_simple_app()
        with patch("codex_api_proxy.gateway.adapters.codex_models", AsyncMock(side_effect=AuthError("not logged in"))):
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://one-port") as client:
                    response = await client.get("/v1/models")
                    self.assertEqual(response.status_code, 503)
        for port in [0, 65536, True, "8766"]:
            with self.assertRaises(ValueError):
                create_simple_app(port)


class DesktopProcessTests(unittest.TestCase):
    def test_native_claude_requires_its_own_credential(self):
        from codex_api_proxy.desktop import NATIVE_CLAUDE
        controller = ProxyController(environment={})
        with patch.object(Path, "read_text", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(RuntimeError, "ANTHROPIC_API_KEY"):
                controller.start(8766, model=NATIVE_CLAUDE)
        self.assertFalse(controller.running)

    def test_two_ports_run_independently_and_reject_duplicate_listener(self):
        from concurrent.futures import ThreadPoolExecutor
        reservations = [socket.socket(), socket.socket()]
        for listener in reservations:
            listener.bind(("127.0.0.1", 0))
        ports = [listener.getsockname()[1] for listener in reservations]
        for listener in reservations:
            listener.close()
        controllers = [ProxyController(), ProxyController()]
        duplicate = ProxyController()
        opener = build_opener(ProxyHandler({}))
        try:
            with ThreadPoolExecutor(2) as executor:
                futures = [executor.submit(controller.start, port, model=model)
                           for controller, port, model in zip(controllers, ports, ["model-a", "model-b"])]
                for future in futures:
                    future.result()
            for port, model in zip(ports, ["model-a", "model-b"]):
                with opener.open(f"http://127.0.0.1:{port}/v1/models", timeout=2) as response:
                    self.assertEqual(json.load(response)["data"][0]["id"], model)
            with self.assertRaisesRegex(RuntimeError, "已被占用"):
                duplicate.start(ports[0], model="model-c")
            self.assertTrue(controllers[0].running)
            controllers[0].stop()
            self.assertTrue(controllers[1].running)
        finally:
            for controller in [*controllers, duplicate]:
                controller.stop()

    def test_binding_conflicts_are_by_port_not_model(self):
        from codex_api_proxy.desktop.bindings import binding_conflict
        self.assertIn("重复", binding_conflict("8766", [("different-model", "8766")]))
        self.assertIn("重复", binding_conflict("8766", [("same-model", "8766")]))
        self.assertIsNone(binding_conflict("8767", [("same-model", "8766")]))

    def test_port_validation(self):
        self.assertEqual(validate_port("8766"), 8766)
        for value in [True, "0", "65536", "abcd", "8.1", " 8766", "８７６６"]:
            with self.assertRaises(ValueError):
                validate_port(value)

    def test_occupied_port_is_preserved(self):
        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
            controller = ProxyController()
            with self.assertRaisesRegex(RuntimeError, "已被占用"):
                controller.start(occupied.getsockname()[1], model="bound")
            self.assertFalse(controller.running)
            occupied.listen()
        controller.stop()

    def test_actual_start_password_stop_and_restart(self):
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        controller = ProxyController()
        opener = build_opener(ProxyHandler({}))
        try:
            for password in ["local-password", ""]:
                controller.start(port, password, model="bound")
                self.assertTrue(controller.running)
                self.assertNotIn("local-password", " ".join(controller.process.args))
                request = Request(f"http://127.0.0.1:{port}/v1/chat/completions", data=b'{}', headers={"content-type": "application/json"})
                try:
                    opener.open(request, timeout=2)
                    self.fail("Expected request validation or authorization failure")
                except Exception as exc:
                    self.assertEqual(getattr(exc, "code", None), 401 if password else 400)
                controller.stop()
                self.assertFalse(controller.running)
        finally:
            controller.stop()

    def test_preferences_store_bindings_without_password(self):
        from codex_api_proxy.desktop.app import load_mappings, save_mappings
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "preferences.json"
            self.assertEqual(load_mappings(path), [])
            save_mappings([{"model": "m", "port": 8989, "password": "secret"}], path)
            self.assertEqual(load_mappings(path), [{"model": "m", "port": 8989}])
            self.assertNotIn("secret", path.read_text())
