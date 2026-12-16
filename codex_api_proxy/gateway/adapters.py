from __future__ import annotations

from dataclasses import replace
import json
import os
from typing import Callable

import httpx
from starlette.requests import Request
from starlette.responses import Response

from codex_api_proxy.auth import AuthError, load_proxy_auth
from codex_api_proxy import main as recovered
from codex_api_proxy.config import Settings, upstream_client
from codex_api_proxy.main import create_app
from codex_api_proxy.models import list_models as codex_models
from .config import ProviderConfig
from .errors import ConfigError, GatewayError
from .transport import new_client, query_params, relay_response
from .native import forward_native

ClientFactory = Callable[[ProviderConfig], httpx.AsyncClient]


class ProviderAdapter:
    native_roots: tuple[str, ...] = ()

    def supports_native(self, endpoint):
        return any(endpoint == root or endpoint.startswith(root + "/") for root in self.native_roots)

    async def native_credentials(self, request):
        return self.provider.base_url, self.headers(request), None

    async def refresh_native_credentials(self, auth):
        return None

    async def native(self, endpoint, request, *, body=None):
        return await forward_native(self, endpoint, request, body=body)

    def __init__(self, provider: ProviderConfig, client_factory: ClientFactory = new_client):
        self.provider = provider
        self.client_factory = client_factory
        self._client: httpx.AsyncClient | None = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = self.client_factory(self.provider)
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()

    def credential(self) -> str | None:
        if not self.provider.api_key_env:
            return None
        value = os.environ.get(self.provider.api_key_env)
        if not value:
            raise GatewayError(503, f"Missing credential for provider {self.provider.name}", "provider_not_ready")
        return value

    def ready(self) -> bool:
        try:
            self.credential()
            return True
        except GatewayError:
            return False

    async def handle(self, endpoint: str, payload: dict, request: Request) -> Response:
        raise NotImplementedError

    async def models(self, request: Request) -> dict:
        raise GatewayError(400, "Model discovery is unavailable for this provider", "unsupported_endpoint")


class OpenAIAdapter(ProviderAdapter):
    native_roots = ("responses", "chat/completions", "completions", "embeddings", "images", "audio", "moderations", "files", "uploads", "batches", "vector_stores", "models")
    async def models(self, request: Request) -> dict:
        response = await self.client.get(f"{self.provider.base_url}/models", headers=self.headers(request))
        response.raise_for_status()
        return response.json()

    def headers(self, request: Request) -> dict[str, str]:
        headers = httpx.Headers(self.provider.headers)
        key = self.credential()
        if key:
            headers["authorization"] = f"Bearer {key}"
        headers["content-type"] = "application/json"
        headers["x-request-id"] = request.state.request_id
        if request.headers.get("accept"):
            headers["accept"] = request.headers["accept"]
        return dict(headers)

    async def send(self, endpoint: str, payload: dict, request: Request) -> httpx.Response:
        url = f"{self.provider.base_url}/{endpoint}"
        return await self.client.send(self.client.build_request(
            "POST", url, json=payload, headers=self.headers(request), params=query_params(request),
        ), stream=True)

    async def handle(self, endpoint: str, payload: dict, request: Request) -> Response:
        return await self.native(endpoint, request, body=json.dumps(payload).encode())


class OpenCodeAdapter(OpenAIAdapter):
    """Native OpenCode Console inference protocols; model selection remains in the client."""
    native_roots = OpenAIAdapter.native_roots + ('messages',)

    async def native_credentials(self, request):
        base, headers, auth = await super().native_credentials(request)
        if base.endswith('/inference/openai/v1'):
            path = request.url.path.removeprefix('/v1').strip('/')
            if path == 'models' or path.startswith('models/'):
                base = base.removesuffix('/openai/v1') + '/v1'
            elif path == 'messages' or path.startswith('messages/'):
                base = base.replace('/inference/openai/v1', '/inference/anthropic/v1')
        headers.setdefault('anthropic-version', request.headers.get('anthropic-version', '2023-06-01'))
        return base, headers, auth


