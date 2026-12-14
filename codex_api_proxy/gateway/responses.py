"""Loss-aware Chat/Responses conversion for the configurable Codex adapter."""
from __future__ import annotations

import json
import time
import uuid

import httpx

from starlette.responses import JSONResponse, Response, StreamingResponse

from codex_api_proxy.chat_completions import apply_response_controls, message_content_to_response_content
from .anthropic import sse
from .errors import GatewayError
from .transport import json_sse


def chat_to_codex(chat: dict) -> dict:
    supported = {"model", "messages", "stream", "stream_options", "tools", "tool_choice", "parallel_tool_calls",
                 "reasoning", "reasoning_effort", "model_reasoning_effort", "text", "verbosity", "text_verbosity",
                 "model_verbosity", "service_tier", "max_tokens", "max_completion_tokens", "temperature", "top_p"}
    if set(chat) - supported:
        raise GatewayError(400, "Unsupported Chat fields for Codex: " + ", ".join(sorted(set(chat) - supported)), "invalid_request_error")
    messages = chat.get("messages")
    if not isinstance(messages, list) or not messages:
        raise GatewayError(400, "messages must be a nonempty array", "invalid_request_error")
    instructions = []
    items = []
    for message in messages:
        if not isinstance(message, dict):
            raise GatewayError(400, "Messages must be objects", "invalid_request_error")
        role = message.get("role")
        content = message.get("content")
        if role in {"system", "developer"}:
            if not isinstance(content, str):
                raise GatewayError(400, "Codex system messages must be strings", "invalid_request_error")
            instructions.append(content)
        elif role == "tool":
            if not isinstance(message.get("tool_call_id"), str) or not isinstance(content, str):
                raise GatewayError(400, "Codex tool results require tool_call_id and string content", "invalid_request_error")
            items.append({"type": "function_call_output", "call_id": message["tool_call_id"], "output": content})
        elif role in {"user", "assistant"}:
            if content:
                if not isinstance(content, (str, list)):
                    raise GatewayError(400, "Invalid message content", "invalid_request_error")
                if isinstance(content, list):
                    for part in content:
                        if isinstance(part, str):
                            continue
                        if not isinstance(part, dict) or part.get("type") not in {"text", "input_text", "image_url", "input_image"}:
                            raise GatewayError(400, "Unsupported Codex content part", "invalid_request_error")
                        if role == "assistant" and part.get("type") in {"image_url", "input_image"}:
                            raise GatewayError(400, "Assistant images are not supported in Codex Chat conversion", "invalid_request_error")
                blocks = message_content_to_response_content(content)
                if role == "assistant":
                    for block in blocks:
                        if block.get("type") == "input_text":
                            block["type"] = "output_text"
                items.append({"type": "message", "role": role, "content": blocks})
            calls = message.get("tool_calls", [])
            if not isinstance(calls, list) or (calls and role != "assistant"):
                raise GatewayError(400, "Invalid tool_calls", "invalid_request_error")
            for call in calls:
                fn = call.get("function") if isinstance(call, dict) else None
                if not isinstance(fn, dict) or call.get("type") != "function" or not isinstance(call.get("id"), str) or not isinstance(fn.get("name"), str) or not isinstance(fn.get("arguments"), str):
                    raise GatewayError(400, "Invalid function tool call", "invalid_request_error")
                items.append({"type": "function_call", "call_id": call["id"], "name": fn["name"], "arguments": fn["arguments"]})
        else:
            raise GatewayError(400, "Unsupported message role", "invalid_request_error")
    if not items:
        raise GatewayError(400, "No input messages", "invalid_request_error")
    result = {"model": chat["model"], "instructions": "\n\n".join(instructions) or "You are a helpful assistant.",
              "input": items, "stream": True, "store": False}
    apply_response_controls(result, chat)
    for key in ["temperature", "top_p", "parallel_tool_calls"]:
        if key in chat:
            result[key] = chat[key]
    if "max_completion_tokens" in chat or "max_tokens" in chat:
        result["max_output_tokens"] = chat.get("max_completion_tokens", chat.get("max_tokens"))
    tools = chat.get("tools", [])
    if not isinstance(tools, list):
        raise GatewayError(400, "tools must be an array", "invalid_request_error")
    for tool in tools:
        fn = tool.get("function") if isinstance(tool, dict) else None
        if not isinstance(fn, dict) or tool.get("type") != "function" or not isinstance(fn.get("name"), str):
            raise GatewayError(400, "Codex Chat supports function tools only", "invalid_request_error")
        result.setdefault("tools", []).append({"type": "function", **fn})
    choice = chat.get("tool_choice")
    if isinstance(choice, dict):
        if choice.get("type") != "function" or not isinstance(choice.get("function"), dict) or not isinstance(choice["function"].get("name"), str):
            raise GatewayError(400, "Invalid tool_choice", "invalid_request_error")
        result["tool_choice"] = {"type": "function", "name": choice["function"]["name"]}
    elif choice is not None:
        if choice not in ("auto", "none", "required"):
            raise GatewayError(400, "Invalid tool_choice", "invalid_request_error")
        result["tool_choice"] = choice
    options = chat.get("stream_options")
    if options is not None and (not isinstance(options, dict) or set(options) - {"include_usage"} or not isinstance(options.get("include_usage", False), bool)):
        raise GatewayError(400, "Only stream_options.include_usage is supported", "invalid_request_error")
    return result


