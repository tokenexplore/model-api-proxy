import json
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from codex_api_proxy.auth import ProxyAuth
from codex_api_proxy.desktop.server import create_simple_app
from codex_api_proxy.gateway.app import create_gateway
from codex_api_proxy.gateway.config import GatewayConfig


class NativeProxyTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_claude_file_password_accepts_sdk_api_key_header(self):
        import os
        with patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'real-upstream-key'}):
            app = create_simple_app(provider='anthropic', password='local-password', client_factory=self.factory)
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://proxy') as client:
                    denied = await client.post('/v1/files', content=b'file')
                    self.assertEqual(denied.status_code, 401)
                    self.assertFalse(self.seen)
                    response = await client.post('/v1/files', content=b'file', headers={'x-api-key': 'local-password', 'content-type': 'multipart/form-data; boundary=test'})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(self.seen[-1].headers['x-api-key'], 'real-upstream-key')
                    self.assertNotIn('local-password', str(self.seen[-1].headers))

    async def test_desktop_claude_native_mode_uses_claude_credential(self):
        import os
        with patch.dict(os.environ, {'ANTHROPIC_API_KEY':'native-api-key','ANTHROPIC_BASE_URL':'https://claude.test'}):
            app = create_simple_app(provider='anthropic',client_factory=self.factory)
            self.response = lambda r: httpx.Response(200,json={'input_tokens':456})
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://proxy') as client:
                    response = await client.post('/messages/count_tokens',json={'model':'claude-selected','messages':[]})
                    self.assertEqual(response.json(),{'input_tokens':456})
                    self.assertEqual(self.seen[-1].headers['x-api-key'],'native-api-key')
                    self.assertEqual(self.seen[-1].url.host,'claude.test')

    async def test_automatic_desktop_marker_keeps_client_model(self):
        app = create_simple_app(model='*',client_factory=self.factory)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://proxy') as client:
                await client.post('/responses',json={'model':'chosen-by-codex','input':[]})
                self.assertEqual(json.loads(self.seen[-1].content)['model'],'chosen-by-codex')

    async def asyncSetUp(self):
        self.seen = []
        self.response = lambda req: httpx.Response(200, json={"ok": True})
        def handler(request):
            self.seen.append(request)
            return self.response(request)
        self.factory = lambda p: httpx.AsyncClient(transport=httpx.MockTransport(handler))
        self.auth = ProxyAuth("chatgpt", "https://codex.test/backend-api/codex", {"Authorization": "Bearer upstream-only"}, Path('/unused'))
        self.patch = patch('codex_api_proxy.main.load_proxy_auth_auto_refresh', AsyncMock(return_value=self.auth))
        self.patch.start()
        self.app = create_simple_app(client_factory=self.factory)
        self.life = self.app.router.lifespan_context(self.app)
        await self.life.__aenter__()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url='http://proxy')

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.life.__aexit__(None,None,None)
        self.patch.stop()

    async def test_codex_compact_preserves_encrypted_reasoning_and_extension_fields(self):
        body = b'{ "model":"client-choice", "input":[{"type":"reasoning","encrypted_content":"opaque-signature"}], "unknown_future":{"a":1} }'
        result = b'{"object":"response.compaction","output":[{"type":"compaction","encrypted_content":"opaque-summary"}],"usage":{"input_tokens":42,"output_tokens":7}}'
        self.response = lambda r: httpx.Response(200, content=result, headers={'content-type':'application/json'})
        response = await self.client.post('/v1/responses/compact?trace=1', content=body, headers={'content-type':'application/json','OpenAI-Beta':'responses=experimental','x-session-id':'session-a','authorization':'Bearer client-secret'})
        self.assertEqual(response.content,result)
        upstream = self.seen[-1]
        self.assertEqual(upstream.content,body)
        self.assertEqual(upstream.url.path,'/backend-api/codex/responses/compact')
        self.assertEqual(upstream.headers['openai-beta'],'responses=experimental')
        self.assertEqual(upstream.headers['x-session-id'],'session-a')
        self.assertEqual(upstream.headers['authorization'],'Bearer upstream-only')
        self.assertNotIn('client-secret',str(upstream.headers))

    async def test_compressed_requests_are_not_parsed_or_reencoded(self):
        compressed = b'\x28\xb5\x2f\xfdopaque-zstd-request'
        response = await self.client.post('/responses', content=compressed, headers={'content-type':'application/json','content-encoding':'zstd'})
        self.assertEqual(response.status_code,200)
        self.assertEqual(self.seen[-1].content,compressed)
        self.assertEqual(self.seen[-1].headers['content-encoding'],'zstd')

    async def test_compaction_trigger_and_compaction_stream_are_opaque(self):
        body = b'{"model":"client-choice","input":[{"type":"compaction_trigger"}],"stream":true,"store":false}'
        stream = b'event: response.compaction.compacting\ndata: {"type":"response.compaction.compacting"}\n\nevent: response.completed\ndata: {"type":"response.completed","response":{"output":[{"type":"compaction","encrypted_content":"opaque-checkpoint"}],"usage":{"input_tokens":71,"output_tokens":12}}}\n\n'
        self.response = lambda r: httpx.Response(200, content=stream, headers={'content-type':'text/event-stream'})
        response = await self.client.post('/v1/responses', content=body, headers={'content-type':'application/json'})
        self.assertEqual(self.seen[-1].content, body)
        self.assertEqual(response.content, stream)

    async def test_unknown_reasoning_tool_and_usage_events_remain_intact(self):
        body = b'event: response.reasoning_summary_text.delta\r\ndata:{"type":"response.reasoning_summary_text.delta","delta":"thinking","future":true}\r\n\ndata: {"type":"response.completed","response":{"usage":{"input_tokens":123,"output_tokens_details":{"reasoning_tokens":19}},"output":[{"type":"future_tool","opaque":"secret-signature"}]}}\n\n'
        self.response = lambda r: httpx.Response(200, content=body,headers={'content-type':'text/event-stream','x-upstream-feature':'new'})
        response = await self.client.post('/responses',json={'model':'different-per-request','stream':True,'reasoning':{'effort':'high'}})
        self.assertEqual(response.content,body)
        self.assertEqual(response.headers['x-upstream-feature'],'new')
        self.assertEqual(json.loads(self.seen[-1].content)['model'],'different-per-request')

    async def test_response_resource_retrieve_delete_and_input_tokens(self):
        for method,path in [('GET','responses/resp_123'),('DELETE','responses/resp_123'),('POST','responses/input_tokens')]:
            response = await self.client.request(method,'/v1/'+path,content=b'{}' if method=='POST' else b'',headers={'content-type':'application/json'})
            self.assertEqual(response.status_code,200)
            self.assertEqual(self.seen[-1].method,method)
            self.assertTrue(self.seen[-1].url.path.endswith(path))

    async def test_oauth_401_retry_preserves_body_and_updates_credentials(self):
        refreshed = ProxyAuth('chatgpt',self.auth.upstream_base,{'Authorization':'Bearer refreshed'},Path('/unused'))
        self.response = lambda r: httpx.Response(401 if r.headers['authorization']=='Bearer upstream-only' else 200,json={'ok':True})
        with patch('codex_api_proxy.main.refresh_proxy_auth',AsyncMock(return_value=refreshed)) as refresh:
            response = await self.client.post('/responses/compact',json={'model':'chosen','input':[]})
            self.assertEqual(response.status_code,200)
            self.assertEqual(refresh.await_count,1)
            self.assertEqual(self.seen[0].content,self.seen[1].content)

    async def test_claude_native_count_compaction_thinking_and_files(self):
        config = GatewayConfig.from_dict({'gateway':{'default_provider':'claude'},'providers':{'claude':{'adapter':'anthropic','base_url':'https://claude.test/v1'}}})
        app = create_gateway(config,client_factory=self.factory,direct_models=True)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://proxy') as client:
                body = b'{"model":"native-claude","thinking":{"type":"adaptive"},"compaction":{"type":"summarize"},"messages":[{"role":"assistant","content":[{"type":"thinking","thinking":"preserved","signature":"signed-by-claude"}]}],"future_field":{"x":1}}'
                for endpoint in ['messages','messages/count_tokens']:
                    result = b'{"input_tokens":321}' if endpoint.endswith('count_tokens') else b'{"content":[{"type":"compaction","content":"summary"}],"usage":{"input_tokens":4,"cache_read_input_tokens":21,"output_tokens":9}}'
                    self.response = lambda r: httpx.Response(200,content=result,headers={'content-type':'application/json'})
                    response = await client.post('/v1/'+endpoint,content=body,headers={'content-type':'application/json','anthropic-beta':'compaction-2026-01-12,interleaved-thinking-2025-05-14','x-stainless-package-version':'test'})
                    self.assertEqual(response.content,result)
                    self.assertEqual(self.seen[-1].content,body)
                    self.assertIn('compaction',self.seen[-1].headers['anthropic-beta'])
                binary = b'--test\r\nopaque-pdf-and-form-data\r\n--test--'
                await client.post('/v1/files',content=binary,headers={'content-type':'multipart/form-data; boundary=test'})
                self.assertEqual(self.seen[-1].content,binary)
                self.assertEqual(self.seen[-1].headers['content-type'],'multipart/form-data; boundary=test')

    async def test_claude_streaming_thinking_signatures_and_usage_are_opaque(self):
        config = GatewayConfig.from_dict({'gateway':{'default_provider':'a'},'providers':{'a':{'adapter':'anthropic','base_url':'https://claude.test/v1'}}})
        app = create_gateway(config,client_factory=self.factory,direct_models=True)
        body = b'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"signature_delta","signature":"keep-verbatim"}}\n\nevent: message_delta\ndata:{"type":"message_delta","usage":{"output_tokens":789},"future":true}\n\n'
        self.response = lambda r: httpx.Response(200,content=body,headers={'content-type':'text/event-stream'})
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://proxy') as client:
                response = await client.post('/messages',json={'model':'claude','stream':True})
                self.assertEqual(response.content,body)

    async def test_native_response_encoding_and_raw_frames_survive(self):
        import gzip
        class EncodedStream(httpx.AsyncByteStream):
            closed = False
            async def __aiter__(self):
                yield compressed[:5]
                yield compressed[5:]
            async def aclose(self):
                self.closed = True
        original = b'event: future.event\ndata: {"opaque":"signed","usage":{"tokens":999}}\n\n'
        compressed = gzip.compress(original)
        stream = EncodedStream()
        self.response = lambda r: httpx.Response(200, stream=stream, headers={'content-type':'text/event-stream','content-encoding':'gzip'})
        response = await self.client.post('/responses',json={'model':'x'})
        self.assertEqual(response.headers['content-encoding'],'gzip')
        self.assertEqual(response.content,original)  # Client decodes, proxy relays wire bytes.
        self.assertTrue(stream.closed)

    async def test_codex_compat_messages_reports_measured_usage(self):
        event = {'type':'response.completed','response':{'id':'resp_x','output':[{'type':'message','content':[{'type':'output_text','text':'hello'}]}],
                 'usage':{'input_tokens':20,'output_tokens':7,'input_tokens_details':{'cached_tokens':5}}}}
        body=('data: '+json.dumps(event)+'\n\n').encode()
        self.response=lambda r:httpx.Response(200,content=body,headers={'content-type':'text/event-stream'})
        for stream in [False,True]:
            result=await self.client.post('/messages',json={'model':'codex-model','messages':[{'role':'user','content':'hi'}],'stream':stream})
            self.assertEqual(result.status_code,200)
            if stream:
                self.assertIn('"output_tokens": 7',result.text)
                self.assertIn('"cache_read_input_tokens": 5',result.text)
            else:
                self.assertEqual(result.json()['usage'],{'input_tokens':15,'cache_read_input_tokens':5,'output_tokens':7})

    async def test_claude_specific_thinking_is_not_silently_dropped_on_codex(self):
        result=await self.client.post('/messages',json={'model':'codex','messages':[{'role':'user','content':'hi'}],
                                                     'thinking':{'type':'adaptive'}})
        self.assertEqual(result.status_code,422)
        self.assertEqual(result.json()['error']['type'],'native_upstream_required')
        self.assertFalse(self.seen)
