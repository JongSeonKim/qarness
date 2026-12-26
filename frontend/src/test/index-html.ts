/// <reference types="node" />

import { readFileSync } from 'node:fs'
import { join } from 'node:path'

const html = readFileSync(join(process.cwd(), 'index.html'), 'utf8')

export function runIndexScript() {
  const script = new DOMParser().parseFromString(html, 'text/html').querySelector('script:not([src])')
  // eslint-disable-next-line @typescript-eslint/no-implied-eval, @typescript-eslint/no-unsafe-call -- 제품의 HTML에 있는 스크립트다.
  new Function(script!.textContent)()
}
