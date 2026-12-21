import type { IconName } from '../icons/icons.gen';

export type DownloadState = 'idle' | 'think' | 'check' | 'done' | 'error';

export const RESET_DELAY_MS = 1500;

export const BUTTON_ICON: Readonly<Record<DownloadState, IconName>> = {
  idle: 'arrow-right',
  think: 'loader-2',
  check: 'refresh',
  done: 'check',
  error: 'alert-triangle',
};

export const BUTTON_LABEL: Readonly<Record<DownloadState, string>> = {
  idle: 'download',
  think: 'processing the link...',
  check: 'verifying download...',
  done: 'downloading done',
  error: 'downloading error',
};
