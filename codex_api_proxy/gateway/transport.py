from __future__ import annotations

from collections.abc import AsyncIterator
import json

import httpx
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse

from codex_api_proxy.config import upstream_ssl_verify
from .config import ProviderConfig

HOP_HEADERS = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "trailers", "transfer-encoding", "upgrade", "content-length", "content-encoding",
}
SECRET_QUERY_PARAMS = {"api_key", "key", "access_token", "token", "authorization"}


def new_client(provider: ProviderConfig) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(provider.timeout, connect=min(30, provider.timeout)),
        proxy=provider.proxy, verify=upstream_ssl_verify(), trust_env=False, follow_redirects=False,
    )


def response_headers(headers: httpx.Headers) -> dict[str, str]:
    connection_headers = {x.strip().lower() for x in headers.get("connection", "").split(",")}
    return {k: v for k, v in headers.items() if k.lower() not in HOP_HEADERS | connection_headers}


def query_params(request: Request) -> list[tuple[str, str]]:
    return [(k, v) for k, v in request.query_params.multi_items() if k.lower() not in SECRET_QUERY_PARAMS]


async def relay_response(upstream: httpx.Response) -> Response:
    headers = response_headers(upstream.headers)
    content_type = upstream.headers.get("content-type", "").lower()
    # Binary audio can stream too. Errors are returned with their original status/body.
    if upstream.status_code < 400 and ("text/event-stream" in content_type or content_type.startswith("audio/")):
        async def chunks():
            try:
                async for chunk in upstream.aiter_bytes():
                    yield chunk
            finally:
                await upstream.aclose()
        return StreamingResponse(chunks(), status_code=upstream.status_code, headers=headers)
    try:
        return Response(await upstream.aread(), status_code=upstream.status_code, headers=headers)
    finally:
        await upstream.aclose()


async def json_sse(source: AsyncIterator[bytes]) -> AsyncIterator[dict]:
    """Incrementally decode UTF-8 SSE with LF/CRLF, multiline data and split bytes."""
    import codecs
    decoder = codecs.getincrementaldecoder("utf-8")()
    buffer = ""
    data_lines: list[str] = []

    def consume(line: str) -> dict | None:
        if line.endswith("\r"):
            line = line[:-1]
        if line:
            if line.startswith("data:"):
                data_lines.append(line[5:].removeprefix(" "))
            return None
        if not data_lines:
            return None
        value = "\n".join(data_lines)
        data_lines.clear()
        if value == "[DONE]":
            return None
        parsed = json.loads(value)
        if not isinstance(parsed, dict):
            raise ValueError("SSE data must be a JSON object")
        return parsed

    async for chunk in source:
        buffer += decoder.decode(chunk)
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            event = consume(line)
            if event is not None:
                yield event
    buffer += decoder.decode(b"", final=True)
    if buffer:
        event = consume(buffer)
        if event is not None:
            yield event
    event = consume("")
    if event is not None:
        yield event
