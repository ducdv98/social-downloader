import { Injectable } from '@angular/core';
import { Observable } from 'rxjs';
import {
  type LocalEvent,
  type LocalJob,
  LocalProcessingError,
  type LocalProcessor,
} from './local-processor';
import { buildFfmpegArgs } from './ffmpeg-args';
import type { LocalErrorCode } from './error-codes';
import type {
  ConvertProgress,
  ConvertRequest,
  FetchProgress,
  WorkerReply,
} from './worker-messages';

const WORKER_START = { timeoutMs: 4000, maxAttempts: 3 } as const;

@Injectable({ providedIn: 'root' })
export class BrowserLocalProcessor implements LocalProcessor {
  protected readonly workerStart: { timeoutMs: number; maxAttempts: number } = WORKER_START;

  process(job: LocalJob): Observable<LocalEvent> {
    const { timeoutMs, maxAttempts } = this.workerStart;
    return new Observable((subscriber) => {
      const fail = (code: LocalErrorCode) => subscriber.error(new LocalProcessingError(code));
      const { type, tunnel } = job;
      const variant = type === 'audio' || type === 'gif' ? 'encode' : 'remux';
      const primaryCount = { remux: 1, merge: 2, mute: 1, audio: 1, gif: 1 }[type];
      const hasExtra =
        type === 'audio' ? job.audio?.cover : variant === 'remux' && job.output.subtitles;
      if (tunnel.length !== primaryCount + (hasExtra ? 1 : 0))
        return fail('queue.ffmpeg.unsupported_type');
      const args = buildFfmpegArgs(job);
      if (!args) return fail('queue.ffmpeg.no_args');

      let active: Worker | undefined;
      let startTimer: ReturnType<typeof setTimeout> | undefined;
      // getRandomValues also works on HTTP origins that use the memory fallback.
      const jobName = 'local-' + crypto.getRandomValues(new Uint32Array(4)).join('-');
      const names: string[] = [];
      const files: File[] = [];
      // Preserve API order: the media is input0, with any cover or subtitles last.
      const request: ConvertRequest = { files, variant, args, output: job.output };
      function workerName(stage: string): string {
        const name = jobName + '-' + stage;
        names.push(name);
        return name;
      }

      subscriber.add(() => {
        clearTimeout(startTimer);
        active?.terminate();
        // Termination can interrupt the worker before its finally block.
        void navigator.storage
          ?.getDirectory?.()
          .then((root) => Promise.allSettled(names.map((name) => root.removeEntry(name))))
          .catch(() => undefined);
      });

      function startWorker<P extends object>(
        create: () => Worker,
        request: ConvertRequest | { url: string },
        onProgress: (p: P) => void,
        onFile: (file: File) => void,
      ) {
        function start(attempt: number): void {
          if (subscriber.closed) return;
          let worker: Worker;
          try {
            worker = create();
          } catch {
            fail('queue.worker_didnt_start');
            return;
          }
          active = worker;
          let ready = false;
          startTimer = setTimeout(() => {
            if (attempt === maxAttempts) return fail('queue.worker_didnt_start');
            worker.terminate();
            active = undefined;
            start(attempt + 1);
          }, timeoutMs);

          worker.onerror = () => {
            if (worker === active && ready) fail('queue.generic_error');
            // Before ready, the startup deadline handles a failed module load.
          };
          worker.onmessage = ({ data }: MessageEvent<WorkerReply<P>>) => {
            if (subscriber.closed || worker !== active) return;
            try {
              if ('ready' in data) {
                if (!ready) {
                  ready = true;
                  clearTimeout(startTimer);
                  worker.postMessage(request);
                }
                return;
              }
              if (!ready) return;
              if (data instanceof File) {
                worker.terminate();
                active = undefined;
                onFile(data);
              } else if ('error' in data) fail(data.error);
              else onProgress(data);
            } catch {
              fail('queue.generic_error');
            }
          };
        }
        start(1);
      }

      function convert() {
        subscriber.next({ kind: 'progress', stage: 'convert', percent: null });
        startWorker<ConvertProgress>(
          () =>
            new Worker(new URL('./ffmpeg.worker', import.meta.url), {
              type: 'module',
              name: workerName('convert'),
            }),
          request,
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
      }

      function download(index: number) {
        subscriber.next({ kind: 'progress', stage: 'download', percent: null });
        startWorker<FetchProgress>(
          () =>
            new Worker(new URL('./fetch.worker', import.meta.url), {
              type: 'module',
              name: workerName('fetch-' + index),
            }),
          { url: tunnel[index] },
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
      }

      try {
        download(0);
      } catch {
        fail('queue.generic_error');
      }
    });
  }
}
