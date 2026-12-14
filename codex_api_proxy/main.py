from __future__ import annotations

from contextlib import asynccontextmanager
import json
import logging
import time
import uuid

import httpx
from fastapi import FastAPI
from fastapi import Request
from fastapi import Response
from fastapi.responses import JSONResponse
from fastapi.responses import StreamingResponse

from codex_api_proxy import __version__
from codex_api_proxy.anthropic_messages import AnthropicMessageError
from codex_api_proxy.anthropic_messages import anthropic_to_responses_request
from codex_api_proxy.anthropic_messages import responses_events_to_anthropic_message
from codex_api_proxy.anthropic_messages import stream_anthropic_message_events
from codex_api_proxy.auth import AuthError
from codex_api_proxy.auth import ProxyAuth
from codex_api_proxy.auth import load_proxy_auth_auto_refresh
from codex_api_proxy.auth import refresh_proxy_auth
from codex_api_proxy.chat_completions import ChatCompletionError
from codex_api_proxy.chat_completions import build_chat_completion
from codex_api_proxy.chat_completions import chat_to_responses_request
from codex_api_proxy.chat_completions import extract_output_text_from_events
from codex_api_proxy.chat_completions import stream_chat_completion_chunks
from codex_api_proxy.config import Settings
from codex_api_proxy.config import default_upstream_headers
from codex_api_proxy.config import upstream_client
from codex_api_proxy.config import upstream_https_proxy
from codex_api_proxy.metrics import Metrics
from codex_api_proxy.models import ModelsCache
from codex_api_proxy.models import list_models
from codex_api_proxy.structured_logging import emit_event
from codex_api_proxy.sse_utils import parse_sse_events

HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "content-length",
    "content-encoding",
}

latency_logger = logging.getLogger("codex_api_proxy.latency")
message_logger = logging.getLogger("codex_api_proxy.messages")
uvicorn_logger = logging.getLogger("uvicorn.error")
structured_log_format = "text"


