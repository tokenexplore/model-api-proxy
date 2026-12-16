import asyncio
import json
from pathlib import Path
import time
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from codex_api_proxy.auth import AuthError, ProxyAuth
from codex_api_proxy.desktop.server import create_simple_app
from codex_api_proxy.gateway.health import ProviderHealth


class ProviderHealthTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.seen = []
        self.reply = lambda request: httpx.Response(200, json={'data': [{'id': 'private-model-id'}]})
        def handler(request):
            self.seen.append(request)
            return self.reply(request)
        self.app = create_simple_app(password='local-health-password', client_factory=lambda provider: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        self.auth = ProxyAuth('apiKey', 'https://upstream.test/v1', {'Authorization':'Bearer upstream-private-key'}, Path('/unused'))
        self.auth_patch = patch('codex_api_proxy.main.load_proxy_auth_auto_refresh', AsyncMock(return_value=self.auth))
        self.auth_patch.start()
        self.life = self.app.router.lifespan_context(self.app)
        await self.life.__aenter__()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url='http://proxy')
        self.headers = {'x-api-key':'local-health-password'}

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.life.__aexit__(None,None,None)
        self.auth_patch.stop()

    async def test_authentication_aliases_and_bounded_cached_single_flight(self):
        self.assertEqual((await self.client.get('/healthz')).status_code,401)
        self.assertFalse(self.seen)
        responses = await asyncio.gather(*[self.client.get(path,headers=self.headers) for path in ['/healthz','/status','/v1/healthz','/v1/status']*4])
        self.assertEqual(len(self.seen),1)
        self.assertTrue(all(response.status_code==200 for response in responses))
        first=responses[0].json()
        self.assertTrue(first['ok'])
        self.assertEqual(first['provider'],'codex')
        self.assertEqual(first['check'],'upstream_models')
        self.assertTrue(first['upstream_reachable'])
        self.assertEqual(sum(not response.json()['cached'] for response in responses),1)
        for response in responses:
            for secret in ['local-health-password','upstream-private-key','private-model-id']:
                self.assertNotIn(secret,response.text)
        upstream=self.seen[0]
        self.assertEqual(upstream.method,'GET')
        self.assertEqual(upstream.url.path,'/v1/models')
        self.assertNotIn('local-health-password',str(upstream.headers))
        self.assertIn('client_version',upstream.url.params)

    async def test_upstream_http_failures_do_not_claim_healthy(self):
        adapter=self.app.state.adapters['codex']
        for code,status in [(401,'auth_error'),(403,'auth_error'),(429,'rate_limited'),(500,'upstream_error')]:
            self.reply=lambda request: httpx.Response(code,content=b'upstream-private-key must not be exposed')
            result=await ProviderHealth(adapter,ttl=0).check()
            self.assertFalse(result['ok'])
            self.assertEqual(result['status'],status)
            self.assertEqual(result['upstream_status'],code)
            self.assertTrue(result['upstream_reachable'])
            self.assertNotIn('upstream-private-key',json.dumps(result))
        self.reply=lambda request: httpx.Response(503)
        response=await self.client.get('/healthz',headers=self.headers)
        self.assertEqual(response.status_code,503)
        self.assertFalse(response.json()['ok'])
        self.assertEqual((await self.client.get('/health')).status_code,200)

    async def test_timeout_is_bounded_and_missing_credentials_are_safe(self):
        adapter=self.app.state.adapters['codex']
        async def slow(request):
            await asyncio.sleep(2)
            return httpx.Response(200,json={'models':[]})
        await adapter.close()
        adapter._client=httpx.AsyncClient(transport=httpx.MockTransport(slow))
        started=time.monotonic()
        result=await ProviderHealth(adapter,timeout=.03).check()
        self.assertEqual(result['status'],'timeout')
        self.assertLess(time.monotonic()-started,1)
        with patch('codex_api_proxy.main.load_proxy_auth_auto_refresh',AsyncMock(side_effect=AuthError('secret credential file detail'))):
            result=await ProviderHealth(adapter).check()
        self.assertEqual(result['status'],'credentials_missing')
        self.assertIsNone(result['upstream_reachable'])
        self.assertNotIn('secret credential file detail',json.dumps(result))

    async def test_successful_html_is_not_a_healthy_models_endpoint(self):
        self.reply=lambda request:httpx.Response(200,text='<html>Login</html>')
        response=await self.client.get('/healthz',headers=self.headers)
        self.assertEqual(response.status_code,503)
        self.assertEqual(response.json()['status'],'invalid_response')

    async def test_health_inputs_do_not_change_upstream_probe(self):
        await self.client.get('/healthz?api_key=must-not-leak&client_version=attacker',headers={**self.headers,'originator':'attacker'})
        self.assertNotIn('attacker',str(self.seen[0].url))
        self.assertNotIn('must-not-leak',str(self.seen[0].url))
        self.assertNotEqual(self.seen[0].headers.get('originator'),'attacker')

    async def test_manual_detection_bypasses_one_minute_cache(self):
        result=(await self.client.get('/healthz',headers=self.headers)).json()
        self.assertEqual(result['cache_ttl_seconds'],60)
        self.assertTrue(result['ok'])
        self.reply=lambda request:httpx.Response(503)
        self.assertEqual((await self.client.get('/healthz',headers=self.headers)).status_code,200)
        response=await self.client.get('/healthz?force=1',headers=self.headers)
        self.assertEqual(response.status_code,503)
        self.assertEqual(len(self.seen),2)
        self.assertFalse(response.json()['cached'])
