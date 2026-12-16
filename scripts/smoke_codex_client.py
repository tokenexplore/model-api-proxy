"""Run the installed Codex CLI against a local proxy and simulated Responses upstream.
No real model credentials or requests; this verifies one client turn, not every feature.
"""
import json
import argparse
import asyncio
from contextlib import nullcontext
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from unittest.mock import AsyncMock, patch

import httpx
import uvicorn

from codex_api_proxy.auth import ProxyAuth
from codex_api_proxy.desktop.server import create_simple_app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--live', action='store_true', help='Use the real Codex account for one minimal generation')
    args = parser.parse_args()
    model = 'gpt-6.1-sol'
    if args.live:
        from codex_api_proxy.models import list_models
        from codex_api_proxy.desktop.bindings import cached_models
        catalog = asyncio.run(list_models())
        ids = [entry['id'] for entry in catalog['data']]
        preferred, _ = cached_models()
        model = preferred if preferred in ids else ids[0]
    binary = shutil.which('codex')
    if not binary:
        raise SystemExit('Install Codex CLI to run this optional client smoke')
    captured = []
    output = {'id':'msg_smoke','type':'message','status':'completed','role':'assistant',
              'content':[{'type':'output_text','text':'pong','annotations':[]}]}
    completed = {'id':'resp_smoke','object':'response','created_at':0,'status':'completed','output':[output],
                 'usage':{'input_tokens':2,'output_tokens':1,'total_tokens':3}}
    events = [
        {'type':'response.created','response':{'id':'resp_smoke','status':'in_progress'}},
        {'type':'response.output_item.added','output_index':0,'item':{**output,'content':[],'status':'in_progress'}},
        {'type':'response.content_part.added','item_id':'msg_smoke','output_index':0,'content_index':0,
         'part':{'type':'output_text','text':'','annotations':[]}},
        {'type':'response.output_text.delta','item_id':'msg_smoke','output_index':0,'content_index':0,'delta':'pong'},
        {'type':'response.output_text.done','item_id':'msg_smoke','output_index':0,'content_index':0,'text':'pong'},
        {'type':'response.output_item.done','output_index':0,'item':output},
        {'type':'response.completed','response':completed},
    ]
    body = ''.join('event: '+e['type']+'\ndata: '+json.dumps(e)+'\n\n' for e in events).encode()
    def handler(request):
        captured.append(request)
        return httpx.Response(200,content=body,headers={'content-type':'text/event-stream'})
    app = create_simple_app() if args.live else create_simple_app(client_factory=lambda p:httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    auth = ProxyAuth('apiKey','https://simulated-upstream.invalid/v1',{'Authorization':'Bearer simulated'},Path('/unused'))
    listener = socket.socket()
    listener.bind(('127.0.0.1',0));listener.listen()
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app,log_level='error'))
    auth_context = nullcontext() if args.live else patch('codex_api_proxy.main.load_proxy_auth_auto_refresh', AsyncMock(return_value=auth))
    with auth_context:
        thread = threading.Thread(target=lambda:server.run(sockets=[listener]),daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:break
                time.sleep(.02)
            assert server.started
            with tempfile.TemporaryDirectory(prefix='codex-proxy-client-') as directory:
                workspace = Path(directory)/'workspace';workspace.mkdir()
                client_home = Path(directory)/'codex';client_home.mkdir()
                result_file = Path(directory)/'reply.txt'
                env = {**os.environ,'CODEX_HOME':str(client_home),'CLIENT_TEST_KEY':'simulated-local-key'}
                table = f'model_providers.smoke={{name="Smoke",base_url="http://127.0.0.1:{port}/v1",env_key="CLIENT_TEST_KEY",wire_api="responses",supports_websockets=false,request_max_retries=0,stream_max_retries=0}}'
                command = [binary,'exec','--skip-git-repo-check','--ephemeral','--ignore-user-config','--ignore-rules',
                           '--sandbox','read-only','-C',str(workspace),'-c','model_provider="smoke"','-c',table,
                           '--model',model,'-o',str(result_file),'Reply with exactly pong. Do not use tools.']
                result = subprocess.run(command,env=env,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=45)
                if result.returncode:
                    raise RuntimeError(result.stderr[-3000:])
                assert result_file.read_text().strip()=='pong'
                if not args.live:
                    assert captured and captured[-1].url.path.endswith('/responses')
                print('Codex live-account smoke passed: actual client -> local proxy -> actual upstream -> final answer' if args.live else 'Real Codex CLI smoke passed: isolated client -> local proxy -> simulated upstream -> final answer')
        finally:
            server.should_exit=True
            thread.join(timeout=5)
            listener.close()
            assert not thread.is_alive()


if __name__=='__main__':
    main()
