import type { FileMetadata } from '../../api/contract';
import type { CopyType } from './ffmpeg-args';

export interface FetchProgress {
  percent: number | null;
  size: number;
}

export interface ConvertProgress {
  durationProcessed: number | null;
  duration: number | null;
  size: number | null;
}

export type WorkerReply<P> = P | File | { error: string };

export interface ConvertRequest {
  files: File[];
  type: CopyType;
  output: { type: string; filename: string; metadata?: FileMetadata };
}
