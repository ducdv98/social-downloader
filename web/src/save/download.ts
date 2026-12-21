import { DOCUMENT } from '@angular/common';
import { Injectable, inject } from '@angular/core';

// Every URL the server hands us is opened or linked, so only http and https
// pass: a hostile instance (the instance URL is a setting from 10.7) could
// otherwise send `javascript:`. No length cap: signed CDN URLs are long.
export function isHttpUrl(value: string): boolean {
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return false;
  }
  return url.protocol === 'http:' || url.protocol === 'https:';
}

@Injectable({ providedIn: 'root' })
export class Downloader {
  private readonly document = inject(DOCUMENT);
  private readonly window = this.document.defaultView;

  saveFile(file: File): void {
    const view = this.window;
    if (view === null) {
      throw new Error('Saving a file requires a browser window');
    }
    const anchor = this.document.createElement('a');
    const url = view.URL.createObjectURL(file);
    try {
      anchor.href = url;
      anchor.download = file.name;
      anchor.click();
    } finally {
      view.setTimeout(() => view.URL.revokeObjectURL(url), 10_000);
    }
  }

  // cobalt download.ts:98: without a live user activation the browser blocks
  // the new tab, so the caller shows a link to click instead. window.open
  // with `noopener` always returns null (HTML spec), so its result can't tell
  // whether the tab opened; cobalt's `!open` check (download.ts:62) is always true.
  open(url: string): boolean {
    if (this.window === null || this.window.navigator.userActivation?.isActive !== true) {
      return false;
    }
    this.window.open(url, '_blank', 'noopener,noreferrer');
    return true;
  }
}
