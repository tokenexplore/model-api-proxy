from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import tomllib
from typing import Any
from urllib.parse import urlsplit

from .errors import ConfigError

OPENAI_ENDPOINTS = (
    "chat/completions", "responses", "embeddings", "images/generations",
    "audio/speech", "moderations", "completions",
    "files", "uploads", "batches", "vector_stores", "models",
)
DEFAULT_ENDPOINTS = {
    "openai": OPENAI_ENDPOINTS,
    "opencode": OPENAI_ENDPOINTS + ("messages", "messages/count_tokens"),
    "anthropic": ("messages", "messages/count_tokens", "files", "skills", "models", "chat/completions"),
    "codex": ("chat/completions", "responses", "models", "web_search", "messages"),
}
RESERVED_PARAMS = {"model", "stream"}


@dataclass(frozen=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8766
    api_key_env: str | None = None
    log_level: str = "info"

    def api_key(self) -> str | None:
        name = self.api_key_env or "MODEL_PROXY_API_KEY"
        value = os.environ.get(name)
        if self.api_key_env and not value:
            raise ConfigError(f"Missing server credential environment variable: {name}")
        return value or None


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    adapter: str
    base_url: str | None = None
    api_key_env: str | None = None
    headers: dict[str, str] = field(default_factory=dict, repr=False)
    endpoints: tuple[str, ...] = ()
    timeout: float = 300.0
    proxy: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class ModelConfig:
    provider: str
    model: str
    defaults: dict[str, Any] = field(default_factory=dict)
    overrides: dict[str, Any] = field(default_factory=dict)
    drop_params: tuple[str, ...] = ()
    endpoints: tuple[str, ...] | None = None


@dataclass(frozen=True)
class GatewayConfig:
    providers: dict[str, ProviderConfig]
    models: dict[str, ModelConfig] = field(default_factory=dict)
    default_provider: str | None = None
    server: ServerConfig = field(default_factory=ServerConfig)

    @classmethod
    def load(cls, path: str | Path) -> "GatewayConfig":
        try:
            with Path(path).expanduser().open("rb") as handle:
                data = tomllib.load(handle)
        except (OSError, tomllib.TOMLDecodeError) as exc:
            # TOML parse errors can contain source lines, so do not echo them.
            raise ConfigError("Cannot read gateway config or invalid TOML") from exc
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict) -> "GatewayConfig":
        _keys(data, {"server", "gateway", "providers", "models"}, "config")
        server_data = _table(data.get("server", {}), "server")
        _keys(server_data, {"host", "port", "api_key_env", "log_level"}, "server")
        host = _string(server_data.get("host", "127.0.0.1"), "server.host")
        port = server_data.get("port", 8766)
        if type(port) is not int or not 1 <= port <= 65535:
            raise ConfigError("server.port must be an integer from 1 to 65535")
        log_level = server_data.get("log_level", "info")
        if log_level not in ("debug", "info", "warning", "error", "critical"):
            raise ConfigError("Invalid server.log_level")
        server = ServerConfig(host, port, _env_name(server_data.get("api_key_env")), log_level)
        gateway = _table(data.get("gateway", {}), "gateway")
        _keys(gateway, {"default_provider"}, "gateway")
        providers = {}
        for name, raw in _table(data.get("providers", {}), "providers").items():
            if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
                raise ConfigError("Provider names must contain only letters, digits, _ or -")
            raw = _table(raw, f"providers.{name}")
            _keys(raw, {"adapter", "base_url", "api_key_env", "headers", "endpoints", "timeout", "proxy"}, f"providers.{name}")
            adapter = _string(raw.get("adapter"), f"providers.{name}.adapter")
            base_url = raw.get("base_url")
            if adapter == "codex":
                if base_url is not None or raw.get("api_key_env") or raw.get("headers"):
                    raise ConfigError("codex uses the recovered auth provider; base_url, api_key_env and headers are not supported")
            else:
                base_url = _string(base_url, f"providers.{name}.base_url").rstrip("/")
                parsed = urlsplit(base_url)
                if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
                    raise ConfigError(f"providers.{name}.base_url must be an HTTP(S) URL without credentials, query or fragment")
            headers = _table(raw.get("headers", {}), f"providers.{name}.headers")
            for key, value in headers.items():
                if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", key) or not isinstance(value, str) or any(c in value for c in "\r\n"):
                    raise ConfigError(f"Invalid headers for provider {name}")
                if key.lower() in {"host", "content-length", "transfer-encoding", "connection"}:
                    raise ConfigError(f"Transport headers cannot be overridden for provider {name}")
            timeout = raw.get("timeout", 300.0)
            if type(timeout) not in (int, float) or not 0 < timeout <= 3600:
                raise ConfigError(f"providers.{name}.timeout must be greater than 0 and at most 3600")
            endpoints = _endpoints(raw.get("endpoints", list(DEFAULT_ENDPOINTS.get(adapter, ()))), f"providers.{name}.endpoints")
            if not endpoints:
                raise ConfigError(f"Provider {name} needs endpoints")
            if adapter in DEFAULT_ENDPOINTS and not set(endpoints) <= set(DEFAULT_ENDPOINTS[adapter]):
                raise ConfigError(f"Unsupported endpoints for adapter {adapter}")
            proxy = raw.get("proxy")
            if proxy is not None:
                proxy = _string(proxy, f"providers.{name}.proxy")
                if urlsplit(proxy).scheme not in {"http", "https"}:
                    raise ConfigError(f"providers.{name}.proxy must be an HTTP(S) URL")
            providers[name] = ProviderConfig(
                name=name, adapter=adapter, base_url=base_url,
                api_key_env=_env_name(raw.get("api_key_env")), headers=dict(headers),
                endpoints=endpoints, timeout=float(timeout), proxy=proxy,
            )
        if not providers:
            raise ConfigError("At least one provider is required")
        default = gateway.get("default_provider")
        if default is not None and (not isinstance(default, str) or default not in providers):
            raise ConfigError("gateway.default_provider must reference a configured provider")
        models = {}
        for alias, raw in _table(data.get("models", {}), "models").items():
            _string(alias, "model alias")
            raw = _table(raw, f"models.{alias}")
            _keys(raw, {"provider", "model", "defaults", "overrides", "drop_params", "endpoints"}, f"models.{alias}")
            provider = raw.get("provider")
            if not isinstance(provider, str) or provider not in providers:
                raise ConfigError(f"models.{alias}.provider must reference a configured provider")
            model = _string(raw.get("model"), f"models.{alias}.model")
            defaults = _table(raw.get("defaults", {}), f"models.{alias}.defaults")
            overrides = _table(raw.get("overrides", {}), f"models.{alias}.overrides")
            drop = _strings(raw.get("drop_params", []), f"models.{alias}.drop_params")
            if RESERVED_PARAMS & (set(defaults) | set(overrides) | set(drop)):
                raise ConfigError(f"models.{alias} policies cannot alter model or stream")
            endpoints = _endpoints(raw["endpoints"], f"models.{alias}.endpoints") if "endpoints" in raw else None
            if endpoints is not None and (not endpoints or not set(endpoints) <= set(providers[provider].endpoints)):
                raise ConfigError(f"models.{alias}.endpoints must be a nonempty subset of provider endpoints")
            models[alias] = ModelConfig(provider, model, dict(defaults), dict(overrides), drop, endpoints)
        return cls(providers, models, default, server)


def _table(value: object, name: str) -> dict:
    if not isinstance(value, dict):
        raise ConfigError(f"{name} must be a table")
    return value


def _keys(value: dict, allowed: set[str], name: str) -> None:
    if not isinstance(value, dict) or set(value) - allowed:
        raise ConfigError(f"Unknown fields in {name}")


def _string(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip() or any(ord(c) < 32 for c in value):
        raise ConfigError(f"{name} must be a nonempty string without surrounding whitespace or control characters")
    return value


def _env_name(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        raise ConfigError("Invalid credential environment variable name")
    return value


def _strings(value: object, name: str) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(x, str) or not x for x in value):
        raise ConfigError(f"{name} must be an array of nonempty strings")
    return tuple(value)


def _endpoints(value: object, name: str) -> tuple[str, ...]:
    endpoints = _strings(value, name)
    if any(not re.fullmatch(r"[a-z][a-z0-9_-]*(/[a-z][a-z0-9_-]*)*", x) for x in endpoints):
        raise ConfigError(f"{name} contains an invalid endpoint")
    return endpoints
