from __future__ import annotations

import json
import uuid
from typing import AsyncIterator

from codex_api_proxy.chat_completions import DEFAULT_INSTRUCTIONS
from codex_api_proxy.chat_completions import apply_response_controls
from codex_api_proxy.chat_completions import extract_output_text_from_events
from codex_api_proxy.sse_utils import parse_sse_chunk
from codex_api_proxy.sse_utils import parse_sse_events


class AnthropicMessageError(ValueError):
    """Raised when an Anthropic Messages request cannot be converted."""


def anthropic_to_responses_request(
    message: dict,
    *,
    default_reasoning_effort: str | None = None,
    default_verbosity: str | None = None,
    default_service_tier: str | None = None,
) -> dict:
    model = message.get("model")
    if not isinstance(model, str) or not model.strip():
        raise AnthropicMessageError("model is required")

    messages = message.get("messages")
    if not isinstance(messages, list) or not messages:
        raise AnthropicMessageError("messages is required")

    input_items: list[dict[str, object]] = []
    for item in messages:
        if not isinstance(item, dict):
            continue
        input_items.extend(anthropic_message_to_response_items(item))

    if not input_items:
        raise AnthropicMessageError("at least one user or assistant message is required")

    payload = {
        "model": model.strip(),
        "instructions": anthropic_system_to_text(message.get("system")) or DEFAULT_INSTRUCTIONS,
        "input": input_items,
        "stream": True,
        "store": False,
    }
    tools = anthropic_tools_to_responses_tools(message.get("tools"))
    if tools:
        payload["tools"] = tools
    apply_response_controls(
        payload,
        message,
        default_reasoning_effort=default_reasoning_effort,
        default_verbosity=default_verbosity,
        default_service_tier=default_service_tier,
    )
    return payload


def anthropic_message_to_response_items(message: dict) -> list[dict[str, object]]:
    role = message.get("role")
    content = message.get("content", "")

    if role == "user":
        return anthropic_user_content_to_response_items(content)
    if role == "assistant":
        return anthropic_assistant_content_to_response_items(content)
    return []


def anthropic_user_content_to_response_items(content: object) -> list[dict[str, object]]:
    if _has_content_block(content, "tool_result"):
        items: list[dict[str, object]] = []
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            tool_use_id = block.get("tool_use_id")
            if not isinstance(tool_use_id, str) or not tool_use_id:
                continue
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": tool_use_id,
                    "output": anthropic_content_to_text(block.get("content", "")),
                }
            )
        return items

    return [
        {
            "type": "message",
            "role": "user",
            "content": anthropic_content_to_response_content(content, user=True),
        }
    ]


def anthropic_assistant_content_to_response_items(content: object) -> list[dict[str, object]]:
    if _has_content_block(content, "tool_use"):
        items: list[dict[str, object]] = []
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            tool_use_id = block.get("id")
            name = block.get("name")
            if not isinstance(tool_use_id, str) or not tool_use_id or not isinstance(name, str) or not name:
                continue
            items.append(
                {
                    "type": "function_call",
                    "call_id": tool_use_id,
                    "name": name,
                    "arguments": _json_arguments(block.get("input")),
                }
            )
        return items

    return [
        {
            "type": "message",
            "role": "assistant",
            "content": anthropic_content_to_response_content(content, user=False),
        }
    ]


def anthropic_tools_to_responses_tools(tools: object) -> list[dict[str, object]]:
    if not isinstance(tools, list):
        return []

    converted: list[dict[str, object]] = []
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        name = tool.get("name")
        if not isinstance(name, str) or not name:
            continue
        response_tool: dict[str, object] = {"type": "function", "name": name}
        description = tool.get("description")
        if isinstance(description, str):
            response_tool["description"] = description
        input_schema = tool.get("input_schema")
        response_tool["parameters"] = input_schema if isinstance(input_schema, dict) else {"type": "object"}
        converted.append(response_tool)
    return converted


def _has_content_block(content: object, block_type: str) -> bool:
    return isinstance(content, list) and any(
        isinstance(block, dict) and block.get("type") == block_type for block in content
    )


def _json_arguments(value: object) -> str:
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return "{}"


def anthropic_system_to_text(system: object) -> str:
    if isinstance(system, str):
        return system
    return anthropic_content_to_text(system)


