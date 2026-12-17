import { Injectable, inject, signal } from '@angular/core';
import { Observable, concat, map, of } from 'rxjs';
import { ApiService } from '../api/api.service';
import type { ApiResponse, ErrorInfo, PickerItem } from '../api/contract';
import { Downloader, isHttpUrl } from './download';
import {
  LOCAL_PROCESSING_UNSUPPORTED,
  TUNNEL_PROBE,
  UNKNOWN_RESPONSE,
  errorMessage,
} from './errors';

export type SaveDialog =
  | { readonly kind: 'error'; readonly message: string }
  | {
      readonly kind: 'picker';
      readonly items: readonly PickerItem[];
      readonly audio: string | null;
    }
  | { readonly kind: 'saving'; readonly url: string };

export type SaveStep = 'check' | 'done' | 'error';

// cobalt web/src/lib/api/saving-handler.ts: one dispatch on `status`. Each
// Observable emits the button states in order, then completes; it never errors.
@Injectable()
export class SavingHandler {
  private readonly api = inject(ApiService);
  private readonly downloader = inject(Downloader);
  private readonly state = signal<SaveDialog | null>(null);
  readonly dialog = this.state.asReadonly();

  save(response: ApiResponse): Observable<SaveStep> {
    switch (response.status) {
      case 'error':
        return of(this.fail(response.error));
      case 'redirect':
        if (!isHttpUrl(response.url)) {
          return of(this.fail({ code: UNKNOWN_RESPONSE }));
        }
        return of(this.download(response.url));
      case 'tunnel': {
        const url = response.url;
        if (!isHttpUrl(url)) {
          return of(this.fail({ code: UNKNOWN_RESPONSE }));
        }
        return concat(
          of('check' as const),
          this.api
            .probeTunnel(url)
            .pipe(map((ok) => (ok ? this.download(url) : this.fail({ code: TUNNEL_PROBE })))),
        );
      }
      case 'picker': {
        const items = response.picker.filter((item) => isHttpUrl(item.url));
        if (items.length === 0) {
          return of(this.fail({ code: UNKNOWN_RESPONSE }));
        }
        const audio =
          response.audio !== undefined && isHttpUrl(response.audio) ? response.audio : null;
        this.state.set({ kind: 'picker', items, audio });
        return of('done');
      }
      case 'local-processing':
        return of(this.fail({ code: LOCAL_PROCESSING_UNSUPPORTED }));
      default:
        // Types say this can't happen, but nothing checks a 200 body at runtime.
        return of(this.fail({ code: UNKNOWN_RESPONSE }));
    }
  }

  closeDialog(): void {
    this.state.set(null);
  }

  private download(url: string): 'done' {
    if (!this.downloader.open(url)) {
      this.state.set({ kind: 'saving', url });
    }
    return 'done';
  }

  private fail(error: ErrorInfo): 'error' {
    this.state.set({ kind: 'error', message: errorMessage(error) });
    return 'error';
  }
}
