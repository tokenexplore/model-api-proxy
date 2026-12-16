"""Prepare a relocatable Python proxy runtime as a private Tauri resource."""
import importlib.metadata
import json
from pathlib import Path
import shutil
import sys
import sysconfig


def prepare_runtime(root):
    runtime = root / 'desktop/.generated/runtime'
    if runtime.exists():
        shutil.rmtree(runtime)
    runtime.mkdir(parents=True)
    python_home = Path(sys.base_prefix)
    if not (python_home / 'bin/python3').exists():
        raise SystemExit('Build with the project standalone Python environment')
    ignore = shutil.ignore_patterns('__pycache__', '*.pyc', '.DS_Store')
    shutil.copytree(python_home, runtime / 'python', symlinks=True, ignore=ignore)
    library = Path(sysconfig.get_path('purelib'))
    target = runtime / 'python/lib' / f'python{sys.version_info.major}.{sys.version_info.minor}' / 'site-packages'
    target.mkdir(parents=True, exist_ok=True)
    excluded = ('codex_api_proxy', '__editable__', 'pytest', '_pytest', 'pygments', 'iniconfig', 'pluggy', 'playwright', 'pyee', 'greenlet')
    for entry in library.iterdir():
        if entry.name.startswith(excluded) or entry.name in {'__pycache__', '_virtualenv.pth', '_virtualenv.py'}:
            continue
        destination = target / entry.name
        if entry.is_dir():
            shutil.copytree(entry, destination, dirs_exist_ok=True, ignore=ignore)
        elif entry.suffix != '.pyc':
            shutil.copy2(entry, destination)
    (runtime / 'backend').mkdir()
    shutil.copytree(root / 'codex_api_proxy', runtime / 'backend/codex_api_proxy', ignore=ignore)
    (runtime / 'runtime-manifest.json').write_text(json.dumps({
        'desktop_version': '0.5.1', 'python': sys.version, 'platform': sysconfig.get_platform(),
        'packages': sorted({f"{dist.metadata['Name']}=={dist.version}" for dist in importlib.metadata.distributions(path=[str(target)])}),
    }, indent=2) + '\n')
    print(f'Prepared private proxy runtime: {runtime}', flush=True)
    return runtime
