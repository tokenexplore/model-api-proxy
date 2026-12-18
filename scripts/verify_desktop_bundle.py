"""Verify the signed app and exercise its bundled Python without the project venv."""
from pathlib import Path
import os
import subprocess
import tomllib


def main():
    root = Path(__file__).resolve().parents[1]
    app = root / "dist/Model API Proxy.app"
    resources = app / "Contents/Resources/runtime"
    python = resources / "python/bin/python3"
    env = {**os.environ, "PYTHONHOME": str(resources / "python"), "PYTHONPATH": str(resources / "backend"),
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1", "PYTHONSAFEPATH": "1"}
    env.pop("VIRTUAL_ENV", None)
    for source in (root / "codex_api_proxy").rglob("*.py"):
        packaged = resources / "backend" / source.relative_to(root)
        assert packaged.read_bytes() == source.read_bytes(), f"Stale bundled source: {source.relative_to(root)}"
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    import plistlib
    info = plistlib.loads((app / 'Contents/Info.plist').read_bytes())
    project = tomllib.loads((root / 'pyproject.toml').read_text())
    assert info['CFBundleShortVersionString'] == project['project']['version']
    executable = app / 'Contents/MacOS' / info['CFBundleExecutable']
    subprocess.run([str(executable), '--backend-self-test'], check=True)
    subprocess.run([str(python), "-c", "import codex_api_proxy.gateway.app as m; print('Bundled backend:', m.__file__)"], env=env, check=True)
    subprocess.run([str(python), str(root / "scripts/smoke_gateway.py")], env=env, check=True)
    print("Tauri desktop bundle verified: version, signature, private IPC and isolated bundled backend HTTP smoke")


if __name__ == "__main__":
    main()
