"""Port uniqueness and automatic discovery, kept out of the window code."""
from __future__ import annotations

import asyncio
import json
import socket
import tomllib

from codex_api_proxy.auth import codex_home
from codex_api_proxy.models import list_models
from .controller import validate_port


def binding_conflict(port, others: list[tuple[str, str]]) -> str | None:
    try:
        number = validate_port(port)
    except ValueError as exc:
        return str(exc)
    for model, other in others:
        try:
            if validate_port(other) == number:
                return f"端口 {number} 与「{model or '另一条映射'}」重复"
        except ValueError:
            continue
    return None


def local_address() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            # Select the LAN interface through the routing table; sends no packet.
            probe.connect(("192.0.2.1", 80))
            return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def cached_models() -> tuple[str, list[str]]:
    home = codex_home()
    default = ""
    models = []
    try:
        config = tomllib.loads((home / "config.toml").read_text())
        profile = config.get("profiles", {}).get(config.get("profile"), {})
        default = profile.get("model") or config.get("model") or ""
        if not isinstance(default, str):
            default = ""
    except (OSError, ValueError, TypeError):
        pass
    try:
        payload = json.loads((home / "models_cache.json").read_text())
        for item in payload.get("models", []):
            name = item.get("slug") if isinstance(item, dict) else None
            if isinstance(name, str) and name and item.get("visibility", "list") == "list":
                models.append(name)
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return default, list(dict.fromkeys(([default] if default else []) + models))


async def _discover():
    return await asyncio.wait_for(list_models(), timeout=12)


def discover_models() -> list[str]:
    """Uses the existing login, with a bounded wait and no configuration dialogs."""
    payload = asyncio.run(_discover())
    return [item["id"] for item in payload.get("data", []) if isinstance(item, dict) and isinstance(item.get("id"), str)]
