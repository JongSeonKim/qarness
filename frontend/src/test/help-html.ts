/// <reference types="node" />

import { readFileSync } from 'node:fs'
import { join } from 'node:path'

export const helpHtml = readFileSync(join(process.cwd(), 'help.html'), 'utf8')

export const helpHtmlWithInstallLink = helpHtml.replace(
  '<!-- INSTALL_GUIDE_LINK -->',
  '<p><a href="https://downloads.example.org/qarness" target="_blank" rel="noopener noreferrer">설치 도구 받기</a> <span>(downloads.example.org)</span></p>',
)
