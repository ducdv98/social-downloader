import { readFile, writeFile } from 'node:fs/promises';
import prettier from 'prettier';
import { generateIconModule } from './icon-nodes.mjs';

const output = 'src/icons/icons.gen.ts';
const names = JSON.parse(await readFile('src/icons/icon-names.json', 'utf8'));
const catalog = JSON.parse(
  await readFile('node_modules/@tabler/icons/tabler-nodes-outline.json', 'utf8'),
);
const source = await prettier.format(generateIconModule(names, catalog), {
  ...(await prettier.resolveConfig(output)),
  filepath: output,
});
await writeFile(output, source);
