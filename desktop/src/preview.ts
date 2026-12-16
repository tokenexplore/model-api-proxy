// Explicit development preview only. Production always uses real private Tauri IPC.
import type { Snapshot, LogEntry, ProviderId } from './types';
const state: Snapshot = {
  ip: '192.168.1.10', log_directory: '~/Library/Logs/Model API Proxy',
  providers: [
    { id: 'codex', name: 'Codex', description: '复用本机 Codex 登录', port: 8766, running: false, password_set: false, credential_ready: true, credential_hint: '', address: 'http://192.168.1.10:8766/v1' },
    { id: 'claude', name: 'Claude', description: 'Anthropic 原生协议', port: 8767, running: false, password_set: false, credential_ready: false, credential_hint: '需要本机已有 ANTHROPIC_API_KEY', address: 'http://192.168.1.10:8767' },
    { id: 'opencode', name: 'OpenCode', description: 'OpenCode Console 模型服务', port: 8768, running: false, password_set: false, credential_ready: false, credential_hint: '需要已有 OpenCode Console API Key', address: 'http://192.168.1.10:8768/v1' },
  ],
};
const logs: LogEntry[] = [{ time: new Date().toISOString(), event: 'app_started', message: '桌面应用已启动（界面预览）' }];
export function previewCall(action: string, payload: Record<string, unknown>): unknown {
  if (action === 'logs') return logs.filter(log => !payload.provider || log.provider === payload.provider);
  if (action === 'snapshot' || action === 'health') return structuredClone(state);
  if (action === 'open_logs') return true;
  const row = state.providers.find(p => p.id === payload.provider);
  if (!row) throw new Error('未知提供方');
  if (action === 'copy_health') return `http://${state.ip}:${row.port}/healthz`;
  if (action === 'copy_address') return payload.format === 'claude' ? `http://${state.ip}:${row.port}` : row.address;
  if (action === 'start' || action === 'configure') {
    row.port = Number(payload.port);
    row.address = `http://${state.ip}:${row.port}${row.id === 'claude' ? '' : '/v1'}`;
  }
  if (action === 'check_health') {
    row.health = { ok: null, status: 'checking', message: '正在检测上游（预览）' };
    setTimeout(() => { row.health = { ok: true, status: 'healthy', message: '上游连通（预览）' }; }, 800);
  }
  if (action === 'start') {
    row.running = true; row.password_set = Boolean(payload.password); row.health = { ok: true, status: 'healthy', message: '上游连通（预览）' };
    logs.push({ time: new Date().toISOString(), event: 'started', provider: row.id as ProviderId, port: row.port, message: '代理已启动，等待连接（预览）' });
  }
  if (action === 'stop') {
    row.running = false;
    logs.push({ time: new Date().toISOString(), event: 'stopped', provider: row.id, port: row.port, message: '代理已停止（预览）' });
  }
  return structuredClone(state);
}
