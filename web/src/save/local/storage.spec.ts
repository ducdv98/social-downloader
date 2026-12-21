import { MemoryStorage, openStorage, retype } from './storage';

afterEach(() => vi.unstubAllGlobals());

it('falls back to memory, supports seeks across chunks, and trims to the actual size', async () => {
  vi.stubGlobal('navigator', { storage: { getDirectory: () => Promise.reject(new Error()) } });
  const storage = await openStorage(2);
  expect(storage).toBeInstanceOf(MemoryStorage);
  storage.write(new Uint8Array([1, 2, 3, 4, 5]), 1);
  storage.write(new Uint8Array([9]), 2);
  const file = retype(await storage.finish(), 'video/mp4');
  expect(file.type).toBe('video/mp4');
  expect(file.size).toBe(6);
  const reader = new FileReader();
  const bytes = new Promise<ArrayBuffer>((resolve) => {
    reader.onload = () => resolve(reader.result as ArrayBuffer);
  });
  reader.readAsArrayBuffer(file);
  expect([...new Uint8Array(await bytes)]).toEqual([0, 1, 9, 3, 4, 5]);
});

it('uses a synchronous file handle when OPFS is available', async () => {
  const write = vi.fn(() => 1);
  const close = vi.fn();
  const handle = { createSyncAccessHandle: async () => ({ write, close }) };
  const root = { getFileHandle: async () => handle, removeEntry: vi.fn() };
  vi.stubGlobal('navigator', { storage: { getDirectory: async () => root } });
  const storage = await openStorage(0);
  const bytes = new Uint8Array([7]);
  storage.write(bytes, 3);
  expect(write).toHaveBeenCalledWith(bytes, { at: 3 });
  await storage.dispose();
  expect(close).toHaveBeenCalledOnce();
  expect(root.removeEntry).toHaveBeenCalledOnce();
});
