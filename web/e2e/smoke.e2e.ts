import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import type { ApiResponse, InstanceInfo } from '../src/api/contract';
import { type ConsoleMessage, type Page, expect, test } from '@playwright/test';

// 10.10: the deployed stack from a real browser (ADR 0035). The offline part
// needs no third-party service and runs in CI; the online part fetches a real
// Streamable video and runs only with E2E_ONLINE=1.

const ONLINE = process.env['E2E_ONLINE'] === '1';
const API = process.env['E2E_API_URL'] ?? 'http://localhost:9000';
const STREAMABLE = 'https://streamable.com/p9cln4';

// Must match web/nginx/security-headers.conf.
const CSP =
  "default-src 'none'; script-src 'self' 'wasm-unsafe-eval' https://challenges.cloudflare.com; worker-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' https: data:; font-src 'self'; connect-src *; frame-src https://challenges.cloudflare.com; manifest-src 'self'; base-uri 'self'; form-action 'none'; object-src 'none'; frame-ancestors 'none'";

interface Watched {
  consoleErrors: string[];
}

const watched = new WeakMap<Page, Watched>();

test.beforeEach(async ({ page }) => {
  const state: Watched = { consoleErrors: [] };
  watched.set(page, state);
  page.on('console', (message: ConsoleMessage) => {
    // Chrome logs every 4xx as an error; an error answer from the API is expected.
    const httpStatus = message.text().startsWith('Failed to load resource: the server responded');
    if (message.type() === 'error' && !httpStatus) {
      state.consoleErrors.push(message.text());
    }
  });
  // Runs before any page script; CSP doesn't apply to scripts Playwright injects.
  await page.addInitScript(() => {
    const violations: string[] = [];
    Object.defineProperty(window, '__cspViolations', { value: violations });
    document.addEventListener('securitypolicyviolation', (event) => {
      violations.push(`${event.effectiveDirective} blocked ${event.blockedURI}`);
    });
  });
});

// Every test is also a CSP test: nothing may be blocked, nothing may log an error.
test.afterEach(async ({ page }) => {
  const violations = await page
    .evaluate(() => (window as unknown as { __cspViolations?: string[] }).__cspViolations ?? [])
    .catch(() => []);
  expect(violations).toEqual([]);
  expect(watched.get(page)?.consoleErrors ?? []).toEqual([]);
});

async function submit(page: Page, link: string): Promise<void> {
  const box = page.getByLabel('link input area');
  await box.fill(link);
  await box.press('Enter');
}

function watchEncodeRequests(page: Page): string[] {
  const urls: string[] = [];
  page.context().on('request', (request) => {
    const url = request.url();
    if (url.includes('/_libav/') && url.includes('encode')) urls.push(url);
  });
  return urls;
}

async function downloadLocalJob(
  page: Page,
  job: Extract<ApiResponse, { status: 'local-processing' }>,
  fixtures: { filename: string; contentType: string }[],
): Promise<Buffer> {
  const headers = { 'access-control-allow-origin': '*' };
  const info: InstanceInfo = {
    cobalt: { version: '1', url: API, startTime: '0', services: ['e2e'] },
    git: {},
  };
  await page.route(`${API}/`, async (route) => {
    const post = route.request().method() === 'POST';
    if (post)
      expect(route.request().postDataJSON()).toMatchObject({ localProcessing: 'preferred' });
    await route.fulfill({ headers, json: post ? job : info });
  });
  for (const [index, fixture] of fixtures.entries()) {
    await page.route(job.tunnel[index], (route) =>
      route.fulfill({
        headers,
        contentType: fixture.contentType,
        path: join(__dirname, 'fixtures', fixture.filename),
      }),
    );
  }
  await page.addInitScript(() =>
    localStorage.setItem(
      'settings',
      JSON.stringify({
        schemaVersion: 1,
        localProcessing: 'preferred',
      }),
    ),
  );
  await page.goto('/');
  const downloadEvent = page.waitForEvent('download');
  await submit(page, STREAMABLE);
  const download = await downloadEvent;
  expect(download.suggestedFilename()).toBe(job.output.filename);
  const path = await download.path();
  if (!path) throw new Error('Missing downloaded file');
  return readFile(path);
}

