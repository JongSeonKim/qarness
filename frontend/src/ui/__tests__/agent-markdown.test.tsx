import '@testing-library/jest-dom/vitest'

import { cleanup, render } from '@testing-library/react'
import { afterEach, expect, test } from 'vitest'

import { AgentMarkdown } from '@/ui/agent-markdown'

afterEach(cleanup)

test('물결표 하나는 글자 그대로 두고 두 개만 취소선으로 그린다', () => {
  const { container } = render(<AgentMarkdown>{'1~3초 후 2~4개, ~~지운 글~~'}</AgentMarkdown>)
  const deleted = container.querySelectorAll('del')
  expect(deleted).toHaveLength(1)
  expect(deleted[0]).toHaveTextContent('지운 글')
  expect(container.textContent).toContain('1~3초 후 2~4개')
})

test('본문 두 개의 같은 각주가 각자의 설명으로 연결된다', () => {
  const { container } = render(
    <>
      <AgentMarkdown>{'첫 본문[^1]\n\n[^1]: 첫 설명'}</AgentMarkdown>
      <AgentMarkdown>{'둘째 본문[^1]\n\n[^1]: 둘째 설명'}</AgentMarkdown>
    </>,
  )
  const refs = [...container.querySelectorAll<HTMLAnchorElement>('a[data-footnote-ref]')]
  expect(refs).toHaveLength(2)
  expect(new Set(refs.map((ref) => ref.id)).size).toBe(2)
  expect(new Set(refs.map((ref) => ref.getAttribute('href'))).size).toBe(2)

  for (const [index, description] of ['첫 설명', '둘째 설명'].entries()) {
    const ref = refs[index]!
    const href = ref.getAttribute('href')!
    expect(href.startsWith('#')).toBe(true)
    const target = document.getElementById(href.slice(1))
    expect(target).not.toBeNull()
    expect(target).toHaveTextContent(description)
    expect(target).not.toHaveTextContent(index === 0 ? '둘째 설명' : '첫 설명')
  }
})

test('기본 렌더링의 링크는 같은 탭에서 열고 각주 링크는 화면 안에서 이동한다', () => {
  const { container } = render(
    <AgentMarkdown>{'[문서](https://example.org/doc)\n\n각주[^1]\n\n[^1]: 설명'}</AgentMarkdown>,
  )
  const link = container.querySelector<HTMLAnchorElement>('a[href="https://example.org/doc"]')
  expect(link).not.toBeNull()
  expect(link).not.toHaveAttribute('target')
  expect(link).not.toHaveAttribute('rel')
  const footnote = container.querySelector<HTMLAnchorElement>('a[data-footnote-ref]')
  expect(footnote).not.toHaveAttribute('target')
})

test('새 탭 링크 옵션은 일반 링크만 새 탭으로 열고 # 링크는 그대로 둔다', () => {
  const { container } = render(
    <AgentMarkdown newTabLinks>{'[문서](https://example.org/doc) [개요](#overview) [^1]\n\n[^1]: 설명'}</AgentMarkdown>,
  )
  const link = container.querySelector<HTMLAnchorElement>('a[href="https://example.org/doc"]')
  expect(link).toHaveAttribute('target', '_blank')
  expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  const hash = container.querySelector<HTMLAnchorElement>('a[href="#overview"]')
  expect(hash).not.toHaveAttribute('target')
  expect(hash).not.toHaveAttribute('rel')
  for (const anchor of [...container.querySelectorAll<HTMLAnchorElement>('a[href^="#"]')]) {
    expect(anchor).not.toHaveAttribute('target')
  }
})
