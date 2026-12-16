from __future__ import annotations

import json
import time
import uuid

import httpx
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse

from .adapters import OpenAIAdapter
from .errors import GatewayError
from .transport import json_sse, relay_response


def invalid(message: str) -> GatewayError:
    return GatewayError(400, message, "invalid_request_error")


def content_blocks(content: object) -> list[dict]:
    if content is None:
        return []
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    if not isinstance(content, list):
        raise invalid("Message content must be a string or an array")
    blocks = []
    for part in content:
        if not isinstance(part, dict):
            raise invalid("Content parts must be objects")
        kind = part.get("type")
        if kind == "text" and isinstance(part.get("text"), str):
            blocks.append({"type": "text", "text": part["text"]})
        elif kind == "image_url":
            image = part.get("image_url")
            url = image.get("url") if isinstance(image, dict) else image
            if not isinstance(url, str):
                raise invalid("image_url requires a URL")
            if url.startswith("data:") and ";base64," in url:
                media_type, data = url[5:].split(";base64,", 1)
                if not media_type.startswith("image/") or not data:
                    raise invalid("Expected a base64 image data URL")
                source = {"type": "base64", "media_type": media_type, "data": data}
            elif url.startswith("https://") or url.startswith("http://"):
                source = {"type": "url", "url": url}
            else:
                raise invalid("Unsupported image URL")
            blocks.append({"type": "image", "source": source})
        else:
            raise invalid("Unsupported content part in Chat to Anthropic conversion")
    return blocks


def chat_to_anthropic(chat: dict) -> dict:
    supported = {"model", "messages", "stream", "max_tokens", "max_completion_tokens", "temperature", "top_p", "stop",
                 "tools", "tool_choice", "parallel_tool_calls", "stream_options", "n"}
    unknown = set(chat) - supported
    if unknown:
        raise invalid("Unsupported Chat fields for Anthropic: " + ", ".join(sorted(unknown)))
    if chat.get("n", 1) != 1:
        raise invalid("Anthropic conversion supports n=1")
    messages = chat.get("messages")
    if not isinstance(messages, list) or not messages:
        raise invalid("messages must be a nonempty array")
    converted = []
    system = []
    for message in messages:
        if not isinstance(message, dict):
            raise invalid("Each message must be an object")
        role = message.get("role")
        if role in {"system", "developer"}:
            blocks = content_blocks(message.get("content"))
            if any(x["type"] != "text" for x in blocks):
                raise invalid("System messages must contain text")
            system.extend(blocks)
            continue
        if role == "tool":
            if not isinstance(message.get("tool_call_id"), str) or not message["tool_call_id"]:
                raise invalid("Tool results require tool_call_id")
            role = "user"
            blocks = [{"type": "tool_result", "tool_use_id": message["tool_call_id"],
                       "content": content_blocks(message.get("content"))}]
        elif role in {"user", "assistant"}:
            blocks = content_blocks(message.get("content"))
            calls = message.get("tool_calls", [])
            if not isinstance(calls, list) or (calls and role != "assistant"):
                raise invalid("Only assistant messages can contain tool_calls")
            for call in calls:
                if not isinstance(call, dict) or call.get("type") != "function" or not isinstance(call.get("function"), dict):
                    raise invalid("Only function tool calls are supported")
                function = call["function"]
                try:
                    arguments = json.loads(function.get("arguments", "{}"))
                except (TypeError, json.JSONDecodeError) as exc:
                    raise invalid("Tool arguments must be a JSON object") from exc
                if not isinstance(arguments, dict) or not isinstance(call.get("id"), str) or not call["id"] or not isinstance(function.get("name"), str) or not function["name"]:
                    raise invalid("Tool calls require id, name and JSON object arguments")
                blocks.append({"type": "tool_use", "id": call["id"], "name": function["name"], "input": arguments})
        else:
            raise invalid("Unsupported message role")
        if not blocks:
            raise invalid("Messages must contain text, images or tool calls")
        if converted and converted[-1]["role"] == role:
            converted[-1]["content"].extend(blocks)
        else:
            converted.append({"role": role, "content": blocks})
    if not converted:
        raise invalid("At least one user or assistant message is required")
    max_tokens = chat.get("max_completion_tokens", chat.get("max_tokens", 1024))
    if type(max_tokens) is not int or max_tokens <= 0:
        raise invalid("max_tokens must be a positive integer")
    payload = {"model": chat["model"], "messages": converted, "max_tokens": max_tokens, "stream": chat.get("stream", False)}
    if system:
        payload["system"] = system
    for field in ("temperature", "top_p"):
        if field in chat:
            payload[field] = chat[field]
    if chat.get("stop") is not None:
        stop = chat["stop"]
        if isinstance(stop, str):
            stop = [stop]
        if not isinstance(stop, list) or any(not isinstance(x, str) for x in stop):
            raise invalid("stop must be a string or an array of strings")
        payload["stop_sequences"] = stop
    tools = chat.get("tools", [])
    if not isinstance(tools, list):
        raise invalid("tools must be an array")
    for tool in tools:
        if not isinstance(tool, dict) or tool.get("type") != "function" or not isinstance(tool.get("function"), dict):
            raise invalid("Anthropic conversion supports function tools only")
        function = tool["function"]
        if not isinstance(function.get("name"), str) or not function["name"]:
            raise invalid("Function tools require a name")
        converted_tool = {"name": function["name"], "input_schema": function.get("parameters", {"type": "object"})}
        if "description" in function:
            converted_tool["description"] = function["description"]
        if function.get("strict"):
            raise invalid("strict function schemas are not implemented for Anthropic conversion")
        payload.setdefault("tools", []).append(converted_tool)
    choice = chat.get("tool_choice")
    if isinstance(choice, str):
        mapped = {"auto": "auto", "required": "any", "none": "none"}.get(choice)
        if mapped is None:
            raise invalid("Invalid tool_choice")
        payload["tool_choice"] = {"type": mapped}
    elif isinstance(choice, dict) and choice.get("type") == "function" and isinstance(choice.get("function"), dict) and isinstance(choice["function"].get("name"), str):
        payload["tool_choice"] = {"type": "tool", "name": choice["function"]["name"]}
    elif choice is not None:
        raise invalid("Invalid tool_choice")
    if "parallel_tool_calls" in chat:
        if not isinstance(chat["parallel_tool_calls"], bool):
            raise invalid("parallel_tool_calls must be a boolean")
        if not tools:
            raise invalid("parallel_tool_calls requires tools")
        payload.setdefault("tool_choice", {"type": "auto"})["disable_parallel_tool_use"] = not chat["parallel_tool_calls"]
    options = chat.get("stream_options")
    if options is not None and (not isinstance(options, dict) or set(options) - {"include_usage"} or not isinstance(options.get("include_usage", False), bool)):
        raise invalid("Only stream_options.include_usage is supported")
    return payload


