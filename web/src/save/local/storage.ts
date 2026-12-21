// libav's writer callback is synchronous and may seek back to rewrite a header.
export interface OutputStorage {
  write(data: Uint8Array | Int8Array, offset: number): void;
  finish(): Promise<File>;
  dispose(): Promise<void>;
}

export class MemoryStorage implements OutputStorage {
  private readonly chunks: Uint8Array<ArrayBuffer>[] = [];
  private readonly chunkSize: number;
  private size = 0;

  constructor(expectedSize: number) {
    const maxChunk = 1024 * 1024;
    this.chunkSize = Math.min(expectedSize || maxChunk, maxChunk);
  }

  write(data: Uint8Array | Int8Array, offset: number): void {
    const end = offset + data.length;
    while (this.chunks.length * this.chunkSize < end) {
      this.chunks.push(new Uint8Array(this.chunkSize));
    }
    for (let pos = offset; pos < end;) {
      const within = pos % this.chunkSize;
      const count = Math.min(this.chunkSize - within, end - pos);
      this.chunks[Math.floor(pos / this.chunkSize)].set(
        data.subarray(pos - offset, pos - offset + count),
        within,
      );
      pos += count;
    }
    this.size = Math.max(this.size, end);
  }

  async finish(): Promise<File> {
    return new File(
      this.chunks.map((chunk, i) => chunk.subarray(0, this.size - i * this.chunkSize)),
      'input',
    );
  }

  async dispose(): Promise<void> {
    this.chunks.length = 0;
  }
}

// Only the worker lib declares createSyncAccessHandle. The DOM spec suite
// exercises this same module with a fake worker storage manager.
interface SyncHandle {
  write(bytes: Uint8Array | Int8Array, options: { at: number }): number;
  close(): void;
}

export async function openStorage(
  expectedSize: number,
  name: string = crypto.randomUUID(),
): Promise<OutputStorage> {
  let root: FileSystemDirectoryHandle | undefined;
  let handle: FileSystemFileHandle | undefined;
  let io: SyncHandle | undefined;
  try {
    root = await navigator.storage.getDirectory();
    handle = await root.getFileHandle(name, { create: true });
    io = await (
      handle as FileSystemFileHandle & { createSyncAccessHandle(): Promise<SyncHandle> }
    ).createSyncAccessHandle();
  } catch {
    if (handle) await root?.removeEntry(name);
    return new MemoryStorage(expectedSize);
  }

  const directory = root;
  const fileHandle = handle;
  return {
    write(bytes, offset) {
      if (io?.write(bytes, { at: offset }) !== bytes.length)
        throw new Error('Incomplete storage write');
    },
    async finish() {
      io?.close();
      io = undefined;
      // A getFile() snapshot becomes unreadable if its entry is removed.
      // Stream it into a browser-managed Blob before releasing the scratch file.
      const blob = await new Response((await fileHandle.getFile()).stream()).blob();
      return new File([blob], 'input');
    },
    async dispose() {
      io?.close();
      await directory.removeEntry(name);
    },
  };
}

export function retype(file: File, type: string): File {
  return new File([file], file.name, { type });
}
