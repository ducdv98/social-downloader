import { openStorage, retype } from './storage';
import type { FetchProgress, WorkerReply } from './worker-messages';

declare const self: DedicatedWorkerGlobalScope;
const send = (reply: WorkerReply<FetchProgress>) => self.postMessage(reply);

self.onmessage = async ({ data }: MessageEvent<{ url: string }>) => {
  try {
    const response = await fetch(data.url);
    if (!response.ok) return send({ error: 'queue.fetch.bad_response' });
    const reader = response.body?.getReader();
    if (!reader) return send({ error: 'queue.fetch.network' });
    const length = Number(
      response.headers.get('Content-Length') ?? response.headers.get('Estimated-Content-Length'),
    );
    const total = Number.isSafeInteger(length) && length > 0 ? length : 0;
    const storage = await openStorage(total, self.name);
    let size = 0;
    let file: File;
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        storage.write(value, size);
        size += value.length;
        send({ percent: total ? Math.min(100, Math.round((size / total) * 100)) : null, size });
      }
      file = retype(await storage.finish(), response.headers.get('Content-Type') ?? '');
    } finally {
      await storage.dispose();
    }
    send(file);
  } catch {
    send({ error: 'queue.fetch.network' });
  }
};

send({ ready: true });
