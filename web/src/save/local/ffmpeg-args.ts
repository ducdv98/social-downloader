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

export function ffmpegArgs(type: CopyType, metadata: FileMetadata | undefined): readonly string[] {
  return [...copyArgs(type), ...metadataArgs(metadata)];
}
