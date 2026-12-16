"""Build the Python/Tk macOS application with its own Python and Tcl/Tk runtime."""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import sysconfig


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-tests", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    app = root / "dist/Model API Proxy.app"
    if app.exists():
        shutil.rmtree(app)
    contents = app / "Contents"
    macos = contents / "MacOS"
    resources = contents / "Resources"
    macos.mkdir(parents=True)
    resources.mkdir()
    launcher = macos / "ModelProxyDesktop"
    launcher.write_text('#!/bin/sh\nAPP_CONTENTS="$(cd "$(dirname "$0")/.." && pwd)"\nexport PYTHONHOME="$APP_CONTENTS/Resources/python"\nexport PYTHONPATH="$APP_CONTENTS/Resources/backend"\nexport TCL_LIBRARY="$PYTHONHOME/lib/tcl9.0"\nexport TK_LIBRARY="$PYTHONHOME/lib/tk9.0"\nexport PYTHONNOUSERSITE=1\nexport PYTHONSAFEPATH=1\nexport PYTHONDONTWRITEBYTECODE=1\nunset VIRTUAL_ENV\nexec "$PYTHONHOME/bin/python3" -m codex_api_proxy.desktop.app "$@"\n')
    launcher.chmod(0o755)
    shutil.copy2(root / "desktop/assets/AppIcon.icns", resources / "AppIcon.icns")
    # uv's standalone Python build is relocatable; copy the base, not venv symlinks.
    python_home = Path(sys.base_prefix)
    if not (python_home / "bin/python3").exists():
        raise SystemExit("Use a standalone Python runtime (for example the project's uv-created .venv).")
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
    shutil.copytree(python_home, resources / "python", symlinks=True, ignore=ignore)
    library = Path(sysconfig.get_path("purelib"))
    target_library = resources / "python/lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
    target_library.mkdir(parents=True, exist_ok=True)
    # Freeze installed runtime dependencies; omit development tooling and editable project hooks.
    for entry in library.iterdir():
        if entry.name.startswith(("codex_api_proxy", "__editable__", "pytest", "_pytest", "pygments", "iniconfig", "pluggy")) or entry.name in {"__pycache__", "_virtualenv.pth", "_virtualenv.py"}:
            continue
        target = target_library / entry.name
        if entry.is_dir():
            shutil.copytree(entry, target, dirs_exist_ok=True, ignore=ignore)
        elif entry.suffix != ".pyc":
            shutil.copy2(entry, target)
    backend = resources / "backend"
    backend.mkdir()
    shutil.copytree(root / "codex_api_proxy", backend / "codex_api_proxy", ignore=ignore)
    (resources / "runtime-manifest.json").write_text(json.dumps({
        "python": sys.version, "platform": sysconfig.get_platform(),
        "gateway_version": "0.3.1",
        "packages": sorted({f"{dist.metadata['Name']}=={dist.version}" for dist in importlib.metadata.distributions(path=[str(target_library)])}),
    }, indent=2) + "\n")
    with (contents / "Info.plist").open("wb") as handle:
        plistlib.dump({"CFBundleExecutable": "ModelProxyDesktop", "CFBundleIdentifier": "local.model-api-proxy.desktop",
                      "CFBundleName": "Model API Proxy", "CFBundleDisplayName": "Model API Proxy",
                      "CFBundleIconFile": "AppIcon",
                      "CFBundleVersion": "2", "CFBundleShortVersionString": "0.3.1", "CFBundlePackageType": "APPL",
                      "LSMinimumSystemVersion": "13.0", "NSHighResolutionCapable": True,
                      "NSHumanReadableCopyright": "Local model gateway workspace"}, handle)
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    if not args.skip_tests:
        subprocess.run([str(launcher), "--self-test"], check=True)
    print(f"Built {app}")


if __name__ == "__main__":
    main()
