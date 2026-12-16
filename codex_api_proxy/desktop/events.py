"""Bounded, human-readable operational history shared safely by all proxy processes."""
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import tempfile
import time

LOG_DIRECTORY = Path.home() / 'Library/Logs/Model API Proxy'
MAX_ENTRIES = 200
FIELDS = {'provider', 'port', 'client', 'protocol', 'method', 'path', 'status', 'duration_ms', 'message'}


class EventLog:
    def __init__(self, path):
        self.path = Path(path).parent / 'activity.jsonl'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._locked():
            if not self.path.exists():
                entries = []
                for file in self.legacy_files(self.path.parent):
                    try:
                        with file.open() as handle:
                            for line in deque(handle, maxlen=MAX_ENTRIES):
                                try:
                                    entry = json.loads(line)
                                    if isinstance(entry, dict) and isinstance(entry.get('time'), str):
                                        entries.append(entry)
                                except ValueError:
                                    pass
                    except OSError:
                        pass
                entries.sort(key=lambda entry: entry['time'])
                self._replace([json.dumps(entry, ensure_ascii=False) + '\n' for entry in entries[-MAX_ENTRIES:]])

    @staticmethod
    def legacy_files(directory):
        for stem in ('desktop', 'codex', 'claude', 'opencode'):
            for suffix in ('', '.1', '.2', '.3'):
                path = Path(directory) / (stem + '.jsonl' + suffix)
                if path.exists():
                    yield path

    @contextmanager
    def _locked(self, shared=False):
        lock = self.path.with_name('.activity.lock')
        with lock.open('a+') as handle:
            lock.chmod(0o600)
            fcntl.flock(handle.fileno(), fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _replace(self, lines):
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.path.parent, prefix='.activity-', delete=False) as handle:
                temporary = Path(handle.name)
                handle.writelines(lines)
            temporary.replace(self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def write(self, event, **fields):
        record = {'time': datetime.now(timezone.utc).isoformat(timespec='milliseconds'), 'event': event,
                  **{key: value for key, value in fields.items() if key in FIELDS}}
        try:
            with self._locked():
                with self.path.open() as handle:
                    recent = deque(handle, maxlen=MAX_ENTRIES - 1)
                self._replace([*recent, json.dumps(record, ensure_ascii=False) + '\n'])
        except OSError:
            # Logging failures must not break an in-flight model request.
            pass

    def entries(self, provider=None):
        result = []
        with self._locked(shared=True):
            try:
                with self.path.open() as handle:
                    for line in deque(handle, maxlen=MAX_ENTRIES):
                        try:
                            entry = json.loads(line)
                        except ValueError:
                            continue
                        if isinstance(entry, dict) and (provider is None or entry.get('provider') == provider):
                            result.append(entry)
            except OSError:
                pass
        return result

    def close(self):
        pass  # Files are opened only while holding the inter-process lock.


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
