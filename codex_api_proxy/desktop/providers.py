"""Desktop provider catalog and reuse of credentials already present on this Mac."""
import json
from pathlib import Path

from codex_api_proxy.auth import load_proxy_auth, AuthError

PROVIDERS = {
    'codex': {'name': 'Codex', 'adapter': 'codex', 'port': 8766, 'description': '复用本机 Codex 登录', 'credential_hint': '请先在本机登录 Codex'},
    'claude': {'name': 'Claude', 'adapter': 'anthropic', 'port': 8767, 'description': 'Anthropic 原生协议', 'credential_hint': '需要本机已有 ANTHROPIC_API_KEY'},
    'opencode': {'name': 'OpenCode', 'adapter': 'opencode', 'port': 8768, 'description': 'OpenCode Console 模型服务', 'credential_hint': '需要已有 OpenCode Console API Key'},
}


def read_object(path):
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def provider_environment(provider, environment):
    env = dict(environment)
    if provider == 'claude':
        settings = read_object(Path.home() / '.claude/settings.json').get('env', {})
        if isinstance(settings, dict):
            for name in ('ANTHROPIC_API_KEY', 'ANTHROPIC_BASE_URL'):
                if not env.get(name) and isinstance(settings.get(name), str):
                    env[name] = settings[name]
    elif provider == 'opencode':
        if not env.get('OPENCODE_API_KEY'):
            env['OPENCODE_API_KEY'] = env.get('OPENCODE_ZEN_API_KEY', '')
        if not env.get('OPENCODE_API_KEY'):
            entry = read_object(Path.home() / '.local/share/opencode/auth.json').get('opencode', {})
            if isinstance(entry, dict) and entry.get('type') == 'api' and isinstance(entry.get('key'), str):
                env['OPENCODE_API_KEY'] = entry['key']
    return env


def credential_status(provider, environment):
    env = provider_environment(provider, environment)
    if provider == 'codex':
        try:
            # No refresh, network request or model discovery is performed here.
            load_proxy_auth()
            return True
        except (AuthError, OSError, ValueError):
            return False
    key = 'ANTHROPIC_API_KEY' if provider == 'claude' else 'OPENCODE_API_KEY'
    return bool(env.get(key))
