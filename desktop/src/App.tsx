import { useCallback, useEffect, useState } from 'react';
import { Activity, ArrowDownLeft, ArrowUpRight, Cable, Check, ChevronRight, CircleHelp, Code2, Copy, Eye, EyeOff, FolderOpen, KeyRound, Loader2, LockKeyhole, Radio, RefreshCw, Server, Sparkle, Terminal } from 'lucide-react';
import { call, isPreview } from './api';
import { labels, type Draft, type LogEntry, type Provider, type ProviderId, type Snapshot } from './types';

const icons = { codex: Terminal, claude: Sparkle, opencode: Code2 };
const eventLabels: Record<string, string> = {
  app_started: '应用启动', app_stopped: '应用退出', starting: '正在启动', started: '服务启动',
  stopped: '服务停止', start_failed: '启动失败', process_exited: '进程退出', connection: '客户端连接',
  disconnected: '连接关闭', connection_error: '连接失败',
};

export function portError(id: ProviderId, drafts: Partial<Record<ProviderId, Draft>>): string | undefined {
  const raw = drafts[id]?.port ?? '';
  if (!/^[0-9]+$/.test(raw) || Number(raw) < 1 || Number(raw) > 65535) return '请输入 1–65535 的端口号';
  const duplicate = Object.entries(drafts).find(([key, value]) => key !== id && Number(value.port) === Number(raw));
  return duplicate ? `端口 ${raw} 与 ${labels[duplicate[0] as ProviderId]} 重复` : undefined;
}

function ProviderCard({ provider, draft, busy, working, invalid, error, onChange, onToggle, onSave, onCheck }: {
  provider: Provider; draft: Draft; busy: boolean; working: boolean; invalid: boolean; error?: string;
  onChange: (draft: Draft) => void; onToggle: () => void; onSave: () => void; onCheck: () => Promise<void>;
}) {
  const [visible, setVisible] = useState(false);
  const [copied, setCopied] = useState('');
  const [copyError, setCopyError] = useState('');
  const [checking, setChecking] = useState(false);
  const healthPending = checking || provider.health?.status === 'checking';
  const Icon = icons[provider.id];
  const copy = async () => {
    try { await call('copy_address', { provider: provider.id }); setCopyError(''); setCopied('default'); setTimeout(() => setCopied(''), 1800); }
    catch { setCopyError('复制失败，请手动复制地址'); }
  };
  const checkHealth = async () => {
    setChecking(true); setCopyError('');
    try { await onCheck(); }
    catch { setCopyError('检测失败，请重试'); }
    finally { setChecking(false); }
  };
  return <article className={`provider-card ${provider.running ? 'is-running' : ''}`} aria-label={`${provider.name} 提供方`}>
    <div className="provider-main">
      <div className={`provider-mark ${provider.id}`}><Icon size={25} strokeWidth={provider.id === 'claude' ? 1.7 : 1.9} /></div>
      <div className="provider-identity">
        <div className="provider-name"><h2>{provider.name}</h2><span className={`state-pill ${provider.running ? 'online' : ''}`}><i />{provider.running ? '运行中' : '未启动'}</span></div>
        <p>{provider.description}</p>
      </div>
      <div className="provider-inputs">
        <label className="port-field">端口<input aria-label={`${provider.name} 端口`} inputMode="numeric" maxLength={5} value={draft.port} disabled={provider.running || busy} onChange={e => onChange({ ...draft, port: e.target.value })} onBlur={onSave} aria-invalid={!!error} /></label>
        <label className="password-field">独立密码<div className="password-control"><LockKeyhole size={13}/><input aria-label={`${provider.name} 密码`} type={visible ? 'text' : 'password'} autoComplete="off" placeholder="可选，留空不验证" value={draft.password} disabled={provider.running || busy} onChange={e => onChange({ ...draft, password: e.target.value })}/><button type="button" className="icon-button" aria-label={`${visible ? '隐藏' : '显示'} ${provider.name} 密码`} onClick={() => setVisible(!visible)}>{visible ? <EyeOff size={14}/> : <Eye size={14}/>}</button></div></label>
      </div>
      <div className="toggle-group"><button type="button" role="switch" aria-label={`${provider.name} 代理`} aria-checked={provider.running} disabled={busy || (!provider.running && invalid)} className={`service-switch ${provider.running ? 'enabled' : ''}`} onClick={onToggle}><span>{working && <Loader2 size={12} className="animate-spin"/>}</span></button><span>{working ? '处理中' : provider.running ? '停止' : '启动'}</span></div>
    </div>
    <div className="provider-foot">
      {error ? <span className="card-error" role="alert">{error}</span> : provider.running ? <span className={`upstream-status ${provider.health?.ok === true ? 'good' : provider.health?.ok === false ? 'bad' : 'pending'}`} title={provider.health?.checked_at ? `最近检测：${new Date(provider.health.checked_at).toLocaleTimeString()}` : ''}><Radio size={12}/>{provider.health?.message || '等待上游检测'}</span> : <span className={`credential ${provider.credential_ready ? 'ready' : ''}`} title={provider.credential_hint}><KeyRound size={12}/>{provider.credential_ready ? '已读取本机凭据' : provider.credential_hint}</span>}
      <div className="endpoint"><span className={provider.running ? '' : 'muted'}>{provider.address}</span><button type="button" className="copy-button" aria-label={`复制 ${provider.name} 地址`} onClick={() => void copy()} disabled={!provider.running}>{copied === 'default' ? <Check size={13}/> : <Copy size={13}/>}<span>{copied === 'default' ? '已复制' : '复制地址'}</span></button><button type="button" className="copy-button" aria-label={`检测 ${provider.name} 地址`} title={provider.health_url} disabled={!provider.running || healthPending} onClick={() => void checkHealth()}>{healthPending ? <Loader2 size={12} className="animate-spin"/> : <Activity size={12}/>}<span>{healthPending ? '检测中' : '检测地址'}</span></button></div>
    </div>
    {copyError && <p className="card-error" role="alert">{copyError}</p>}
  </article>;
}