def anthropic_content_to_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""

    parts: list[str] = []
    for item in content:
        if isinstance(item, str):
            parts.append(item)
            continue
        if not isinstance(item, dict):
            continue
        if item.get("type") == "text" and isinstance(item.get("text"), str):
            parts.append(item["text"])
            continue
        if item.get("type") == "tool_result":
            parts.append(anthropic_content_to_text(item.get("content", "")))
    return "".join(parts)


def anthropic_content_to_response_content(content: object, *, user: bool) -> list[dict[str, str]]:
    text_type = "input_text" if user else "output_text"
    if isinstance(content, str):
        return [{"type": text_type, "text": content}]
    if not isinstance(content, list):
        return [{"type": text_type, "text": ""}]

    parts: list[dict[str, str]] = []
    for item in content:
        if isinstance(item, str):
            parts.append({"type": text_type, "text": item})
            continue
        if not isinstance(item, dict):
            continue

        part_type = item.get("type")
        if part_type == "text" and isinstance(item.get("text"), str):
            parts.append({"type": text_type, "text": item["text"]})
            continue
        if user and part_type == "image":
            image_part = _anthropic_image_to_response_part(item)
            if image_part:
                parts.append(image_part)
            continue
        if user and part_type == "tool_result":
            tool_text = anthropic_content_to_text(item.get("content", ""))
            if tool_text:
                parts.append({"type": "input_text", "text": tool_text})

    return parts or [{"type": text_type, "text": ""}]


def _anthropic_image_to_response_part(item: dict) -> dict[str, str] | None:
    source = item.get("source")
    if not isinstance(source, dict):
        return None

    if source.get("type") == "base64":
        media_type = source.get("media_type")
        data = source.get("data")
        if isinstance(media_type, str) and isinstance(data, str):
            return {"type": "input_image", "image_url": f"data:{media_type};base64,{data}"}

    if source.get("type") == "url" and isinstance(source.get("url"), str):
        return {"type": "input_image", "image_url": source["url"]}

    return None


def build_anthropic_message(
    *,
    message_id: str,
    model: str,
    content: str,
    stop_reason: str = "end_turn",
) -> dict[str, object]:
    return {
        "id": message_id,
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [{"type": "text", "text": content}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 0, "output_tokens": 0},
    }


def responses_events_to_anthropic_message(events: list[dict], *, model: str) -> dict[str, object]:
    completed_response = _completed_response_from_events(events)
    if completed_response:
        content = response_output_to_anthropic_content(completed_response.get("output", []))
        if content:
            return {
                "id": _message_id_from_response(completed_response),
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": content,
                "stop_reason": "tool_use" if any(block.get("type") == "tool_use" for block in content) else "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 0, "output_tokens": 0},
            }

    return build_anthropic_message(
        message_id=_message_id_from_events(events),
        model=model,
        content=extract_output_text_from_events(events),
    )


def response_output_to_anthropic_content(output: object) -> list[dict[str, object]]:
    if not isinstance(output, list):
        return []

    content: list[dict[str, object]] = []
    text_parts: list[str] = []
    for item in output:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "function_call":
            if text_parts:
                content.append({"type": "text", "text": "".join(text_parts)})
                text_parts = []
            tool_use = response_function_call_to_anthropic_tool_use(item)
            if tool_use:
                content.append(tool_use)
            continue
        for block in item.get("content", []):
            if not isinstance(block, dict):
                continue
            text = block.get("text")
            if isinstance(text, str):
                text_parts.append(text)

    if text_parts:
        content.append({"type": "text", "text": "".join(text_parts)})
    return content


def response_function_call_to_anthropic_tool_use(item: dict) -> dict[str, object] | None:
    name = item.get("name")
    if not isinstance(name, str) or not name:
        return None
    call_id = item.get("call_id") or item.get("id")
    if not isinstance(call_id, str) or not call_id:
        call_id = f"call_{uuid.uuid4().hex[:24]}"
    return {
        "type": "tool_use",
        "id": call_id,
        "name": name,
        "input": _parse_tool_arguments(item.get("arguments")),
    }


def _parse_tool_arguments(arguments: object) -> dict[str, object]:
    if isinstance(arguments, dict):
        return arguments
    if not isinstance(arguments, str) or not arguments.strip():
        return {}
    try:
        parsed = json.loads(arguments)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


