"""Verify recovery baseline; run against the original Git commit after refactors."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--revision", help="Verify the specified Git revision instead of working files")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads((root / "docs/recovery/manifest.json").read_text())
    failures = []
    for entry in manifest["files"]:
        if args.revision:
            content = subprocess.check_output(["git", "show", f"{args.revision}:{entry['path']}"], cwd=root)
        else:
            content = (root / entry["path"]).read_bytes()
        if hashlib.sha256(content).hexdigest() != entry["sha256"]:
            failures.append(entry["path"])
    if failures:
        print("Changed modules:", ", ".join(failures))
        return 1
    print(f"Verified {len(manifest['files'])} original modules against recovery SHA-256 manifest")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
