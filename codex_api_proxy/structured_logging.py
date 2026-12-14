from __future__ import annotations

import json
import logging
import time
from collections.abc import Mapping

SENSITIVE_KEYS = {
    "authorization",
    "api_key",
    "access_token",
    "refresh_token",
    "id_token",
    "cookie",
    "set-cookie",
    "x-api-key",
}


def redact(value: object) -> object:
    if isinstance(value, Mapping):
        redacted: dict[str, object] = {}
        for key, item in value.items():
            text_key = str(key)
            if text_key.lower() in SENSITIVE_KEYS:
                redacted[text_key] = "<redacted>"
            else:
                redacted[text_key] = redact(item)
        return redacted
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def emit_event(
    logger: logging.Logger,
    event: str,
    payload: Mapping[str, object],
    *,
    level: int = logging.INFO,
    log_format: str = "text",
) -> None:
    body: dict[str, object] = {
        "ts": round(time.time(), 3),
        "event": event,
        **dict(redact(payload)),
    }
    message = json.dumps(body, ensure_ascii=False, sort_keys=True)
    if log_format == "json":
        logger.log(level, message)
    else:
        logger.log(level, "%s %s", event, message)
