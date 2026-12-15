"""Build a native macOS .app using the local Swift and Python toolchains."""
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
    scratch = root / ".runtime/swift-build"
    module_cache = root / ".runtime/swift-module-cache"
    module_cache.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "CLANG_MODULE_CACHE_PATH": str(module_cache), "SWIFTPM_MODULECACHE_OVERRIDE": str(module_cache)}
    common = ["--package-path", str(root / "desktop"), "--scratch-path", str(scratch),
              "--cache-path", str(root / ".runtime/swift-cache"),
              "--config-path", str(root / ".runtime/swift-config"),
              "--security-path", str(root / ".runtime/swift-security"), "--disable-sandbox"]
    subprocess.run(["swift", "build", *common, "-c", "release"], env=env, check=True)
    binary_dir = subprocess.check_output(["swift", "build", *common, "-c", "release", "--show-bin-path"], env=env, text=True).strip()
    if not args.skip_tests:
        subprocess.run([str(Path(binary_dir) / "ModelProxyDesktop"), "--self-test"], env=env, check=True)
    app = root / "dist/Model API Proxy.app"
    if app.exists():
        shutil.rmtree(app)
    contents = app / "Contents"
    macos = contents / "MacOS"
    resources = contents / "Resources"
    macos.mkdir(parents=True)
    resources.mkdir()
    shutil.copy2(Path(binary_dir) / "ModelProxyDesktop", macos / "ModelProxyDesktop")
    iconset = root / ".runtime/ModelProxy.iconset"
    subprocess.run(["swift", str(root / "desktop/render_icon.swift"), str(iconset)], env=env, check=True)
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(resources / "AppIcon.icns")], check=True)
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
    shutil.copy2(root / "gateway.example.toml", resources / "gateway.example.toml")
    (resources / "runtime.json").write_text(json.dumps({"workspace": str(root)}, indent=2))
    (resources / "runtime-manifest.json").write_text(json.dumps({
        "python": sys.version, "platform": sysconfig.get_platform(),
        "gateway_version": "0.2.0",
        "packages": sorted({f"{dist.metadata['Name']}=={dist.version}" for dist in importlib.metadata.distributions(path=[str(target_library)])}),
    }, indent=2) + "\n")
    with (contents / "Info.plist").open("wb") as handle:
        plistlib.dump({"CFBundleExecutable": "ModelProxyDesktop", "CFBundleIdentifier": "local.model-api-proxy.desktop",
                      "CFBundleName": "Model API Proxy", "CFBundleDisplayName": "Model API Proxy",
                      "CFBundleIconFile": "AppIcon",
                      "CFBundleVersion": "1", "CFBundleShortVersionString": "0.2.0", "CFBundlePackageType": "APPL",
                      "LSMinimumSystemVersion": "13.0", "NSHighResolutionCapable": True,
                      "NSHumanReadableCopyright": "Local model gateway workspace"}, handle)
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True)
    print(f"Built {app}")


if __name__ == "__main__":
    main()