async def response_bytes(response: Response):
    if isinstance(response, StreamingResponse):
        try:
            async for chunk in response.body_iterator:
                yield chunk.encode() if isinstance(chunk, str) else chunk
        finally:
            close = getattr(response.body_iterator, "aclose", None)
            if close:
                await close()
    else:
        yield response.body


def usage(response: dict) -> dict:
    value = response.get("usage") or {}
    prompt, output = value.get("input_tokens", 0), value.get("output_tokens", 0)
    return {"prompt_tokens": prompt, "completion_tokens": output, "total_tokens": value.get("total_tokens", prompt + output),
            "prompt_tokens_details": value.get("input_tokens_details", {}),
            "completion_tokens_details": value.get("output_tokens_details", {})}


def completed_chat(response: dict, model: str) -> dict:
    texts, tools = [], []
    for item in response.get("output", []):
        if item.get("type") == "function_call":
            tools.append({"id": item.get("call_id", item.get("id")), "type": "function", "function": {
                "name": item["name"], "arguments": item.get("arguments", "{}")}})
        elif item.get("type") == "message":
            texts.extend(c["text"] for c in item.get("content", []) if c.get("type") == "output_text")
    message = {"role": "assistant", "content": "".join(texts) if texts else None}
    if tools:
        message["tool_calls"] = tools
    reason = "length" if response.get("status") == "incomplete" else "tool_calls" if tools else "stop"
    return {"id": response.get("id", "chatcmpl-" + uuid.uuid4().hex), "object": "chat.completion", "created": int(time.time()),
            "model": model, "choices": [{"index": 0, "message": message, "finish_reason": reason}], "usage": usage(response)}


async def codex_chat_response(response: Response, model: str, stream: bool, include_usage: bool) -> Response:
    if response.status_code >= 400:
        return response
    if not stream:
        source = response_bytes(response)
        try:
            text_parts = []
            async for event in json_sse(source):
                if event.get("type") == "response.output_text.delta":
                    text_parts.append(event.get("delta", ""))
                if event.get("type") in {"response.completed", "response.incomplete"}:
                    completed = event["response"]
                    if not completed.get("output") and text_parts:
                        completed = {**completed, "output": [{"type": "message", "content": [{"type": "output_text", "text": "".join(text_parts)}]}]}
                    return JSONResponse(completed_chat(completed, model))
                if event.get("type") in {"error", "response.failed"}:
                    raise ValueError("Upstream error")
        except (ValueError, KeyError, TypeError) as exc:
            raise GatewayError(502, "Invalid Codex response stream", "upstream_protocol_error") from exc
        finally:
            await source.aclose()
        raise GatewayError(502, "Codex stream ended without completion", "upstream_protocol_error")

    async def generate():
        completion_id = "chatcmpl-" + uuid.uuid4().hex
        created = int(time.time())
        tool_indices = {}

        def chunk(delta, reason=None):
            return {"id": completion_id, "object": "chat.completion.chunk", "created": created, "model": model,
                    "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}
        yield sse(chunk({"role": "assistant", "content": ""}))
        source = response_bytes(response)
        try:
            async for event in json_sse(source):
                kind = event.get("type")
                if kind == "response.output_text.delta":
                    yield sse(chunk({"content": event["delta"]}))
                elif kind == "response.output_item.added" and event.get("item", {}).get("type") == "function_call":
                    item = event["item"]
                    index = len(tool_indices)
                    tool_indices[event["output_index"]] = index
                    yield sse(chunk({"tool_calls": [{"index": index, "id": item.get("call_id", item.get("id")), "type": "function",
                        "function": {"name": item["name"], "arguments": item.get("arguments", "")}}]}))
                elif kind == "response.function_call_arguments.delta":
                    yield sse(chunk({"tool_calls": [{"index": tool_indices[event["output_index"]], "function": {"arguments": event["delta"]}}]}))
                elif kind in {"response.completed", "response.incomplete"}:
                    final = completed_chat(event["response"], model)
                    yield sse(chunk({}, final["choices"][0]["finish_reason"]))
                    if include_usage:
                        value = chunk({})
                        value["choices"] = []
                        value["usage"] = final["usage"]
                        yield sse(value)
                    yield b"data: [DONE]\n\n"
                    return
                elif kind in {"error", "response.failed"}:
                    raise ValueError("Upstream error")
            raise ValueError("Truncated stream")
        except (ValueError, KeyError, TypeError, httpx.HTTPError):
            yield sse({"error": {"type": "upstream_protocol_error", "message": "Codex stream failed or ended prematurely"}})
        finally:
            await source.aclose()
    return StreamingResponse(generate(), media_type="text/event-stream")
