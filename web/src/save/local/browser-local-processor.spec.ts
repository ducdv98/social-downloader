import { BrowserLocalProcessor } from './browser-local-processor';
import { type LocalJob, type LocalEvent, LocalProcessingError } from './local-processor';

class FakeWorker {
  static workers: FakeWorker[] = [];
  onmessage?: (event: { data: unknown }) => void;
  onerror?: () => void;
  postMessage = vi.fn();
  terminate = vi.fn();
  constructor() {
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
  FakeWorker.workers = [];
  vi.stubGlobal('Worker', FakeWorker);
});
afterEach(() => vi.unstubAllGlobals());

it('downloads, converts, and saves the named and typed result', () => {
  const { events, subscription } = run();
  const [fetch] = FakeWorker.workers;
  fetch.send({ percent: 25, size: 1 });
  fetch.send(file);
  expect(fetch.terminate).toHaveBeenCalledOnce();
  const converter = FakeWorker.workers[1];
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
  if (stage === 'convert') FakeWorker.workers[0].send(file);
  subscription.unsubscribe();
  for (const worker of FakeWorker.workers) expect(worker.terminate).toHaveBeenCalledOnce();
});

it.each([true, false])('maps worker failure (bare event %s)', (bare) => {
  const { error } = run();
  const [worker] = FakeWorker.workers;
  if (bare) worker.onerror?.();
  else worker.send({ error: 'queue.fetch.network' });
  expect(error.mock.calls[0][0]).toBeInstanceOf(LocalProcessingError);
  expect(error.mock.calls[0][0].code).toBe(bare ? 'queue.generic_error' : 'queue.fetch.network');
  expect(worker.terminate).toHaveBeenCalledOnce();
});

it.each<LocalJob>([
  { ...job, type: 'mute' },
  { ...job, tunnel: ['a', 'b'] },
])('rejects unsupported jobs before creating a worker', (input) => {
  expect(run(input).error).toHaveBeenCalledWith(
    expect.objectContaining({ code: 'queue.ffmpeg.unsupported_type' }),
  );
  expect(FakeWorker.workers).toHaveLength(0);
});
