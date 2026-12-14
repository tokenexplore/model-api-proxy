from __future__ import annotations

import argparse
import json
import tomllib
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import uvicorn

from .config import FAST_REASONING_EFFORT
from .config import FAST_SERVICE_TIER
from .config import FAST_VERBOSITY
from .auth import AuthError
from .auth import auth_json_path
from .auth import load_proxy_auth
from .config import Settings
from .config import upstream_https_proxy
from .models import list_models
from .main import create_app

STOP_POLL_INTERVAL_SECONDS = 0.1
STOP_TIMEOUT_SECONDS = 30.0
STOP_FORCE_TIMEOUT_SECONDS = 5.0


def default_state_dir() -> Path:
    return Path.home() / ".codex-api-proxy"


def default_pid_file() -> Path:
    return default_state_dir() / "codex-api-proxy.pid"


def default_log_file() -> Path:
    return default_state_dir() / "codex-api-proxy.log"


def default_state_file() -> Path:
    return default_state_dir() / "config.toml"


def _path(value: str) -> Path:
    return Path(value).expanduser()


def add_settings_args(parser: argparse.ArgumentParser, *, defaults: bool = True) -> None:
    parser.add_argument("--host", default="127.0.0.1" if defaults else None, help="Bind host. Defaults to 127.0.0.1.")
    parser.add_argument("--port", type=int, default=8765 if defaults else None, help="Bind port. Defaults to 8765.")
    parser.add_argument("--api-key", default=None, help="Require Authorization: Bearer <api-key>.")
    parser.add_argument("--proxy", default=None, help="Upstream HTTP(S) proxy URL for OpenAI/Codex API calls.")
    fast_group = parser.add_mutually_exclusive_group()
    fast_group.add_argument(
        "--fast",
        dest="fast",
        action="store_true",
        default=False if defaults else None,
        help=(
            "Use low-latency defaults when request fields are absent: "
            f"reasoning_effort={FAST_REASONING_EFFORT}, verbosity={FAST_VERBOSITY}, "
            f"service_tier={FAST_SERVICE_TIER}."
        ),
    )
    fast_group.add_argument(
        "--no-fast",
        dest="fast",
        action="store_false",
        help="Disable the --fast preset and use request/upstream defaults unless explicit controls are set.",
    )
    parser.add_argument(
        "--reasoning-effort",
        choices=["none", "minimal", "low", "medium", "high", "xhigh"],
        default=None,
        help="Default Responses reasoning.effort when the request does not specify one.",
    )
    parser.add_argument(
        "--verbosity",
        choices=["low", "medium", "high"],
        default=None,
        help="Default Responses text.verbosity when the request does not specify one.",
    )
    parser.add_argument(
        "--service-tier",
        default=None,
        help="Default Responses service_tier when the request does not specify one.",
    )
    parser.add_argument(
        "--log-level",
        choices=["debug", "info", "warning", "error"],
        default="info" if defaults else None,
        help="Uvicorn log level. Defaults to info.",
    )
    parser.add_argument(
        "--log-format",
        choices=["text", "json"],
        default="text" if defaults else None,
        help="Application event log format. Defaults to text.",
    )
    parser.add_argument(
        "--models-cache-ttl",
        type=int,
        default=300 if defaults else None,
        help="Seconds to cache /v1/models responses. Use 0 to disable. Defaults to 300.",
    )


def add_process_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--pid-file", type=_path, default=default_pid_file(), help="Path to the daemon pid file.")


