from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class Metrics:
    started_at: float = field(default_factory=time.monotonic)
    requests_total: int = 0
    requests_ok: int = 0
    requests_error: int = 0
    errors_by_status: dict[str, int] = field(default_factory=dict)
    token_refresh_total: int = 0
    models_cache_hits: int = 0
    models_cache_misses: int = 0

    def record_success(self) -> None:
        self.requests_ok += 1

    def record_error(self, status_code: int) -> None:
        self.requests_error += 1
        key = str(status_code)
        self.errors_by_status[key] = self.errors_by_status.get(key, 0) + 1

    def snapshot(self) -> dict[str, object]:
        return {
            "requests_total": self.requests_total,
            "requests_ok": self.requests_ok,
            "requests_error": self.requests_error,
            "errors_by_status": self.errors_by_status,
            "token_refresh_total": self.token_refresh_total,
            "models_cache_hits": self.models_cache_hits,
            "models_cache_misses": self.models_cache_misses,
            "uptime_seconds": round(time.monotonic() - self.started_at, 3),
        }

    def prometheus(self) -> str:
        lines = [
            "# HELP codex_api_proxy_requests_total Total proxied API requests.",
            "# TYPE codex_api_proxy_requests_total counter",
            f"codex_api_proxy_requests_total {self.requests_total}",
            "# HELP codex_api_proxy_requests_ok_total Successful proxied API requests.",
            "# TYPE codex_api_proxy_requests_ok_total counter",
            f"codex_api_proxy_requests_ok_total {self.requests_ok}",
            "# HELP codex_api_proxy_requests_error_total Failed proxied API requests.",
            "# TYPE codex_api_proxy_requests_error_total counter",
            f"codex_api_proxy_requests_error_total {self.requests_error}",
            "# HELP codex_api_proxy_errors_by_status_total Failed proxied API requests by HTTP status.",
            "# TYPE codex_api_proxy_errors_by_status_total counter",
        ]
        for status, count in sorted(self.errors_by_status.items()):
            lines.append(f'codex_api_proxy_errors_by_status_total{{status="{status}"}} {count}')
        lines.extend(
            [
                "# HELP codex_api_proxy_models_cache_hits_total Models cache hits.",
                "# TYPE codex_api_proxy_models_cache_hits_total counter",
                f"codex_api_proxy_models_cache_hits_total {self.models_cache_hits}",
                "# HELP codex_api_proxy_models_cache_misses_total Models cache misses.",
                "# TYPE codex_api_proxy_models_cache_misses_total counter",
                f"codex_api_proxy_models_cache_misses_total {self.models_cache_misses}",
                "# HELP codex_api_proxy_uptime_seconds Proxy process uptime.",
                "# TYPE codex_api_proxy_uptime_seconds gauge",
                f"codex_api_proxy_uptime_seconds {round(time.monotonic() - self.started_at, 3)}",
            ]
        )
        return "\n".join(lines) + "\n"