def create_app(settings: Settings | None = None) -> FastAPI:
    global structured_log_format
    settings = settings or Settings.from_env()
    structured_log_format = settings.log_format
    if settings.log_level.lower() == "debug":
        message_logger.setLevel(logging.DEBUG)
        latency_logger.setLevel(logging.INFO)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            client = getattr(app.state, "upstream_client", None)
            if isinstance(client, httpx.AsyncClient) and not client.is_closed:
                await client.aclose()

    app = FastAPI(
        title="Codex API Proxy",
        description="OpenAI-compatible proxy using Codex/OpenAI credentials from ~/.codex/auth.json.",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.started_at = time.monotonic()
    app.state.metrics = Metrics()
    app.state.models_cache = ModelsCache(settings.models_cache_ttl)

    @app.get("/health")
    async def health() -> Response:
        return JSONResponse(
            content={
                "ok": True,
                "version": __version__,
                "uptime_seconds": round(time.monotonic() - app.state.started_at, 3),
            }
        )

    @app.get("/ready")
    async def ready() -> Response:
        try:
            auth = await load_proxy_auth_auto_refresh(
                upstream_proxy=settings.proxy,
                upstream_client_instance=_shared_upstream_client(app, settings),
            )
        except AuthError as exc:
            return JSONResponse(status_code=503, content={"ok": False, "error": str(exc)})
        return JSONResponse(
            content={
                "ok": True,
                "https_proxy": upstream_https_proxy(settings.proxy),
                **auth.public_view(),
            }
        )

    @app.get("/metrics")
    async def metrics() -> dict[str, object]:
        return _metrics(app).snapshot()

    @app.get("/metrics/prometheus")
    async def prometheus_metrics() -> Response:
        return Response(content=_metrics(app).prometheus(), media_type="text/plain; version=0.0.4")

    @app.get("/v1/models")
    @app.get("/models")
    async def proxy_models(request: Request) -> Response:
        if not _authorized(request, settings):
            return _unauthorized()
        try:
            bypass_cache = request.query_params.get("refresh", "").lower() in {"1", "true", "yes"}
            cache = app.state.models_cache
            payload = None if bypass_cache else cache.get()
            if payload is None:
                _metrics(app).models_cache_misses += 1
                payload = await list_models(
                    upstream_proxy=settings.proxy,
                    upstream_client_instance=_shared_upstream_client(app, settings),
                )
                cache.set(payload)
            else:
                _metrics(app).models_cache_hits += 1
        except AuthError as exc:
            return JSONResponse(status_code=503, content={"error": str(exc)})
        except httpx.HTTPStatusError as exc:
            return JSONResponse(status_code=exc.response.status_code, content={"error": str(exc)})
        return JSONResponse(content=payload)

    @app.post("/v1/chat/completions")
    @app.post("/chat/completions")
    async def proxy_chat_completions(request: Request) -> Response:
        if not _authorized(request, settings):
            return _unauthorized()

        request_id = _request_id(request)
        _metrics(app).requests_total += 1
        started_at = time.perf_counter()
        body = await request.body()
        try:
            chat_body = json.loads(body)
        except json.JSONDecodeError:
            return _counted_error(app, 400, {"error": "invalid JSON body"})
        if not isinstance(chat_body, dict):
            return _counted_error(app, 400, {"error": "request body must be a JSON object"})

        model = chat_body.get("model")
        stream = bool(chat_body.get("stream"))
        _log_input_messages(request_id, chat_body)
        client = _shared_upstream_client(app, settings)

        try:
            auth = await load_proxy_auth_auto_refresh(
                upstream_proxy=settings.proxy,
                upstream_client_instance=client,
            )
        except AuthError as exc:
            return _counted_error(app, 503, {"error": str(exc)})

        try:
            if auth.mode == "apiKey":
                upstream_url = f"{auth.upstream_base.rstrip('/')}/chat/completions"
                response = await _forward_upstream_post(
                    request,
                    body,
                    auth,
                    upstream_url,
                    retry_on_unauthorized=True,
                    upstream_proxy=settings.proxy,
                    upstream_client_instance=client,
                    request_id=request_id,
                    model=str(model),
                )
            else:
                try:
                    responses_payload = chat_to_responses_request(
                        chat_body,
                        default_reasoning_effort=settings.effective_reasoning_effort,
                        default_verbosity=settings.effective_verbosity,
                        default_service_tier=settings.effective_service_tier,
                    )
                except ChatCompletionError as exc:
                    return _counted_error(app, 400, {"error": str(exc)})

                responses_bytes = json.dumps(responses_payload).encode("utf-8")
                if stream:
                    response = await _forward_chat_completions_stream(
                        request,
                        responses_bytes,
                        auth,
                        str(model),
                        retry_on_unauthorized=True,
                        upstream_proxy=settings.proxy,
                        upstream_client_instance=client,
                        request_id=request_id,
                        request_started_at=started_at,
                    )
                else:
                    response = await _forward_chat_completions_unary(
                        request,
                        responses_bytes,
                        auth,
                        str(model),
                        retry_on_unauthorized=True,
                        request_id=request_id,
                        upstream_proxy=settings.proxy,
                        upstream_client_instance=client,
                    )
        except ChatCompletionError as exc:
            return _counted_error(app, 502, {"error": str(exc)})

        if 200 <= response.status_code < 400:
            _metrics(app).record_success()
        else:
            _record_error(app, response.status_code)
        _log_latency_event(
            {
                "event": "chat_completion_latency",
                "request_id": request_id,
                "status": "ok" if 200 <= response.status_code < 400 else "error",
                "stream": stream,
                "model": model,
                "upstream_mode": auth.mode,
                "total_ms": round((time.perf_counter() - started_at) * 1000, 2),
            }
        )
        return _with_request_id(response, request_id)

    @app.post("/v1/responses")
    @app.post("/responses")
    async def proxy_responses(request: Request) -> Response:
        if not _authorized(request, settings):
            return _unauthorized()
        body = await request.body()
        client = _shared_upstream_client(app, settings)
        try:
            auth = await load_proxy_auth_auto_refresh(
                upstream_proxy=settings.proxy,
                upstream_client_instance=client,
            )
        except AuthError as exc:
            return JSONResponse(status_code=503, content={"error": str(exc)})
        return await _forward_upstream_post(
            request,
            body,
            auth,
            auth.responses_url(),
            retry_on_unauthorized=True,
            upstream_proxy=settings.proxy,
            upstream_client_instance=client,
        )

    @app.post("/v1/messages")
    @app.post("/messages")
    async def proxy_anthropic_messages(request: Request) -> Response:
        if not _authorized_anthropic(request, settings):
            return _unauthorized()

        request_id = _request_id(request)
        _metrics(app).requests_total += 1
        started_at = time.perf_counter()
        body = await request.body()
        try:
            message_body = json.loads(body)
        except json.JSONDecodeError:
            return _counted_error(app, 400, {"error": {"type": "invalid_request_error", "message": "invalid JSON body"}})
        if not isinstance(message_body, dict):
            return _counted_error(
                app,
                400,
                {"error": {"type": "invalid_request_error", "message": "request body must be a JSON object"}},
            )

        model = message_body.get("model")
        stream = bool(message_body.get("stream"))
        client = _shared_upstream_client(app, settings)

        try:
            auth = await load_proxy_auth_auto_refresh(
                upstream_proxy=settings.proxy,
                upstream_client_instance=client,
            )
        except AuthError as exc:
            return _counted_error(app, 503, {"error": {"type": "api_error", "message": str(exc)}})

        try:
            try:
                responses_payload = anthropic_to_responses_request(
                    message_body,
                    default_reasoning_effort=settings.effective_reasoning_effort,
                    default_verbosity=settings.effective_verbosity,
                    default_service_tier=settings.effective_service_tier,
                )
            except AnthropicMessageError as exc:
                return _counted_error(app, 400, {"error": {"type": "invalid_request_error", "message": str(exc)}})

            responses_bytes = json.dumps(responses_payload).encode("utf-8")
            if stream:
                response = await _forward_anthropic_messages_stream(
                    request,
                    responses_bytes,
                    auth,
                    str(model),
                    retry_on_unauthorized=True,
                    upstream_proxy=settings.proxy,
                    upstream_client_instance=client,
                )
            else:
                response = await _forward_anthropic_messages_unary(
                    request,
                    responses_bytes,
                    auth,
                    str(model),
                    retry_on_unauthorized=True,
                    upstream_proxy=settings.proxy,
                    upstream_client_instance=client,
                )
        except AnthropicMessageError as exc:
            return _counted_error(app, 502, {"error": {"type": "api_error", "message": str(exc)}})

        if 200 <= response.status_code < 400:
            _metrics(app).record_success()
        else:
            _record_error(app, response.status_code)
        _log_latency_event(
            {
                "event": "anthropic_message_latency",
                "request_id": request_id,
                "status": "ok" if 200 <= response.status_code < 400 else "error",
                "stream": stream,
                "model": model,
                "upstream_mode": auth.mode,
                "total_ms": round((time.perf_counter() - started_at) * 1000, 2),
            }
        )
        return _with_request_id(response, request_id)

    return app


def _metrics(app: FastAPI) -> Metrics:
    return app.state.metrics


def _request_id(request: Request) -> str:
    return request.headers.get("x-request-id") or request.headers.get("x-correlation-id") or uuid.uuid4().hex


def _with_request_id(response: Response, request_id: str | None) -> Response:
    if request_id:
        response.headers["x-request-id"] = request_id
    return response


def _shared_upstream_client(app: FastAPI, settings: Settings) -> httpx.AsyncClient:
    client = getattr(app.state, "upstream_client", None)
    if not isinstance(client, httpx.AsyncClient) or client.is_closed:
        client = upstream_client(settings.proxy)
        app.state.upstream_client = client
    return client


def _authorized(request: Request, settings: Settings) -> bool:
    if not settings.api_key:
        return True
    return request.headers.get("authorization") == f"Bearer {settings.api_key}"


def _authorized_anthropic(request: Request, settings: Settings) -> bool:
    if _authorized(request, settings):
        return True
    return bool(settings.api_key and request.headers.get("x-api-key") == settings.api_key)


def _unauthorized() -> JSONResponse:
    return JSONResponse(status_code=401, content={"error": "unauthorized"})


def _record_error(app: FastAPI, status_code: int) -> None:
    _metrics(app).record_error(status_code)


def _counted_error(app: FastAPI, status_code: int, content: dict[str, object]) -> JSONResponse:
    _record_error(app, status_code)
    return JSONResponse(status_code=status_code, content=content)


def _log_input_messages(request_id: str, chat_body: dict) -> None:
    if not message_logger.isEnabledFor(logging.DEBUG):
        return
    _log_debug_message(
        {
            "event": "chat_completion_input_messages",
            "request_id": request_id,
            "model": chat_body.get("model"),
            "stream": bool(chat_body.get("stream")),
            "messages": chat_body.get("messages"),
        }
    )


def _log_output_message(request_id: str, model: str, content: str) -> None:
    if not message_logger.isEnabledFor(logging.DEBUG):
        return
    _log_debug_message(
        {
            "event": "chat_completion_output_message",
            "request_id": request_id,
            "model": model,
            "message": {"role": "assistant", "content": content},
        }
    )


def _log_debug_message(payload: dict[str, object]) -> None:
    message = json.dumps(payload, ensure_ascii=False)
    message_logger.debug(message)
    uvicorn_logger.debug("codex_api_proxy.messages %s", message)


def _log_latency_event(payload: dict[str, object]) -> None:
    if structured_log_format == "json":
        emit_event(latency_logger, "latency", payload, log_format="json")
        emit_event(uvicorn_logger, "codex_api_proxy.latency", payload, log_format="json")
        return
    message = json.dumps(payload, ensure_ascii=False)
    latency_logger.info(message)
    uvicorn_logger.info("codex_api_proxy.latency %s", message)


def _content_from_chat_completion_bytes(content: bytes) -> str | None:
    try:
        payload = json.loads(content)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    first_choice = choices[0]
    if not isinstance(first_choice, dict):
        return None
    message = first_choice.get("message")
    if not isinstance(message, dict):
        return None
    content_text = message.get("content")
    return content_text if isinstance(content_text, str) else None


def _content_from_chat_completion_sse_chunk(chunk: bytes) -> str:
    text = chunk.decode("utf-8", errors="replace")
    parts: list[str] = []
    for line in text.splitlines():
        if not line.startswith("data: "):
            continue
        raw = line.removeprefix("data: ").strip()
        if not raw or raw == "[DONE]":
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        choices = payload.get("choices") if isinstance(payload, dict) else None
        if not isinstance(choices, list) or not choices:
            continue
        first_choice = choices[0]
        if not isinstance(first_choice, dict):
            continue
        delta = first_choice.get("delta")
        if isinstance(delta, dict) and isinstance(delta.get("content"), str):
            parts.append(delta["content"])
    return "".join(parts)


def _filter_response_headers(headers: httpx.Headers) -> dict[str, str]:
    return {
        key: value
        for key, value in headers.items()
        if key.lower() not in HOP_BY_HOP_HEADERS
    }


def _build_forward_headers(request: Request, auth: ProxyAuth) -> dict[str, str]:
    headers = default_upstream_headers(auth.headers)
    headers["Content-Type"] = request.headers.get("content-type") or "application/json"
    accept = request.headers.get("accept")
    if accept:
        headers["Accept"] = accept
    return headers


async def _forward_upstream_post(
    request: Request,
    body: bytes,
    auth: ProxyAuth,
    upstream_url: str,
    *,
    retry_on_unauthorized: bool,
    upstream_proxy: str | None,
    upstream_client_instance: httpx.AsyncClient | None = None,
    request_id: str | None = None,
    model: str | None = None,
) -> Response:
    headers = _build_forward_headers(request, auth)
    owns_client = upstream_client_instance is None
    client = upstream_client_instance or upstream_client(upstream_proxy)
    try:
        upstream = await client.send(
            client.build_request("POST", upstream_url, content=body, headers=headers),
            stream=True,
        )
    except Exception:
        if owns_client:
            await client.aclose()
        raise
    if upstream.status_code == 401 and retry_on_unauthorized:
        await upstream.aclose()
        if owns_client:
            await client.aclose()
        try:
            refreshed_auth = await refresh_proxy_auth(
                auth,
                upstream_proxy=upstream_proxy,
                upstream_client_instance=upstream_client_instance,
            )
        except AuthError as exc:
            return JSONResponse(status_code=503, content={"error": str(exc)})
        return await _forward_upstream_post(
            request,
            body,
            refreshed_auth,
            upstream_url,
            retry_on_unauthorized=False,
            upstream_proxy=upstream_proxy,
            upstream_client_instance=upstream_client_instance,
            request_id=request_id,
            model=model,
        )

    if _should_stream(upstream, request):
        async def generate():
            content_parts: list[str] = []
            try:
                async for chunk in upstream.aiter_bytes():
                    if request_id and model:
                        content_parts.append(_content_from_chat_completion_sse_chunk(chunk))
                    yield chunk
            finally:
                if request_id and model:
                    _log_output_message(request_id, model, "".join(content_parts))
                await upstream.aclose()
                if owns_client:
                    await client.aclose()

        return StreamingResponse(
            generate(),
            status_code=upstream.status_code,
            headers=_filter_response_headers(upstream.headers),
        )

    content = await upstream.aread()
    if request_id and model:
        _log_output_message(request_id, model, _content_from_chat_completion_bytes(content) or "")
    await upstream.aclose()
    if owns_client:
        await client.aclose()
    return Response(
        content=content,
        status_code=upstream.status_code,
        headers=_filter_response_headers(upstream.headers),
    )


async def _close_upstream(upstream: httpx.Response, client: httpx.AsyncClient, owns_client: bool) -> None:
    try:
        await upstream.aclose()
    finally:
        if owns_client:
            await client.aclose()


async def _forward_chat_completions_stream(
    request: Request,
    responses_body: bytes,
    auth: ProxyAuth,
    model: str,
    *,
    retry_on_unauthorized: bool,
    upstream_proxy: str | None,
    upstream_client_instance: httpx.AsyncClient | None = None,
    request_id: str,
    request_started_at: float,
) -> Response:
    headers = _build_forward_headers(request, auth)
    headers["Accept"] = "text/event-stream"
    owns_client = upstream_client_instance is None
    client = upstream_client_instance or upstream_client(upstream_proxy)
    try:
        upstream = await client.send(
            client.build_request("POST", auth.responses_url(), content=responses_body, headers=headers),
            stream=True,
        )
        _log_latency_event(
            {
                "event": "chat_completion_upstream_headers",
                "request_id": request_id,
                "time_to_upstream_headers_ms": round((time.perf_counter() - request_started_at) * 1000, 2),
            }
        )
        if upstream.status_code == 401 and retry_on_unauthorized:
            await upstream.aclose()
            if owns_client:
                await client.aclose()
            try:
                refreshed_auth = await refresh_proxy_auth(
                    auth,
                    upstream_proxy=upstream_proxy,
                    upstream_client_instance=upstream_client_instance,
                )
            except AuthError as exc:
                return JSONResponse(status_code=503, content={"error": str(exc)})
            return await _forward_chat_completions_stream(
                request,
                responses_body,
                refreshed_auth,
                model,
                retry_on_unauthorized=False,
                upstream_proxy=upstream_proxy,
                upstream_client_instance=upstream_client_instance,
                request_id=request_id,
                request_started_at=request_started_at,
            )
        if upstream.status_code >= 400:
            content = await upstream.aread()
            await _close_upstream(upstream, client, owns_client)
            return Response(
                content=content,
                status_code=upstream.status_code,
                headers=_filter_response_headers(upstream.headers),
            )

        async def generate():
            content_parts: list[str] = []
            first_content_logged = False
            try:
                async for chunk in stream_chat_completion_chunks(upstream.aiter_bytes(), model=model):
                    if not first_content_logged and _content_from_chat_completion_sse_chunk(chunk):
                        first_content_logged = True
                        _log_latency_event(
                            {
                                "event": "chat_completion_first_content_sse",
                                "request_id": request_id,
                                "time_to_first_content_sse_ms": round(
                                    (time.perf_counter() - request_started_at) * 1000,
                                    2,
                                ),
                            }
                        )
                    content_parts.append(_content_from_chat_completion_sse_chunk(chunk))
                    yield chunk
            finally:
                _log_output_message(request_id, model, "".join(content_parts))
                await upstream.aclose()
                if owns_client:
                    await client.aclose()

        return StreamingResponse(generate(), status_code=200, media_type="text/event-stream")
    except Exception:
        if owns_client:
            await client.aclose()
        raise


async def _forward_chat_completions_unary(
    request: Request,
    responses_body: bytes,
    auth: ProxyAuth,
    model: str,
    *,
    retry_on_unauthorized: bool,
    request_id: str,
    upstream_proxy: str | None,
    upstream_client_instance: httpx.AsyncClient | None = None,
) -> Response:
    headers = _build_forward_headers(request, auth)
    headers["Accept"] = "text/event-stream"
    owns_client = upstream_client_instance is None
    client = upstream_client_instance or upstream_client(upstream_proxy)
    try:
        upstream = await client.send(
            client.build_request("POST", auth.responses_url(), content=responses_body, headers=headers),
            stream=True,
        )
        if upstream.status_code == 401 and retry_on_unauthorized:
            await upstream.aclose()
            if owns_client:
                await client.aclose()
            try:
                refreshed_auth = await refresh_proxy_auth(
                    auth,
                    upstream_proxy=upstream_proxy,
                    upstream_client_instance=upstream_client_instance,
                )
            except AuthError as exc:
                return JSONResponse(status_code=503, content={"error": str(exc)})
            return await _forward_chat_completions_unary(
                request,
                responses_body,
                refreshed_auth,
                model,
                retry_on_unauthorized=False,
                request_id=request_id,
                upstream_proxy=upstream_proxy,
                upstream_client_instance=upstream_client_instance,
            )
        if upstream.status_code >= 400:
            content = await upstream.aread()
            await _close_upstream(upstream, client, owns_client)
            return Response(
                content=content,
                status_code=upstream.status_code,
                headers=_filter_response_headers(upstream.headers),
            )

        body = await upstream.aread()
        await upstream.aclose()
        events = parse_sse_events(body.decode("utf-8", errors="replace"))
        content_text = extract_output_text_from_events(events)
        _log_output_message(request_id, model, content_text)
        return JSONResponse(
            content=build_chat_completion(
                completion_id="chatcmpl-proxy",
                model=model,
                content=content_text,
            )
        )
    finally:
        if owns_client:
            await client.aclose()


async def _forward_anthropic_messages_stream(
    request: Request,
    responses_body: bytes,
    auth: ProxyAuth,
    model: str,
    *,
    retry_on_unauthorized: bool,
    upstream_proxy: str | None,
    upstream_client_instance: httpx.AsyncClient | None = None,
) -> Response:
    headers = _build_forward_headers(request, auth)
    headers["Accept"] = "text/event-stream"
    owns_client = upstream_client_instance is None
    client = upstream_client_instance or upstream_client(upstream_proxy)
    try:
        upstream = await client.send(
            client.build_request("POST", auth.responses_url(), content=responses_body, headers=headers),
            stream=True,
        )
        if upstream.status_code == 401 and retry_on_unauthorized:
            await upstream.aclose()
            if owns_client:
                await client.aclose()
            try:
                refreshed_auth = await refresh_proxy_auth(
                    auth,
                    upstream_proxy=upstream_proxy,
                    upstream_client_instance=upstream_client_instance,
                )
            except AuthError as exc:
                return JSONResponse(status_code=503, content={"error": {"type": "api_error", "message": str(exc)}})
            return await _forward_anthropic_messages_stream(
                request,
                responses_body,
                refreshed_auth,
                model,
                retry_on_unauthorized=False,
                upstream_proxy=upstream_proxy,
                upstream_client_instance=upstream_client_instance,
            )
        if upstream.status_code >= 400:
            content = await upstream.aread()
            await _close_upstream(upstream, client, owns_client)
            return Response(
                content=content,
                status_code=upstream.status_code,
                headers=_filter_response_headers(upstream.headers),
            )

        async def generate():
            try:
                async for chunk in stream_anthropic_message_events(upstream.aiter_bytes(), model=model):
                    yield chunk
            finally:
                await upstream.aclose()
                if owns_client:
                    await client.aclose()

        return StreamingResponse(generate(), status_code=200, media_type="text/event-stream")
    except Exception:
        if owns_client:
            await client.aclose()
        raise


async def _forward_anthropic_messages_unary(
    request: Request,
    responses_body: bytes,
    auth: ProxyAuth,
    model: str,
    *,
    retry_on_unauthorized: bool,
    upstream_proxy: str | None,
    upstream_client_instance: httpx.AsyncClient | None = None,
) -> Response:
    headers = _build_forward_headers(request, auth)
    headers["Accept"] = "text/event-stream"
    owns_client = upstream_client_instance is None
    client = upstream_client_instance or upstream_client(upstream_proxy)
    try:
        upstream = await client.send(
            client.build_request("POST", auth.responses_url(), content=responses_body, headers=headers),
            stream=True,
        )
        if upstream.status_code == 401 and retry_on_unauthorized:
            await upstream.aclose()
            if owns_client:
                await client.aclose()
            try:
                refreshed_auth = await refresh_proxy_auth(
                    auth,
                    upstream_proxy=upstream_proxy,
                    upstream_client_instance=upstream_client_instance,
                )
            except AuthError as exc:
                return JSONResponse(status_code=503, content={"error": {"type": "api_error", "message": str(exc)}})
            return await _forward_anthropic_messages_unary(
                request,
                responses_body,
                refreshed_auth,
                model,
                retry_on_unauthorized=False,
                upstream_proxy=upstream_proxy,
                upstream_client_instance=upstream_client_instance,
            )
        if upstream.status_code >= 400:
            content = await upstream.aread()
            await _close_upstream(upstream, client, owns_client)
            return Response(
                content=content,
                status_code=upstream.status_code,
                headers=_filter_response_headers(upstream.headers),
            )

        body = await upstream.aread()
        await upstream.aclose()
        events = parse_sse_events(body.decode("utf-8", errors="replace"))
        return JSONResponse(content=responses_events_to_anthropic_message(events, model=model))
    finally:
        if owns_client:
            await client.aclose()


def _should_stream(upstream: httpx.Response, request: Request) -> bool:
    content_type = upstream.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        return True
    accept = request.headers.get("accept", "")
    return "text/event-stream" in accept
