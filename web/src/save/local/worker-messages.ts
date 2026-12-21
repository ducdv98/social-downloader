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
  file: File;
  output: { type: string; filename: string };
}