export function LogRows({ entries }: { entries: LogEntry[] }) {
  const [selectedPage, setSelectedPage] = useState(1);
  const history = [...entries].reverse().slice(0, 200);
  const pages = Math.max(1, Math.ceil(history.length / 20));
  const page = Math.min(selectedPage, pages);
  const rows = history.slice((page - 1) * 20, page * 20);
  if (!rows.length) return <div className="empty-log"><Radio size={24}/><span>等待服务活动</span><p>启动或连接代理后，记录会出现在这里。</p></div>;
  return <><div className="log-table" role="table" aria-label="运行日志">
    <div className="log-table-head" role="row"><span>时间</span><span>提供方</span><span>活动</span><span>状态</span></div>
    {rows.map((entry, index) => <div className="log-row" role="row" key={`${entry.time}-${index}`}>
      <time dateTime={entry.time}>{new Date(entry.time).toLocaleTimeString('zh-CN', { hour12: false })}</time>
      <span className="log-provider">{entry.provider ? labels[entry.provider] : '应用'}</span>
      <div className="log-detail"><span className={`log-symbol ${entry.event.includes('failed') || entry.event.includes('error') ? 'failure' : ''}`}>{entry.event === 'connection' ? <ArrowDownLeft size={13}/> : <Activity size={13}/>}</span><span>{eventLabels[entry.event] || entry.event}</span><span className="log-meta">{entry.client ? `${entry.client} · ${entry.protocol === 'websocket' ? 'WebSocket' : entry.method} ${entry.path || ''}` : entry.message}</span></div>
      <span className={`log-status ${entry.status && entry.status >= 400 && entry.status !== 1000 ? 'error-status' : ''}`}>{entry.status || (entry.event.includes('failed') ? '失败' : '—')}</span>
    </div>)}
  </div><div className="log-pagination"><span>共 {history.length} 条 · 每页 20 条</span><nav aria-label="日志分页"><button type="button" disabled={page === 1} onClick={() => setSelectedPage(page - 1)}>上一页</button>{Array.from({ length: pages }, (_, index) => index + 1).map(number => <button type="button" key={number} aria-label={`第 ${number} 页`} aria-current={page === number ? 'page' : undefined} onClick={() => setSelectedPage(number)}>{number}</button>)}<button type="button" disabled={page === pages} onClick={() => setSelectedPage(page + 1)}>下一页</button></nav></div></>;
}

