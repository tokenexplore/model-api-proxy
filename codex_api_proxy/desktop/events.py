"""Small rotating operational logs; never record request bodies, queries or credentials."""
from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import time

LOG_DIRECTORY = Path.home() / 'Library/Logs/Model API Proxy'
FIELDS = {'provider', 'port', 'client', 'protocol', 'method', 'path', 'status', 'duration_ms', 'message'}


class EventLog:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handler = RotatingFileHandler(self.path, maxBytes=1_000_000, backupCount=3, encoding='utf-8')
        self.path.chmod(0o600)
        self.handler.setFormatter(logging.Formatter('%(message)s'))

    def write(self, event, **fields):
        record = {'time': datetime.now(timezone.utc).isoformat(timespec='milliseconds'), 'event': event,
                  **{key: value for key, value in fields.items() if key in FIELDS}}
        self.handler.handle(logging.LogRecord('proxy.operations', logging.INFO, '', 0,
                                            json.dumps(record, ensure_ascii=False), (), None))
        if self.path.exists():
            self.path.chmod(0o600)

    def close(self):
        self.handler.close()


def safe_path(path):
    parts = path.strip('/').split('/')
    if parts and parts[0] == 'v1':
        parts = parts[1:]
    root = parts[0] if parts else ''
    if root not in {'responses', 'messages', 'models', 'chat', 'files', 'skills', 'embeddings', 'audio', 'images', 'web_search', 'uploads', 'batches', 'vector_stores'}:
        return '/other'
    suffix = '/count_tokens' if parts[:2] == ['messages', 'count_tokens'] else ''
    return '/' + root + suffix


class ConnectionLogMiddleware:
    def __init__(self, app, log, provider, port):
        self.app, self.log, self.provider, self.port = app, log, provider, port

    async def __call__(self, scope, receive, send):
        kind = scope['type']
        if kind not in {'http', 'websocket'} or scope.get('path') in {'/health', '/ready', '/metrics', '/healthz', '/status', '/v1/healthz', '/v1/status'}:
            return await self.app(scope, receive, send)
        started = time.monotonic()
        info = {'provider': self.provider, 'port': self.port, 'protocol': kind,
                'client': (scope.get('client') or ('unknown',))[0], 'path': safe_path(scope.get('path', ''))}
        if kind == 'http':
            info['method'] = scope.get('method', '')
        async def logged_send(message):
            event = message['type']
            if event in {'http.response.start', 'websocket.accept', 'websocket.http.response.start'}:
                self.log.write('connection', **info, status=message.get('status', 101),
                               duration_ms=round((time.monotonic() - started) * 1000))
            elif event == 'websocket.close':
                self.log.write('disconnected', **info, status=message.get('code', 1000))
            await send(message)
        try:
            await self.app(scope, receive, logged_send)
        except Exception:
            self.log.write('connection_error', **info, message='连接处理失败')
            raise
