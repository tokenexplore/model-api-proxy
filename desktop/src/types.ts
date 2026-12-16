export type ProviderId = 'codex' | 'claude' | 'opencode';
export interface Provider {
  id: ProviderId; name: string; description: string; port: number; running: boolean;
  password_set: boolean; credential_ready: boolean; credential_hint: string; address: string;
  root_address?: string; health_url?: string; health?: ProviderHealth;
}
export interface ProviderHealth { ok: boolean | null; status: string; message: string; checked_at?: string; upstream_status?: number | null }
export interface Snapshot { providers: Provider[]; ip: string; log_directory: string }
export interface LogEntry {
  time: string; event: string; provider?: ProviderId; port?: number; client?: string;
  protocol?: string; method?: string; path?: string; status?: number; message?: string;
}
export type Draft = { port: string; password: string };
export const labels: Record<ProviderId, string> = { codex: 'Codex', claude: 'Claude', opencode: 'OpenCode' };