export default function App() {
  const [page, setPage] = useState<'providers' | 'logs'>('providers');
  const [state, setState] = useState<Snapshot | null>(null);
  const [drafts, setDrafts] = useState<Partial<Record<ProviderId, Draft>>>({});
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [filter, setFilter] = useState<ProviderId | ''>('');
  const [pending, setPending] = useState<ProviderId | null>(null);
  const [errors, setErrors] = useState<Partial<Record<ProviderId, string>>>({});
  const [fatal, setFatal] = useState('');
  const [help, setHelp] = useState(false);
  const [refreshingAddress, setRefreshingAddress] = useState(false);
  const accept = useCallback((snapshot: Snapshot) => {
    setState(snapshot);
    setDrafts(current => Object.fromEntries(snapshot.providers.map(provider => [provider.id, current[provider.id] || { port: String(provider.port), password: '' }])));
  }, []);
  const refresh = useCallback(async () => {
    try {
      const snapshot = await call<Snapshot>('snapshot'); accept(snapshot);
      setLogs(await call<LogEntry[]>('logs')); setFatal('');
      accept(await call<Snapshot>('health'));
    } catch (error) { setFatal(String(error)); }
  }, [accept]);
  useEffect(() => { void refresh(); const timer = setInterval(() => void refresh(), 2500); return () => clearInterval(timer); }, [refresh]);
  const running = state?.providers.filter(provider => provider.running).length || 0;
  const update = (id: ProviderId, draft: Draft) => { setDrafts(current => ({ ...current, [id]: draft })); setErrors(current => ({ ...current, [id]: '' })); };
  const save = async (provider: Provider) => {
    const draft = drafts[provider.id];
    if (!draft || provider.running || pending || Number(draft.port) === provider.port || portError(provider.id, drafts)) return;
    try { accept(await call<Snapshot>('configure', { provider: provider.id, port: Number(draft.port) })); }
    catch (error) { setErrors(current => ({ ...current, [provider.id]: String(error) })); }
  };
  const toggle = async (provider: Provider) => {
    const draft = drafts[provider.id]; if (!draft || pending) return;
    setPending(provider.id); setErrors(current => ({ ...current, [provider.id]: '' }));
    try {
      const result = await call<Snapshot>(provider.running ? 'stop' : 'start', { provider: provider.id, port: Number(draft.port), password: draft.password });
      accept(result); setLogs(await call<LogEntry[]>('logs'));
    } catch (error) { setErrors(current => ({ ...current, [provider.id]: String(error) })); }
    finally { setPending(null); }
  };
  const check = async (provider: Provider) => { accept(await call<Snapshot>('check_health', { provider: provider.id })); };
  const refreshAddress = async () => {
    setRefreshingAddress(true);
    try { accept(await call<Snapshot>('refresh_address')); setFatal(''); }
    catch (error) { setFatal(String(error)); }
    finally { setRefreshingAddress(false); }
  };
  return <div className="app-shell">
    <aside className="rail"><div className="app-logo" aria-label="Model API Proxy"><Cable size={25}/></div><nav aria-label="主导航"><button type="button" aria-label="提供方" title="提供方" className={page === 'providers' ? 'active' : ''} onClick={() => setPage('providers')}><Server size={20}/></button><button type="button" aria-label="运行日志" title="运行日志" className={page === 'logs' ? 'active' : ''} onClick={() => setPage('logs')}><Activity size={20}/></button></nav><div className="rail-bottom"><button type="button" aria-label="使用帮助" className={help ? 'active' : ''} onClick={() => setHelp(!help)}><CircleHelp size={19}/></button><span>0.5</span></div></aside>
    <main>
      <header className="page-header"><div><div className="eyebrow">MODEL API PROXY {isPreview && <b>界面预览</b>}</div><h1>{page === 'providers' ? '提供方代理' : '运行日志'}</h1><p>{page === 'providers' ? '在这里开启服务，在另一台机器自由选择模型。' : '查看服务启停和客户端连接，保留刚好够用的信息。'}</p></div><div className={`service-summary ${running ? 'has-running' : ''}`}><i/>{running ? `${running} 个服务运行中` : '所有服务已停止'}</div></header>
      {fatal && <div className="global-error" role="alert">{fatal}<button type="button" onClick={() => void refresh()}>重试</button></div>}
      {help && <section className="help-panel"><Radio size={18}/><div><strong>只选提供方，不选模型。</strong><p>A 机器启动服务后，在 B 机器的客户端或 CC Switch 中填写对应地址，API Key 填这里的独立密码。Codex 使用地址加 /v1；Claude Code 使用根地址。OpenCode 客户端也可以连接这两个端口；这里的 OpenCode 项代表 Console 服务。</p><p>凭据复用本机已有配置；密码仅在本次应用会话中保留。</p></div></section>}
      {!state && !fatal && <div className="loading"><Loader2 className="animate-spin" size={20}/>正在连接本地服务…</div>}
      {page === 'providers' ? <>
        <div className="section-caption"><span>提供方</span><span>独立端口 · 独立密码</span></div>
        <section className="provider-list">{state?.providers.map(provider => <ProviderCard key={provider.id} provider={provider} draft={drafts[provider.id] || { port: String(provider.port), password: '' }} busy={pending !== null} working={pending === provider.id} invalid={!!portError(provider.id, drafts)} error={errors[provider.id] || (!provider.running ? portError(provider.id, drafts) : undefined)} onChange={draft => update(provider.id, draft)} onToggle={() => void toggle(provider)} onSave={() => void save(provider)} onCheck={() => check(provider)}/>)}</section>
        <div className="quiet-note"><LockKeyhole size={13}/><span>模型由 B 机器选择，密码仅对所在提供方生效，本次会话保存。</span></div>
        <section className="activity-panel"><div className="panel-heading"><h2><Activity size={15}/>最近活动</h2><button type="button" onClick={() => setPage('logs')}>全部日志<ChevronRight size={14}/></button></div><LogRows entries={logs}/></section>
      </> : <section className="logs-panel"><div className="log-toolbar"><div className="filter-tabs">{(['', 'codex', 'claude', 'opencode'] as const).map(id => <button type="button" key={id || 'all'} className={filter === id ? 'selected' : ''} onClick={() => setFilter(id)}>{id ? labels[id] : '全部'}</button>)}</div><button type="button" className="folder-button" onClick={() => void call('open_logs').catch(error => setFatal(String(error)))}><FolderOpen size={14}/>打开日志目录<ArrowUpRight size={12}/></button></div><LogRows key={filter} entries={filter ? logs.filter(log => log.provider === filter) : logs}/><div className="log-privacy"><LockKeyhole size={12}/>只记录运行状态，不记录对话内容或密钥。仅保留最近 200 条，超出后自动清理。</div></section>}
      <footer><span><span className="footer-dot"/>本机地址 <code>{state?.ip || '…'}</code><button type="button" className="address-refresh" aria-label="刷新本机地址" title="重新读取局域网地址并检测运行中的代理" disabled={refreshingAddress} onClick={() => void refreshAddress()}>{refreshingAddress ? <Loader2 size={12} className="animate-spin"/> : <RefreshCw size={12}/>}<span>{refreshingAddress ? '刷新中' : '刷新'}</span></button></span><span>Model API Proxy <span className="footer-version">v0.5.3</span></span></footer>
    </main>
  </div>;
}
