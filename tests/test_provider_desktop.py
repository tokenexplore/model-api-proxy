import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import httpx

from codex_api_proxy.desktop.events import EventLog
from codex_api_proxy.desktop.manager import ProviderManager
from codex_api_proxy.desktop.server import create_simple_app


class StubController:
    def __init__(self, **kwargs):
        self.running = False
        self.calls = []
    def start(self, port, password, **kwargs):
        self.calls.append((port, password, kwargs))
        self.running = True
    def stop(self):
        self.running = False


class ProviderManagerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.manager = ProviderManager(preferences=self.root/'providers.json', log_directory=self.root/'logs', environment={}, controller_factory=StubController)
    def tearDown(self):
        self.manager.close()
        self.directory.cleanup()

    def test_provider_only_mapping_and_independent_passwords(self):
        self.manager.start('codex', 18901, 'codex-password')
        self.manager.start('claude', 18902, 'claude-password')
        self.assertEqual(self.manager.controllers['codex'].calls, [(18901, 'codex-password', {'provider':'codex'})])
        self.assertEqual(self.manager.controllers['claude'].calls, [(18902, 'claude-password', {'provider':'claude'})])
        snapshot = self.manager.snapshot()
        self.assertEqual({x['id'] for x in snapshot['providers']}, {'codex','claude','opencode'})
        self.assertTrue(all('model' not in x for x in snapshot['providers']))
        self.assertNotIn('password', self.manager.preferences.read_text())
        self.assertNotIn('codex-password', json.dumps(snapshot))
        self.manager.stop('codex')
        self.assertTrue(self.manager.controllers['claude'].running)

    def test_conflicts_and_running_port_changes_are_rejected(self):
        with self.assertRaisesRegex(ValueError, '已分配'):
            self.manager.configure('claude', self.manager.ports['codex'])
        self.manager.start('codex', 18901)
        with self.assertRaisesRegex(ValueError, '先停止'):
            self.manager.configure('codex', 18903)

    def test_copied_urls_are_ready_for_clients_and_health(self):
        rows={row['id']:row for row in self.manager.snapshot()['providers']}
        self.assertTrue(rows['codex']['address'].endswith(':8766/v1'))
        self.assertTrue(rows['claude']['address'].endswith(':8767'))
        self.assertTrue(rows['opencode']['address'].endswith(':8768/v1'))
        self.assertTrue(rows['codex']['health_url'].endswith(':8766/healthz'))
        with patch('codex_api_proxy.desktop.manager.subprocess.run') as copy:
            self.manager.dispatch('copy_address',{'provider':'codex'})
            self.assertTrue(copy.call_args.kwargs['input'].endswith(':8766/v1'))
            self.manager.dispatch('copy_address',{'provider':'opencode','format':'claude'})
            self.assertTrue(copy.call_args.kwargs['input'].endswith(':8768'))
            self.manager.dispatch('copy_health',{'provider':'claude'})
            self.assertTrue(copy.call_args.kwargs['input'].endswith(':8767/healthz'))

    def test_background_health_poll_is_nonblocking_and_keeps_password_private(self):
        self.manager.start('codex',18901,'never-show-health-key')
        release=threading.Event()
        def check(*args):
            release.wait(timeout=2)
            return {'ok':True,'status':'healthy','message':'上游连通'}
        with patch.object(self.manager,'_fetch_health',side_effect=check) as fetch:
            try:
                started=time.monotonic()
                result=self.manager.poll_health()
                self.assertLess(time.monotonic()-started,.5)
                self.assertEqual(result['providers'][0]['health']['status'],'checking')
                release.set()
                deadline=time.monotonic()+2
                while time.monotonic()<deadline:
                    snapshot=self.manager.snapshot()
                    row=next(row for row in snapshot['providers'] if row['id']=='codex')
                    if row['health']['ok'] is True:
                        break
                    time.sleep(.01)
                self.assertTrue(row['health']['ok'])
                self.assertNotIn('never-show-health-key',json.dumps(snapshot))
                self.manager.poll_health()
                self.assertEqual(fetch.call_count,1)
            finally:
                release.set()

    def test_logs_have_lifecycle_without_passwords(self):
        self.manager.start('codex', 18901, 'never-log-password')
        self.manager.stop('codex')
        events = self.manager.logs('codex')
        self.assertEqual([x['event'] for x in events], ['starting','started','stopped'])
        self.assertNotIn('never-log-password', json.dumps(self.manager.logs()))

    def test_one_minute_automatic_interval_and_manual_force(self):
        self.manager.start('codex',18901,'test-key')
        with patch.object(self.manager,'_fetch_health',return_value={'ok':True,'status':'healthy','message':'ok'}) as fetch:
            with patch('codex_api_proxy.desktop.manager.time.monotonic',return_value=100):
                self.manager.poll_health()
                if 'codex' in self.manager.health_jobs:
                    self.manager.health_jobs['codex'][1].result(timeout=2)
                self.manager.snapshot()
            with patch('codex_api_proxy.desktop.manager.time.monotonic',return_value=159):
                self.manager.poll_health()
                self.assertEqual(fetch.call_count,1)
            with patch('codex_api_proxy.desktop.manager.time.monotonic',return_value=160):
                self.manager.poll_health()
                if 'codex' in self.manager.health_jobs:
                    self.manager.health_jobs['codex'][1].result(timeout=2)
                self.manager.snapshot()
                self.assertEqual(fetch.call_count,2)
                self.manager.dispatch('check_health',{'provider':'codex'})
                if 'codex' in self.manager.health_jobs:
                    self.manager.health_jobs['codex'][1].result(timeout=2)
                self.manager.snapshot()
                self.assertEqual(fetch.call_count,3)
                self.assertTrue(fetch.call_args.args[2])

    def test_old_fixed_models_migrate_to_provider_ports(self):
        self.manager.close()
        self.manager.preferences.with_name('preferences.json').write_text(json.dumps({'mappings':[{'model':'previous-fixed-model','port':19101},{'model':'another-model','port':19102}]}))
        self.manager = ProviderManager(preferences=self.root/'providers.json', log_directory=self.root/'logs', environment={}, controller_factory=StubController)
        self.assertEqual(self.manager.ports['codex'], 19101)
        self.assertNotIn('previous-fixed-model', json.dumps(self.manager.snapshot()))

    def test_private_bridge_eof_stops_actual_listener_and_password_isolation(self):
        listeners = [socket.socket(), socket.socket()]
        for listener in listeners:
            listener.bind(('127.0.0.1', 0))
        ports = [listener.getsockname()[1] for listener in listeners]
        for listener in listeners:
            listener.close()
        env = {**os.environ, 'ANTHROPIC_API_KEY':'test-upstream-key',
               'MODEL_PROXY_DESKTOP_PREFERENCES':str(self.root/'ipc/providers.json'),
               'MODEL_PROXY_DESKTOP_LOG_DIRECTORY':str(self.root/'ipc/logs')}
        process = subprocess.Popen([sys.executable, '-u', '-m', 'codex_api_proxy.desktop.bridge'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        try:
            for provider, port, password in [('codex',ports[0],'alpha-password'),('claude',ports[1],'beta-password')]:
                process.stdin.write(json.dumps({'action':'start','payload':{'provider':provider,'port':port,'password':password}})+'\n')
                process.stdin.flush()
                response = json.loads(process.stdout.readline())
                self.assertTrue(response['ok'], response)
            async def requests():
                async with httpx.AsyncClient(trust_env=False) as client:
                    for port, own, other in [(ports[0],'alpha-password','beta-password'),(ports[1],'beta-password','alpha-password')]:
                        base=f'http://127.0.0.1:{port}'
                        self.assertEqual((await client.get(base+'/metrics',headers={'authorization':'Bearer '+own})).status_code,200)
                        self.assertEqual((await client.get(base+'/metrics',headers={'authorization':'Bearer '+other})).status_code,401)
            asyncio.run(requests())
        finally:
            process.stdin.close()
            process.wait(timeout=12)
            process.stdout.close()
            diagnostics=process.stderr.read();process.stderr.close()
            self.assertEqual(process.returncode,0,diagnostics)
        for port in ports:
            with socket.socket() as check:
                check.settimeout(.3)
                self.assertNotEqual(check.connect_ex(('127.0.0.1',port)),0)


class OperationalLogTests(unittest.IsolatedAsyncioTestCase):
    async def test_connection_log_omits_query_credentials_and_conversation(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'codex.jsonl'
            log=EventLog(path)
            app=create_simple_app(password='local-private-password',event_log=log)
            try:
                async with app.router.lifespan_context(app):
                    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://proxy') as client:
                        response=await client.post('/unknown-resource?api_key=query-secret',json={'model':'x','messages':[{'role':'user','content':'private-prompt'}]},headers={'authorization':'Bearer local-private-password'})
                        self.assertEqual(response.status_code,400)
                raw=log.path.read_text()
                for secret in ['local-private-password','query-secret','private-prompt','unknown-resource']:
                    self.assertNotIn(secret,raw)
                entry=json.loads(raw.strip())
                self.assertEqual(entry['event'],'connection')
                self.assertEqual(entry['status'],400)
                self.assertEqual(entry['path'],'/other')
                self.assertEqual(log.path.stat().st_mode & 0o777,0o600)
            finally:
                log.close()

    async def test_opencode_native_endpoints_preserve_client_models_and_credentials(self):
        seen=[]
        def upstream(request):
            seen.append(request)
            return httpx.Response(200,json={'ok':True})
        with patch.dict(os.environ,{'OPENCODE_API_KEY':'console-upstream-secret'},clear=False):
            app=create_simple_app(provider='opencode',password='local-console',client_factory=lambda p:httpx.AsyncClient(transport=httpx.MockTransport(upstream)))
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://proxy') as client:
                    for endpoint, expected in [('responses','/inference/openai/v1/responses'),('messages','/inference/anthropic/v1/messages')]:
                        body=b'{ "model":"chosen-on-B", "future":{"keep":true} }'
                        response=await client.post('/v1/'+endpoint,content=body,headers={'x-api-key':'local-console','content-type':'application/json'})
                        self.assertEqual(response.status_code,200)
                        self.assertEqual(seen[-1].content,body)
                        self.assertEqual(seen[-1].url.path,expected)
                        self.assertEqual(seen[-1].headers['authorization'],'Bearer console-upstream-secret')
                    await client.get('/v1/models',headers={'x-api-key':'local-console'})
                    self.assertEqual(seen[-1].url.path,'/inference/v1/models')
