"""Compatibility entry point for the Tauri desktop; old preference helpers only."""
import json
from pathlib import Path

from .controller import validate_port

PREFERENCES = Path.home() / 'Library/Application Support/Model API Proxy/preferences.json'


def load_mappings(path=PREFERENCES):
    try:
        return [{'model': str(item['model']), 'port': validate_port(item['port'])}
                for item in json.loads(path.read_text()).get('mappings', [])]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def save_mappings(mappings, path=PREFERENCES):
    data = [{'model': item['model'].strip(), 'port': validate_port(item['port'])}
            for item in mappings if item['model'].strip()]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'mappings': data}, ensure_ascii=False) + '\n')
    path.chmod(0o600)


def main(argv=None):
    from .launcher import main as launch
    return launch(argv)


if __name__ == '__main__':
    raise SystemExit(main())