def add_state_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--state-file", type=_path, default=default_state_file(), help="Path to the daemon config file.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="codex-api-proxy", description="Manage the local Codex API proxy.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    start = subparsers.add_parser(
        "start",
        help="Start codex-api-proxy.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  codex-api-proxy start\n"
            "  codex-api-proxy start --host 0.0.0.0 --api-key local-secret\n"
            "  codex-api-proxy start --proxy=http://127.0.0.1:8118\n"
            "  codex-api-proxy start --foreground --log-level debug"
        ),
    )
    add_settings_args(start)
    add_process_args(start)
    add_state_arg(start)
    start.add_argument("--log-file", type=_path, default=default_log_file(), help="Path to daemon log file.")
    start.add_argument("--foreground", action="store_true", help="Run in the foreground instead of daemonizing.")

    restart_parser = subparsers.add_parser("restart", help="Restart codex-api-proxy, reusing the last start settings.")
    add_settings_args(restart_parser, defaults=False)
    restart_parser.add_argument("--pid-file", type=_path, default=None, help="Override the daemon pid file.")
    restart_parser.add_argument("--log-file", type=_path, default=None, help="Override the daemon log file.")
    add_state_arg(restart_parser)

    stop = subparsers.add_parser("stop", help="Stop a running codex-api-proxy daemon.")
    add_process_args(stop)

    status = subparsers.add_parser("status", help="Show codex-api-proxy daemon status.")
    add_process_args(status)
    add_state_arg(status)
    status.add_argument("--verbose", action="store_true", help="Show saved runtime settings.")

    doctor_parser = subparsers.add_parser("doctor", help="Check local configuration and upstream connectivity.")
    add_settings_args(doctor_parser, defaults=False)
    add_state_arg(doctor_parser)
    doctor_parser.add_argument("--skip-upstream", action="store_true", help="Do not call upstream /models during diagnostics.")

    return parser


def build_serve_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="codex-api-proxy _serve", add_help=False)
    parser.set_defaults(command="_serve")
    add_settings_args(parser)
    add_process_args(parser)
    return parser


def settings_from_args(args: argparse.Namespace) -> Settings:
    return Settings(
        host=args.host,
        port=args.port,
        api_key=args.api_key,
        proxy=args.proxy,
        log_level=args.log_level,
        reasoning_effort=args.reasoning_effort,
        verbosity=args.verbosity,
        service_tier=args.service_tier,
        fast=bool(args.fast),
        models_cache_ttl=args.models_cache_ttl,
        log_format=args.log_format,
    )


def state_from_args(args: argparse.Namespace) -> dict[str, object]:
    settings = settings_from_args(args)
    return {
        "host": settings.host,
        "port": settings.port,
        "api_key": settings.api_key,
        "proxy": settings.proxy,
        "log_level": settings.log_level,
        "log_format": settings.log_format,
        "models_cache_ttl": settings.models_cache_ttl,
        "reasoning_effort": settings.reasoning_effort,
        "verbosity": settings.verbosity,
        "service_tier": settings.service_tier,
        "fast": settings.fast,
        "pid_file": str(args.pid_file),
        "log_file": str(args.log_file),
    }