test.describe('offline', () => {
  test('serves the save page with the security headers', async ({ page }) => {
    const response = await page.goto('/');
    expect(response?.status()).toBe(200);
    const headers = response?.headers() ?? {};
    expect(headers['content-security-policy']).toBe(CSP);
    expect(headers['x-content-type-options']).toBe('nosniff');
    expect(headers['referrer-policy']).toBe('no-referrer');
    expect(headers['permissions-policy']).toBe('camera=(), microphone=(), geolocation=()');
    expect(headers['cache-control']).toBe('no-cache');
    await expect(page.getByLabel('link input area')).toBeVisible();
  });

  test('serves /settings on a direct load (SPA fallback)', async ({ page }) => {
    const response = await page.goto('/settings');
    expect(response?.status()).toBe(200);
    await expect(page.getByRole('heading', { name: 'access key' })).toBeVisible();
  });

  test('caches hashed files for a year and index.html never', async ({ page, request }) => {
    await page.goto('/');
    const main = await page.locator('script[type="module"]').getAttribute('src');
    expect(main).toMatch(/^main-[A-Z0-9]+\.js$/);
    const script = await request.get(`/${main}`);
    expect(script.status()).toBe(200);
    expect(script.headers()['cache-control']).toBe('public, max-age=31536000, immutable');
    expect(script.headers()['content-security-policy']).toBe(CSP);

    const index = await request.get('/index.html');
    expect(index.headers()['cache-control']).toBe('no-cache');
  });

  test('answers 404 for a missing script instead of index.html', async ({ request }) => {
    const response = await request.get('/main-MISSING.js');
    expect(response.status()).toBe(404);
  });

  test('has its own title, favicon, manifest and icons', async ({ page, request }) => {
    const info: InstanceInfo = {
      cobalt: { version: '1', url: API, startTime: '0', services: ['e2e'] },
      git: {},
    };
    await page.route(`${API}/`, (route) =>
      route.fulfill({ headers: { 'access-control-allow-origin': '*' }, json: info }),
    );
    await page.goto('/');
    await expect(page).toHaveTitle('social downloader');
    const links = await page
      .locator('head link[rel~="icon"], head link[rel="apple-touch-icon"]')
      .evaluateAll((nodes) => nodes.map((node) => node.getAttribute('href')));
    expect(links).toEqual(['icon.svg', 'favicon.ico', 'apple-touch-icon.png']);

    const manifest = await request.get('/site.webmanifest');
    expect(manifest.status()).toBe(200);
    expect(manifest.headers()['content-type']).toContain('manifest+json');
    const body = (await manifest.json()) as { icons: { src: string; type: string }[] };
    expect(body.icons.map((icon) => icon.src)).toEqual([
      '/icon-192.png',
      '/icon-512.png',
      '/icon-maskable-512.png',
    ]);

    for (const [path, type] of [
      ['/icon.svg', 'image/svg+xml'],
      ['/favicon.ico', 'image/x-icon'],
      ['/apple-touch-icon.png', 'image/png'],
      ...body.icons.map((icon) => [icon.src, icon.type]),
    ]) {
      const response = await request.get(path);
      expect(response.status(), path).toBe(200);
      expect(response.headers()['content-type'], path).toContain(type);
      // Not hashed, so never cached for a year.
      expect(response.headers()['cache-control'], path).toBe('no-cache');
    }
  });

  test('has no inline script in index.html', async ({ request }) => {
    const html = await (await request.get('/')).text();
    expect(html).not.toMatch(/<script(?![^>]*\bsrc=)[^>]*>/);
  });

  test('remuxes a tunnel file in the browser', async ({ page }) => {
    const encodeRequests = watchEncodeRequests(page);
    const bytes = await downloadLocalJob(
      page,
      {
        status: 'local-processing',
        type: 'remux',
        service: 'e2e',
        tunnel: ['https://cdn.e2e.invalid/in.mp4'],
        output: { type: 'video/mp4', filename: 'e2e-remux.mp4' },
      },
      [{ filename: 'tiny.mp4', contentType: 'video/mp4' }],
    );
    expect(bytes.length).toBeGreaterThan(8);
    expect(encodeRequests).toHaveLength(0);
    expect(bytes.toString('ascii', 4, 8)).toBe('ftyp');
  });

  test('merges a video and an audio tunnel file in the browser', async ({ page }) => {
    const encodeRequests = watchEncodeRequests(page);
    const bytes = await downloadLocalJob(
      page,
      {
        status: 'local-processing',
        type: 'merge',
        service: 'e2e',
        tunnel: ['https://cdn.e2e.invalid/video.mp4', 'https://cdn.e2e.invalid/audio.m4a'],
        output: { type: 'video/mp4', filename: 'e2e-merge.mp4', metadata: { title: 'e2e title' } },
      },
      [
        { filename: 'tiny-video.mp4', contentType: 'video/mp4' },
        { filename: 'tiny-audio.m4a', contentType: 'audio/mp4' },
      ],
    );
    expect(encodeRequests).toHaveLength(0);
    expect(bytes.toString('ascii', 4, 8)).toBe('ftyp');
    for (const text of ['vide', 'soun', 'e2e title']) expect(bytes.includes(text)).toBe(true);
  });

  test('extracts audio in the browser', async ({ page }) => {
    const encodeRequests = watchEncodeRequests(page);
    const bytes = await downloadLocalJob(
      page,
      {
        status: 'local-processing',
        type: 'audio',
        service: 'e2e',
        tunnel: ['https://cdn.e2e.invalid/in.mp4'],
        output: { type: 'audio/mpeg', filename: 'e2e-audio.mp3' },
        audio: { copy: false, format: 'mp3', bitrate: '128' },
      },
      [{ filename: 'tiny.mp4', contentType: 'video/mp4' }],
    );
    expect(bytes.length).toBeGreaterThan(2);
    const frameSync = bytes[0] === 0xff && (bytes[1] & 0xe0) === 0xe0;
    expect(bytes.subarray(0, 3).equals(Buffer.from('ID3')) || frameSync).toBe(true);
    expect(bytes.includes('vide')).toBe(false);
    expect(encodeRequests.length).toBeGreaterThan(0);
  });

  test('shows the API error for an unsupported link, through CORS', async ({ page, baseURL }) => {
    await page.goto('/');
    const answer = page.waitForResponse(
      (response) => response.url() === `${API}/` && response.request().method() === 'POST',
    );
    await submit(page, 'https://x.com/user/likes');
    const response = await answer;
    expect(response.status()).toBe(400);
    expect(response.headers()['access-control-allow-origin']).toBe(baseURL);
    await expect(page.getByRole('dialog')).toContainText(
      "twitter is supported, but i couldn't recognize your link.",
    );
  });
});

