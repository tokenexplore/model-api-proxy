import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App, { LogRows } from './App';
import type { Snapshot } from './types';

const { call } = vi.hoisted(() => ({ call: vi.fn() }));
vi.mock('./api', () => ({ call, isPreview: false }));

let state: Snapshot;
beforeEach(() => {
  state = { ip: '192.168.1.10', log_directory: '/logs', providers: [
    {id:'codex',name:'Codex',description:'复用本机 Codex 登录',port:8766,running:false,password_set:false,credential_ready:true,credential_hint:'',address:'http://192.168.1.10:8766/v1'},
    {id:'claude',name:'Claude',description:'Anthropic 原生协议',port:8767,running:false,password_set:false,credential_ready:false,credential_hint:'需要本机已有 ANTHROPIC_API_KEY',address:'http://192.168.1.10:8767'},
    {id:'opencode',name:'OpenCode',description:'OpenCode Console 模型服务',port:8768,running:false,password_set:false,credential_ready:false,credential_hint:'需要已有 OpenCode Console API Key',address:'http://192.168.1.10:8768/v1'},
  ]};
  call.mockReset();
  call.mockImplementation(async (action, payload) => {
    if (action === 'logs') return [];
    if (action === 'start' || action === 'stop') state.providers.find(p => p.id === payload.provider)!.running = action === 'start';
    return structuredClone(state);
  });
});

async function openApp() {
  render(<App/>);
  await screen.findByRole('switch', {name:'Codex 代理'});
}

describe('provider desktop', () => {
  it('shows providers and no model picker or global password', async () => {
    await openApp();
    expect(screen.getAllByRole('switch')).toHaveLength(3);
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Codex 密码')).toHaveAttribute('type','password');
    expect(screen.getByLabelText('Claude 密码')).toHaveValue('');
  });

  it('sends only the selected provider password and stops independently', async () => {
    const user=userEvent.setup();
    await openApp();
    await user.type(screen.getByLabelText('Codex 密码'),'codex-private');
    await user.type(screen.getByLabelText('Claude 密码'),'claude-private');
    await user.click(screen.getByRole('switch',{name:'Codex 代理'}));
    await waitFor(() => expect(screen.getByRole('switch',{name:'Codex 代理'})).toBeChecked());
    expect(call).toHaveBeenCalledWith('start',{provider:'codex',port:8766,password:'codex-private'});
    expect(screen.getByRole('switch',{name:'Claude 代理'})).not.toBeChecked();
    expect(screen.getByLabelText('Claude 密码')).toHaveValue('claude-private');
    await user.click(screen.getByRole('switch',{name:'Codex 代理'}));
    await waitFor(() => expect(screen.getByRole('switch',{name:'Codex 代理'})).not.toBeChecked());
  });

  it('blocks conflicting ports and recovers immediately after correction', async () => {
    await openApp();
    fireEvent.change(screen.getByLabelText('Codex 端口'),{target:{value:'8767'}});
    expect(screen.getByRole('switch',{name:'Codex 代理'})).toBeDisabled();
    expect(screen.getAllByRole('alert')[0]).toHaveTextContent('重复');
    fireEvent.change(screen.getByLabelText('Codex 端口'),{target:{value:'9876'}});
    expect(screen.getByRole('switch',{name:'Codex 代理'})).toBeEnabled();
  });

  it('shows start failure and lets the user retry', async () => {
    await openApp();
    call.mockImplementation(async action => {
      if (action === 'start') throw '端口 8766 已被占用';
      return action === 'logs' ? [] : structuredClone(state);
    });
    await userEvent.click(screen.getByRole('switch',{name:'Codex 代理'}));
    expect(await screen.findByRole('alert')).toHaveTextContent('已被占用');
    expect(screen.getByRole('switch',{name:'Codex 代理'})).not.toBeChecked();
    expect(screen.getByRole('switch',{name:'Codex 代理'})).toBeEnabled();
  });

  it('filters basic connection logs by provider', async () => {
    call.mockImplementation(async action => action === 'logs' ? [
      {time:'2026-12-16T10:00:00Z',event:'connection',provider:'codex',client:'192.168.1.2',protocol:'http',method:'POST',path:'/responses',status:200},
      {time:'2026-12-16T10:00:01Z',event:'connection',provider:'claude',client:'192.168.1.3',protocol:'http',method:'POST',path:'/messages',status:200},
    ] : structuredClone(state));
    await openApp();
    await userEvent.click(screen.getByRole('button',{name:'运行日志'}));
    expect(screen.getByText(/192.168.1.2/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button',{name:'Claude'}));
    expect(screen.queryByText(/192.168.1.2/)).not.toBeInTheDocument();
    expect(screen.getByText(/192.168.1.3/)).toBeInTheDocument();
  });

  it('distinguishes running from upstream failure and copies client-specific URLs', async () => {
    state.providers[0].running=true;
    state.providers[0].health={ok:false,status:'auth_error',message:'上游凭据失效或无访问权限'};
    state.providers[2].running=true;
    await openApp();
    expect(screen.getByRole('switch',{name:'Codex 代理'})).toBeChecked();
    expect(screen.getByText('上游凭据失效或无访问权限')).toBeVisible();
    expect(screen.getByText('http://192.168.1.10:8766/v1')).toBeVisible();
    await userEvent.click(screen.getByRole('button',{name:'复制 Codex 地址'}));
    expect(call).toHaveBeenCalledWith('copy_address',{provider:'codex'});
    expect(screen.getAllByText('复制地址')).toHaveLength(2);
    expect(screen.queryByText('Claude 地址')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button',{name:'检测 Codex 地址'}));
    expect(call).toHaveBeenCalledWith('check_health',{provider:'codex'});
    expect(call).not.toHaveBeenCalledWith('copy_health',expect.anything());
  });

  it('shows detection pending without copying anything', async () => {
    state.providers[0].running=true;
    await openApp();
    let release!: (value: Snapshot) => void;
    call.mockImplementation(async action => action === 'check_health' ? new Promise<Snapshot>(resolve => {release=resolve;}) : action === 'logs' ? [] : structuredClone(state));
    await userEvent.click(screen.getByRole('button',{name:'检测 Codex 地址'}));
    expect(screen.getByText('检测中')).toBeVisible();
    expect(screen.getByRole('button',{name:'检测 Codex 地址'})).toBeDisabled();
    expect(screen.queryByText('已复制')).not.toBeInTheDocument();
    release(structuredClone(state));
    await waitFor(() => expect(screen.queryByText('检测中')).not.toBeInTheDocument());
  });

  it('paginates the latest 200 activities into ten pages', async () => {
    const entries=Array.from({length:230},(_,index)=>({time:`2026-12-16T10:00:00Z`,event:'connection',message:`activity-${index}`}));
    render(<LogRows entries={entries}/>);
    expect(screen.getAllByRole('row')).toHaveLength(21);
    expect(screen.getByText('activity-229')).toBeVisible();
    expect(screen.queryByText('activity-209')).not.toBeInTheDocument();
    expect(screen.getByText('共 200 条 · 每页 20 条')).toBeVisible();
    await userEvent.click(screen.getByRole('button',{name:'第 10 页'}));
    expect(screen.getByText('activity-30')).toBeVisible();
    expect(screen.queryByText('activity-29')).not.toBeInTheDocument();
    expect(screen.getByRole('button',{name:'下一页'})).toBeDisabled();
    await userEvent.click(screen.getByRole('button',{name:'上一页'}));
    expect(screen.getByRole('button',{name:'第 9 页'})).toHaveAttribute('aria-current','page');
  });
});
