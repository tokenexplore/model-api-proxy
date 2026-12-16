"""Own one child process; never attach to or stop someone else's proxy."""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener
import uuid

from . import AUTO_MODEL, NATIVE_CLAUDE
from .providers import PROVIDERS, provider_environment


def validate_port(value: str | int) -> int:
    if isinstance(value, bool) or not str(value).isascii() or not str(value).isdigit():
        raise ValueError("请输入 1～65535 的端口号")
    port = int(value)
    if not 1 <= port <= 65535:
        raise ValueError("端口范围为 1～65535")
    return port


class ProxyController:
    def __init__(self, *, environment: dict[str, str] | None = None, event_path=None):
        self.environment = dict(environment) if environment is not None else dict(os.environ)
        self.process: subprocess.Popen | None = None
        self.port = 8766
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self._log = None
        self.event_path = event_path

    @property
    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    @property
    def address(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def start(self, port: str | int, password: str = "", *, model: str = "", provider: str | None = None) -> None:
        port = validate_port(port)
        if provider is not None:
            if provider not in PROVIDERS:
                raise ValueError('未知提供方')
            model = '*'
        else:
            if not isinstance(model, str) or not model.strip():
                raise ValueError("请选择要绑定的模型")
            model = model.strip()
            provider = 'claude' if model == NATIVE_CLAUDE else 'codex'
            if model == AUTO_MODEL:
                model = '*'
        self.environment = provider_environment(provider, self.environment)
        if provider == 'claude':
            model = "*"
            if not self.environment.get("ANTHROPIC_API_KEY"):
                raise RuntimeError("Claude 原生通路需要可用的 ANTHROPIC_API_KEY；Codex 登录不能替代 Claude 凭据")
        if provider == 'opencode' and not self.environment.get('OPENCODE_API_KEY'):
            raise RuntimeError('OpenCode Console 通路需要已有 OPENCODE_API_KEY 或 OpenCode API 凭据')
        adapter = PROVIDERS[provider]['adapter']
        with self._lock:
            if self.running:
                raise RuntimeError("代理已经启动")
            self._cancel.clear()
            # On macOS a wildcard listener can coexist with a more specific
            # loopback listener. Check that address too before reserving all interfaces.
            try:
                with socket.socket() as local_probe:
                    local_probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    local_probe.bind(("127.0.0.1", port))
                    local_probe.listen()
            except OSError as exc:
                raise RuntimeError(f"端口 {port} 已被占用或不可用，请换一个端口") from exc
            listener = socket.socket()
            try:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                listener.bind(("0.0.0.0", port))
                listener.listen()
            except OSError as exc:
                listener.close()
                raise RuntimeError(f"端口 {port} 已被占用，请换一个端口") from exc
            self._close_log()
            self._log = tempfile.TemporaryFile()
            instance = uuid.uuid4().hex
            env = {**self.environment, "MODEL_PROXY_DESKTOP_PASSWORD": password,
                   "MODEL_PROXY_DESKTOP_INSTANCE": instance, "PYTHONDONTWRITEBYTECODE": "1"}
            if self.event_path:
                env['MODEL_PROXY_DESKTOP_LOG_PATH'] = str(self.event_path)
                env['MODEL_PROXY_DESKTOP_PROVIDER_ID'] = provider
            # Development and bundled launches both use the same shipped Python modules.
            package_root = str(Path(__file__).resolve().parents[2])
            env["PYTHONPATH"] = package_root
            env["PYTHONNOUSERSITE"] = "1"
            env["PYTHONSAFEPATH"] = "1"
            try:
                self.process = subprocess.Popen(
                    [sys.executable, "-m", "codex_api_proxy.desktop.server", "--port", str(port),
                     "--model", model, "--provider", adapter, "--listen-fd", str(listener.fileno())],
                    env=env, stdin=subprocess.DEVNULL, stdout=self._log, stderr=self._log,
                    pass_fds=(listener.fileno(),),
                )
            except OSError:
                self._close_log()
                raise RuntimeError("代理未能启动，请重新打开应用") from None
            finally:
                listener.close()
            self.port = port
            opener = build_opener(ProxyHandler({}))
            deadline = time.monotonic() + 12
            try:
                while time.monotonic() < deadline:
                    if self._cancel.is_set():
                        raise RuntimeError("已取消启动")
                    if not self.running:
                        raise RuntimeError("代理启动失败，请确认端口可用后重试")
                    try:
                        with opener.open(f"http://127.0.0.1:{port}/health", timeout=0.3) as response:
                            health = json.load(response)
                        if health.get("instance_id") == instance:
                            return
                    except (OSError, URLError, ValueError):
                        pass
                    self._cancel.wait(0.08)
                raise RuntimeError("启动超时，请重试或更换端口")
            except Exception:
                self._stop_locked()
                raise

    def request_stop(self) -> None:
        self._cancel.set()

    def stop(self) -> None:
        self.request_stop()
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        process = self.process
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
        self.process = None
        self._close_log()

    def _close_log(self) -> None:
        if self._log is not None:
            self._log.close()
            self._log = None