def usage_from_anthropic(usage: dict) -> dict:
    cached = usage.get("cache_read_input_tokens", 0)
    prompt = usage.get("input_tokens", 0) + cached + usage.get("cache_creation_input_tokens", 0)
    output = usage.get("output_tokens", 0)
    return {"prompt_tokens": prompt, "completion_tokens": output, "total_tokens": prompt + output,
            "prompt_tokens_details": {"cached_tokens": cached}}


def finish_reason(value: str | None) -> str:
    return {"tool_use": "tool_calls", "max_tokens": "length", "refusal": "content_filter"}.get(value, "stop")


def anthropic_to_chat(message: dict, model: str) -> dict:
    if not isinstance(message.get("content"), list):
        raise GatewayError(502, "Invalid Anthropic response", "upstream_protocol_error")
    text = []
    tools = []
    for block in message["content"]:
        if block.get("type") == "text":
            text.append(block["text"])
        elif block.get("type") == "tool_use":
            tools.append({"id": block["id"], "type": "function", "function": {
                "name": block["name"], "arguments": json.dumps(block.get("input", {}), ensure_ascii=False)}})
    output = {"role": "assistant", "content": "".join(text) if text else None}
    if tools:
        output["tool_calls"] = tools
    return {"id": message.get("id", "chatcmpl-" + uuid.uuid4().hex), "object": "chat.completion",
            "created": int(time.time()), "model": model,
            "choices": [{"index": 0, "message": output, "finish_reason": finish_reason(message.get("stop_reason"))}],
            "usage": usage_from_anthropic(message.get("usage", {}))}


def sse(payload: dict) -> bytes:
    return ("data: " + json.dumps(payload, ensure_ascii=False) + "\n\n").encode()