test.describe('online', () => {
  test.skip(!ONLINE, 'set E2E_ONLINE=1: fetches a real Streamable video');

  test('a Streamable link opens the CDN file', async ({ page, context, request }) => {
    await page.goto('/');
    // The new tab's navigation; its URL stays about:blank when Chrome turns it into a download.
    const opened = context.waitForEvent('request', (r) => r.url().includes('streamable.com/video'));
    await submit(page, STREAMABLE);
    const url = (await opened).url();

    const file = await request.get(url, { headers: { Range: 'bytes=0-15' } });
    expect([200, 206]).toContain(file.status());
    expect(file.headers()['content-type']).toBe('video/mp4');
    expect((await file.body()).subarray(4, 8).toString('latin1')).toBe('ftyp');
  });

  test('mute mode streams the file through the tunnel', async ({ page, context, request }) => {
    await page.goto('/');
    await page.getByRole('radio', { name: 'mute' }).click();
    // The probe (`&p=1`) comes first; the tab opens the link without it.
    const opened = context.waitForEvent(
      'request',
      (r) => r.url().startsWith(`${API}/tunnel?`) && !new URL(r.url()).searchParams.has('p'),
    );
    await submit(page, STREAMABLE);
    const url = (await opened).url();

    const file = await request.get(url, { timeout: 120_000 });
    expect(file.status()).toBe(200);
    // Like cobalt's ffmpeg streams (stream/ffmpeg.js:82-89): a file name, no Content-Type.
    expect(file.headers()['content-disposition']).toMatch(/^attachment; filename=.*\.mp4"?/);
    expect((await file.body()).subarray(4, 8).toString('latin1')).toBe('ftyp');
  });
});
