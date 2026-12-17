import type { ApiResponse, DownloadMode } from '../api/contract';

export type DownloadState = 'idle' | 'think' | 'check' | 'done' | 'error';

export const DOWNLOAD_MODES: readonly DownloadMode[] = ['auto', 'audio', 'mute'];

export const RESET_DELAY_MS = 1500;

export const BUTTON_TEXT: Readonly<Record<DownloadState, string>> = {
  idle: '>>',
  think: '...',
  check: '..?',
  done: '>>>',
  error: '!!',
};

export const BUTTON_LABEL: Readonly<Record<DownloadState, string>> = {
  idle: 'download',
  think: 'processing the link...',
  check: 'verifying download...',
  done: 'downloading done',
  error: 'downloading error',
};

export function isDownloadMode(value: string | null): value is DownloadMode {
  return DOWNLOAD_MODES.some((mode) => mode === value);
}

export function finalState(response: ApiResponse): 'done' | 'error' {
  return response.status === 'error' ? 'error' : 'done';
}
