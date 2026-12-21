import { DOCUMENT } from '@angular/common';
import { TestBed } from '@angular/core/testing';
import { Downloader, isHttpUrl } from './download';

// Step 10.5: opening a file (cobalt web/src/lib/download.ts).

describe('isHttpUrl', () => {
  it.each([
    'https://cdn.example.com/a.mp4',
    'http://cdn.example.com/a.mp4',
    'HTTPS://CDN.EXAMPLE.COM/A.MP4',
    'https://api.example.com/tunnel?id=1&exp=2&sig=3',
    `https://cdn.example.com/${'a'.repeat(2000)}`,
  ])('accepts %s', (value) => {
    expect(isHttpUrl(value)).toBe(true);
  });

  it.each([
    '',
    'cdn.example.com/a.mp4',
    '/tunnel?id=1',
    'javascript:alert(1)',
    'JavaScript:alert(1)',
    'data:text/html,<script>alert(1)</script>',
    'blob:https://example.com/1',
    'ftp://example.com/a',
    'file:///etc/passwd',
    'https://',
  ])('rejects %j', (value) => {
    expect(isHttpUrl(value)).toBe(false);
  });
});

describe('Downloader', () => {
  const URL_ = 'https://cdn.example.com/a.mp4';
  let open: ReturnType<typeof vi.fn>;
  let activation: { isActive: boolean } | undefined;

  function setup(defaultView: unknown, createElement = vi.fn()): Downloader {
    TestBed.configureTestingModule({
      providers: [{ provide: DOCUMENT, useValue: { defaultView, createElement } }],
    });
    return TestBed.inject(Downloader);
  }

  function fakeWindow() {
    return {
      open,
      navigator: {
        get userActivation() {
          return activation;
        },
      },
    };
  }

  beforeEach(() => {
    open = vi.fn().mockReturnValue(null);
    activation = { isActive: true };
  });

  it('downloads the named file and releases its object URL after ten seconds', () => {
    const file = new File(['video'], 'clip.mp4');
    const url = 'blob:https://example.com/clip';
    const anchor = { href: '', download: '', click: vi.fn() };
    const createElement = vi.fn().mockReturnValue(anchor);
    const urlApi = { createObjectURL: vi.fn(() => url), revokeObjectURL: vi.fn() };
    const setTimeout = vi.fn<(callback: () => void, delay: number) => number>();
    setup({ URL: urlApi, setTimeout }, createElement).saveFile(file);

    expect(createElement).toHaveBeenCalledExactlyOnceWith('a');
    expect(urlApi.createObjectURL).toHaveBeenCalledExactlyOnceWith(file);
    expect(anchor.href).toBe(url);
    expect(anchor.download).toBe(file.name);
    expect(anchor.click).toHaveBeenCalledOnce();
    expect(urlApi.revokeObjectURL).not.toHaveBeenCalled();
    expect(setTimeout).toHaveBeenCalledExactlyOnceWith(expect.any(Function), 10_000);
    setTimeout.mock.calls[0][0]();
    expect(urlApi.revokeObjectURL).toHaveBeenCalledExactlyOnceWith(url);
  });

  it('opens the URL in a new tab without opener or referrer while the user activation lasts', () => {
    const downloader = setup(fakeWindow());
    expect(downloader.open(URL_)).toBe(true);
    expect(open).toHaveBeenCalledExactlyOnceWith(URL_, '_blank', 'noopener,noreferrer');
  });

  it('returns true although window.open returns null: with noopener it always does', () => {
    open.mockReturnValue(null);
    const downloader = setup(fakeWindow());
    expect(downloader.open(URL_)).toBe(true);
  });

  it('opens nothing and returns false once the user activation has expired', () => {
    activation = { isActive: false };
    const downloader = setup(fakeWindow());
    expect(downloader.open(URL_)).toBe(false);
    expect(open).not.toHaveBeenCalled();
  });

  it('opens nothing and returns false when the browser has no userActivation', () => {
    activation = undefined;
    const downloader = setup(fakeWindow());
    expect(downloader.open(URL_)).toBe(false);
    expect(open).not.toHaveBeenCalled();
  });

  it('returns false without a window', () => {
    const downloader = setup(null);
    expect(downloader.open(URL_)).toBe(false);
  });
});
