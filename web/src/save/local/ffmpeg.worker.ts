import type { LocalErrorCode } from './error-codes';
import { LibAVWrapper, missingAudioChannel } from './libav-wrapper';
import type { ConvertProgress, ConvertRequest, WorkerReply } from './worker-messages';

declare const self: DedicatedWorkerGlobalScope;
const send = (reply: WorkerReply<ConvertProgress>) => self.postMessage(reply);

self.onmessage = async ({ data }: MessageEvent<ConvertRequest>) => {
  if (!data?.files || !data.args || !data.variant || !data.output)
    return send({ error: 'queue.ffmpeg.no_args' });
  let ff: LibAVWrapper | undefined;
  let failure: LocalErrorCode = 'queue.ffmpeg.crashed';
  try {
    ff = await LibAVWrapper.open(data.variant);
    failure = 'queue.ffmpeg.probe_failed';
    const info = await ff.probe(data.files[0]);
    if (!info.format) return send({ error: 'queue.ffmpeg.no_input_format' });
    if (data.files.some((file) => !file.type)) return send({ error: 'queue.ffmpeg.no_input_type' });
    if (missingAudioChannel(data.files.length, data.output.type, info.streams)) {
      return send({ error: 'queue.ffmpeg.no_audio_channel' });
    }
    const seconds = Number(info.format.duration);
    const duration = Number.isFinite(seconds) && seconds > 0 ? seconds : null;
    failure = 'queue.ffmpeg.crashed';
    const output = await ff.render(data, duration, self.name, send);
    send(output.size ? output : { error: 'queue.ffmpeg.no_render' });
  } catch (error) {
    const oom = /out of memory/i.test(String(error));
    send({ error: oom ? 'queue.ffmpeg.out_of_memory' : failure });
  } finally {
    ff?.terminate();
  }
};

send({ ready: true });
