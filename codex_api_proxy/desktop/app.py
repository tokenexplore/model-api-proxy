"""Python desktop: one model and one port per row, with optional shared password."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import tkinter as tk
from tkinter import ttk

from .bindings import binding_conflict, cached_models, discover_models, local_address
from .controller import ProxyController, validate_port
from . import AUTO_MODEL, NATIVE_CLAUDE

PREFERENCES = Path.home() / 'Library/Application Support/Model API Proxy/preferences.json'


def load_mappings(path=PREFERENCES):
    try:
        return [{'model': str(x['model']), 'port': validate_port(x['port'])}
                for x in json.loads(path.read_text()).get('mappings', [])]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def save_mappings(mappings, path=PREFERENCES):
    data = [{'model': x['model'].strip(), 'port': validate_port(x['port'])} for x in mappings if x['model'].strip()]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'mappings': data}, ensure_ascii=False) + '\n')
    path.chmod(0o600)


class MappingRow:
    def __init__(self, window, model, port):
        self.window = window
        self.controller = ProxyController()
        self.model = tk.StringVar(value=model)
        self.port = tk.StringVar(value=str(port))
        self.status = tk.StringVar(value='未启动')
        self.future = None
        self.was_running = False
        self.last_conflict = None
        self.frame = ttk.Frame(window.rows_frame, padding=(0, 10))
        self.frame.pack(fill='x')
        self.frame.columnconfigure(0, weight=1)
        self.model_input = ttk.Combobox(self.frame, textvariable=self.model, values=window.models, width=28)
        self.model_input.grid(row=0, column=0, sticky='ew', padx=(0, 10))
        self.port_input = ttk.Entry(self.frame, textvariable=self.port, width=8)
        self.port_input.grid(row=0, column=1, padx=(0, 10))
        self.button = ttk.Button(self.frame, text='启动', width=7, command=self.toggle)
        self.button.grid(row=0, column=2, padx=(0, 7))
        self.remove_button = ttk.Button(self.frame, text='−', width=2, command=lambda: window.remove(self))
        self.remove_button.grid(row=0, column=3)
        ttk.Label(self.frame, textvariable=self.status, foreground='#667085', wraplength=440).grid(row=1, column=0, columnspan=3, sticky='w', pady=(6, 0))
        self.copy_button = ttk.Button(self.frame, text='复制地址', command=self.copy, state='disabled')
        self.copy_button.grid(row=1, column=3, pady=(6, 0))
        for value in (self.model, self.port):
            value.trace_add('write', self.changed)

    def changed(self, *_):
        if not self.controller.running and self.future is None:
            self.status.set('未启动')
        self.window.validate_rows()

    def toggle(self):
        if self.future is not None or self.window.closing:
            return
        if self.controller.running:
            self.status.set('正在停止…')
            self.future = self.window.executor.submit(self.controller.stop)
        else:
            error = self.window.error_for(self)
            password = self.window.password.get()
            if password and (not password.isascii() or any(not 33 <= ord(c) <= 126 for c in password)):
                error = '密码请使用英文字母、数字或符号，不含空格'
            if error:
                self.status.set(error)
                return
            self.status.set('正在启动…')
            self.future = self.window.executor.submit(self.controller.start, self.port.get(), password, model=self.model.get())
        self.window.validate_rows()

    def copy(self):
        address = f'http://{self.window.ip}:{self.controller.port}'
        self.window.root.clipboard_clear()
        self.window.root.clipboard_append(address)
        self.status.set(f'已复制 · {address}')

    def poll(self):
        if self.future is not None and self.future.done():
            future, self.future = self.future, None
            try:
                future.result()
                self.was_running = self.controller.running
                self.status.set(f'运行中 · http://{self.window.ip}:{self.controller.port}' if self.was_running else '已停止')
                self.window.save()
            except Exception as exc:
                self.status.set(str(exc))
            self.window.validate_rows()
        if self.future is None and self.was_running and not self.controller.running:
            self.was_running = False
            self.status.set('代理已退出，请重新启动')
            self.window.validate_rows()


class ProxyWindow:
    def __init__(self, root, *, preferences=PREFERENCES, discovery=True):
        self.root, self.preferences = root, preferences
        self.executor = ThreadPoolExecutor(max_workers=4)
        self.closing, self.close_future = False, None
        self.rows = []
        self.password = tk.StringVar()
        _, models = cached_models()
        self.default_model, self.models = AUTO_MODEL, [AUTO_MODEL, NATIVE_CLAUDE, *models]
        self.ip = local_address()
        self.discovery = self.executor.submit(discover_models) if discovery else None
        root.title('Model API Proxy')
        root.resizable(False, False)
        root.protocol('WM_DELETE_WINDOW', self.close)
        if sys.platform == 'darwin':
            root.createcommand('tk::mac::Quit', self.close)
        main = ttk.Frame(root, padding=(25, 23))
        main.pack(fill='both', expand=True)
        ttk.Label(main, text='模型端口映射', font=('Helvetica Neue', 22, 'bold')).pack(anchor='w')
        ttk.Label(main, text='自动模式保留客户端选模，也可为端口指定模型。', foreground='#667085').pack(anchor='w', pady=(5, 18))
        ttk.Label(main, text='模型                                               端口').pack(anchor='w')
        area = ttk.Frame(main)
        area.pack(fill='both', expand=True)
        self.canvas = tk.Canvas(area, highlightthickness=0, height=90)
        scrollbar = ttk.Scrollbar(area, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.canvas.pack(side='left', fill='both', expand=True)
        scrollbar.pack(side='right', fill='y')
        self.rows_frame = ttk.Frame(self.canvas)
        interior = self.canvas.create_window((0, 0), window=self.rows_frame, anchor='nw')
        self.canvas.bind('<Configure>', lambda e: self.canvas.itemconfigure(interior, width=e.width))
        self.rows_frame.bind('<Configure>', lambda e: self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.add_button = ttk.Button(main, text='＋ 添加映射', command=self.add)
        self.add_button.pack(anchor='w', pady=(7, 18))
        password_frame = ttk.Frame(main)
        password_frame.pack(fill='x')
        ttk.Label(password_frame, text='密码（可选）').pack(side='left', padx=(0, 10))
        self.password_input = ttk.Entry(password_frame, textvariable=self.password, show='●', width=24)
        self.password_input.pack(side='left')
        ttk.Label(main, text='密码对所有端口生效。Codex 复用登录；Claude 原生复用已有 API Key。', foreground='#8a8f98', font=('Helvetica Neue', 11)).pack(anchor='w', pady=(9, 0))
        for mapping in load_mappings(preferences) or [{'model': self.default_model, 'port': 8766}]:
            self.add(mapping)
        root.after(100, self.poll)

    def add(self, mapping=None):
        if self.closing:
            return
        if mapping is None:
            ports = {row.port.get() for row in self.rows}
            port = next((x for x in range(8766, 65536) if str(x) not in ports), 8766)
            mapping = {'model': self.default_model, 'port': port}
        self.rows.append(MappingRow(self, mapping['model'], mapping['port']))
        self.root.geometry(f'650x{240 + min(len(self.rows), 5) * 90}')
        self.validate_rows()

    def remove(self, row):
        if len(self.rows) <= 1 or row.controller.running or row.future is not None:
            return
        self.rows.remove(row)
        row.controller.stop()
        row.frame.destroy()
        self.root.geometry(f'650x{240 + min(len(self.rows), 5) * 90}')
        self.save()
        self.validate_rows()

    def error_for(self, row):
        error = binding_conflict(row.port.get(), [(other.model.get(), other.port.get()) for other in self.rows if other is not row])
        return error or (None if row.model.get().strip() else '请选择模型，也可直接输入模型名')

    def validate_rows(self):
        if self.closing:
            return
        active = False
        for row in self.rows:
            running, busy = row.controller.running, row.future is not None
            active |= running or busy
            error = self.error_for(row)
            if not running and not busy:
                if error:
                    row.status.set(error)
                elif row.last_conflict:
                    row.status.set('未启动')
                row.last_conflict = error
            row.button.configure(text='停止' if running else '启动')
            row.button.state(['disabled'] if busy or (error and not running) else ['!disabled'])
            row.remove_button.state(['disabled'] if busy or running or len(self.rows) == 1 else ['!disabled'])
            row.copy_button.state(['!disabled'] if running and not busy else ['disabled'])
            for widget in (row.model_input, row.port_input):
                widget.state(['disabled'] if running or busy else ['!disabled'])
        self.password_input.state(['disabled'] if active else ['!disabled'])

    def save(self):
        try:
            save_mappings([{'model': row.model.get(), 'port': row.port.get()} for row in self.rows if not self.error_for(row)], self.preferences)
        except (OSError, ValueError):
            pass

    def poll(self):
        if self.closing:
            if self.close_future.done():
                self.close_future.result()
                self.password.set('')
                self.executor.shutdown(wait=False)
                self.root.destroy()
                return
        else:
            for row in self.rows:
                row.poll()
            if self.discovery is not None and self.discovery.done():
                try:
                    self.models = list(dict.fromkeys(self.models + self.discovery.result()))
                    for row in self.rows:
                        row.model_input.configure(values=self.models)
                        if not row.model.get() and self.models:
                            row.model.set(self.models[0])
                except Exception:
                    pass
                self.discovery = None
        self.root.after(100, self.poll)

    def close(self):
        if self.closing:
            return
        self.save()
        self.closing = True
        self.add_button.state(['disabled'])
        for row in self.rows:
            row.controller.request_stop()
            if row.future is not None:
                row.future.cancel()
            row.button.state(['disabled'])
            row.status.set('正在退出…')
        self.close_future = self.executor.submit(self.stop_all)

    def stop_all(self):
        for row in self.rows:
            row.controller.stop()


def main():
    if '--self-test' in sys.argv:
        from .selftest import main as selftest
        return selftest()
    root = tk.Tk(className='Model API Proxy')
    window = ProxyWindow(root)
    try:
        root.mainloop()
    finally:
        window.stop_all()
        window.executor.shutdown(wait=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
