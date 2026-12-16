"""Compatibility entry point for the native bundled-runtime self-test."""
from .launcher import main

if __name__ == '__main__':
    raise SystemExit(main(['--self-test']))
