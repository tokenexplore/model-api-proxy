import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class GatewayCLITests(unittest.TestCase):
    def invoke(self, command, text, environment=None):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config with spaces.toml"
            path.write_text(text)
            return subprocess.run([sys.executable, "-m", "codex_api_proxy.gateway.cli", command, "--config", str(path)],
                                  env={**os.environ, **(environment or {})}, text=True, capture_output=True)

    def test_inspect_never_requires_or_discloses_keys(self):
        result = self.invoke("inspect", '[server]\napi_key_env="MISSING_LOCAL"\n[providers.remote]\nadapter="openai"\nbase_url="https://example.test/v1"\napi_key_env="REMOTE_TEST"', {"REMOTE_TEST": "must-not-appear"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("must-not-appear", result.stdout)
        self.assertEqual(json.loads(result.stdout)["providers"][0]["api_key_env"], "REMOTE_TEST")

    def test_check_returns_one_for_missing_provider_key(self):
        result = self.invoke("check", '[providers.remote]\nadapter="openai"\nbase_url="https://example.test/v1"\napi_key_env="MISSING_PROVIDER_KEY"', {"MISSING_PROVIDER_KEY": "", "MODEL_PROXY_API_KEY": ""})
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertFalse(json.loads(result.stdout)["providers"]["remote"])

    def test_public_binding_requires_key(self):
        result = self.invoke("check", '[server]\nhost="192.0.2.1"\n[providers.remote]\nadapter="openai"\nbase_url="https://example.test/v1"', {"MODEL_PROXY_API_KEY": ""})
        self.assertEqual(result.returncode, 2)
        self.assertIn("beyond localhost", result.stderr)

    def test_invalid_toml_does_not_echo_secret_line(self):
        result = self.invoke("check", 'must-not-appear = "unterminated')
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("must-not-appear", result.stderr)
