from __future__ import annotations

import json
import time
import uuid
from typing import AsyncIterator

from codex_api_proxy.sse_utils import parse_sse_chunk
from codex_api_proxy.sse_utils import parse_sse_events

DEFAULT_INSTRUCTIONS = "You are a helpful assistant."


class ChatCompletionError(ValueError):
    """Raised when a chat completion request cannot be converted."""


def chat_to_responses_request(
    chat: dict,
    *,
    default_reasoning_effort: str | None = None,
    default_verbosity: str | None = None,
    default_service_tier: str | None = None,
) -> dict:
    model = chat.get("model")
    if not isinstance(model, str) or not model.strip():
        raise ChatCompletionError("model is required")

    messages = chat.get("messages")
    if not isinstance(messages, list) or not messages:
        raise ChatCompletionError("messages is required")

    instructions_parts: list[str] = []
    input_items: list[dict] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        text = message_content_to_text(message.get("content", ""))
        if role == "system":
            if text:
                instructions_parts.append(text)
            continue
        if role == "user":
            input_items.append(
                {
                    "type": "message",
                    "role": "user",
                    "content": message_content_to_response_content(message.get("content", "")),
                }
            )
            continue
        if role == "assistant":
            input_items.append(
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": text}],
                }
            )

    if not input_items:
        raise ChatCompletionError("at least one user or assistant message is required")

    instructions = "\n\n".join(instructions_parts) if instructions_parts else DEFAULT_INSTRUCTIONS
    payload = {
        "model": model,
        "instructions": instructions,
        "input": input_items,
        "stream": True,
        "store": False,
    }
    apply_response_controls(
        payload,
        chat,
        default_reasoning_effort=default_reasoning_effort,
        default_verbosity=default_verbosity,
        default_service_tier=default_service_tier,
    )
    return payload


def apply_response_controls(
    payload: dict,
    chat: dict,
    *,
    default_reasoning_effort: str | None = None,
    default_verbosity: str | None = None,
    default_service_tier: str | None = None,
) -> None:
    reasoning = _dict_value(chat.get("reasoning"))
    effort = _string_value(chat.get("reasoning_effort")) or _string_value(chat.get("model_reasoning_effort"))
    if not effort:
        effort = default_reasoning_effort
    if effort:
        reasoning = dict(reasoning or {})
        reasoning.setdefault("effort", effort)
    if reasoning:
        payload["reasoning"] = reasoning

    text = _dict_value(chat.get("text"))
    verbosity = (
        _string_value(chat.get("verbosity"))
        or _string_value(chat.get("text_verbosity"))
        or _string_value(chat.get("model_verbosity"))
        or default_verbosity
    )
    if verbosity:
        text = dict(text or {})
        text.setdefault("verbosity", verbosity)
    if text:
        payload["text"] = text

    service_tier = _string_value(chat.get("service_tier")) or default_service_tier
    if service_tier:
        payload["service_tier"] = service_tier


def _dict_value(value: object) -> dict | None:
    if isinstance(value, dict):
        return dict(value)
    return None


def _string_value(value: object) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def message_content_to_text(content: object) -> str:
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
        text = item.get("text")
        if isinstance(text, str):
            parts.append(text)
    return "".join(parts)


def message_content_to_response_content(content: object) -> list[dict[str, str]]:
    if isinstance(content, str):
        return [{"type": "input_text", "text": content}]
    if not isinstance(content, list):
        return [{"type": "input_text", "text": ""}]

    parts: list[dict[str, str]] = []
    for item in content:
        if isinstance(item, str):
            parts.append({"type": "input_text", "text": item})
            continue
        if not isinstance(item, dict):
            continue

        part_type = item.get("type")
        text = item.get("text")
        if part_type in {"text", "input_text"} and isinstance(text, str):
            parts.append({"type": "input_text", "text": text})
            continue

        image_part = _image_content_part(item)
        if image_part:
            parts.append(image_part)

    return parts or [{"type": "input_text", "text": ""}]


