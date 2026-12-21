import type LibAV from '@imput/libav.js-remux-cli';
import { openStorage, retype } from './storage';
import type { ConvertProgress, ConvertRequest, LibAVVariant } from './worker-messages';

interface Probe {
  streams?: readonly { codec_type?: string }[];
  format?: { duration?: string };
}

export function missingAudioChannel(
  fileCount: number,
  outputType: string,
  streams: Probe['streams'],
): boolean {
  return (
    fileCount === 1 &&
    outputType.startsWith('audio') &&
    streams !== undefined &&
    streams.length > 0 &&
    streams.every((stream) => stream.codec_type !== 'audio')
  );
}

// Import the published ESM loader by URL so its own dynamic imports resolve
// against the same-origin asset directory in both ng serve and production.
const base = '/_libav';

export function parseProgress(text: string, duration: number | null): ConvertProgress {
  const fields = Object.fromEntries(
    text
      .trim()
      .split('\n')
      .map((line) => {
        const [key, value] = line.split('=');
        return [key, value] as const;
      }),
  );
  function numericField(key: string): number | null {
    const field = fields[key];
    return field && Number.isFinite(Number(field)) ? Number(field) : null;
  }
  const micros = numericField('out_time_us');
  return {
    duration,
    durationProcessed: micros === null ? null : micros / 1e6,
    size: numericField('total_size'),
  };
}

export class LibAVWrapper {
  private constructor(private readonly av: LibAV.LibAV) {}

  static async open(variant: LibAVVariant): Promise<LibAVWrapper> {
    const loaderUrl = `${base}/libav-${variant}-cli.mjs?v=6.8.7`;
    const { default: loader }: { default: typeof LibAV } = await import(loaderUrl);
    return new LibAVWrapper(await loader.LibAV({ base, nothreads: true, noworker: true }));
  }

  async probe(file: File): Promise<Probe> {
    await this.av.mkreadaheadfile('input', file);
    try {
      const status = await this.av.ffprobe([
        '-v',
        'quiet',
        '-print_format',
        'json',
        '-show_format',
        '-show_streams',
        'input',
        '-o',
        'probe.json',
      ]);
      if (status !== 0) throw new Error('ffprobe failed');
      return JSON.parse(new TextDecoder().decode(await this.av.readFile('probe.json'))) as Probe;
    } finally {
      await this.av.unlinkreadaheadfile('input');
    }
  }

  async render(
    { files, args, output }: ConvertRequest,
    duration: number | null,
    name: string,
    progress: (event: ConvertProgress) => void,
  ): Promise<File> {
    const format = /\.([a-z0-9]+)$/i.exec(output.filename)?.[1];
    if (!format) throw new Error('Missing output format');
    const outputName = 'output.' + format.toLowerCase();
    const mounted: string[] = [];
    const totalSize = files.reduce((sum, file) => sum + file.size, 0);
    const storage = await openStorage(totalSize, name);
    try {
      for (const [index, file] of files.entries()) {
        const input = 'input' + index;
        await this.av.mkreadaheadfile(input, file);
        mounted.push(input);
      }
      await this.av.mkwriterdev(outputName);
      await this.av.mkwriterdev('progress.txt');
      this.av.onwrite = (path, pos, bytes) => {
        if (path === outputName) storage.write(bytes, pos);
        if (path === 'progress.txt') {
          progress(parseProgress(new TextDecoder().decode(bytes), duration));
        }
      };
      const status = await this.av.ffmpeg([
        '-nostdin',
        '-y',
        '-loglevel',
        'error',
        '-progress',
        'progress.txt',
        ...mounted.flatMap((input) => ['-i', input]),
        ...args,
        outputName,
      ]);
      if (status !== 0) throw new Error('ffmpeg failed');
      return retype(await storage.finish(), output.type);
    } finally {
      await Promise.all([
        storage.dispose(),
        ...mounted.map((input) => this.av.unlinkreadaheadfile(input)),
      ]);
    }
  }

  terminate(): void {
    this.av.terminate();
  }
}
