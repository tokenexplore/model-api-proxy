from __future__ import annotations

import json


def parse_sse_events(body: str) -> list[dict]:
    events: list[dict] = []
    for block in body.split("\n\n"):
        data_lines = [
            line.removeprefix("data: ")
            for line in block.splitlines()
            if line.startswith("data: ")
        ]
        if not data_lines:
            continue
        payload = "".join(data_lines).strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            events.append(json.loads(payload))
        except json.JSONDecodeError:
            continue
    return events


def parse_sse_chunk(chunk: bytes, buffer: bytearray) -> tuple[list[dict], bytearray]:
    buffer.extend(chunk)
    events: list[dict] = []
    while True:
        separator = buffer.find(b"\n\n")
        if separator < 0:
            break
        block = bytes(buffer[:separator])
        del buffer[: separator + 2]
        text = block.decode("utf-8", errors="replace")
        events.extend(parse_sse_events(text))
    return events, buffer
