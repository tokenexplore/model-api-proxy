from __future__ import annotations

import asyncio
import base64
import json
import os
import threading
from dataclasses import dataclass
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

import httpx

from codex_api_proxy.config import upstream_client

CHATGPT_CODEX_BASE_URL = "https://chatgpt.com/backend-api/codex"
OPENAI_API_BASE_URL = "https://api.openai.com/v1"
REFRESH_TOKEN_URL = "https://auth.openai.com/oauth/token"
REFRESH_TOKEN_URL_OVERRIDE_ENV_VAR = "CODEX_REFRESH_TOKEN_URL_OVERRIDE"
CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
CLIENT_ID_OVERRIDE_ENV_VAR = "CODEX_APP_SERVER_LOGIN_CLIENT_ID"
ACCESS_TOKEN_REFRESH_WINDOW = timedelta(minutes=5)
TOKEN_REFRESH_INTERVAL = timedelta(days=8)
_refresh_locks: dict[Path, asyncio.Lock] = {}
_refresh_locks_guard = threading.Lock()


class AuthError(Exception):
    """Raised when Codex/OpenAI credentials cannot be loaded."""


@dataclass(frozen=True)
class ProxyAuth:
    mode: str
    upstream_base: str
    headers: dict[str, str]
    auth_path: Path

    def responses_url(self) -> str:
        return f"{self.upstream_base.rstrip('/')}/responses"

    def public_view(self) -> dict[str, str]:
        return {
            "mode": self.mode,
            "upstream_base": self.upstream_base,
            "auth_path": str(self.auth_path),
        }


