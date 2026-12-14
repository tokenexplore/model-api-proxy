import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from codex_api_proxy.auth import ProxyAuth
from codex_api_proxy.gateway.app import create_gateway
from codex_api_proxy.gateway.config import GatewayConfig
from codex_api_proxy.gateway.anthropic import chat_to_anthropic


class ByteStream(httpx.AsyncByteStream):
    def __init__(self, parts):
        self.parts = parts
        self.closed = False

    async def __aiter__(self):
        for part in self.parts:
            yield part

    async def aclose(self):
        self.closed = True


def data():
    return {"server": {"api_key_env": "TEST_LOCAL_KEY"}, "providers": {
        "remote": {"adapter": "openai", "base_url": "https://openai.test/v1", "api_key_env": "TEST_REMOTE_KEY"},
        "claude": {"adapter": "anthropic", "base_url": "https://anthropic.test/v1", "api_key_env": "TEST_CLAUDE_KEY"},
    }, "models": {
        "fast": {"provider": "remote", "model": "org/actual"},
        "smart": {"provider": "claude", "model": "actual-claude"},
    }}


class GatewayHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = patch.dict(os.environ, {"TEST_LOCAL_KEY": "local-secret", "TEST_REMOTE_KEY": "remote-secret", "TEST_CLAUDE_KEY": "claude-secret"})
        self.env.start()
        self.seen = []
        self.handler = lambda request: httpx.Response(200, json={"ok": True})
        self.clients = []

        async def dispatch(request):
            self.seen.append(request)
            result = self.handler(request)
            return await result if asyncio.iscoroutine(result) else result

        def factory(provider):
            client = httpx.AsyncClient(transport=httpx.MockTransport(dispatch))
            self.clients.append(client)
            return client

        self.factory = factory
        self.app = create_gateway(GatewayConfig.from_dict(data()), client_factory=factory)
        self.lifespan = self.app.router.lifespan_context(self.app)
        await self.lifespan.__aenter__()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://gateway.test",
                                        headers={"authorization": "Bearer local-secret"})

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.lifespan.__aexit__(None, None, None)
        self.assertTrue(all(x.is_closed for x in self.clients))
        self.env.stop()

    async def test_native_model_and_credential_routing(self):
        payload = {"model": "fast", "messages": [{"role": "user", "content": "hi"}], "tools": [{"arbitrary": "preserved"}], "vendor_field": {"x": True}}
        response = await self.client.post("/v1/chat/completions?api_key=local-secret&custom=1&custom=2", json=payload)
        self.assertEqual(response.status_code, 200)
        request = self.seen[0]
        self.assertEqual(str(request.url), "https://openai.test/v1/chat/completions?custom=1&custom=2")
        self.assertEqual(request.headers["authorization"], "Bearer remote-secret")
        self.assertNotIn("local-secret", str(request.headers))
        self.assertNotIn("x-api-key", request.headers)
        self.assertEqual(json.loads(request.content), {**payload, "model": "org/actual"})
        self.assertEqual(response.headers["x-model-provider"], "remote")
        self.assertIn("x-request-id", response.headers)

    async def test_json_capabilities(self):
        for endpoint in ["responses", "embeddings", "images/generations", "moderations", "completions"]:
            response = await self.client.post(f"/v1/{endpoint}", json={"model": "remote/any-new-model", "input": "x"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(self.seen[-1].url.path, f"/v1/{endpoint}")

    async def test_auth_and_private_operational_endpoints(self):
        for path in ["/v1/models", "/ready", "/metrics"]:
            self.assertEqual((await self.client.get(path, headers={"authorization": "Bearer wrong"})).status_code, 401)
        self.assertEqual((await self.client.get("/health", headers={"authorization": "wrong"})).status_code, 200)
        self.assertEqual((await self.client.post("/v1/messages", headers={"authorization": "", "x-api-key": "wrong"}, json={"model": "smart"})).status_code, 401)
        self.assertFalse(self.seen)

    async def test_validation_errors(self):
        for body in [[], {}, {"model": "unknown/model"}, {"model": "fast", "stream": "yes"}]:
            response = await self.client.post("/v1/chat/completions", json=body)
            self.assertIn(response.status_code, [400, 404])
            self.assertIn("error", response.json())
        self.assertEqual((await self.client.post("/v1/chat/completions", content="{", headers={"content-type": "application/json"})).status_code, 400)
        self.assertEqual((await self.client.post("/v1/chat/completions", content="x")).status_code, 415)
        self.assertEqual((await self.client.post("/v1/embeddings", json={"model": "smart"})).status_code, 400)
        self.assertFalse(self.seen)

    async def test_upstream_status_and_headers(self):
        self.handler = lambda r: httpx.Response(429, content=b'{"error":"rate limited"}', headers={"retry-after": "5", "connection": "x-private", "x-private": "remove", "content-type": "application/json"})
        response = await self.client.post("/v1/chat/completions", json={"model": "fast"})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()["error"], "rate limited")
        self.assertEqual(response.headers["retry-after"], "5")
        self.assertNotIn("x-private", response.headers)

    async def test_connection_errors_are_sanitized(self):
        for error, status in [(httpx.ConnectError("remote-secret"), 502), (httpx.ReadTimeout("remote-secret"), 504)]:
            def fail(r):
                raise error
            self.handler = fail
            response = await self.client.post("/v1/chat/completions", json={"model": "fast"})
            self.assertEqual(response.status_code, status)
            self.assertNotIn("remote-secret", response.text)

    async def test_sse_and_audio_relay_close_resources(self):
        for content_type, parts, endpoint in [("text/event-stream", [b'data: {"x":', b'1}\n\ndata: [DONE]\n\n'], "chat/completions"),
                                               ("audio/mpeg", [b"\x00\x01", b"\x02\x03"], "audio/speech")]:
            stream = ByteStream(parts)
            self.handler = lambda r: httpx.Response(200, stream=stream, headers={"content-type": content_type})
            response = await self.client.post(f"/v1/{endpoint}", json={"model": "fast", "stream": True})
            self.assertEqual(response.content, b"".join(parts))
            self.assertTrue(stream.closed)

    async def test_native_anthropic_preserves_payload(self):
        payload = {"model": "smart", "max_tokens": 20, "messages": [{"role": "user", "content": "hi"}], "thinking": {"type": "adaptive"}}
        response = await self.client.post("/v1/messages", json=payload, headers={"authorization": "", "x-api-key": "local-secret", "anthropic-beta": "some-beta"})
        self.assertEqual(response.status_code, 200)
        request = self.seen[0]
        self.assertEqual(request.headers["x-api-key"], "claude-secret")
        self.assertNotIn("authorization", request.headers)
        self.assertEqual(request.headers["anthropic-beta"], "some-beta")
        self.assertEqual(json.loads(request.content), {**payload, "model": "actual-claude"})

    async def test_chat_anthropic_tool_image_roundtrip(self):
        self.handler = lambda r: httpx.Response(200, json={"id": "msg_test", "content": [
            {"type": "text", "text": "查天气"}, {"type": "tool_use", "id": "call_1", "name": "weather", "input": {"city": "上海"}}],
            "stop_reason": "tool_use", "usage": {"input_tokens": 4, "output_tokens": 8, "cache_read_input_tokens": 3}})
        response = await self.client.post("/v1/chat/completions", json={"model": "smart", "max_tokens": 300,
            "messages": [{"role": "system", "content": "Be brief"}, {"role": "user", "content": [
                {"type": "text", "text": "weather?"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,YQ=="}}]}],
            "tools": [{"type": "function", "function": {"name": "weather", "parameters": {"type": "object"}}}], "tool_choice": "required"})
        self.assertEqual(response.status_code, 200, response.text)
        outbound = json.loads(self.seen[-1].content)
        self.assertEqual(outbound["tool_choice"], {"type": "any"})
        self.assertEqual(outbound["messages"][0]["content"][1]["source"]["data"], "YQ==")
        message = response.json()["choices"][0]
        self.assertEqual(message["finish_reason"], "tool_calls")
        self.assertEqual(json.loads(message["message"]["tool_calls"][0]["function"]["arguments"]), {"city": "上海"})
        self.assertEqual(response.json()["usage"]["total_tokens"], 15)

    async def test_anthropic_stream_unicode_tools_and_usage(self):
        events = [
            {"type": "message_start", "message": {"id": "msg_1", "usage": {"input_tokens": 3}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "你好"}},
            {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "c1", "name": "f", "input": {}}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"a":1}'}},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 2}},
            {"type": "message_stop"},
        ]
        body = b"".join(("data:" + json.dumps(e, ensure_ascii=False) + "\r\n\r\n").encode() for e in events)
        stream = ByteStream([body[i:i+1] for i in range(len(body))])
        self.handler = lambda r: httpx.Response(200, stream=stream, headers={"content-type": "text/event-stream"})
        response = await self.client.post("/v1/chat/completions", json={"model": "smart", "stream": True,
            "stream_options": {"include_usage": True}, "messages": [{"role": "user", "content": "hi"}]})
        self.assertIn("你好", response.text)
        self.assertIn('"finish_reason": "tool_calls"', response.text)
        self.assertIn('"total_tokens": 5', response.text)
        self.assertIn('"arguments": "{\\"a\\":1}"', response.text)
        self.assertTrue(response.text.endswith("data: [DONE]\n\n"))
        self.assertTrue(stream.closed)

    async def test_truncated_stream_emits_error_without_done(self):
        stream = ByteStream([b'data: {"type":"message_start","message":{}}\n\n'])
        self.handler = lambda r: httpx.Response(200, stream=stream, headers={"content-type": "text/event-stream"})
        response = await self.client.post("/v1/chat/completions", json={"model": "smart", "stream": True, "messages": [{"role": "user", "content": "hi"}]})
        self.assertIn("upstream_protocol_error", response.text)
        self.assertNotIn("[DONE]", response.text)
        self.assertTrue(stream.closed)

    async def test_missing_provider_key_and_readiness(self):
        with patch.dict(os.environ, {"TEST_REMOTE_KEY": ""}):
            response = await self.client.post("/v1/chat/completions", json={"model": "fast"})
            self.assertEqual(response.status_code, 503)
            ready = await self.client.get("/ready")
            self.assertEqual(ready.status_code, 503)
            self.assertFalse(ready.json()["providers"]["remote"])
        self.assertFalse(self.seen)

    async def test_codex_integration_uses_recovered_handler(self):
        config = GatewayConfig.from_dict({"providers": {"codex": {"adapter": "codex"}}, "models": {"coding": {"provider": "codex", "model": "codex-model"}}})
        app = create_gateway(config, client_factory=self.factory)
        auth = ProxyAuth("chatgpt", "https://codex.test", {"authorization": "Bearer fake-token"}, Path("/unused/auth.json"))
        self.handler = lambda r: httpx.Response(200, text='data: {"type":"response.output_text.delta","delta":"pong"}\n\ndata: {"type":"response.completed","response":{"output":[]}}\n\n', headers={"content-type": "text/event-stream"})
        with patch("codex_api_proxy.main.load_proxy_auth_auto_refresh", AsyncMock(return_value=auth)):
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                    for stream in [False, True]:
                        result = await client.post("/v1/chat/completions", json={"model": "coding", "stream": stream, "messages": [{"role": "user", "content": "hi"}]})
                        self.assertEqual(result.status_code, 200)
                        self.assertIn("pong", result.text)
                        self.assertEqual(self.seen[-1].url.path, "/responses")
                        self.assertEqual(json.loads(self.seen[-1].content)["model"], "codex-model")


class AnthropicConversionValidation(unittest.TestCase):
    def test_tool_history(self):
        result = chat_to_anthropic({"model": "x", "messages": [
            {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "f", "arguments": '{"x":1}'}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "result"},
            {"role": "user", "content": "continue"}]})
        self.assertEqual(result["messages"][0]["content"][0]["input"], {"x": 1})
        self.assertEqual(result["messages"][1]["content"][0]["type"], "tool_result")
        self.assertEqual(len(result["messages"]), 2)

    def test_unsupported_features_are_not_silently_dropped(self):
        from codex_api_proxy.gateway.errors import GatewayError
        for extra in [{"response_format": {"type": "json_object"}}, {"n": 2}, {"tools": "invalid"}]:
            with self.assertRaises(GatewayError):
                chat_to_anthropic({"model": "x", "messages": [{"role": "user", "content": "hi"}], **extra})