async def anthropic_chat_stream(upstream: httpx.Response, model: str, include_usage: bool):
    completion_id = "chatcmpl-" + uuid.uuid4().hex
    created = int(time.time())
    usage = {}
    reason = None
    tools = {}
    started = False

    def chunk(delta: dict, stop: str | None = None) -> dict:
        return {"id": completion_id, "object": "chat.completion.chunk", "created": created,
                "model": model, "choices": [{"index": 0, "delta": delta, "finish_reason": stop}]}

    try:
        async for event in json_sse(upstream.aiter_bytes()):
            kind = event.get("type")
            if kind == "error":
                raise GatewayError(502, "Upstream stream reported an error", "upstream_error")
            if kind == "message_start":
                message = event.get("message", {})
                completion_id = message.get("id", completion_id)
                usage.update(message.get("usage", {}))
                started = True
                yield sse(chunk({"role": "assistant", "content": ""}))
            elif kind == "content_block_start":
                block = event["content_block"]
                if block.get("type") == "tool_use":
                    index = len(tools)
                    tools[event["index"]] = index
                    yield sse(chunk({"tool_calls": [{"index": index, "id": block["id"], "type": "function",
                        "function": {"name": block["name"], "arguments": ""}}]}))
                elif block.get("type") == "text" and block.get("text"):
                    yield sse(chunk({"content": block["text"]}))
            elif kind == "content_block_delta":
                delta = event["delta"]
                if delta.get("type") == "text_delta":
                    yield sse(chunk({"content": delta["text"]}))
                elif delta.get("type") == "input_json_delta":
                    yield sse(chunk({"tool_calls": [{"index": tools[event["index"]], "function": {"arguments": delta["partial_json"]}}]}))
            elif kind == "message_delta":
                reason = event.get("delta", {}).get("stop_reason") or reason
                usage.update(event.get("usage", {}))
            elif kind == "message_stop":
                if not started or reason is None:
                    raise GatewayError(502, "Incomplete upstream stream", "upstream_protocol_error")
                yield sse(chunk({}, finish_reason(reason)))
                if include_usage:
                    final = chunk({})
                    final["choices"] = []
                    final["usage"] = usage_from_anthropic(usage)
                    yield sse(final)
                yield b"data: [DONE]\n\n"
                return
        raise GatewayError(502, "Upstream stream ended before message_stop", "upstream_protocol_error")
    except (httpx.HTTPError, ValueError, KeyError, TypeError, GatewayError) as exc:
        code = exc.code if isinstance(exc, GatewayError) else "upstream_protocol_error"
        yield sse({"error": {"type": code, "message": "Upstream stream failed or ended prematurely"}})
    finally:
        await upstream.aclose()


class AnthropicAdapter(OpenAIAdapter):
    native_roots = ("messages", "files", "skills", "models")
    def headers(self, request: Request) -> dict[str, str]:
        headers = httpx.Headers(self.provider.headers)
        key = self.credential()
        if key:
            headers["x-api-key"] = key
        headers["content-type"] = "application/json"
        headers["x-request-id"] = request.state.request_id
        headers.setdefault("anthropic-version", request.headers.get("anthropic-version", "2023-06-01"))
        if request.headers.get("anthropic-beta"):
            headers["anthropic-beta"] = request.headers["anthropic-beta"]
        return dict(headers)

    async def handle(self, endpoint: str, payload: dict, request: Request) -> Response:
        if self.supports_native(endpoint):
            return await self.native(endpoint, request, body=json.dumps(payload).encode())
        converted = chat_to_anthropic(payload)
        upstream = await self.send("messages", converted, request)
        if upstream.status_code >= 400:
            return await relay_response(upstream)
        if payload.get("stream"):
            if "text/event-stream" not in upstream.headers.get("content-type", ""):
                await upstream.aclose()
                raise GatewayError(502, "Expected Anthropic SSE stream", "upstream_protocol_error")
            include_usage = bool(payload.get("stream_options", {}).get("include_usage"))
            return StreamingResponse(anthropic_chat_stream(upstream, payload["model"], include_usage), media_type="text/event-stream")
        try:
            body = json.loads(await upstream.aread())
            if not isinstance(body, dict):
                raise ValueError("Expected object")
            return JSONResponse(anthropic_to_chat(body, payload["model"]))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise GatewayError(502, "Invalid Anthropic response", "upstream_protocol_error") from exc
        finally:
            await upstream.aclose()
