"""Test our own window/controller without third-party desktop automation."""
import json
from pathlib import Path
import socket
import tempfile
import time
import tkinter as tk
from .app import ProxyWindow


def main():
    with socket.socket() as s:
        s.bind(('0.0.0.0', 0))
        port = s.getsockname()[1]
    with tempfile.TemporaryDirectory() as directory:
        root = tk.Tk()
        root.withdraw()
        window = ProxyWindow(root, preferences=Path(directory)/'prefs.json', discovery=False)
        try:
            from . import AUTO_MODEL, NATIVE_CLAUDE
            assert window.rows[0].model.get() == AUTO_MODEL
            assert NATIVE_CLAUDE in window.models
            row = window.rows[0]
            row.model.set('test-model')
            row.port.set(str(port))
            window.add({'model': 'another-model', 'port': port})
            assert '重复' in row.status.get()
            assert row.button.instate(['disabled'])
            window.remove(window.rows[1])
            assert not row.button.instate(['disabled'])
            assert '重复' not in row.status.get()
            window.password.set('selftest-password')
            row.toggle()
            deadline = time.monotonic() + 15
            while row.future is not None and time.monotonic() < deadline:
                root.update()
                time.sleep(.02)
            assert row.controller.running, row.status.get()
            assert row.button.cget('text') == '停止'
            assert json.loads(window.preferences.read_text()) == {'mappings': [{'model': 'test-model', 'port': port}]}
            window.close()
            deadline = time.monotonic() + 8
            while not window.close_future.done() and time.monotonic() < deadline:
                root.update()
                time.sleep(.02)
            assert not row.controller.running
        finally:
            window.stop_all()
            window.executor.shutdown(wait=True)
            try: root.destroy()
            except tk.TclError: pass
    print('Python UI self-test passed: mappings, duplicate conflict, password, start and exit cleanup')
    return 0
