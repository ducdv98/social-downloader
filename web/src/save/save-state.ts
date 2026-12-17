export type DownloadState = 'idle' | 'think' | 'check' | 'done' | 'error';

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
