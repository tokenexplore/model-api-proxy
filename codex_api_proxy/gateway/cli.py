from __future__ import annotations

import argparse
import ipaddress
import json
import os
import sys

import uvicorn

from .app import create_gateway
from .config import GatewayConfig
from .errors import ConfigError


def loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="model-api-proxy", description="Configurable model gateway")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in [("serve", "Run the gateway in the foreground"),
                            ("check", "Validate config and local credentials without network"),
                            ("models", "Print configured model aliases"),
                            ("inspect", "Print public config metadata for desktop integration")]:
        command = sub.add_parser(name, help=help_text)
        command.add_argument("--config", default=os.environ.get("MODEL_PROXY_CONFIG", "gateway.local.toml"))
    args = parser.parse_args(argv)
    try:
        config = GatewayConfig.load(args.config)
        if args.command == "inspect":
            from .routing import ModelRouter
            print(json.dumps({"server": {"host": config.server.host, "port": config.server.port,
                                         "api_key_env": config.server.api_key_env or "MODEL_PROXY_API_KEY"},
                              "providers": [{"name": p.name, "adapter": p.adapter, "base_url": p.base_url,
                                             "api_key_env": p.api_key_env} for p in config.providers.values()],
                              "models": ModelRouter(config).catalog()["data"]}, ensure_ascii=False))
            return 0
        app = create_gateway(config)
        if args.command == "models":
            from .routing import ModelRouter
            print(json.dumps(ModelRouter(config).catalog(), ensure_ascii=False, indent=2))
            return 0
        if not loopback(config.server.host) and not config.server.api_key():
            raise ConfigError("A server API key is required when binding beyond localhost")
        if args.command == "check":
            ready = {name: adapter.ready() for name, adapter in app.state.adapters.items()}
            print(json.dumps({"valid": True, "providers": ready, "check": "local_credentials_only"}))
            return 0 if all(ready.values()) else 1
        uvicorn.run(app, host=config.server.host, port=config.server.port, log_level=config.server.log_level)
        return 0
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
