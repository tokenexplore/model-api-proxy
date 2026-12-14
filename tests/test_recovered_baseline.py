import asyncio
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

import httpx

from codex_api_proxy.config import Settings
from codex_api_proxy.main import create_app


class RecoveredBaselineTests(unittest.TestCase):
    def test_cli_entrypoint(self):
        result = subprocess.run([sys.executable, "-m", "codex_api_proxy.cli", "--help"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("start", result.stdout)

    def test_health_and_auth_without_credentials(self):
        async def check():
            app = create_app(Settings(api_key="local-test-secret"))
            with patch("codex_api_proxy.main.load_proxy_auth_auto_refresh", side_effect=AssertionError("must not load credentials")):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                    health = await client.get("/health")
                    self.assertEqual(health.status_code, 200)
                    self.assertTrue(health.json()["ok"])
                    self.assertEqual((await client.post("/v1/chat/completions", json={})).status_code, 401)
        asyncio.run(check())

    def test_invalid_json(self):
        async def check():
            app = create_app(Settings())
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                for endpoint in ["chat/completions", "messages"]:
                    response = await client.post(f"/v1/{endpoint}", content="{")
                    self.assertEqual(response.status_code, 400)
        asyncio.run(check())