def _toml_scalar(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return json.dumps(str(value))


def _dumps_toml(data: dict[str, object]) -> str:
    lines: list[str] = []
    for key in sorted(data):
        value = data[key]
        if value is None:
            continue
        lines.append(f"{key} = {_toml_scalar(value)}")
    return "\n".join(lines) + "\n"


def write_start_state(args: argparse.Namespace) -> None:
    args.state_file.parent.mkdir(parents=True, exist_ok=True)
    args.state_file.write_text(_dumps_toml(state_from_args(args)), encoding="utf-8")
    args.state_file.chmod(0o600)


def load_start_state(state_file: Path) -> dict[str, object]:
    text = state_file.read_text(encoding="utf-8")
    if state_file.suffix == ".json" or text.lstrip().startswith("{"):
        return json.loads(text)
    return dict(tomllib.loads(text))


def _path_or_none(value: object) -> Path | None:
    return Path(str(value)).expanduser() if value else None


def display_host(host: object) -> str:
    value = str(host)
    if value in {"0.0.0.0", "::", "[::]"}:
        return "127.0.0.1"
    return value


def endpoint_urls(host: object, port: object) -> tuple[str, str]:
    base_url = f"http://{display_host(host)}:{port}"
    return base_url, f"{base_url}/v1/chat/completions"


def print_endpoint_summary(host: object, port: object) -> None:
    base_url, chat_url = endpoint_urls(host, port)
    print("api endpoints:")
    print(f"  base_url: {base_url}")
    print(f"  chat_completions_url: {chat_url}")


def _proxy_display(explicit_proxy: object = None) -> str:
    proxy = upstream_https_proxy(str(explicit_proxy) if explicit_proxy else None)
    return proxy or "<none>"


def _is_public_bind_host(host: object) -> bool:
    return str(host) in {"0.0.0.0", "::", "[::]"}


def validate_public_bind_auth(args: argparse.Namespace) -> bool:
    if _is_public_bind_host(args.host) and not args.api_key:
        print(
            "ERROR: --host 0.0.0.0 exposes codex-api-proxy beyond localhost. "
            "Set --api-key before binding to a public interface."
        )
        return False
    return True


def print_start_summary(args: argparse.Namespace, *, pid: int) -> None:
    settings = settings_from_args(args)
    print(f"codex-api-proxy started with pid {pid}")
    print(f"config: {args.state_file}")
    print(f"log: {args.log_file}")
    print("effective parameters:")
    print(f"  host: {settings.host}")
    print(f"  port: {settings.port}")
    print(f"  api_key: {'<redacted>' if settings.api_key else '<none>'}")
    print(f"  proxy: {_proxy_display(settings.proxy)}")
    print(f"  log_level: {settings.log_level}")
    print(f"  log_format: {settings.log_format}")
    print(f"  models_cache_ttl: {settings.models_cache_ttl}")
    print(f"  fast: {str(settings.fast).lower()}")
    print(f"  reasoning_effort: {settings.effective_reasoning_effort or '<request/default>'}")
    print(f"  verbosity: {settings.effective_verbosity or '<request/default>'}")
    print(f"  service_tier: {settings.effective_service_tier or '<request/default>'}")
    print(f"  pid_file: {args.pid_file}")
    print_endpoint_summary(settings.host, settings.port)


def settings_from_state(state: dict[str, object], overrides: argparse.Namespace) -> Settings:
    return Settings(
        host=overrides.host if overrides.host is not None else str(state.get("host", "127.0.0.1")),
        port=overrides.port if overrides.port is not None else int(state.get("port", 8765)),
        api_key=overrides.api_key if overrides.api_key is not None else state.get("api_key"),
        proxy=overrides.proxy if overrides.proxy is not None else state.get("proxy"),
        log_level=overrides.log_level if overrides.log_level is not None else str(state.get("log_level", "info")),
        log_format=overrides.log_format if overrides.log_format is not None else str(state.get("log_format", "text")),
        models_cache_ttl=(
            overrides.models_cache_ttl if overrides.models_cache_ttl is not None else int(state.get("models_cache_ttl", 300))
        ),
        reasoning_effort=(
            overrides.reasoning_effort if overrides.reasoning_effort is not None else state.get("reasoning_effort")
        ),
        verbosity=overrides.verbosity if overrides.verbosity is not None else state.get("verbosity"),
        service_tier=overrides.service_tier if overrides.service_tier is not None else state.get("service_tier"),
        fast=overrides.fast if overrides.fast is not None else bool(state.get("fast", False)),
    )


def args_from_state(state: dict[str, object], overrides: argparse.Namespace) -> argparse.Namespace:
    pid_file = overrides.pid_file or _path_or_none(state.get("pid_file")) or default_pid_file()
    log_file = overrides.log_file or _path_or_none(state.get("log_file")) or default_log_file()
    settings = settings_from_state(state, overrides)
    return argparse.Namespace(
        command="start",
        host=settings.host,
        port=settings.port,
        api_key=settings.api_key,
        proxy=settings.proxy,
        log_level=settings.log_level,
        log_format=settings.log_format,
        models_cache_ttl=settings.models_cache_ttl,
        reasoning_effort=settings.reasoning_effort,
        verbosity=settings.verbosity,
        service_tier=settings.service_tier,
        fast=settings.fast,
        pid_file=pid_file,
        log_file=log_file,
        state_file=overrides.state_file,
        foreground=False,
    )


def is_process_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read_pid(pid_file: Path) -> int | None:
    try:
        return int(pid_file.read_text(encoding="utf-8").strip())
    except (FileNotFoundError, ValueError):
        return None


def serve(args: argparse.Namespace) -> int:
    if not validate_public_bind_auth(args):
        return 2
    settings = settings_from_args(args)
    app = create_app(settings)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level=settings.log_level)
    return 0


