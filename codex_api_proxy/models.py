from __future__ import annotations

import time

import httpx

from codex_api_proxy.auth import ProxyAuth
from codex_api_proxy.auth import load_proxy_auth_auto_refresh
from codex_api_proxy.auth import refresh_proxy_auth
from codex_api_proxy.config import default_upstream_headers
from codex_api_proxy.config import upstream_client

DEFAULT_CLIENT_VERSION = "1.0.0"


class ModelsCache:
    def __init__(self, ttl_seconds: int = 300) -> None:
        self.ttl_seconds = ttl_seconds
        self._payload: dict[str, object] | None = None
        self._expires_at = 0.0

    def get(self) -> dict[str, object] | None:
        if self.ttl_seconds <= 0 or self._payload is None or time.monotonic() >= self._expires_at:
            return None
        return self._payload

    def set(self, payload: dict[str, object]) -> None:
        if self.ttl_seconds <= 0:
            return
        self._payload = payload
        self._expires_at = time.monotonic() + self.ttl_seconds

    def clear(self) -> None:
        self._payload = None
        self._expires_at = 0.0


def models_upstream_url(auth: ProxyAuth, client_version: str = DEFAULT_CLIENT_VERSION) -> str:
    base = auth.upstream_base.rstrip("/")
    if auth.mode == "apiKey":
        return f"{base}/models"
    return f"{base}/models?client_version={client_version}"


def codex_models_to_openai(payload: dict) -> dict[str, object]:
    models = payload.get("models")
    if not isinstance(models, list):
        return {"object": "list", "data": []}

    entries: list[dict[str, object]] = []
    for model in models:
        if not isinstance(model, dict):
            continue
        if model.get("supported_in_api") is False:
            continue
        if model.get("visibility") != "list":
            continue
        model_id = model.get("slug")
        if not isinstance(model_id, str) or not model_id.strip():
            continue
        entries.append(
            {
                "id": model_id,
                "object": "model",
                "created": 0,
                "owned_by": "openai",
            }
        )

    entries.sort(key=lambda item: str(item["id"]))
    return {"object": "list", "data": entries}


async def list_models(
    auth: ProxyAuth | None = None,
    *,
    client_version: str = DEFAULT_CLIENT_VERSION,
    retry_on_unauthorized: bool = True,
    upstream_proxy: str | None = None,
    upstream_client_instance: httpx.AsyncClient | None = None,
) -> dict[str, object]:
    auth = auth or await load_proxy_auth_auto_refresh(
        upstream_proxy=upstream_proxy,
        upstream_client_instance=upstream_client_instance,
    )
    headers = default_upstream_headers(auth.headers)
    url = models_upstream_url(auth, client_version)
    owns_client = upstream_client_instance is None
    client = upstream_client_instance or upstream_client(upstream_proxy)

    try:
        response = await client.get(url, headers=headers)
        if response.status_code == 401 and retry_on_unauthorized:
            return await list_models(
                await refresh_proxy_auth(
                    auth,
                    upstream_proxy=upstream_proxy,
                    upstream_client_instance=upstream_client_instance,
                ),
                client_version=client_version,
                retry_on_unauthorized=False,
                upstream_proxy=upstream_proxy,
                upstream_client_instance=upstream_client_instance,
            )

        if response.status_code >= 400:
            detail = response.text[:2000]
            raise httpx.HTTPStatusError(
                f"upstream models request failed: {response.status_code}: {detail}",
                request=response.request,
                response=response,
            )

        payload = response.json()
        if auth.mode == "apiKey":
            if isinstance(payload, dict) and isinstance(payload.get("data"), list):
                return payload
            return codex_models_to_openai(payload)

        return codex_models_to_openai(payload)
    finally:
        if owns_client:
            await client.aclose()
