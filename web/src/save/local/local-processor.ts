import { Injectable, inject } from '@angular/core';
import type { Observable } from 'rxjs';
import type { ApiResponse } from '../../api/contract';
import { BrowserLocalProcessor } from './browser-local-processor';

import type { LocalErrorCode } from './error-codes';

export type LocalJob = Extract<ApiResponse, { status: 'local-processing' }>;
export type LocalStage = 'download' | 'convert' | 'save';

export interface LocalProgress {
  readonly kind: 'progress';
  readonly stage: LocalStage;
  /** Percentage from 0 to 100, or null when the total is unknown. */
  readonly percent: number | null;
}

export interface LocalDone {
  readonly kind: 'done';
  readonly file: File;
}

export type LocalEvent = LocalProgress | LocalDone;

export class LocalProcessingError extends Error {
  constructor(readonly code: LocalErrorCode) {
    super(code);
  }
}

@Injectable({ providedIn: 'root', useFactory: () => inject(BrowserLocalProcessor) })
export abstract class LocalProcessor {
  /** Unsubscribe to cancel the job and release its resources. */
  abstract process(job: LocalJob): Observable<LocalEvent>;
}