def start(args: argparse.Namespace) -> int:
    existing_pid = read_pid(args.pid_file)
    if existing_pid and is_process_running(existing_pid):
        print(f"codex-api-proxy already running with pid {existing_pid}")
        return 0

    if not validate_public_bind_auth(args):
        return 2
    if args.foreground:
        return serve(args)

    args.pid_file.parent.mkdir(parents=True, exist_ok=True)
    args.log_file.parent.mkdir(parents=True, exist_ok=True)
    write_start_state(args)
    command = [
        sys.executable,
        "-m",
        "codex_api_proxy.cli",
        "_serve",
        "--host",
        args.host,
        "--port",
        str(args.port),
        "--log-level",
        args.log_level,
        "--log-format",
        args.log_format,
        "--models-cache-ttl",
        str(args.models_cache_ttl),
        "--pid-file",
        str(args.pid_file),
    ]
    if args.api_key:
        command.extend(["--api-key", args.api_key])
    if args.proxy:
        command.extend(["--proxy", args.proxy])

    with args.log_file.open("ab") as log:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    args.pid_file.write_text(f"{process.pid}\n", encoding="utf-8")
    print_start_summary(args, pid=process.pid)
    return 0


def restart(args: argparse.Namespace) -> int:
    try:
        state = load_start_state(args.state_file)
    except FileNotFoundError:
        print(f"codex-api-proxy config file not found: {args.state_file}")
        return 1
    start_args = args_from_state(state, args)
    stopped = stop(argparse.Namespace(pid_file=start_args.pid_file))
    if stopped != 0:
        return stopped
    return start(start_args)


def stop(args: argparse.Namespace) -> int:
    pid = read_pid(args.pid_file)
    if not pid:
        print("codex-api-proxy is not running")
        return 0
    if not is_process_running(pid):
        args.pid_file.unlink(missing_ok=True)
        print("codex-api-proxy is not running")
        return 0

    try:
        os.kill(pid, signal.SIGTERM)
    except PermissionError:
        print(f"permission denied stopping codex-api-proxy pid {pid}")
        return 1
    stop_checks = max(1, int(STOP_TIMEOUT_SECONDS / STOP_POLL_INTERVAL_SECONDS))
    for _ in range(stop_checks):
        if not is_process_running(pid):
            args.pid_file.unlink(missing_ok=True)
            print(f"codex-api-proxy stopped pid {pid}")
            return 0
        time.sleep(STOP_POLL_INTERVAL_SECONDS)

    print(f"forcing codex-api-proxy pid {pid} to stop")
    try:
        os.kill(pid, signal.SIGINT)
    except PermissionError:
        print(f"permission denied forcing codex-api-proxy pid {pid} to stop")
        return 1
    force_checks = max(1, int(STOP_FORCE_TIMEOUT_SECONDS / STOP_POLL_INTERVAL_SECONDS))
    for _ in range(force_checks):
        if not is_process_running(pid):
            args.pid_file.unlink(missing_ok=True)
            print(f"codex-api-proxy stopped pid {pid}")
            return 0
        time.sleep(STOP_POLL_INTERVAL_SECONDS)
    print(f"codex-api-proxy pid {pid} did not stop after SIGTERM and SIGINT")
    return 1


