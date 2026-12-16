"""Open the current native application instead of a Python widget window."""
import argparse
from pathlib import Path
import plistlib
import subprocess

from . import __version__


def main(argv=None):
    parser = argparse.ArgumentParser(description='Open the Tauri provider desktop')
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[2]
    for app in [Path('/Applications/Model API Proxy.app'), root/'dist/Model API Proxy.app']:
        try:
            info = plistlib.loads((app/'Contents/Info.plist').read_bytes())
            if info.get('CFBundleShortVersionString') != __version__:
                continue
        except (OSError, ValueError):
            continue
        if args.self_test:
            return subprocess.call([str(app/'Contents/MacOS'/info['CFBundleExecutable']), '--backend-self-test'])
        return subprocess.call(['/usr/bin/open', str(app)])
    raise SystemExit('请先运行 .venv/bin/python desktop/build.py 构建当前 Tauri 桌面版。')


if __name__ == '__main__':
    raise SystemExit(main())
