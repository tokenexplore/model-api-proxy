"""Same-protocol transport. Payloads and SSE events are opaque to the proxy."""
from __future__ import annotations

import httpx
from starlette.responses import Response, StreamingResponse
from starlette.background import BackgroundTask

from starlette.requests import Request

from .errors import GatewayError
from .transport import HOP_HEADERS, query_params, response_headers


async def relay_native(upstream):
    if upstream.is_stream_consumed:
        # Preloaded responses (e.g. mock transports) have already been decoded.
        await upstream.aclose()
        return Response(upstream.content, status_code=upstream.status_code, headers=response_headers(upstream.headers))
    connection = {x.strip().lower() for x in upstream.headers.get('connection', '').split(',')}
    blocked = (HOP_HEADERS - {'content-encoding'}) | connection
    headers = {k: v for k, v in upstream.headers.items() if k.lower() not in blocked}

    async def close():
        import anyio
        with anyio.CancelScope(shield=True):
            await upstream.aclose()

    async def chunks():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await close()
    return StreamingResponse(chunks(), status_code=upstream.status_code, headers=headers,
                             background=BackgroundTask(close))


def forward_headers(request, credentials):
    connection = {x.strip().lower() for x in request.headers.get("connection", "").split(",")}
    blocked = (HOP_HEADERS - {"content-encoding"}) | connection | {"host", "authorization", "x-api-key", "cookie"}
    headers = httpx.Headers({k: v for k, v in request.headers.items() if k.lower() not in blocked})
    headers.update(credentials)
    if request.headers.get("content-type"):
        headers["content-type"] = request.headers["content-type"]
    else:
        headers.pop("content-type", None)
    return dict(headers)


async def forward_native(adapter, endpoint: str, request: Request, *, body: bytes | None = None):
    if any(part in {".", "..", ""} for part in endpoint.split("/")) or "\\" in endpoint:
        raise GatewayError(400, "Invalid upstream path", "invalid_request_error")
    content = await request.body() if body is None else body
    auth = await adapter.native_credentials(request)
    for attempt in range(2):
        headers = forward_headers(request, auth[1])
        upstream = await adapter.client.send(adapter.client.build_request(
            request.method, f"{auth[0].rstrip('/')}/{endpoint}", content=content,
            headers=headers, params=query_params(request)), stream=True)
        if upstream.status_code == 401 and attempt == 0:
            try:
                refreshed = await adapter.refresh_native_credentials(auth)
            except BaseException:
                await upstream.aclose()
                raise
            if refreshed is not None:
                await upstream.aclose()
                auth = refreshed
                continue
        return await relay_native(upstream)
