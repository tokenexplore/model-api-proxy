import { invoke } from '@tauri-apps/api/core';

export const isPreview = import.meta.env.DEV && import.meta.env.VITE_DESKTOP_PREVIEW === '1';

export async function call<T>(action: string, payload: Record<string, unknown> = {}): Promise<T> {
  if (isPreview) {
    const { previewCall } = await import('./preview');
    return previewCall(action, payload) as T;
  }
  return invoke<T>('desktop_call', { action, payload });
}
