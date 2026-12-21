import type { LocalJob } from './local-processor';
import { buildFfmpegArgs, copyArgs, metadataArgs } from './ffmpeg-args';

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

const job: LocalJob = {
  status: 'local-processing',
  type: 'audio',
  service: 'test',
  tunnel: ['source'],
  output: { type: 'audio/mpeg', filename: 'song.mp3' },
};
const audio = { format: 'mp3', bitrate: '128', copy: false };

it.each(['merge', 'remux', 'mute'] as const)('appends metadata after %s copy arguments', (type) => {
  expect(
    buildFfmpegArgs({ ...job, type, output: { ...job.output, metadata: { title: 'tag' } } }),
  ).toEqual([...copyArgs(type), '-metadata', 'title=tag']);
});

it.each([
  ['remux', 'movie.mp4', 'mov_text'],
  ['merge', 'movie.webm', 'webvtt'],
  ['mute', 'movie.mkv', 'webvtt'],
] as const)('adds subtitles before metadata for %s into %s', (type, filename, codec) => {
  const output = { ...job.output, filename, subtitles: true, metadata: { sublanguage: 'eng' } };
  expect(buildFfmpegArgs({ ...job, type, output })).toEqual([
    ...copyArgs(type),
    '-c:s',
    codec,
    '-metadata:s:s:0',
    'language=eng',
  ]);
});

it.each([
  [{}, ['-vn', '-b:a', '128k', '-f', 'mp3']],
  [{ bitrate: '8' }, ['-vn', '-b:a', '8k', '-ar', '12000', '-f', 'mp3']],
  [{ format: 'opus', bitrate: '8' }, ['-vn', '-b:a', '8k', '-vbr', 'off', '-f', 'opus']],
  [{ format: 'm4a', copy: true }, ['-vn', '-c:a', 'copy', '-f', 'ipod']],
  [{ format: 'ogg', cover: true, bitrate: '96' }, ['-vn', '-b:a', '96k', '-f', 'ogg']],
  [{ format: 'wav', bitrate: '320' }, ['-vn', '-b:a', '320k', '-f', 'wav']],
  [
    { cover: true, bitrate: '256' },
    ['-map', '0', '-map', '1', '-c:v', 'copy', '-b:a', '256k', '-f', 'mp3'],
  ],
  [
    { cover: true, cropCover: true, bitrate: '64' },
    [
      '-map',
      '0',
      '-map',
      '1',
      '-c:v',
      'mjpeg',
      '-vf',
      'scale=-1:720,crop=720:720',
      '-b:a',
      '64k',
      '-f',
      'mp3',
    ],
  ],
] as const)('builds audio arguments for %j', (options, expected) => {
  expect(buildFfmpegArgs({ ...job, audio: { ...audio, ...options } })).toEqual(expected);
});

it('places audio metadata before format-specific flags', () => {
  expect(
    buildFfmpegArgs({
      ...job,
      audio: { ...audio, format: 'opus' },
      output: { ...job.output, metadata: { title: 'tag' } },
    }),
  ).toEqual(['-vn', '-b:a', '128k', '-metadata', 'title=tag', '-vbr', 'off', '-f', 'opus']);
});

it.each([undefined, { ...audio, format: 'unknown' }])('rejects unusable audio info %j', (audio) => {
  expect(buildFfmpegArgs({ ...job, audio })).toBeNull();
});

it.each([undefined, { title: 'tag' }])('builds a looping GIF for metadata %j', (metadata) => {
  expect(buildFfmpegArgs({ ...job, type: 'gif', output: { ...job.output, metadata } })).toEqual([
    '-vf',
    'scale=iw:ih:flags=lanczos,split[a][b];[a]palettegen[pal];[b][pal]paletteuse',
    '-loop',
    '0',
    '-f',
    'gif',
  ]);
});