def codex_home() -> Path:
    override = os.environ.get("CODEX_HOME", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".codex"


def auth_json_path() -> Path:
    return codex_home() / "auth.json"


def _decode_jwt_payload(token: str) -> dict:
    parts = token.split(".")
    if len(parts) < 2:
        return {}

    payload = parts[1]
    padding = "=" * (-len(payload) % 4)
    try:
        decoded = base64.urlsafe_b64decode(payload + padding)
        return json.loads(decoded)
    except (ValueError, json.JSONDecodeError):
        return {}


def _jwt_expiration(token: str) -> datetime | None:
    exp = _decode_jwt_payload(token).get("exp")
    if not isinstance(exp, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(exp, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _is_fedramp_account(tokens: dict) -> bool:
    id_token = tokens.get("id_token")
    if isinstance(id_token, dict):
        return bool(id_token.get("https://api.openai.com/auth", {}).get("chatgpt_account_is_fedramp"))
    if isinstance(id_token, str):
        claims = _decode_jwt_payload(id_token)
        auth_claims = claims.get("https://api.openai.com/auth", {})
        if isinstance(auth_claims, dict):
            return bool(auth_claims.get("chatgpt_account_is_fedramp"))
    return False


def _read_auth_data(auth_path: Path) -> dict:
    if not auth_path.is_file():
        raise AuthError(f"auth file not found: {auth_path}")
    try:
        data = json.loads(auth_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise AuthError(f"invalid JSON in {auth_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise AuthError(f"auth file must contain a JSON object: {auth_path}")
    return data


def _write_auth_data(auth_path: Path, data: dict) -> None:
    auth_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(auth_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, indent=2, sort_keys=True) + "\n")
    finally:
        try:
            auth_path.chmod(0o600)
        except OSError:
            pass


def _refresh_lock_for_path(auth_path: Path) -> asyncio.Lock:
    key = auth_path.expanduser().resolve()
    with _refresh_locks_guard:
        lock = _refresh_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            _refresh_locks[key] = lock
        return lock


def _parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = f"{normalized[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _refresh_token_url() -> str:
    override = os.environ.get(REFRESH_TOKEN_URL_OVERRIDE_ENV_VAR, "").strip()
    return override or REFRESH_TOKEN_URL


def _oauth_client_id() -> str:
    override = os.environ.get(CLIENT_ID_OVERRIDE_ENV_VAR, "").strip()
    return override or CLIENT_ID


def _should_refresh_chatgpt_tokens(data: dict) -> bool:
    tokens = data.get("tokens")
    if not isinstance(tokens, dict):
        return False
    access_token = tokens.get("access_token")
    if isinstance(access_token, str) and access_token.strip():
        expires_at = _jwt_expiration(access_token)
        if expires_at is not None:
            return expires_at <= datetime.now(timezone.utc) + ACCESS_TOKEN_REFRESH_WINDOW

    last_refresh = _parse_datetime(data.get("last_refresh"))
    if last_refresh is None:
        return False
    return last_refresh < datetime.now(timezone.utc) - TOKEN_REFRESH_INTERVAL


def load_proxy_auth(path: Path | None = None) -> ProxyAuth:
    auth_path = path or auth_json_path()
    data = _read_auth_data(auth_path)

    api_key = data.get("OPENAI_API_KEY")
    if isinstance(api_key, str) and api_key.strip():
        return ProxyAuth(
            mode="apiKey",
            upstream_base=OPENAI_API_BASE_URL,
            headers={"Authorization": f"Bearer {api_key.strip()}"},
            auth_path=auth_path,
        )

    tokens = data.get("tokens")
    if not isinstance(tokens, dict):
        raise AuthError("auth.json has no OPENAI_API_KEY or tokens object")

    access_token = tokens.get("access_token")
    if not isinstance(access_token, str) or not access_token.strip():
        raise AuthError("tokens.access_token is missing in auth.json")

    headers = {"Authorization": f"Bearer {access_token.strip()}"}
    account_id = tokens.get("account_id")
    if isinstance(account_id, str) and account_id.strip():
        headers["ChatGPT-Account-ID"] = account_id.strip()
    if _is_fedramp_account(tokens):
        headers["X-OpenAI-Fedramp"] = "true"

    mode = data.get("auth_mode")
    if not isinstance(mode, str) or not mode.strip():
        mode = "chatgpt"

    return ProxyAuth(
        mode=mode,
        upstream_base=CHATGPT_CODEX_BASE_URL,
        headers=headers,
        auth_path=auth_path,
    )


async def load_proxy_auth_auto_refresh(
    path: Path | None = None,
    *,
    upstream_proxy: str | None = None,
    upstream_client_instance: httpx.AsyncClient | None = None,
) -> ProxyAuth:
    auth_path = path or auth_json_path()
    data = _read_auth_data(auth_path)
    if data.get("OPENAI_API_KEY"):
        return load_proxy_auth(auth_path)
    if _should_refresh_chatgpt_tokens(data):
        async with _refresh_lock_for_path(auth_path):
            data = _read_auth_data(auth_path)
            if _should_refresh_chatgpt_tokens(data):
                await _refresh_auth_json_unlocked(
                    auth_path,
                    data,
                    upstream_proxy=upstream_proxy,
                    upstream_client_instance=upstream_client_instance,
                )
    return load_proxy_auth(auth_path)


async def refresh_proxy_auth(
    auth: ProxyAuth,
    *,
    upstream_proxy: str | None = None,
    upstream_client_instance: httpx.AsyncClient | None = None,
) -> ProxyAuth:
    if auth.mode == "apiKey":
        return auth

    async with _refresh_lock_for_path(auth.auth_path):
        current = load_proxy_auth(auth.auth_path)
        if current.headers.get("Authorization") != auth.headers.get("Authorization"):
            return current

        await _refresh_auth_json_unlocked(
            auth.auth_path,
            _read_auth_data(auth.auth_path),
            upstream_proxy=upstream_proxy,
            upstream_client_instance=upstream_client_instance,
        )
    return load_proxy_auth(auth.auth_path)


async def refresh_auth_json(
    auth_path: Path,
    *,
    upstream_proxy: str | None = None,
    upstream_client_instance: httpx.AsyncClient | None = None,
) -> None:
    async with _refresh_lock_for_path(auth_path):
        await _refresh_auth_json_unlocked(
            auth_path,
            _read_auth_data(auth_path),
            upstream_proxy=upstream_proxy,
            upstream_client_instance=upstream_client_instance,
        )


async def _refresh_auth_json_unlocked(
    auth_path: Path,
    data: dict,
    *,
    upstream_proxy: str | None = None,
    upstream_client_instance: httpx.AsyncClient | None = None,
) -> None:
    tokens = data.get("tokens")
    if not isinstance(tokens, dict):
        raise AuthError("auth.json has no tokens object to refresh")
    refresh_token = tokens.get("refresh_token")
    if not isinstance(refresh_token, str) or not refresh_token.strip():
        raise AuthError("tokens.refresh_token is missing in auth.json")

    request_body = {
        "client_id": _oauth_client_id(),
        "grant_type": "refresh_token",
        "refresh_token": refresh_token.strip(),
    }
    owns_client = upstream_client_instance is None
    client = upstream_client_instance or upstream_client(upstream_proxy)
    try:
        response = await client.post(
            _refresh_token_url(),
            headers={"Content-Type": "application/json"},
            json=request_body,
        )
        if response.status_code >= 400:
            raise AuthError(f"failed to refresh token: HTTP {response.status_code}: {response.text[:1000]}")
        try:
            refreshed = response.json()
        except json.JSONDecodeError as exc:
            raise AuthError(f"invalid token refresh response JSON: {exc}") from exc
    finally:
        if owns_client:
            await client.aclose()

    if not isinstance(refreshed, dict):
        raise AuthError("token refresh response must be a JSON object")

    id_token = refreshed.get("id_token")
    if isinstance(id_token, str) and id_token.strip():
        tokens["id_token"] = id_token.strip()
    access_token = refreshed.get("access_token")
    if isinstance(access_token, str) and access_token.strip():
        tokens["access_token"] = access_token.strip()
    refresh_token = refreshed.get("refresh_token")
    if isinstance(refresh_token, str) and refresh_token.strip():
        tokens["refresh_token"] = refresh_token.strip()

    data["tokens"] = tokens
    data["last_refresh"] = _now_iso()
    _write_auth_data(auth_path, data)
