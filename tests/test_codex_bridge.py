import json
import unittest

from starlette.responses import StreamingResponse

from codex_api_proxy.gateway.responses import chat_to_codex, codex_chat_response


def completed_event():
    return {"type": "response.completed", "response": {"id": "resp_test", "status": "completed", "output": [
        {"type": "message", "content": [{"type": "output_text", "text": "checking"}]},
        {"type": "function_call", "call_id": "c1", "name": "weather", "arguments": '{"city":"上海"}'}],
        "usage": {"input_tokens": 10, "output_tokens": 3, "total_tokens": 13}}}


class CodexBridgeTests(unittest.IsolatedAsyncioTestCase):
    def test_tool_history_preserves_mixed_content(self):
        payload = chat_to_codex({"model": "x", "messages": [
            {"role": "developer", "content": "brief"},
            {"role": "assistant", "content": "checking", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "f", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "done"}],
            "tools": [{"type": "function", "function": {"name": "f", "parameters": {"type": "object"}}}],
            "tool_choice": {"type": "function", "function": {"name": "f"}}})
        self.assertEqual([x["type"] for x in payload["input"]], ["message", "function_call", "function_call_output"])
        self.assertEqual(payload["instructions"], "brief")
        self.assertEqual(payload["tools"][0]["name"], "f")
        self.assertEqual(payload["tool_choice"], {"type": "function", "name": "f"})

    async def test_unary_tools_usage_and_stream_closure(self):
        closed = []
        async def chunks():
            try:
                yield ("data: " + json.dumps(completed_event(), ensure_ascii=False) + "\n\n").encode()
                yield b"ignored after completion"
            finally:
                closed.append(True)
        response = await codex_chat_response(StreamingResponse(chunks()), "x", False, False)
        body = json.loads(response.body)
        self.assertEqual(body["choices"][0]["finish_reason"], "tool_calls")
        self.assertEqual(body["choices"][0]["message"]["content"], "checking")
        self.assertEqual(body["usage"]["total_tokens"], 13)
        self.assertTrue(closed)

    async def test_stream_tools_and_usage(self):
        closed = []
        async def chunks():
            try:
                for event in [
                    {"type": "response.output_item.added", "output_index": 2, "item": {"type": "function_call", "call_id": "c1", "name": "weather", "arguments": ""}},
                    {"type": "response.function_call_arguments.delta", "output_index": 2, "delta": '{"city":"上海"}'},
                    completed_event(),
                ]:
                    yield ("data:" + json.dumps(event, ensure_ascii=False) + "\r\n\r\n").encode()
            finally:
                closed.append(True)
        response = await codex_chat_response(StreamingResponse(chunks()), "x", True, True)
        body = b"".join([x async for x in response.body_iterator]).decode()
        self.assertIn('"index": 0', body)
        self.assertIn('"name": "weather"', body)
        self.assertIn('"finish_reason": "tool_calls"', body)
        self.assertIn('"total_tokens": 13', body)
        self.assertTrue(body.endswith("data: [DONE]\n\n"))
        self.assertTrue(closed)

    async def test_truncated_stream_is_not_a_success(self):
        async def chunks():
            yield b'data: {"type":"response.output_text.delta","delta":"hi"}\n\n'
        from codex_api_proxy.gateway.errors import GatewayError
        with self.assertRaises(GatewayError):
            await codex_chat_response(StreamingResponse(chunks()), "x", False, False)
        response = await codex_chat_response(StreamingResponse(chunks()), "x", True, False)
        body = b"".join([x async for x in response.body_iterator])
        self.assertIn(b"upstream_protocol_error", body)
        self.assertNotIn(b"[DONE]", body)
