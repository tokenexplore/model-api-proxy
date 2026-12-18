"""Provider listeners owned by the desktop application, controlled over private stdio IPC."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import socket
import subprocess
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from . import NATIVE_CLAUDE
from .bindings import local_address
from .controller import ProxyController, validate_port
from .events import EventLog, LOG_DIRECTORY
from .providers import PROVIDERS, credential_status, read_object

PREFERENCES = Path.home() / 'Library/Application Support/Model API Proxy/providers.json'


class ProviderManager:
    def __init__(self, *, preferences=PREFERENCES, log_directory=LOG_DIRECTORY, environment=None, controller_factory=ProxyController):
        self.preferences, self.log_directory = Path(preferences), Path(log_directory)
        self.environment = dict(os.environ if environment is None else environment)
        self.ip = local_address()
        self.log = EventLog(self.log_directory / 'desktop.jsonl')
        self.ports = {key: item['port'] for key, item in PROVIDERS.items()}
        saved = read_object(self.preferences).get('providers')
        if not isinstance(saved, dict):
            saved = {}
            # Retain the first port for each provider; old model restrictions are removed.
            previous = read_object(self.preferences.with_name('preferences.json')).get('mappings', [])
            for entry in previous if isinstance(previous, list) else []:
                if isinstance(entry, dict):
                    key = 'claude' if entry.get('model') == NATIVE_CLAUDE else 'codex'
                    saved.setdefault(key, {'port': entry.get('port')})
        used = set()
        for key in PROVIDERS:
            try:
                port = validate_port(saved.get(key, {}).get('port', self.ports[key]))
            except (ValueError, AttributeError):
                port = self.ports[key]
            while port in used and port < 65535:
                port += 1
            if port in used:
                port = next(x for x in range(8766, 65536) if x not in used)
            self.ports[key] = port
            used.add(port)
        self.controllers = {key: controller_factory(environment=self.environment, event_path=self.log_directory / f'{key}.jsonl') for key in PROVIDERS}
        self.passwords = {key: False for key in PROVIDERS}
        self.was_running = {key: False for key in PROVIDERS}
        self.access_keys = {key: '' for key in PROVIDERS}
        self.health_states = {key: {'ok': None, 'status': 'not_checked', 'message': '尚未检测'} for key in PROVIDERS}
        self.health_jobs = {}
        self.health_epoch = {key: 0 for key in PROVIDERS}
        self.health_last = {key: 0 for key in PROVIDERS}
        self.health_force_pending = set()
        self.health_executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix='provider-health')
        self.log.write('app_started', message='桌面应用已启动')

    def _refresh_ip(self):
        current = local_address()
        if current == self.ip:
            return False
        self.ip = current
        for key in PROVIDERS:
            self.health_epoch[key] += 1
            self.health_last[key] = 0
            self.health_force_pending.add(key)
            self.health_states[key] = {
                'ok': None,
                'status': 'not_checked',
                'message': '网络地址已变化，正在重新检测',
            }
        return True

    def snapshot(self):
        self._refresh_ip()
        self._collect_health()
        rows = []
        for key, item in PROVIDERS.items():
            controller = self.controllers[key]
            running = controller.running
            if self.was_running[key] and not running:
                self.log.write('process_exited', provider=key, port=self.ports[key], message='代理进程意外退出')
            self.was_running[key] = running
            ready = credential_status(key, self.environment)
            root = f'http://{self.ip}:{self.ports[key]}'
            rows.append({'id': key, 'name': item['name'], 'description': item['description'], 'port': self.ports[key],
                         'running': running, 'password_set': self.passwords[key], 'credential_ready': ready,
                         'credential_hint': '' if ready else item['credential_hint'],
                         'address': root if key == 'claude' else root + '/v1',
                         'root_address': root, 'health_url': root + '/healthz',
                         'health': self.health_states[key] if running else {'ok': None, 'status': 'stopped', 'message': '代理未启动'}})
        return {'providers': rows, 'ip': self.ip, 'log_directory': str(self.log_directory)}

    def save(self):
        self.preferences.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.preferences.with_suffix('.tmp')
        # Passwords stay in memory for this session, never in preferences or IPC responses.
        with open(temporary, 'w', opener=lambda path, flags: os.open(path, flags, 0o600)) as handle:
            json.dump({'version': 2, 'providers': {key: {'port': port} for key, port in self.ports.items()}}, handle)
            handle.write('\n')
        temporary.chmod(0o600)
        temporary.replace(self.preferences)

    def configure(self, key, port):
        if key not in PROVIDERS:
            raise ValueError('未知提供方')
        port = validate_port(port)
        if self.controllers[key].running and port != self.ports[key]:
            raise ValueError('请先停止该提供方，再修改端口')
        for other, number in self.ports.items():
            if other != key and port == number:
                raise ValueError(f'端口 {port} 已分配给 {PROVIDERS[other]["name"]}')
        self.ports[key] = port
        self.save()

    def start(self, key, port, password=''):
        if not isinstance(password, str) or (password and (not password.isascii() or any(not 33 <= ord(c) <= 126 for c in password))):
            raise ValueError('密码请使用英文字母、数字或符号，不含空格')
        self.configure(key, port)
        self.log.write('starting', provider=key, port=self.ports[key], message='正在启动提供方代理')
        try:
            self.controllers[key].start(self.ports[key], password, provider=key)
        except Exception:
            self.log.write('start_failed', provider=key, port=self.ports[key], message='启动失败，请检查凭据或端口占用')
            raise
        self.passwords[key] = bool(password)
        self.access_keys[key] = password
        self.health_epoch[key] += 1
        self.health_last[key] = 0
        self.health_states[key] = {'ok': None, 'status': 'not_checked', 'message': '尚未检测'}
        self.was_running[key] = True
        self.log.write('started', provider=key, port=self.ports[key], message='代理已启动，等待连接')
        return self.snapshot()

    def stop(self, key):
        if key not in self.controllers:
            raise ValueError('未知提供方')
        self.controllers[key].stop()
        self.access_keys[key] = ''
        self.health_epoch[key] += 1
        self.was_running[key] = False
        self.log.write('stopped', provider=key, port=self.ports[key], message='代理已停止')
        return self.snapshot()

    def logs(self, provider=None):
        if provider is not None and provider not in PROVIDERS:
            raise ValueError('未知提供方')
        return self.log.entries(provider)

    @staticmethod
    def _fetch_health(host, port, password, force=False):
        if host.startswith('127.') or host == '::1':
            return {'ok': False, 'status': 'no_lan_address', 'message': '未检测到可用的局域网地址'}
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as address_probe:
                address_probe.bind((host, 0))
        except OSError:
            return {'ok': False, 'status': 'address_unavailable', 'message': '显示的局域网地址已失效'}
        request = Request(f'http://127.0.0.1:{port}/healthz' + ('?force=1' if force else ''))
        if password:
            request.add_header('Authorization', 'Bearer ' + password)
        try:
            opener = build_opener(ProxyHandler({}))
            try:
                response = opener.open(request, timeout=8)
            except HTTPError as exc:
                response = exc
            with response:
                result = json.loads(response.read(16384))
            if not isinstance(result, dict) or not isinstance(result.get('ok'), bool) or not isinstance(result.get('status'), str):
                raise ValueError('Invalid local health response')
            if result['ok']:
                result['message'] = '当前局域网地址有效，上游模型目录正常'
            else:
                result['message'] = '当前局域网地址有效；' + str(result.get('message') or '上游检测失败')
            return result
        except (OSError, ValueError):
            return {'ok': False, 'status': 'unreachable', 'message': '当前局域网地址不可达'}

    def _collect_health(self):
        for key, (epoch, job) in list(self.health_jobs.items()):
            if job.done():
                if epoch == self.health_epoch[key]:
                    try:
                        self.health_states[key] = job.result()
                    except Exception:
                        self.health_states[key] = {'ok': False, 'status': 'check_failed', 'message': '检测未能完成'}
                del self.health_jobs[key]

    def poll_health(self, provider=None, *, force=False):
        if provider is not None and provider not in PROVIDERS:
            raise ValueError('未知提供方')
        self._refresh_ip()
        self._collect_health()
        for key, controller in self.controllers.items():
            if provider is not None and provider != key:
                continue
            force_check = force or key in self.health_force_pending
            if controller.running and key not in self.health_jobs and (force_check or time.monotonic() - self.health_last[key] >= 60):
                self.health_last[key] = time.monotonic()
                self.health_jobs[key] = (self.health_epoch[key], self.health_executor.submit(self._fetch_health, self.ip, self.ports[key], self.access_keys[key], force_check))
                self.health_force_pending.discard(key)
                self.health_states[key] = {'ok': None, 'status': 'checking', 'message': '正在检测本机地址和上游', 'checking': True}
        return self.snapshot()

    def dispatch(self, action, payload):
        if not isinstance(payload, dict):
            raise ValueError('无效操作参数')
        if action == 'snapshot':
            return self.snapshot()
        if action == 'logs':
            return self.logs(payload.get('provider'))
        if action == 'health':
            return self.poll_health()
        if action == 'check_health':
            if payload.get('provider') not in PROVIDERS:
                raise ValueError('未知提供方')
            return self.poll_health(payload['provider'], force=True)
        if action == 'refresh_address':
            self._refresh_ip()
            return self.poll_health(force=True)
        if action == 'configure':
            self.configure(payload.get('provider'), payload.get('port'))
            return self.snapshot()
        if action == 'start':
            return self.start(payload.get('provider'), payload.get('port'), payload.get('password', ''))
        if action == 'stop':
            return self.stop(payload.get('provider'))
        if action in {'copy_address', 'copy_health'}:
            key = payload.get('provider')
            if key not in PROVIDERS:
                raise ValueError('未知提供方')
            self._refresh_ip()
            root = f'http://{self.ip}:{self.ports[key]}'
            flavor = payload.get('format', 'default')
            if flavor not in {'default', 'claude'} or (flavor == 'claude' and key != 'opencode'):
                raise ValueError('未知地址格式')
            address = root if key == 'claude' or flavor == 'claude' else root + '/v1'
            if action == 'copy_health':
                address = root + '/healthz'
            subprocess.run(['/usr/bin/pbcopy'], input=address, text=True, check=True, timeout=3)
            return address
        if action == 'open_logs':
            subprocess.Popen(['/usr/bin/open', str(self.log_directory)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        raise ValueError('未知操作')

    def close(self):
        with ThreadPoolExecutor(max_workers=4) as executor:
            futures = [executor.submit(controller.stop) for controller in self.controllers.values()]
            for future in futures:
                future.result()
        self.health_executor.shutdown(wait=True, cancel_futures=True)
        self.log.write('app_stopped', message='桌面应用已退出，代理已停止')
        self.log.close()
