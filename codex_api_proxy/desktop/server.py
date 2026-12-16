"""Build the proxy automatically; desktop users never need a config file."""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import os
import socket

import uvicorn

from codex_api_proxy.gateway.app import create_gateway
from codex_api_proxy.gateway.config import GatewayConfig, ProviderConfig, ServerConfig, DEFAULT_ENDPOINTS


@dataclass(frozen=True)
class LocalServer(ServerConfig):
    password: str | None = field(default=None, repr=False)

    def api_key(self) -> str | None:
        return self.password


def create_simple_app(port: int = 8766, password: str = "", *, model: str | None = None,
                      instance_id: str | None = None, client_factory=None, provider: str = "codex"):
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("端口必须是 1～65535 的整数")
    if model == "*":
        model = None
    if provider not in {"codex", "anthropic"}:
        raise ValueError("Unknown native provider")
    if provider == "anthropic":
        base = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/")
        if not base.endswith("/v1"):
            base += "/v1"
        config = GatewayConfig.from_dict({"gateway": {"default_provider": provider}, "providers": {
            provider: {"adapter": provider, "base_url": base, "api_key_env": "ANTHROPIC_API_KEY"}}})
        from dataclasses import replace
        config = replace(config, server=LocalServer(host="0.0.0.0", port=port, password=password or None))
    else:
        config = GatewayConfig(
            providers={provider: ProviderConfig(name=provider, adapter=provider, endpoints=DEFAULT_ENDPOINTS[provider])},
            default_provider=provider, server=LocalServer(host="0.0.0.0", port=port, password=password or None),
        )
    options = {"client_factory": client_factory} if client_factory else {}
    app = create_gateway(config, direct_models=True, fixed_model=model, **options)
    if instance_id:
        app.state.instance_id = instance_id
    return app


def main(argv=None):
    parser = argparse.ArgumentParser(description="Start the proxy with a port and optional password")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--model")
    parser.add_argument("--listen-fd", type=int)
    parser.add_argument("--provider", choices=["codex", "anthropic"], default="codex")
    args = parser.parse_args(argv)
    password = os.environ.pop("MODEL_PROXY_DESKTOP_PASSWORD", "")
    instance_id = os.environ.pop("MODEL_PROXY_DESKTOP_INSTANCE", "")
    app = create_simple_app(args.port, password, model=args.model, instance_id=instance_id, provider=args.provider)
    server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=args.port, log_level="warning",
                                         access_log=False, timeout_graceful_shutdown=2))
    if args.listen_fd is not None:
        with socket.socket(fileno=args.listen_fd) as listener:
            server.run(sockets=[listener])
    else:
        server.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