def _image_content_part(item: dict) -> dict[str, str] | None:
    part_type = item.get("type")
    if part_type == "image_url":
        image_url = item.get("image_url")
        url: object
        detail: object = item.get("detail")
        if isinstance(image_url, dict):
            url = image_url.get("url")
            detail = image_url.get("detail", detail)
        else:
            url = image_url
        if not isinstance(url, str):
            return None
        part = {"type": "input_image", "image_url": url}
        if isinstance(detail, str):
            part["detail"] = detail
        return part

    if part_type == "input_image":
        part = {"type": "input_image"}
        image_url = item.get("image_url")
        file_id = item.get("file_id")
        detail = item.get("detail")
        if isinstance(image_url, str):
            part["image_url"] = image_url
        if isinstance(file_id, str):
            part["file_id"] = file_id
        if isinstance(detail, str):
            part["detail"] = detail
        if "image_url" not in part and "file_id" not in part:
            return None
        return part

    return None


def extract_output_text(response: dict) -> str:
    chunks: list[str] = []
    for item in response.get("output", []):
        if not isinstance(item, dict):
            continue
        for content in item.get("content", []):
            if not isinstance(content, dict):
                continue
            text = content.get("text")
            if isinstance(text, str):
                chunks.append(text)
    return "".join(chunks).strip()


def extract_output_text_from_events(events: list[dict]) -> str:
    completed_text = ""
    delta_chunks: list[str] = []
    for event in events:
        event_type = event.get("type")
        if event_type == "response.output_text.delta":
            delta = event.get("delta")
            if isinstance(delta, str):
                delta_chunks.append(delta)
        elif event_type == "response.completed":
            response = event.get("response")
            if isinstance(response, dict):
                completed_text = extract_output_text(response)
    return (completed_text or "".join(delta_chunks)).strip()


def build_chat_completion(
    *,
    completion_id: str,
    model: str,
    content: str,
    finish_reason: str = "stop",
) -> dict:
    return {
        "id": completion_id,
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": finish_reason,
            }
        ],
    }


def build_chat_completion_chunk(
    *,
    completion_id: str,
    model: str,
    delta: dict[str, str],
    finish_reason: str | None = None,
) -> dict:
    return {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }


def encode_chat_sse(payload: dict) -> bytes:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")


async def stream_chat_completion_chunks(
    upstream_bytes: AsyncIterator[bytes],
    *,
    model: str,
) -> AsyncIterator[bytes]:
    completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
    sent_role = False
    buffer = bytearray()

    async for chunk in upstream_bytes:
        events, buffer = parse_sse_chunk(chunk, buffer)
        for event in events:
            event_type = event.get("type")
            if event_type == "response.output_text.delta":
                delta_text = event.get("delta")
                delta: dict[str, str] = {}
                if not sent_role:
                    delta["role"] = "assistant"
                    sent_role = True
                if isinstance(delta_text, str) and delta_text:
                    delta["content"] = delta_text
                if delta:
                    yield encode_chat_sse(
                        build_chat_completion_chunk(
                            completion_id=completion_id,
                            model=model,
                            delta=delta,
                        )
                    )
            elif event_type == "response.completed":
                yield encode_chat_sse(
                    build_chat_completion_chunk(
                        completion_id=completion_id,
                        model=model,
                        delta={},
                        finish_reason="stop",
                    )
                )
                yield b"data: [DONE]\n\n"
                return
            elif event_type == "error":
                message = "upstream responses stream failed"
                error = event.get("error")
                if isinstance(error, dict) and isinstance(error.get("message"), str):
                    message = error["message"]
                raise ChatCompletionError(message)

    if buffer:
        events = parse_sse_events(buffer.decode("utf-8", errors="replace"))
        if any(event.get("type") == "response.completed" for event in events):
            yield encode_chat_sse(
                build_chat_completion_chunk(
                    completion_id=completion_id,
                    model=model,
                    delta={},
                    finish_reason="stop",
                )
            )
            yield b"data: [DONE]\n\n"
            return

    yield encode_chat_sse(
        build_chat_completion_chunk(
            completion_id=completion_id,
            model=model,
            delta={},
            finish_reason="stop",
        )
    )
    yield b"data: [DONE]\n\n"
