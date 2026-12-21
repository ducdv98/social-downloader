import type { LocalJob } from './local-processor';
import type { FileMetadata } from '../../api/contract';

export type CopyType = 'remux' | 'merge' | 'mute';

export function copyArgs(type: CopyType): readonly string[] {
  return type === 'mute' ? ['-c:v', 'copy', '-an'] : ['-c:v', 'copy', '-c:a', 'copy'];
}

const metadataKeys = new Set<string>([
  'album',
  'composer',
  'genre',
  'copyright',
  'title',
  'artist',
  'album_artist',
  'track',
  'date',
  'sublanguage',
] satisfies (keyof FileMetadata)[]);

export function metadataArgs(metadata: FileMetadata | undefined): readonly string[] {
  return Object.entries(metadata ?? {}).flatMap(([key, value]) => {
    if (!metadataKeys.has(key) || typeof value !== 'string') return [];
    // eslint-disable-next-line no-control-regex
    const cleaned = value.replace(/[\u0000-\u0009]/g, '');
    return key === 'sublanguage'
      ? ['-metadata:s:s:0', `language=${cleaned}`]
      : ['-metadata', `${key}=${cleaned}`];
  });
}

const audioFormats = new Set(['mp3', 'm4a', 'ogg', 'opus', 'wav']);

export function buildFfmpegArgs(job: LocalJob): readonly string[] | null {
  const { type, audio, output } = job;
  switch (type) {
    case 'remux':
    case 'merge':
    case 'mute': {
      const args = [...copyArgs(type)];
      if (output.subtitles)
        args.push('-c:s', output.filename.endsWith('.mp4') ? 'mov_text' : 'webvtt');
      return [...args, ...metadataArgs(output.metadata)];
    }
    case 'gif':
      return [
        '-vf',
        // ffmpeg's documented palette recipe: one palette per clip, then dithered frames.
        'scale=iw:ih:flags=lanczos,split[a][b];[a]palettegen[pal];[b][pal]paletteuse',
        '-loop',
        '0',
        '-f',
        'gif',
      ];
    case 'audio': {
      if (!audio || !audioFormats.has(audio.format)) return null;
      const { format, bitrate } = audio;
      const args: string[] = [];
      if (audio.cover && format === 'mp3') {
        args.push('-map', '0', '-map', '1');
        if (audio.cropCover) args.push('-c:v', 'mjpeg', '-vf', 'scale=-1:720,crop=720:720');
        else args.push('-c:v', 'copy');
      } else {
        args.push('-vn');
      }
      args.push(
        ...(audio.copy ? ['-c:a', 'copy'] : ['-b:a', bitrate + 'k']),
        ...metadataArgs(output.metadata),
      );
      if (format === 'mp3' && bitrate === '8') args.push('-ar', '12000');
      if (format === 'opus') args.push('-vbr', 'off');
      return [...args, '-f', format === 'm4a' ? 'ipod' : format];
    }
  }
}
