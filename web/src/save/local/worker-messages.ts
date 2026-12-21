import type { LocalErrorCode } from './error-codes';

export interface FetchProgress {
  percent: number | null;
  size: number;
}

export interface ConvertProgress {
  durationProcessed: number | null;
  duration: number | null;
  size: number | null;
}

export type WorkerReply<P> = P | File | { ready: true } | { error: LocalErrorCode };

export type LibAVVariant = 'remux' | 'encode';

export interface ConvertRequest {
  files: File[];
  variant: LibAVVariant;
  args: readonly string[];
  output: { type: string; filename: string };
}
