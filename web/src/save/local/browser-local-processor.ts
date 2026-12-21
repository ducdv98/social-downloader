import { Injectable } from '@angular/core';
import { Observable } from 'rxjs';
import {
  type LocalEvent,
  type LocalJob,
  LocalProcessingError,
  type LocalProcessor,
} from './local-processor';
import type {
  ConvertProgress,
  ConvertRequest,
  FetchProgress,
  WorkerReply,
} from './worker-messages';

@Injectable({ providedIn: 'root' })
export class BrowserLocalProcessor implements LocalProcessor {
  process(job: LocalJob): Observable<LocalEvent> {
    return new Observable((subscriber) => {
      const fail = (code: string) => subscriber.error(new LocalProcessingError(code));
      const { type, tunnel } = job;
      if (
        (type !== 'remux' && type !== 'mute' && type !== 'merge') ||
        tunnel.length !== (type === 'merge' ? 2 : 1)
      )
        return fail('queue.ffmpeg.unsupported_type');

      const copyType = type;
      let active: Worker | undefined;
      // getRandomValues also works on HTTP origins that use the memory fallback.
      const jobName = 'local-' + crypto.getRandomValues(new Uint32Array(4)).join('-');
      const names: string[] = [];
      const files: File[] = [];
      function workerName(stage: string): string {
        const name = jobName + '-' + stage;
        names.push(name);
        return name;
      }

      subscriber.add(() => {
        active?.terminate();
        // Termination can interrupt the worker before its finally block.
        void navigator.storage
          ?.getDirectory?.()
          .then((root) => Promise.allSettled(names.map((name) => root.removeEntry(name))))
          .catch(() => undefined);
      });

      function listen<P extends object>(
        worker: Worker,
        onProgress: (p: P) => void,
        onFile: (file: File) => void,
      ) {
        active = worker;
        worker.onerror = () => fail('queue.generic_error');
        worker.onmessage = ({ data }: MessageEvent<WorkerReply<P>>) => {
          if (subscriber.closed || worker !== active) return;
          if (data instanceof File) {
            worker.terminate();
            active = undefined;
            try {
              onFile(data);
            } catch {
              fail('queue.generic_error');
            }
          } else if ('error' in data) fail(data.error);
          else onProgress(data);
        };
      }

      function convert() {
        const worker = new Worker(new URL('./ffmpeg.worker', import.meta.url), {
          type: 'module',
          name: workerName('convert'),
        });
        listen<ConvertProgress>(
          worker,
          ({ duration, durationProcessed }) => {
            const percent =
              duration && duration > 0 && durationProcessed !== null
                ? Math.max(0, Math.min(100, (durationProcessed / duration) * 100))
                : null;
            subscriber.next({ kind: 'progress', stage: 'convert', percent });
          },
          (converted) => {
            subscriber.next({ kind: 'progress', stage: 'save', percent: null });
            subscriber.next({
              kind: 'done',
              file: new File([converted], job.output.filename, { type: job.output.type }),
            });
            subscriber.complete();
          },
        );
        subscriber.next({ kind: 'progress', stage: 'convert', percent: null });
        worker.postMessage({ files, type: copyType, output: job.output } satisfies ConvertRequest);
      }

      function download(index: number) {
        const worker = new Worker(new URL('./fetch.worker', import.meta.url), {
          type: 'module',
          name: workerName('fetch-' + index),
        });
        listen<FetchProgress>(
          worker,
          ({ percent }) =>
            subscriber.next({
              kind: 'progress',
              stage: 'download',
              percent: percent === null ? null : ((index + percent / 100) / tunnel.length) * 100,
            }),
          (file) => {
            files.push(file);
            if (files.length === tunnel.length) convert();
            else download(index + 1);
          },
        );
        subscriber.next({ kind: 'progress', stage: 'download', percent: null });
        worker.postMessage({ url: tunnel[index] });
      }

      try {
        download(0);
      } catch {
        fail('queue.generic_error');
      }
    });
  }
}
