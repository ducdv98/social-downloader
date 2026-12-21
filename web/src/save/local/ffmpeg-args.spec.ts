import { copyArgs, ffmpegArgs, metadataArgs } from './ffmpeg-args';

it.each([
  ['remux', ['-c:v', 'copy', '-c:a', 'copy']],
  ['merge', ['-c:v', 'copy', '-c:a', 'copy']],
  ['mute', ['-c:v', 'copy', '-an']],
] as const)('builds the stream copy arguments for %s', (type, args) => {
  expect(copyArgs(type)).toEqual(args);
});

it.each([
  'album',
  'composer',
  'genre',
  'copyright',
  'title',
  'artist',
  'album_artist',
  'track',
  'date',
])('writes %s as file metadata', (key) => {
  expect(metadataArgs({ [key]: 'tag' })).toEqual(['-metadata', key + '=tag']);
});

it.each([
  [undefined, []],
  [{}, []],
  [{ title: '', unknown: 'discard' }, ['-metadata', 'title=']],
  [{ title: 42, artist: null }, []],
  [
    { artist: 'a', sublanguage: 'e\tg', title: 'b' },
    ['-metadata', 'artist=a', '-metadata:s:s:0', 'language=eg', '-metadata', 'title=b'],
  ],
  [
    { title: 'x' + String.fromCharCode(0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11) + 'y' },
    ['-metadata', 'title=x\n\vy'],
  ],
] as const)('filters and sanitizes metadata %j', (metadata, expected) => {
  // The wire response may contain values outside the generated schema.
  expect(metadataArgs(metadata as Parameters<typeof metadataArgs>[0])).toEqual(expected);
});

it.each(['merge', 'remux', 'mute'] as const)('appends metadata after %s copy arguments', (type) => {
  expect(ffmpegArgs(type, { title: 'tag' })).toEqual([...copyArgs(type), '-metadata', 'title=tag']);
});
