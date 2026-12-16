"""JSON lines over inherited pipes; no management TCP listener and no secret-bearing argv."""
import json
import os
import sys

from .manager import ProviderManager


def main():
    options = {}
    if os.environ.get('MODEL_PROXY_DESKTOP_PREFERENCES'):
        options['preferences'] = os.environ['MODEL_PROXY_DESKTOP_PREFERENCES']
    if os.environ.get('MODEL_PROXY_DESKTOP_LOG_DIRECTORY'):
        options['log_directory'] = os.environ['MODEL_PROXY_DESKTOP_LOG_DIRECTORY']
    manager = ProviderManager(**options)
    try:
        for line in sys.stdin:
            try:
                request = json.loads(line)
                if not isinstance(request, dict):
                    raise ValueError('无效请求')
                if request.get('action') == 'shutdown':
                    break
                result = manager.dispatch(request.get('action'), request.get('payload', {}))
                response = {'ok': True, 'result': result}
            except (ValueError, RuntimeError) as exc:
                response = {'ok': False, 'error': str(exc)}
            except Exception:
                response = {'ok': False, 'error': '操作失败，请查看运行日志'}
            print(json.dumps(response, ensure_ascii=False), flush=True)
    finally:
        manager.close()


if __name__ == '__main__':
    main()
