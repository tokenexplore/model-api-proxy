"""Build and verify the Tauri + React desktop with its bundled Python protocol engine."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

from package_runtime import prepare_runtime


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--skip-tests', action='store_true')
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    prepare_runtime(root)
    if args.prepare_only:
        return
    env = {**os.environ, 'PATH': str(Path.home() / '.cargo/bin') + os.pathsep + os.environ.get('PATH', '')}
    if not (root / 'desktop/node_modules').exists():
        subprocess.run(['npm', 'ci'], cwd=root / 'desktop', env=env, check=True)
    if not args.skip_tests:
        subprocess.run([sys.executable, '-m', 'pytest', '-q'], cwd=root, check=True)
        subprocess.run(['npm', 'test'], cwd=root / 'desktop', env=env, check=True)
    subprocess.run(['npm', 'run', 'bundle'], cwd=root / 'desktop', env=env, check=True)
    source = root / 'desktop/src-tauri/target/release/bundle/macos/Model API Proxy.app'
    destination = root / 'dist/Model API Proxy.app'
    if destination.exists():
        shutil.rmtree(destination)
    destination.parent.mkdir(exist_ok=True)
    subprocess.run(['ditto', str(source), str(destination)], check=True)
    subprocess.run(['codesign', '--force', '--deep', '--sign', '-', str(destination)], check=True)
    subprocess.run(['codesign', '--verify', '--deep', '--strict', str(destination)], check=True)
    subprocess.run([sys.executable, str(root / 'scripts/verify_desktop_bundle.py')], check=True)
    print(f'Built {destination}', flush=True)


if __name__ == '__main__':
    main()
