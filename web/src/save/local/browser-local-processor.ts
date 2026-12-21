import { Injectable } from '@angular/core';
import { type Observable, throwError } from 'rxjs';
import {
  type LocalEvent,
  type LocalJob,
  LocalProcessingError,
  type LocalProcessor,
} from './local-processor';

@Injectable({ providedIn: 'root' })
export class BrowserLocalProcessor implements LocalProcessor {
  process(job: LocalJob): Observable<LocalEvent> {
    void job; // Part B will run this job in the browser.
    return throwError(() => new LocalProcessingError('error.api.local_processing.unsupported'));
  }
}
