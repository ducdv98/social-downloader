import { Injectable, inject, signal } from '@angular/core';
import {
  Observable,
  catchError,
  concat,
  defer,
  finalize,
  first,
  map,
  of,
  startWith,
  tap,
} from 'rxjs';
import { ApiService } from '../api/api.service';
import type { ApiResponse, ErrorInfo, PickerItem } from '../api/contract';
import { Downloader, isHttpUrl } from './download';
import { TUNNEL_PROBE, UNKNOWN_RESPONSE, errorMessage } from './errors';
import {
  type LocalDone,
  type LocalJob,
  LocalProcessingError,
  LocalProcessor,
  type LocalStage,
} from './local/local-processor';

export type SaveDialog =
  | { readonly kind: 'processing'; readonly stage: LocalStage; readonly percent: number | null }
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
  private readonly processor = inject(LocalProcessor);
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
        return this.processLocal(response);
      default:
        // Types say this can't happen, but nothing checks a 200 body at runtime.
        return of(this.fail({ code: UNKNOWN_RESPONSE }));
    }
  }

  closeDialog(): void {
    this.state.set(null);
  }

  private processLocal(job: LocalJob): Observable<SaveStep> {
    return defer(() => {
      let progressDialog: SaveDialog | undefined;
      return this.processor.process(job).pipe(
        tap((event) => {
          if (event.kind === 'progress') {
            progressDialog = { kind: 'processing', stage: event.stage, percent: event.percent };
            this.state.set(progressDialog);
          }
        }),
        first((event): event is LocalDone => event.kind === 'done'),
        map(({ file }) => {
          this.downloader.saveFile(file);
          this.closeDialog();
          return 'done' as const;
        }),
        finalize(() => {
          if (this.state() === progressDialog) {
            this.closeDialog();
          }
        }),
      );
    }).pipe(
      catchError((error: unknown) =>
        of(
          this.fail({
            code: error instanceof LocalProcessingError ? error.code : UNKNOWN_RESPONSE,
          }),
        ),
      ),
      startWith('check' as const),
    );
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
