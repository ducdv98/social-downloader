import { DOCUMENT } from '@angular/common';
import { Injectable, InjectionToken, inject } from '@angular/core';
import { BehaviorSubject, type Observable, catchError, filter, of, take, timeout } from 'rxjs';

// cobalt components/misc/Turnstile.svelte. `render=explicit`: the script renders
// only where `render()` is called, instead of scanning the page.
export const TURNSTILE_SCRIPT_URL =
  'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
// cobalt api.ts:23-27: how long a request waits for the widget to solve.
export const CAPTCHA_TIMEOUT_MS = 15_000;

export interface TurnstileOptions {
  readonly sitekey: string;
  readonly 'refresh-expired': 'never';
  readonly 'retry-interval': number;
  readonly callback: (answer: string) => void;
  readonly 'expired-callback': () => void;
  readonly 'error-callback': (code: string) => boolean;
}

export interface TurnstileApi {
  render(element: HTMLElement, options: TurnstileOptions): string;
  reset(widgetId: string): void;
  remove(widgetId: string): void;
}

interface TurnstileWindow {
  turnstile?: TurnstileApi;
}

export const TURNSTILE_LOADER = new InjectionToken<() => Promise<TurnstileApi>>(
  'TURNSTILE_LOADER',
  {
    providedIn: 'root',
    factory: () => {
      const document = inject(DOCUMENT);
      let loading: Promise<TurnstileApi> | null = null;
      return () => {
        loading ??= new Promise<TurnstileApi>((resolve, reject) => {
          const script = document.createElement('script');
          script.src = TURNSTILE_SCRIPT_URL;
          script.async = true;
          script.addEventListener('load', () => {
            const api = (document.defaultView as TurnstileWindow | null)?.turnstile;
            if (api === undefined) {
              reject(new Error('the Turnstile script loaded without window.turnstile'));
            } else {
              resolve(api);
            }
          });
          script.addEventListener('error', () => {
            loading = null; // let a later mount try again
            reject(new Error('the Turnstile script failed to load'));
          });
          document.head.appendChild(script);
        });
        return loading;
      };
    },
  },
);

@Injectable({ providedIn: 'root' })
export class TurnstileService {
  private readonly load = inject(TURNSTILE_LOADER);
  private api: TurnstileApi | null = null;
  private widgetId: string | null = null;
  // Bumped by unmount(), so a mount still waiting for the script renders nothing.
  private generation = 0;
  private readonly answers = new BehaviorSubject<string | null>(null);

  async mount(element: HTMLElement, sitekey: string): Promise<void> {
    const generation = ++this.generation;
    let api: TurnstileApi;
    try {
      api = await this.load();
    } catch {
      return; // no widget: answer() times out into captcha_too_long
    }
    if (generation !== this.generation) {
      return;
    }
    this.api = api;
    this.widgetId = api.render(element, {
      sitekey,
      'refresh-expired': 'never',
      'retry-interval': 800,
      callback: (answer) => this.answers.next(answer),
      'expired-callback': () => this.reset(),
      // true: handled, so Turnstile keeps retrying on its own (as in cobalt).
      'error-callback': () => true,
    });
  }

  unmount(): void {
    this.generation++;
    if (this.api !== null && this.widgetId !== null) {
      this.api.remove(this.widgetId);
    }
    this.widgetId = null;
    this.answers.next(null);
  }

  answer(): Observable<string | null> {
    return this.answers.pipe(
      filter((answer): answer is string => answer !== null),
      take(1),
      timeout(CAPTCHA_TIMEOUT_MS),
      catchError(() => of(null)),
    );
  }

  // An answer works once: the server's siteverify call uses it up.
  reset(): void {
    this.answers.next(null);
    if (this.api !== null && this.widgetId !== null) {
      this.api.reset(this.widgetId);
    }
  }
}
