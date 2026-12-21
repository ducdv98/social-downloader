import { parseProgress } from './libav-wrapper';

it.each([
  ['out_time_us=350000\ntotal_size=1024\nprogress=end\n', 0.35, 1024],
  ['out_time_us=N/A\ntotal_size=N/A\n', null, null],
  ['progress=continue\n', null, null],
  ['out_time_us=0\ntotal_size=0\n', 0, 0],
] as const)('reads elapsed seconds and bytes from %s', (text, durationProcessed, size) => {
  expect(parseProgress(text, 1)).toEqual({ duration: 1, durationProcessed, size });
});
