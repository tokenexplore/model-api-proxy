"""Bounded, single-flight provider connectivity checks; never generate model output."""
import asyncio
import json
from datetime import datetime, timezone
import time
import uuid

import httpx
from starlette.requests import Request

from codex_api_proxy.auth import AuthError
from codex_api_proxy.models import DEFAULT_CLIENT_VERSION
from .errors import GatewayError


class ProviderHealth:
    def __init__(self, adapter, *, ttl=60, timeout=6):
        self.adapter, self.ttl, self.timeout = adapter, ttl, timeout
        self._lock = asyncio.Lock()
        self._result = None
        self._expires = 0

    async def check(self, *, force=False):
        async with self._lock:
            if not force and self._result is not None and time.monotonic() < self._expires:
                return {**self._result, 'cached': True}
            started = time.monotonic()
            try:
                async with asyncio.timeout(self.timeout):
                    details = await self._probe()
            except (AuthError, GatewayError):
                details = self.result('credentials_missing', '上游凭据不可用', None)
            except (TimeoutError, httpx.TimeoutException):
                details = self.result('timeout', '上游连接超时', False)
            except httpx.HTTPError:
                details = self.result('unreachable', '无法连接上游', False)
            except Exception:
                # Never return exception strings: they can contain URLs or credentials.
                details = self.result('check_failed', '上游检测未能完成', None)
            name = self.adapter.provider.name
            self._result = {**details, 'provider': 'claude' if name == 'anthropic' else name,
                            'proxy': 'running', 'check': 'upstream_models',
                            'checked_at': datetime.now(timezone.utc).isoformat(timespec='milliseconds'),
                            'latency_ms': round((time.monotonic() - started) * 1000),
                            'cache_ttl_seconds': self.ttl}
            self._expires = time.monotonic() + self.ttl
            return {**self._result, 'cached': False}

    @staticmethod
    def result(status, message, reachable, code=None):
        return {'ok': status == 'healthy', 'status': status, 'message': message,
                'upstream_reachable': reachable, 'upstream_status': code}

    async def _probe(self):
        # Use a synthetic models request so provider-specific URL selection is correct;
        # health callers cannot inject credentials, headers or query fields upstream.
        request = Request({'type': 'http', 'method': 'GET', 'scheme': 'http',
                           'server': ('localhost', 80), 'path': '/v1/models',
                           'headers': [], 'query_string': b''})
        request.state.request_id = uuid.uuid4().hex
        auth = await self.adapter.native_credentials(request)
        params = {'client_version': DEFAULT_CLIENT_VERSION} if self.adapter.provider.adapter == 'codex' else {}
        for attempt in range(2):
            upstream = await self.adapter.client.send(self.adapter.client.build_request(
                'GET', auth[0].rstrip('/') + '/models', headers=auth[1], params=params, timeout=self.timeout), stream=True)
            try:
                code = upstream.status_code
                if code == 401 and attempt == 0:
                    refreshed = await self.adapter.refresh_native_credentials(auth)
                    if refreshed is not None:
                        auth = refreshed
                        continue
                if 200 <= code < 300:
                    body = bytearray()
                    async for chunk in upstream.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > 2_000_000:
                            return self.result('invalid_response', '上游模型目录响应超出检测限制', True, code)
                    try:
                        catalog = json.loads(body)
                    except (ValueError, UnicodeDecodeError):
                        catalog = None
                    if not isinstance(catalog, dict) or not any(isinstance(catalog.get(key), list) for key in ('data', 'models')):
                        return self.result('invalid_response', '上游未返回有效模型目录', True, code)
                    return self.result('healthy', '上游连通，模型目录可访问', True, code)
                if code in {401, 403}:
                    return self.result('auth_error', '上游凭据失效或无访问权限', True, code)
                if code == 429:
                    return self.result('rate_limited', '上游已连接，但请求受限', True, code)
                return self.result('upstream_error', '上游已连接，但模型目录返回错误', True, code)
            finally:
                await upstream.aclose()