class CodexAdapter(ProviderAdapter):
    native_roots = ("responses", "models", "web_search")

    async def native_credentials(self, request):
        from codex_api_proxy.config import default_upstream_headers
        auth = await recovered.load_proxy_auth_auto_refresh(upstream_proxy=self.provider.proxy, upstream_client_instance=self.client)
        headers = default_upstream_headers(auth.headers)
        for key in ("User-Agent", "originator", "x-openai-internal-codex-residency"):
            if request.headers.get(key):
                headers[key] = request.headers[key]
        return auth.upstream_base, headers, auth

    async def refresh_native_credentials(self, value):
        if value[2].mode == "apiKey":
            return None
        auth = await recovered.refresh_proxy_auth(value[2], upstream_proxy=self.provider.proxy, upstream_client_instance=self.client)
        headers = httpx.Headers(value[1])
        headers.update(auth.headers)
        return auth.upstream_base, dict(headers), auth

    """Call recovered route handlers directly, preserving incremental StreamingResponse."""
    def __init__(self, provider: ProviderConfig, client_factory: ClientFactory = new_client):
        super().__init__(provider, client_factory)
        self.legacy = create_app(replace(Settings.from_env(), api_key=None, proxy=provider.proxy))
        self.handlers = {
            route.path.removeprefix("/v1/"): route.endpoint
            for route in self.legacy.routes
            if getattr(route, "path", "").startswith("/v1/") and "POST" in getattr(route, "methods", set())
        }

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = (upstream_client(self.provider.proxy) if self.client_factory is new_client
                            else self.client_factory(self.provider))
            self._client.timeout = httpx.Timeout(self.provider.timeout, connect=min(30, self.provider.timeout))
        return self._client

    def ready(self) -> bool:
        try:
            load_proxy_auth()  # Local validation only; no refresh or network.
            return True
        except (AuthError, OSError):
            return False

    async def models(self, request: Request) -> dict:
        return await codex_models(upstream_proxy=self.provider.proxy, upstream_client_instance=self.client)

    async def handle(self, endpoint: str, payload: dict, request: Request) -> Response:
        if self.supports_native(endpoint):
            return await self.native(endpoint, request, body=json.dumps(payload).encode())
        if endpoint == "messages":
            from .messages_compat import forward_messages
            return await forward_messages(self, payload, request)
        if endpoint == "chat/completions":
            return await self.chat(payload, request)
        body = json.dumps(payload, ensure_ascii=False).encode()
        scope = dict(request.scope)
        scope["path"] = f"/v1/{endpoint}"
        scope["headers"] = [(k, v) for k, v in request.scope["headers"] if k.lower() != b"content-length"]
        scope["headers"].append((b"content-length", str(len(body)).encode()))
        sent = False

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await request.receive()

        self.legacy.state.upstream_client = self.client
        return await self.handlers[endpoint](Request(scope, receive))

    async def chat(self, payload: dict, request: Request) -> Response:
        from .responses import chat_to_codex, codex_chat_response
        try:
            auth = await recovered.load_proxy_auth_auto_refresh(
                upstream_proxy=self.provider.proxy, upstream_client_instance=self.client)
        except AuthError as exc:
            raise GatewayError(503, "Codex credentials are unavailable", "provider_not_ready") from exc
        native = auth.mode == "apiKey"
        if native:
            return await self.native("chat/completions", request, body=json.dumps(payload).encode())
        converted = payload if native else chat_to_codex(payload)
        if not native:
            settings = self.legacy.state.settings
            from codex_api_proxy.chat_completions import apply_response_controls
            apply_response_controls(converted, payload, default_reasoning_effort=settings.effective_reasoning_effort,
                                    default_verbosity=settings.effective_verbosity, default_service_tier=settings.effective_service_tier)
        response = await recovered._forward_upstream_post(
            request, json.dumps(converted).encode(), auth,
            f"{auth.upstream_base.rstrip('/')}/chat/completions" if native else auth.responses_url(),
            retry_on_unauthorized=True, upstream_proxy=self.provider.proxy,
            upstream_client_instance=self.client, request_id=request.state.request_id,
        )
        return response if native else await codex_chat_response(
            response, payload["model"], bool(payload.get("stream")), bool(payload.get("stream_options", {}).get("include_usage")))


class AdapterRegistry:
    def __init__(self):
        self.factories: dict[str, type[ProviderAdapter]] = {}

    def register(self, name: str, adapter: type[ProviderAdapter]) -> None:
        if name in self.factories:
            raise ConfigError(f"Adapter already registered: {name}")
        self.factories[name] = adapter

    def build(self, provider: ProviderConfig, client_factory: ClientFactory) -> ProviderAdapter:
        factory = self.factories.get(provider.adapter)
        if factory is None:
            raise ConfigError(f"Unknown adapter: {provider.adapter}")
        return factory(provider, client_factory)


def default_registry() -> AdapterRegistry:
    from .anthropic import AnthropicAdapter
    registry = AdapterRegistry()
    registry.register("openai", OpenAIAdapter)
    registry.register("opencode", OpenCodeAdapter)
    registry.register("anthropic", AnthropicAdapter)
    registry.register("codex", CodexAdapter)
    return registry
