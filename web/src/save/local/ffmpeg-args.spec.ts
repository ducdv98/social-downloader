import { copyArgs } from './ffmpeg-args';

it.each([
  ['remux', ['-c:v', 'copy', '-c:a', 'copy']],
  ['merge', ['-c:v', 'copy', '-c:a', 'copy']],
  ['mute', ['-c:v', 'copy', '-an']],
] as const)('builds the stream copy arguments for %s', (type, args) => {
  expect(copyArgs(type)).toEqual(args);
});
