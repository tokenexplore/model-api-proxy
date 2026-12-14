from __future__ import annotations

import os
from dataclasses import dataclass

import httpx

DEFAULT_ORIGINATOR = "codex_cli_rs"
DEFAULT_USER_AGENT = "codex_cli_rs/0.1.0 (Darwin; codex-api-proxy)"
DEFAULT_RESIDENCY = "us"
RESIDENCY_HEADER = "x-openai-internal-codex-residency"
DEFAULT_TIMEOUT = httpx.Timeout(300.0, connect=30.0)
FAST_REASONING_EFFORT = "minimal"
FAST_VERBOSITY = "low"
FAST_SERVICE_TIER = "priority"


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8765
    api_key: str | None = None
    proxy: str | None = None
    log_level: str = "info"
    reasoning_effort: str | None = None
    verbosity: str | None = None
    service_tier: str | None = None
    fast: bool = False
    models_cache_ttl: int = 300
    log_format: str = "text"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            host=os.environ.get("CODEX_PROXY_HOST", "127.0.0.1"),
            port=int(os.environ.get("CODEX_PROXY_PORT", "8765")),
            api_key=os.environ.get("CODEX_PROXY_API_KEY") or None,
            proxy=os.environ.get("CODEX_API_PROXY_HTTPS_PROXY") or None,
            log_level=os.environ.get("CODEX_PROXY_LOG_LEVEL", "info"),
            reasoning_effort=os.environ.get("CODEX_PROXY_REASONING_EFFORT") or None,
            verbosity=os.environ.get("CODEX_PROXY_VERBOSITY") or None,
            service_tier=os.environ.get("CODEX_PROXY_SERVICE_TIER") or None,
            fast=_env_flag("CODEX_PROXY_FAST"),
            models_cache_ttl=int(os.environ.get("CODEX_PROXY_MODELS_CACHE_TTL", "300")),
            log_format=os.environ.get("CODEX_PROXY_LOG_FORMAT", "text"),
        )

    @property
    def effective_reasoning_effort(self) -> str | None:
        return self.reasoning_effort or (FAST_REASONING_EFFORT if self.fast else None)

    @property
    def effective_verbosity(self) -> str | None:
        return self.verbosity or (FAST_VERBOSITY if self.fast else None)

    @property
    def effective_service_tier(self) -> str | None:
        return self.service_tier or (FAST_SERVICE_TIER if self.fast else None)


def _env_flag(key: str) -> bool:
    value = os.environ.get(key, "").strip().lower()
    return value in {"1", "true", "yes", "on"}


def upstream_https_proxy(explicit_proxy: str | None = None) -> str | None:
    if explicit_proxy:
        return explicit_proxy

    override = os.environ.get("CODEX_API_PROXY_HTTPS_PROXY", "").strip()
    if override:
        return override

    for key in ("HTTPS_PROXY", "https_proxy"):
        value = os.environ.get(key, "").strip()
        if value:
            return value

    return None


def upstream_ssl_verify() -> bool | str:
    for key in ("CODEX_API_PROXY_CA_BUNDLE", "REQUESTS_CA_BUNDLE", "SSL_CERT_FILE"):
        value = os.environ.get(key, "").strip()
        if value:
            return value
    return True


def upstream_originator() -> str:
    override = os.environ.get("CODEX_INTERNAL_ORIGINATOR_OVERRIDE", "").strip()
    return override or DEFAULT_ORIGINATOR


def upstream_user_agent() -> str:
    override = os.environ.get("CODEX_API_PROXY_USER_AGENT", "").strip()
    return override or DEFAULT_USER_AGENT


def upstream_residency() -> str | None:
    override = os.environ.get("CODEX_API_PROXY_RESIDENCY", DEFAULT_RESIDENCY).strip()
    return override or None


def upstream_client(explicit_proxy: str | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=DEFAULT_TIMEOUT,
        proxy=upstream_https_proxy(explicit_proxy),
        verify=upstream_ssl_verify(),
        trust_env=False,
    )


def default_upstream_headers(auth_headers: dict[str, str]) -> dict[str, str]:
    headers = {
        **auth_headers,
        "originator": upstream_originator(),
        "User-Agent": upstream_user_agent(),
    }
    residency = upstream_residency()
    if residency:
        headers[RESIDENCY_HEADER] = residency
    return headers
