from __future__ import annotations

from contextlib import asynccontextmanager
import hmac
import json
import time
import uuid

import httpx
from fastapi import FastAPI, Request
from fastapi import WebSocket
from fastapi.responses import JSONResponse, Response

from . import __version__
from codex_api_proxy.anthropic_messages import AnthropicMessageError
from codex_api_proxy.auth import AuthError
from codex_api_proxy.chat_completions import ChatCompletionError
from codex_api_proxy.metrics import Metrics
from .adapters import AdapterRegistry, ClientFactory, default_registry
from .config import GatewayConfig
from .errors import GatewayError
from .routing import ModelRouter
from .transport import new_client
from .health import ProviderHealth


def create_gateway(config: GatewayConfig, *, registry: AdapterRegistry | None = None,
                   client_factory: ClientFactory = new_client, direct_models: bool = False,
                   fixed_model: str | None = None) -> FastAPI:
    local_key = config.server.api_key()
    registry = registry or default_registry()
    adapters = {name: registry.build(provider, client_factory) for name, provider in config.providers.items()}
    router = ModelRouter(config, direct_models=direct_models)
    metrics = Metrics()
    started_at = time.monotonic()
    health_checks = {name: ProviderHealth(adapter) for name, adapter in adapters.items()}

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            for adapter in adapters.values():
                await adapter.close()

    app = FastAPI(title="Model API Proxy", version=__version__, lifespan=lifespan)
    app.state.adapters = adapters
    app.state.config = config
    app.state.metrics = metrics

    def authorize(request: Request, *, messages: bool = False):
        if not local_key:
            return
        bearer = request.headers.get("authorization", "")
        supplied = bearer.removeprefix("Bearer ") if bearer.startswith("Bearer ") else ""
        if not supplied and messages:
            supplied = request.headers.get("x-api-key", "")
        if not hmac.compare_digest(supplied.encode(), local_key.encode()):
            raise GatewayError(401, "Unauthorized", "authentication_error")

    def native_default(endpoint):
        adapter = adapters.get(config.default_provider)
        if adapter and adapter.supports_native(endpoint) and any(
            endpoint == root or endpoint.startswith(root + "/") for root in adapter.provider.endpoints
        ):
            return adapter
        return None

    async def native_response(adapter, endpoint, request, body=None):
        try:
            response = await adapter.native(endpoint, request, body=body)
        except AuthError as exc:
            raise GatewayError(503, "Upstream credentials are unavailable", "provider_not_ready") from exc
        except httpx.TimeoutException as exc:
            raise GatewayError(504, "Upstream request timed out", "upstream_timeout") from exc
        except httpx.HTTPError as exc:
            raise GatewayError(502, "Upstream connection failed", "upstream_connection_error") from exc
        response.headers["x-request-id"] = request.state.request_id
        response.headers["x-model-provider"] = adapter.provider.name
        return response

    @app.exception_handler(GatewayError)
    async def gateway_error(request: Request, exc: GatewayError):
        return JSONResponse(status_code=exc.status, content={"error": {"type": exc.code, "message": str(exc)}},
                            headers={"x-request-id": getattr(request.state, "request_id", uuid.uuid4().hex)})

    @app.get("/health")
    async def health():
        return {"ok": True, "version": __version__, "service": "model-api-proxy",
                "uptime_seconds": round(time.monotonic() - started_at, 3),
                **({"instance_id": app.state.instance_id} if hasattr(app.state, "instance_id") else {})}

    @app.get("/ready")
    async def ready(request: Request):
        authorize(request)
        statuses = {name: adapter.ready() for name, adapter in adapters.items()}
        ok = all(statuses.values())
        return JSONResponse(status_code=200 if ok else 503, content={"ok": ok, "providers": statuses,
                            "check": "local_credentials_only"})

    @app.get('/healthz')
    @app.get('/status')
    @app.get('/v1/healthz')
    @app.get('/v1/status')
    async def upstream_health(request: Request):
        authorize(request, messages=True)
        force = request.query_params.get('force') == '1'
        if config.default_provider:
            result = await health_checks[config.default_provider].check(force=force)
        else:
            import asyncio
            results = await asyncio.gather(*(probe.check(force=force) for probe in health_checks.values()))
            result = {'ok': all(row['ok'] for row in results), 'proxy': 'running',
                      'check': 'upstream_models', 'providers': dict(zip(health_checks, results))}
        return JSONResponse(status_code=200 if result['ok'] else 503, content=result,
                            headers={'cache-control': 'no-store'})

    @app.get("/models")
    @app.get("/v1/models")
    async def models(request: Request):
        authorize(request, messages=True)
        if fixed_model is not None:
            return {"object": "list", "data": [{"id": fixed_model, "object": "model", "created": 0,
                                                 "owned_by": config.default_provider or "proxy"}]}
        if direct_models and config.default_provider:
            request.state.request_id = uuid.uuid4().hex
            adapter = adapters[config.default_provider]
            if adapter.provider.adapter != "codex" or "client_version" in request.query_params:
                return await native_response(adapter, "models", request)
            try:
                return await adapters[config.default_provider].models(request)
            except AuthError as exc:
                raise GatewayError(503, "Codex login is unavailable; sign in with Codex first", "provider_not_ready") from exc
            except httpx.HTTPStatusError as exc:
                raise GatewayError(exc.response.status_code, "Upstream model discovery failed", "upstream_error") from exc
            except httpx.TimeoutException as exc:
                raise GatewayError(504, "Model discovery timed out", "upstream_timeout") from exc
            except (httpx.HTTPError, ValueError) as exc:
                raise GatewayError(502, "Cannot load upstream model list", "upstream_error") from exc
        return router.catalog()

    @app.get("/metrics")
    async def get_metrics(request: Request):
        authorize(request)
        return metrics.snapshot()

    @app.post("/{endpoint:path}")
    @app.post("/v1/{endpoint:path}")
    async def proxy(endpoint: str, request: Request) -> Response:
        authorize(request, messages=True)
        incoming_id = request.headers.get("x-request-id", "")
        request.state.request_id = incoming_id if incoming_id and len(incoming_id) <= 128 and incoming_id.isascii() and incoming_id.isprintable() else uuid.uuid4().hex
        metrics.requests_total += 1
        try:
            native = native_default(endpoint)
            if native and (direct_models or not config.models) and (fixed_model is None or not request.headers.get("content-type", "").startswith("application/json")):
                response = await native_response(native, endpoint, request)
                if response.status_code >= 400:
                    metrics.record_error(response.status_code)
                else:
                    metrics.record_success()
                return response
            content_type = request.headers.get("content-type", "").split(";", 1)[0].lower()
            if content_type != "application/json":
                raise GatewayError(415, "This gateway accepts application/json requests", "unsupported_media_type")
            try:
                payload = await request.json()
            except (ValueError, UnicodeDecodeError) as exc:
                raise GatewayError(400, "Invalid JSON body", "invalid_request_error") from exc
            if not isinstance(payload, dict):
                raise GatewayError(400, "Request body must be a JSON object", "invalid_request_error")
            if fixed_model is not None:
                payload = {**payload, "model": fixed_model}
            route_endpoint = endpoint
            if native:
                route_endpoint = next((root for root in sorted(native.provider.endpoints, key=len, reverse=True)
                                       if endpoint == root or endpoint.startswith(root + "/")), endpoint)
            resolved = router.resolve(payload, route_endpoint)
            response = await adapters[resolved.provider.name].handle(endpoint, resolved.payload, request)
        except httpx.TimeoutException as exc:
            metrics.record_error(504)
            raise GatewayError(504, "Upstream request timed out", "upstream_timeout") from exc
        except httpx.HTTPError as exc:
            metrics.record_error(502)
            raise GatewayError(502, "Upstream connection failed", "upstream_connection_error") from exc
        except (ChatCompletionError, AnthropicMessageError) as exc:
            metrics.record_error(502)
            raise GatewayError(502, "Upstream protocol conversion failed", "upstream_protocol_error") from exc
        except GatewayError as exc:
            metrics.record_error(exc.status)
            raise
        if response.status_code >= 400:
            metrics.record_error(response.status_code)
        else:
            metrics.record_success()
        response.headers["x-request-id"] = request.state.request_id
        response.headers["x-model-provider"] = resolved.provider.name
        return response

    @app.api_route("/{endpoint:path}", methods=["GET", "DELETE", "PUT", "PATCH"])
    @app.api_route("/v1/{endpoint:path}", methods=["GET", "DELETE", "PUT", "PATCH"])
    async def native_resource(endpoint: str, request: Request):
        authorize(request, messages=True)
        request.state.request_id = uuid.uuid4().hex
        adapter = native_default(endpoint)
        if adapter is None:
            raise GatewayError(404, "Endpoint is unavailable for this upstream", "unsupported_endpoint")
        return await native_response(adapter, endpoint, request)

    @app.websocket("/responses")
    @app.websocket("/v1/responses")
    async def responses_socket(socket: WebSocket):
        from .websocket import relay_websocket
        try:
            authorize(socket, messages=True)
        except GatewayError:
            await socket.close(code=1008)
            return
        socket.state.request_id = uuid.uuid4().hex
        adapter = native_default("responses")
        if adapter is None:
            await socket.close(code=1008)
            return
        try:
            await relay_websocket(socket, adapter, fixed_model)
        except Exception as exc:
            # No credential-bearing exception messages are sent to the client.
            from starlette.websockets import WebSocketState
            if socket.application_state == WebSocketState.CONNECTING and "websocket.http.response" in socket.scope.get("extensions", {}):
                status = getattr(getattr(exc, "response", None), "status_code", 502)
                if isinstance(exc, (AuthError, GatewayError)):
                    status = 503
                await socket.send_denial_response(JSONResponse(status_code=status, content={
                    "error": {"type": "upstream_websocket_error", "message": "Upstream WebSocket is unavailable"}}))
                return
            try:
                await socket.close(code=1011, reason="Upstream WebSocket connection failed")
            except RuntimeError:
                pass

    return app