def status(args: argparse.Namespace) -> int:
    pid = read_pid(args.pid_file)
    if pid and is_process_running(pid):
        print(f"codex-api-proxy running with pid {pid}")
        try:
            state = load_start_state(args.state_file)
        except FileNotFoundError:
            return 0
        print_endpoint_summary(state.get("host", "127.0.0.1"), state.get("port", 8765))
        if args.verbose:
            print(f"config: {args.state_file}")
            print(f"log: {state.get('log_file', default_log_file())}")
            print("runtime:")
            print(f"  host: {state.get('host', '127.0.0.1')}")
            print(f"  port: {state.get('port', 8765)}")
            print(f"  api_key: {'<redacted>' if state.get('api_key') else '<none>'}")
            print(f"  proxy: {_proxy_display(state.get('proxy'))}")
            print(f"  log_level: {state.get('log_level', 'info')}")
            print(f"  log_format: {state.get('log_format', 'text')}")
            print(f"  models_cache_ttl: {state.get('models_cache_ttl', 300)}")
            fast = bool(state.get("fast", False))
            print(f"  fast: {str(fast).lower()}")
            print(f"  reasoning_effort: {state.get('reasoning_effort') or (FAST_REASONING_EFFORT if fast else '<request/default>')}")
            print(f"  verbosity: {state.get('verbosity') or (FAST_VERBOSITY if fast else '<request/default>')}")
            print(f"  service_tier: {state.get('service_tier') or (FAST_SERVICE_TIER if fast else '<request/default>')}")
        return 0
    print("codex-api-proxy stopped")
    return 1


def _doctor_line(ok: bool, label: str, detail: str) -> None:
    print(f"{'✓' if ok else '✗'} {label}: {detail}")


def doctor(args: argparse.Namespace) -> int:
    try:
        state = load_start_state(args.state_file)
    except FileNotFoundError:
        state = {}
    settings = settings_from_state(state, args)
    print("codex-api-proxy doctor")
    if state:
        _doctor_line(True, "config file", str(args.state_file))
    failures = 0

    _doctor_line(True, "auth file", str(auth_json_path()))
    try:
        auth = load_proxy_auth()
    except AuthError as exc:
        _doctor_line(False, "auth", str(exc))
        failures += 1
        auth = None
    else:
        _doctor_line(True, "auth mode", auth.mode)

    _doctor_line(True, "upstream proxy", upstream_https_proxy(settings.proxy) or "<none>, direct connection")
    _doctor_line(True, "models cache ttl", f"{settings.models_cache_ttl}s")
    if _is_public_bind_host(settings.host) and not settings.api_key:
        _doctor_line(False, "local bind", "public interface requires --api-key")
        failures += 1
    else:
        _doctor_line(True, "local bind", f"{settings.host}:{settings.port}")

    if auth and not args.skip_upstream:
        try:
            import asyncio

            payload = asyncio.run(list_models(auth, upstream_proxy=settings.proxy))
            models = payload.get("data") if isinstance(payload, dict) else None
            count = len(models) if isinstance(models, list) else 0
            _doctor_line(True, "upstream models", f"reachable, {count} models")
        except Exception as exc:  # pragma: no cover - exercised by CLI usage and mocked tests
            _doctor_line(False, "upstream models", str(exc))
            failures += 1
    elif args.skip_upstream:
        _doctor_line(True, "upstream models", "skipped")

    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "_serve":
        args = build_serve_parser().parse_args(argv[1:])
        return serve(args)

    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "start":
        return start(args)
    if args.command == "restart":
        return restart(args)
    if args.command == "stop":
        return stop(args)
    if args.command == "status":
        return status(args)
    if args.command == "doctor":
        return doctor(args)
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
