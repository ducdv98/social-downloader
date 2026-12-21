// Rebuilds the app icons in public/ from the SVG sources in brand/.
// Run `pnpm icons:app`. It rasterizes with the headless Chromium that
// Playwright installs for the e2e tests, so it needs no extra tool.
import { readFile, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const brand = (name) => readFile(join(root, 'brand', name), 'utf8');
const out = (name) => join(root, 'public', name);

// [source, file, size]: the maskable and Apple icons are full-bleed squares,
// because the system rounds them itself.
const PNGS = [
  ['logo.svg', 'icon-192.png', 192],
  ['logo.svg', 'icon-512.png', 512],
  ['logo-maskable.svg', 'icon-maskable-512.png', 512],
  ['logo-maskable.svg', 'apple-touch-icon.png', 180],
];
const ICO_SIZES = [16, 32, 48];

async function render(page, svg, size) {
  await page.setViewportSize({ width: size, height: size });
  await page.setContent(
    `<body style="margin:0;background:transparent">${svg.replace('<svg ', `<svg width="${size}" height="${size}" `)}</body>`,
  );
  return page.screenshot({
    type: 'png',
    omitBackground: true,
    clip: { x: 0, y: 0, width: size, height: size },
  });
}

// An ICO file is a header, one directory entry per image, then the PNG data.
function ico(images) {
  const head = Buffer.alloc(6 + 16 * images.length);
  head.writeUInt16LE(0, 0);
  head.writeUInt16LE(1, 2);
  head.writeUInt16LE(images.length, 4);
  let offset = head.length;
  images.forEach(({ size, png }, i) => {
    const at = 6 + 16 * i;
    head.writeUInt8(size, at);
    head.writeUInt8(size, at + 1);
    head.writeUInt16LE(1, at + 4);
    head.writeUInt16LE(32, at + 6);
    head.writeUInt32LE(png.length, at + 8);
    head.writeUInt32LE(offset, at + 12);
    offset += png.length;
  });
  return Buffer.concat([head, ...images.map(({ png }) => png)]);
}

const logo = await brand('logo.svg');
await writeFile(out('icon.svg'), logo);

const browser = await chromium.launch();
try {
  const page = await browser.newPage();
  for (const [source, file, size] of PNGS) {
    await writeFile(out(file), await render(page, await brand(source), size));
  }
  const images = [];
  for (const size of ICO_SIZES) images.push({ size, png: await render(page, logo, size) });
  await writeFile(out('favicon.ico'), ico(images));
} finally {
  await browser.close();
}
console.log('app icons written to public/');
