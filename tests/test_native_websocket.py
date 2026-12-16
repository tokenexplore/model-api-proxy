from pathlib import Path
import threading
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from websockets.sync.server import serve

from codex_api_proxy.auth import ProxyAuth
from codex_api_proxy.desktop.server import create_simple_app


class NativeWebSocketTests(unittest.TestCase):
    def setUp(self):
        self.headers = []
        self.paths = []
        self.frames = []
        def echo(connection):
            self.headers.append(connection.request.headers)
            self.paths.append(connection.request.path)
            for frame in connection:
                self.frames.append(frame)
                connection.send(frame)
        def handshake(connection, request, response):
            response.headers['x-codex-turn-state'] = 'opaque-turn-state'
            response.headers['x-reasoning-included'] = 'true'
            return response
        self.server = serve(echo, '127.0.0.1', 0, process_response=handshake)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        port = self.server.socket.getsockname()[1]
        self.auth = ProxyAuth('apiKey', f'http://127.0.0.1:{port}', {'Authorization':'Bearer upstream-token'}, Path('/unused'))
        self.patch = patch('codex_api_proxy.main.load_proxy_auth_auto_refresh', AsyncMock(return_value=self.auth))
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.server.shutdown()
        self.thread.join(timeout=3)
        self.assertFalse(self.thread.is_alive())

    def test_automatic_mode_preserves_text_binary_parallel_stream_ids_and_headers(self):
        app = create_simple_app(password='local-key')
        first = '{ "type":"response.create", "stream_id":"one", "model":"client-model", "reasoning":{"effort":"high"}, "future":1 }'
        second = '{"type":"response.create","stream_id":"two","previous_response_id":"resp_parent","input":[]}'
        with TestClient(app) as client:
            with client.websocket_connect('/v1/responses?custom=1&api_key=must-not-leak', headers={'authorization':'Bearer local-key','OpenAI-Beta':'responses_websockets=2026-02-06','x-session-id':'session'}) as socket:
                handshake_headers = dict(socket.extra_headers)
                self.assertEqual(handshake_headers.get(b'x-codex-turn-state'), b'opaque-turn-state')
                self.assertEqual(handshake_headers.get(b'x-reasoning-included'), b'true')
                self.assertNotIn(b'sec-websocket-accept', handshake_headers)
                for message in [first, second]:
                    socket.send_text(message)
                    self.assertEqual(socket.receive_text(),message)
                socket.send_bytes(b'opaque-binary-frame')
                self.assertEqual(socket.receive_bytes(),b'opaque-binary-frame')
        self.assertEqual(self.headers[0]['Authorization'],'Bearer upstream-token')
        self.assertEqual(self.headers[0]['x-session-id'],'session')
        self.assertIn('custom=1',self.paths[0])
        self.assertNotIn('must-not-leak',self.paths[0])

    def test_fixed_mode_only_changes_response_create_model(self):
        import json
        app = create_simple_app(model='fixed-model')
        with TestClient(app) as client:
            with client.websocket_connect('/responses') as socket:
                socket.send_text('{"type":"response.create","model":"wrong","input":[],"stream_id":"x"}')
                result = json.loads(socket.receive_text())
                self.assertEqual(result['model'],'fixed-model')
                self.assertEqual(result['stream_id'],'x')
                raw = '{ "type":"future.event", "opaque":"keep" }'
                socket.send_text(raw)
                self.assertEqual(socket.receive_text(),raw)

    def test_unauthorized_websocket_never_connects_upstream(self):
        app = create_simple_app(password='required')
        with TestClient(app) as client:
            with self.assertRaises(WebSocketDisconnect):
                with client.websocket_connect('/responses'):
                    pass
        self.assertFalse(self.headers)
