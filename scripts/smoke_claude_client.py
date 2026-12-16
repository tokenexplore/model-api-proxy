"""Real Claude Code CLI -> native proxy -> simulated Anthropic upstream, no paid calls."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from unittest.mock import patch

import httpx
import uvicorn

from codex_api_proxy.desktop.server import create_simple_app


def main():
    binary=shutil.which('claude')
    if not binary: raise SystemExit('Install Claude Code for this optional client smoke')
    captured=[]
    message={'id':'msg_smoke','type':'message','role':'assistant','model':'claude-sonnet-4-6',
             'content':[{'type':'text','text':'pong'}],'stop_reason':'end_turn','stop_sequence':None,
             'usage':{'input_tokens':2,'output_tokens':1}}
    events=[
        {'type':'message_start','message':{**message,'content':[],'stop_reason':None}},
        {'type':'content_block_start','index':0,'content_block':{'type':'text','text':''}},
        {'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':'pong'}},
        {'type':'content_block_stop','index':0},
        {'type':'message_delta','delta':{'stop_reason':'end_turn','stop_sequence':None},'usage':{'output_tokens':1}},
        {'type':'message_stop'},
    ]
    stream=''.join('event: '+e['type']+'\ndata: '+json.dumps(e)+'\n\n' for e in events).encode()
    def handler(request):
        captured.append(request)
        if request.url.path.endswith('count_tokens'): return httpx.Response(200,json={'input_tokens':2})
        payload=json.loads(request.content or b'{}')
        if payload.get('stream'): return httpx.Response(200,content=stream,headers={'content-type':'text/event-stream'})
        return httpx.Response(200,json=message)
    with patch.dict(os.environ,{'ANTHROPIC_API_KEY':'simulated-upstream-key','ANTHROPIC_BASE_URL':'https://simulated-upstream.invalid'}):
        app=create_simple_app(provider='anthropic',password='local-test-key',client_factory=lambda p:httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen()
        port=listener.getsockname()[1]
        server=uvicorn.Server(uvicorn.Config(app,log_level='error'))
        thread=threading.Thread(target=lambda:server.run(sockets=[listener]),daemon=True);thread.start()
        try:
            for _ in range(100):
                if server.started: break
                time.sleep(.02)
            assert server.started
            with tempfile.TemporaryDirectory(prefix='claude-proxy-client-') as directory:
                env={**os.environ,'CLAUDE_CONFIG_DIR':str(Path(directory)/'config'),
                     'ANTHROPIC_BASE_URL':f'http://127.0.0.1:{port}','ANTHROPIC_AUTH_TOKEN':'local-test-key',
                     'ANTHROPIC_API_KEY':'','CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC':'1'}
                env.pop('CLAUDECODE',None)
                result=subprocess.run([binary,'-p','Reply with exactly pong. Do not use tools.','--model','claude-sonnet-4-6',
                                       '--output-format','json','--max-turns','1'],cwd=directory,env=env,
                                      stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=45)
                if result.returncode: raise RuntimeError((result.stderr+result.stdout)[-3000:])
                answer=json.loads(result.stdout)
                assert answer['result'].strip()=='pong',answer
                assert any(r.url.path.endswith('/messages') for r in captured)
                assert all(r.headers.get('x-api-key')=='simulated-upstream-key' for r in captured)
                print('Real Claude Code smoke passed: isolated client -> native proxy -> simulated upstream -> final answer')
        finally:
            server.should_exit=True;thread.join(timeout=5);listener.close()
            assert not thread.is_alive()


if __name__=='__main__': main()