async def stream_anthropic_message_events(upstream_bytes: AsyncIterator[bytes], *, model: str) -> AsyncIterator[bytes]:
    message_id = f"msg_{uuid.uuid4().hex[:24]}"
    yield encode_anthropic_sse(
        "message_start",
        {
            "type": "message_start",
            "message": build_anthropic_message(message_id=message_id, model=model, content="", stop_reason=None),
        },
    )

    buffer = bytearray()
    block_index = 0
    text_block_open = False
    saw_tool_use = False
    async for chunk in upstream_bytes:
        events, buffer = parse_sse_chunk(chunk, buffer)
        for event in events:
            event_type = event.get("type")
            if event_type == "response.output_text.delta":
                delta = event.get("delta")
                if isinstance(delta, str) and delta:
                    if not text_block_open:
                        yield encode_anthropic_sse(
                            "content_block_start",
                            {
                                "type": "content_block_start",
                                "index": block_index,
                                "content_block": {"type": "text", "text": ""},
                            },
                        )
                        text_block_open = True
                    yield encode_anthropic_sse(
                        "content_block_delta",
                        {
                            "type": "content_block_delta",
                            "index": block_index,
                            "delta": {"type": "text_delta", "text": delta},
                        },
                    )
            elif event_type == "response.output_item.done":
                item = event.get("item")
                if isinstance(item, dict) and item.get("type") == "function_call":
                    if text_block_open:
                        yield encode_anthropic_sse(
                            "content_block_stop",
                            {"type": "content_block_stop", "index": block_index},
                        )
                        block_index += 1
                        text_block_open = False
                    tool_use = response_function_call_to_anthropic_tool_use(item)
                    if tool_use:
                        saw_tool_use = True
                        arguments = item.get("arguments")
                        partial_json = arguments if isinstance(arguments, str) else json.dumps(tool_use["input"])
                        yield encode_anthropic_sse(
                            "content_block_start",
                            {
                                "type": "content_block_start",
                                "index": block_index,
                                "content_block": {
                                    "type": "tool_use",
                                    "id": tool_use["id"],
                                    "name": tool_use["name"],
                                    "input": {},
                                },
                            },
                        )
                        if partial_json:
                            yield encode_anthropic_sse(
                                "content_block_delta",
                                {
                                    "type": "content_block_delta",
                                    "index": block_index,
                                    "delta": {"type": "input_json_delta", "partial_json": partial_json},
                                },
                            )
                        yield encode_anthropic_sse(
                            "content_block_stop",
                            {"type": "content_block_stop", "index": block_index},
                        )
                        block_index += 1
            elif event_type == "response.completed":
                if text_block_open:
                    yield encode_anthropic_sse(
                        "content_block_stop",
                        {"type": "content_block_stop", "index": block_index},
                    )
                for stop_event in _anthropic_stream_stop_events("tool_use" if saw_tool_use else "end_turn"):
                    yield stop_event
                return
            elif event_type == "error":
                message = "upstream responses stream failed"
                error = event.get("error")
                if isinstance(error, dict) and isinstance(error.get("message"), str):
                    message = error["message"]
                raise AnthropicMessageError(message)

    if buffer:
        events = parse_sse_events(buffer.decode("utf-8", errors="replace"))
        if any(event.get("type") == "response.completed" for event in events):
            if text_block_open:
                yield encode_anthropic_sse(
                    "content_block_stop",
                    {"type": "content_block_stop", "index": block_index},
                )
            for stop_event in _anthropic_stream_stop_events("tool_use" if saw_tool_use else "end_turn"):
                yield stop_event
            return

    if text_block_open:
        yield encode_anthropic_sse("content_block_stop", {"type": "content_block_stop", "index": block_index})
    for stop_event in _anthropic_stream_stop_events("tool_use" if saw_tool_use else "end_turn"):
        yield stop_event


def encode_anthropic_sse(event: str, payload: dict[str, object]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")


def _anthropic_stream_stop_events(stop_reason: str) -> list[bytes]:
    return [
        encode_anthropic_sse(
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                "usage": {"output_tokens": 0},
            },
        ),
        encode_anthropic_sse("message_stop", {"type": "message_stop"}),
    ]


def _message_id_from_events(events: list[dict]) -> str:
    response = _completed_response_from_events(events)
    if response:
        return _message_id_from_response(response)
    return f"msg_{uuid.uuid4().hex[:24]}"


def _completed_response_from_events(events: list[dict]) -> dict[str, object] | None:
    for event in events:
        if event.get("type") != "response.completed":
            continue
        response = event.get("response")
        if isinstance(response, dict):
            return response
    return None


def _message_id_from_response(response: dict[str, object]) -> str:
    response_id = response.get("id")
    if isinstance(response_id, str) and response_id:
        return response_id.replace("resp_", "msg_", 1)
    return f"msg_{uuid.uuid4().hex[:24]}"
