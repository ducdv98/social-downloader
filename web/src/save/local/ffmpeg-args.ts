export type CopyType = 'remux' | 'merge' | 'mute';

export function copyArgs(type: CopyType): readonly string[] {
  return type === 'mute' ? ['-c:v', 'copy', '-an'] : ['-c:v', 'copy', '-c:a', 'copy'];
}
