import { readdir, readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { promisify } from 'node:util'
import { brotliCompress, constants } from 'node:zlib'

const assets = new URL('../dist/assets/', import.meta.url)
const compress = promisify(brotliCompress)

for (const entry of await readdir(assets, { recursive: true, withFileTypes: true })) {
  if (!entry.isFile() || !/\.(js|css)$/.test(entry.name)) continue

  const source = join(entry.parentPath, entry.name)
  const compressed = await compress(await readFile(source), {
    params: { [constants.BROTLI_PARAM_QUALITY]: 11 },
  })
  await writeFile(source + '.br', compressed)
}
