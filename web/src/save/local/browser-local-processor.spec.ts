import { BrowserLocalProcessor } from './browser-local-processor';
import { type LocalJob, type LocalEvent, LocalProcessingError } from './local-processor';

class FakeWorker {
  static workers: FakeWorker[] = [];
  onmessage?: (event: { data: unknown }) => void;
  onerror?: () => void;
  postMessage = vi.fn();
  terminate = vi.fn();
  constructor(
    _url: URL,
    readonly options: WorkerOptions,
  ) {
    FakeWorker.workers.push(this);
  }
  send(data: unknown): void {
    this.onmessage?.({ data });
  }
}

const job: LocalJob = {
  status: 'local-processing',
  type: 'remux',
  service: 'test',
  tunnel: ['https://cdn.test/in'],
  output: { type: 'video/mp4', filename: 'out.mp4' },
};
const audio = { format: 'mp3', bitrate: '128', copy: false };
const subtitles = { ...job.output, subtitles: true };
const file = new File(['data'], 'input');

function run(input = job) {
  const events: LocalEvent[] = [];
  const error = vi.fn();
  const subscription = new BrowserLocalProcessor()
    .process(input)
    .subscribe({ next: (event) => events.push(event), error });
  return { events, error, subscription };
}

beforeEach(() => {
  vi.useFakeTimers();
  FakeWorker.workers = [];
  vi.stubGlobal('Worker', FakeWorker);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it('downloads, converts, and saves the named and typed result', () => {
  const { events, subscription } = run();
  const [fetch] = FakeWorker.workers;
  fetch.send({ ready: true });
  fetch.send({ percent: 25, size: 1 });
  fetch.send(file);
  expect(fetch.terminate).toHaveBeenCalledOnce();
  const converter = FakeWorker.workers[1];
  converter.send({ ready: true });
  converter.send({ duration: null, durationProcessed: 0, size: 0 });
  converter.send({ duration: 4, durationProcessed: 2, size: 1 });
  converter.send(file);
  expect(events).toContainEqual({ kind: 'progress', stage: 'download', percent: 25 });
  expect(events.slice(-4)).toEqual([
    { kind: 'progress', stage: 'convert', percent: null },
    { kind: 'progress', stage: 'convert', percent: 50 },
    { kind: 'progress', stage: 'save', percent: null },
    {
      kind: 'done',
      file: expect.objectContaining({ name: 'out.mp4', type: 'video/mp4', size: 4 }),
    },
  ]);
  expect(subscription.closed).toBe(true);
  expect(converter.terminate).toHaveBeenCalledOnce();
});

it.each(['fetch', 'convert'])('terminates during %s on unsubscribe', (stage) => {
  const { subscription } = run();
  if (stage === 'convert') {
    FakeWorker.workers[0].send({ ready: true });
    FakeWorker.workers[0].send(file);
  }
  subscription.unsubscribe();
  for (const worker of FakeWorker.workers) expect(worker.terminate).toHaveBeenCalledOnce();
});

it.each([true, false])('maps worker failure (bare event %s)', (bare) => {
  const { error } = run();
  const [worker] = FakeWorker.workers;
  worker.send({ ready: true });
  if (bare) worker.onerror?.();
  else worker.send({ error: 'queue.fetch.network' });
  expect(error.mock.calls[0][0]).toBeInstanceOf(LocalProcessingError);
  expect(error.mock.calls[0][0].code).toBe(bare ? 'queue.generic_error' : 'queue.fetch.network');
  expect(worker.terminate).toHaveBeenCalledOnce();
});

it.each<LocalJob>([
  { ...job, type: 'merge' },
  { ...job, type: 'mute', tunnel: [] },
  { ...job, type: 'audio', audio, tunnel: ['media', 'extra'] },
  { ...job, type: 'audio', audio: { ...audio, cover: true } },
  { ...job, type: 'gif', tunnel: [] },
  { ...job, type: 'gif', output: subtitles, tunnel: ['media', 'extra'] },
  { ...job, output: subtitles },
  { ...job, type: 'merge', output: subtitles, tunnel: ['video', 'audio'] },
  { ...job, type: 'mute', output: subtitles, tunnel: ['media', 'subs', 'extra'] },
  { ...job, tunnel: ['a', 'b'] },
])('rejects unsupported jobs before creating a worker', (input) => {
  expect(run(input).error).toHaveBeenCalledWith(
    expect.objectContaining({ code: 'queue.ffmpeg.unsupported_type' }),
  );
  expect(FakeWorker.workers).toHaveLength(0);
});

it('rejects audio without conversion arguments before fetching', () => {
  expect(run({ ...job, type: 'audio' }).error).toHaveBeenCalledWith(
    new LocalProcessingError('queue.ffmpeg.no_args'),
  );
  expect(FakeWorker.workers).toHaveLength(0);
});

const merge: LocalJob = {
  ...job,
  type: 'merge',
  tunnel: ['video', 'audio'],
  output: { ...job.output, metadata: { title: 'Example' } },
};

it('fetches each merge input in order, reports whole-job progress, then converts both', () => {
  const { events } = run(merge);
  const workers = FakeWorker.workers;
  expect(workers).toHaveLength(1);
  workers[0].send({ ready: true });
  expect(workers[0].postMessage).toHaveBeenCalledWith({ url: 'video' });
  workers[0].send({ percent: 60, size: 3 });
  workers[0].send(file);
  expect(workers).toHaveLength(2);
  workers[1].send({ ready: true });
  expect(workers[1].postMessage).toHaveBeenCalledWith({ url: 'audio' });
  workers[1].send({ percent: null, size: 1 });
  workers[1].send({ percent: 20, size: 2 });
  expect(events).toEqual(
    [null, 30, null, null, 60].map((percent) => ({
      kind: 'progress',
      stage: 'download',
      percent,
    })),
  );
  const audio = new File(['audio'], 'track');
  workers[1].send(audio);
  workers[2].send({ ready: true });
  const request = workers[2].postMessage.mock.calls[0][0];
  expect(request).toEqual({
    files: [file, audio],
    variant: 'remux',
    args: ['-c:v', 'copy', '-c:a', 'copy', '-metadata', 'title=Example'],
    output: merge.output,
  });
  expect(request.files[0]).toBe(file);
  expect(request.files[1]).toBe(audio);
  const names = workers.map((worker) => worker.options.name);
  expect(names.every(Boolean)).toBe(true);
  expect(new Set(names).size).toBe(3);
  workers[2].send(file);
  for (const worker of workers) expect(worker.terminate).toHaveBeenCalledOnce();
});

it.each<[LocalJob, 'encode' | 'remux']>([
  [job, 'remux'],
  [{ ...job, type: 'mute' }, 'remux'],
  [{ ...job, type: 'gif' }, 'encode'],
  [{ ...job, type: 'audio', audio }, 'encode'],
  [
    { ...job, type: 'audio', audio: { ...audio, cover: true }, tunnel: ['song', 'cover'] },
    'encode',
  ],
  [{ ...job, output: subtitles, tunnel: ['video', 'subtitles'] }, 'remux'],
  [{ ...merge, output: subtitles, tunnel: ['video', 'audio', 'subtitles'] }, 'remux'],
  [{ ...job, type: 'mute', output: subtitles, tunnel: ['video', 'subtitles'] }, 'remux'],
])('converts %j in API order using %s', (input, variant) => {
  run(input);
  const files = input.tunnel.map((url, i) => {
    const worker = FakeWorker.workers[i];
    worker.send({ ready: true });
    expect(worker.postMessage).toHaveBeenCalledWith({ url });
    const source = new File([url], url);
    worker.send(source);
    return source;
  });
  const converter = FakeWorker.workers[files.length];
  converter.send({ ready: true });
  const request = converter.postMessage.mock.calls[0][0];
  expect(request.variant).toBe(variant);
  expect(request.files).toHaveLength(files.length);
  files.forEach((source, index) => expect(request.files[index]).toBe(source));
});

it('cancels the second fetch and cleans up both storage names', async () => {
  const removeEntry = vi.fn();
  vi.stubGlobal('navigator', { storage: { getDirectory: async () => ({ removeEntry }) } });
  const { subscription } = run(merge);
  FakeWorker.workers[0].send({ ready: true });
  FakeWorker.workers[0].send(file);
  const workers = FakeWorker.workers;
  subscription.unsubscribe();
  workers[1].send(file);
  expect(workers).toHaveLength(2);
  await Promise.resolve();
  for (const worker of workers) {
    expect(worker.terminate).toHaveBeenCalledOnce();
    expect(removeEntry).toHaveBeenCalledWith(worker.options.name);
  }
});

describe('worker startup', () => {
  function startConverter() {
    const result = run();
    const [fetch] = FakeWorker.workers;
    fetch.send({ ready: true });
    fetch.send(file);
    return result;
  }

  it.each([0, 1])('starts work after %i silent converter attempts', (silent) => {
    const { events, error, subscription } = startConverter();
    const progress = [...events];
    vi.advanceTimersByTime(4000 * silent + 3999);
    const converter = FakeWorker.workers[1 + silent];
    expect(converter.postMessage).not.toHaveBeenCalled();
    converter.send({ ready: true });
    expect(converter.postMessage).toHaveBeenCalledOnce();
    vi.advanceTimersByTime(12000);
    expect(events).toEqual(progress);
    expect(error).not.toHaveBeenCalled();
    subscription.unsubscribe();
    expect(FakeWorker.workers).toHaveLength(2 + silent);
    for (const worker of FakeWorker.workers) expect(worker.terminate).toHaveBeenCalledOnce();
  });

  it('fails at 12 seconds and terminates all three silent attempts', () => {
    const { error } = startConverter();
    vi.advanceTimersByTime(11999);
    expect(error).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(error).toHaveBeenCalledWith(new LocalProcessingError('queue.worker_didnt_start'));
    expect(FakeWorker.workers).toHaveLength(4);
    for (const worker of FakeWorker.workers) expect(worker.terminate).toHaveBeenCalledOnce();
  });

  it('cannot retry a silent fetch after cancellation', () => {
    run().subscription.unsubscribe();
    vi.advanceTimersByTime(12000);
    expect(FakeWorker.workers).toHaveLength(1);
    expect(FakeWorker.workers[0].terminate).toHaveBeenCalledOnce();
  });
});

it.each(['queue.fetch.bad_response', 'queue.fetch.network'])(
  'aborts a merge on second input failure %s',
  (code) => {
    const { events, error } = run(merge);
    const workers = FakeWorker.workers;
    workers[0].send({ ready: true });
    workers[0].send(file);
    workers[1].send({ ready: true });
    workers[1].send({ error: code });
    workers[1].send(file);
    expect(error).toHaveBeenCalledWith(expect.objectContaining({ code }));
    expect(events.some((event) => event.kind === 'done')).toBe(false);
    expect(workers).toHaveLength(2);
    for (const worker of workers) expect(worker.terminate).toHaveBeenCalledOnce();
  },
);
