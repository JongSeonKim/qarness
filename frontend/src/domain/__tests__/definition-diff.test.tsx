import '@testing-library/jest-dom/vitest'

import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, expect, test } from 'vitest'

import type { CaseDetail, StepView, ToolDetail, ToolListItem } from '@/api/schema.gen'
import { DefinitionDiff } from '@/domain/definition-diff'

afterEach(cleanup)

const baseCase: CaseDetail = {
  categoryIds: [],
  categories: [],
  savedByEmail: 'writer@example.org',
  savedAt: '2026-12-14T06:30:00Z',
  id: '11111111-1111-4111-8111-111111111111',
  key: 'TC-104',
  name: '주문 취소 후 재고 복구',
  revision: 3,
  outlineMarkdown: '취소 전 재고 수량을 기록합니다.',
  exclusiveRun: false,
  steps: [
    { stepNo: 5, title: '취소 전 재고 확인', bodyMarkdown: '주문 상품의 현재 수량을 기록한다.' },
    { stepNo: 2, title: '주문 취소', bodyMarkdown: '주문 취소 응답의 성공 여부를 확인한다.' },
  ],
  toolIds: ['tool-a', 'tool-b'],
}

const baseTool: ToolDetail = {
  savedByEmail: 'writer@example.org',
  savedAt: '2026-12-14T06:30:00Z',
  id: '22222222-2222-4222-8222-222222222222',
  key: 'TOOL-12',
  name: '주문 API 응답 확인',
  revision: 2,
  purpose: '주문 콘솔의 주문·재고 API 응답을 확인합니다.',
  requiresBrowserSession: false,
  bodyMarkdown: '주문 키를 확인한다.\n주문 키로 주문·재고 응답을 읽는다.',
}

const tools: ToolListItem[] = [
  {
    id: 'tool-a',
    key: 'TOOL-1',
    name: '주문 조회',
    revision: 1,
    purpose: '주문을 조회합니다.',
    requiresBrowserSession: false,
    bodyMarkdown: '주문을 조회한다.',
    usedByTcCount: 1,
  },
  {
    id: 'tool-b',
    key: 'TOOL-2',
    name: '결제 확인',
    revision: 1,
    purpose: '결제를 확인합니다.',
    requiresBrowserSession: false,
    bodyMarkdown: '결제를 확인한다.',
    usedByTcCount: 1,
  },
]

const fieldTitles = () => screen.getAllByRole('heading', { level: 3 }).map((heading) => heading.textContent)

test('TC는 바뀐 필드만 이름, 분류, 단독 실행, 참조 Tool, 개요, 단계 순서로 보여 준다', () => {
  const after: CaseDetail = {
    ...baseCase,
    name: '주문 취소 후 재고 되돌리기',
    categories: [{ id: 'cat-none', name: '분류 없음' }],
    categoryIds: ['cat-none'],
    exclusiveRun: true,
    toolIds: ['tool-a'],
    outlineMarkdown: '취소 전 수량과 취소 후 수량을 기록합니다.',
    steps: [{ ...baseCase.steps[0]!, bodyMarkdown: '주문 상품의 취소 전 수량을 기록한다.' }, baseCase.steps[1]!],
  }
  render(<DefinitionDiff kind="tc" before={baseCase} after={after} tools={tools} />)

  expect(screen.getByText('분류 없음 (이름)').closest('ins')).toBeVisible()
  expect(fieldTitles()).toEqual(['이름', '분류 추가', '단독 실행', '참조 Tool', '개요', '단계'])
  expect(screen.getByText('아니요').closest('del')).toBeVisible()
  expect(screen.getByText('예').closest('ins')).toBeVisible()
})

const orderCategory = { id: 'cat-a', name: '주문' }
const payCategory = { id: 'cat-b', name: '결제' }
const shipCategory = { id: 'cat-c', name: '배송' }
const withCategories = (...categories: CaseDetail['categories']): CaseDetail => ({
  ...baseCase,
  categories,
  categoryIds: categories.map((category) => category.id),
})

test.each([
  {
    label: '이름이 같아도 ID가 다르면 제거와 추가',
    before: [orderCategory],
    after: [{ ...shipCategory, name: '주문' }],
    titles: ['분류 제거', '분류 추가'],
    list: ['− 주문', '+ 주문'],
  },
  {
    label: '이름 변경과 추가·제거',
    before: [orderCategory, payCategory],
    after: [{ ...payCategory, name: '정산' }, shipCategory],
    titles: ['분류 제거', '분류 이름 변경', '분류 추가'],
    list: ['− 주문', '결제 → 정산 · 이름 변경', '+ 배송'],
  },
])('TC 분류는 ID로 비교해 $label를 보여 준다', ({ before, after, titles, list }) => {
  const view = render(
    <DefinitionDiff kind="tc" before={withCategories(...before)} after={withCategories(...after)} tools={tools} />,
  )
  expect(fieldTitles()).toEqual(titles)
  view.rerender(
    <DefinitionDiff
      kind="tc"
      before={withCategories(...before)}
      after={withCategories(...after)}
      tools={tools}
      groupCategories
    />,
  )
  const items = within(screen.getByRole('list', { name: '분류 변경' })).getAllByRole('listitem')
  expect(items.map((item) => item.textContent)).toEqual(list)
})

test('TC 분류의 순서만 다르면 변경이 아니다', () => {
  render(
    <DefinitionDiff
      kind="tc"
      before={withCategories(orderCategory, payCategory)}
      after={withCategories(payCategory, orderCategory)}
      tools={tools}
    />,
  )
  expect(screen.getByText('변경 없음')).toBeVisible()
})

test('TC 참조 Tool은 순서와 관계없이 ID 묶음으로 비교하고 이름을 모르면 ID를 보여 준다', () => {
  const orderOnly: CaseDetail = { ...baseCase, toolIds: ['tool-b', 'tool-a'] }
  const first = render(<DefinitionDiff kind="tc" before={baseCase} after={orderOnly} tools={tools} />)
  expect(screen.getByText('변경 없음')).toBeVisible()
  first.unmount()

  const changed: CaseDetail = { ...baseCase, toolIds: ['tool-a', 'tool-z'] }
  render(<DefinitionDiff kind="tc" before={baseCase} after={changed} tools={tools} />)
  expect(fieldTitles()).toEqual(['참조 Tool'])
  const removed = screen.getByText('결제 확인').closest('del')
  const added = screen.getByText('tool-z').closest('ins')
  expect(removed).toBeVisible()
  expect(added).toBeVisible()
  expect(screen.getAllByText('주문 조회')).toHaveLength(2)
})

test.each<{
  label: string
  before: StepView[]
  after: StepView[]
  title: string
  beforeText: string
  afterText: string
}>([
  {
    label: '추가',
    before: [
      { stepNo: 5, title: '먼저 하기', bodyMarkdown: '첫 본문' },
      { stepNo: 2, title: '나중에 하기', bodyMarkdown: '둘째 본문' },
    ],
    after: [
      { stepNo: 5, title: '먼저 하기', bodyMarkdown: '첫 본문' },
      { stepNo: 7, title: '새 단계', bodyMarkdown: '새 본문' },
      { stepNo: 2, title: '나중에 하기', bodyMarkdown: '둘째 본문' },
    ],
    title: '추가된 단계',
    beforeText: '(빈 줄)',
    afterText: 'S2 새 단계',
  },
  {
    label: '삭제',
    before: [
      { stepNo: 5, title: '먼저 하기', bodyMarkdown: '첫 본문' },
      { stepNo: 7, title: '지울 단계', bodyMarkdown: '지울 본문' },
      { stepNo: 2, title: '나중에 하기', bodyMarkdown: '둘째 본문' },
    ],
    after: [
      { stepNo: 5, title: '먼저 하기', bodyMarkdown: '첫 본문' },
      { stepNo: 2, title: '나중에 하기', bodyMarkdown: '둘째 본문' },
    ],
    title: '삭제된 단계',
    beforeText: 'S2 지울 단계',
    afterText: '(빈 줄)',
  },
  {
    label: '수정',
    before: baseCase.steps,
    after: [
      { stepNo: 5, title: '취소 전 재고 세기', bodyMarkdown: '주문 상품의 현재 수량을 센다.' },
      baseCase.steps[1]!,
    ],
    title: '단계',
    beforeText: 'S1 취소 전 재고 확인',
    afterText: 'S1 취소 전 재고 세기',
  },
])('TC 단계 $label 결과는 $title로 보여 준다', ({ before, after, title, beforeText, afterText }) => {
  render(
    <DefinitionDiff
      kind="tc"
      before={{ ...baseCase, steps: before }}
      after={{ ...baseCase, steps: after }}
      tools={tools}
    />,
  )

  expect(fieldTitles()).toEqual([title])
  expect(screen.getByText(beforeText).closest('del')).toBeVisible()
  expect(screen.getByText(afterText).closest('ins')).toBeVisible()
})

test('앞 단계 추가로 번호만 밀린 단계는 바뀐 것으로 보지 않는다', () => {
  const before: CaseDetail = {
    ...baseCase,
    steps: [
      { stepNo: 5, title: '첫 제목', bodyMarkdown: '첫 본문' },
      { stepNo: 2, title: '둘째 제목', bodyMarkdown: '둘째 본문' },
    ],
  }
  const after: CaseDetail = {
    ...baseCase,
    steps: [
      { stepNo: 9, title: '새 제목', bodyMarkdown: '새 본문' },
      { stepNo: 5, title: '첫 제목', bodyMarkdown: '첫 본문' },
      { stepNo: 2, title: '둘째 제목', bodyMarkdown: '둘째 본문' },
    ],
  }
  render(<DefinitionDiff kind="tc" before={before} after={after} tools={tools} />)

  expect(fieldTitles()).toEqual(['추가된 단계'])
  expect(screen.getByText('S1 새 제목').closest('ins')).toBeVisible()
  expect(screen.queryByText('첫 제목')).not.toBeInTheDocument()
  expect(screen.queryByText('둘째 제목')).not.toBeInTheDocument()
})

test.each([
  {
    label: '추가',
    before: [] as StepView[],
    after: [{ stepNo: 1, title: '단계', bodyMarkdown: '첫 줄\n\n둘째 줄' }] as StepView[],
    title: '추가된 단계',
    emptyBox: '변경 전',
    otherBox: '변경 후',
    emptyMark: 'del' as const,
    otherMark: 'ins' as const,
  },
  {
    label: '삭제',
    before: [{ stepNo: 1, title: '단계', bodyMarkdown: '첫 줄\n\n둘째 줄' }] as StepView[],
    after: [] as StepView[],
    title: '삭제된 단계',
    emptyBox: '변경 후',
    otherBox: '변경 전',
    emptyMark: 'ins' as const,
    otherMark: 'del' as const,
  },
])(
  '빈 줄이 든 단계 $label 시 빈 쪽은 바뀐 빈 줄 하나이고 다른 쪽은 모든 줄이 바뀐 줄이다',
  ({ before, after, title, emptyBox, otherBox, emptyMark, otherMark }) => {
    render(
      <DefinitionDiff
        kind="tc"
        before={{ ...baseCase, steps: before }}
        after={{ ...baseCase, steps: after }}
        tools={tools}
      />,
    )

    expect(fieldTitles()).toEqual([title])
    const empty = screen.getByRole('heading', { name: emptyBox, level: 4 }).closest('section')
    const other = screen.getByRole('heading', { name: otherBox, level: 4 }).closest('section')
    expect(empty).not.toBeNull()
    expect(other).not.toBeNull()
    expect(within(empty!).getAllByText('(빈 줄)')).toHaveLength(1)
    expect(within(empty!).getByText('(빈 줄)').closest(emptyMark)).toBeVisible()
    for (const line of ['S1 단계', '첫 줄', '(빈 줄)', '둘째 줄']) {
      expect(within(other!).getByText(line).closest(otherMark)).toBeVisible()
    }
  },
)

test('공통 단계의 상대 순서가 바뀌면 전후의 보이는 순서 목록을 단계 순서로 비교한다', () => {
  const before: CaseDetail = {
    ...baseCase,
    steps: [
      { stepNo: 5, title: '첫 제목', bodyMarkdown: '첫 본문' },
      { stepNo: 2, title: '둘째 제목', bodyMarkdown: '둘째 본문' },
    ],
  }
  const after: CaseDetail = {
    ...baseCase,
    steps: [
      { stepNo: 2, title: '둘째 제목', bodyMarkdown: '둘째 본문' },
      { stepNo: 5, title: '첫 제목', bodyMarkdown: '첫 본문' },
    ],
  }
  render(<DefinitionDiff kind="tc" before={before} after={after} tools={tools} />)

  expect(fieldTitles()).toEqual(['단계 순서'])
  expect(screen.getByText('S1 첫 제목').closest('del')).toBeVisible()
  expect(screen.getByText('S2 첫 제목 (변경 전 S1)').closest('ins')).toBeVisible()
  expect(screen.getByText('S2 둘째 제목').closest('del')).toBeVisible()
  expect(screen.getByText('S1 둘째 제목 (변경 전 S2)').closest('ins')).toBeVisible()
})

test('제목이 같은 단계끼리 자리를 바꾸면 변경 후 줄에 이전 번호를 붙인다', () => {
  const before: CaseDetail = {
    ...baseCase,
    steps: [
      { stepNo: 1, title: '재시도', bodyMarkdown: '본문' },
      { stepNo: 2, title: '재시도', bodyMarkdown: '본문' },
    ],
  }
  const after: CaseDetail = {
    ...baseCase,
    steps: [
      { stepNo: 2, title: '재시도', bodyMarkdown: '본문' },
      { stepNo: 1, title: '재시도', bodyMarkdown: '본문' },
    ],
  }
  render(<DefinitionDiff kind="tc" before={before} after={after} tools={tools} />)

  expect(fieldTitles()).toEqual(['단계 순서'])
  const beforeBox = screen.getByRole('heading', { name: '변경 전', level: 4 }).closest('section')
  const afterBox = screen.getByRole('heading', { name: '변경 후', level: 4 }).closest('section')
  expect(beforeBox).not.toBeNull()
  expect(afterBox).not.toBeNull()
  expect(within(beforeBox!).getByText('S1 재시도').closest('del')).toBeVisible()
  expect(within(beforeBox!).getByText('S2 재시도').closest('del')).toBeVisible()
  expect(within(afterBox!).getByText('S1 재시도 (변경 전 S2)').closest('ins')).toBeVisible()
  expect(within(afterBox!).getByText('S2 재시도 (변경 전 S1)').closest('ins')).toBeVisible()
})

test('stepNo와 보이는 순서가 달라도 바뀐 단계는 각 버전에서 보이는 순서로 적는다', () => {
  const before: CaseDetail = {
    ...baseCase,
    steps: [
      { stepNo: 5, title: '옛 제목', bodyMarkdown: '옛 본문' },
      { stepNo: 2, title: '그대로', bodyMarkdown: '그대로 본문' },
    ],
  }
  const after: CaseDetail = {
    ...baseCase,
    steps: [
      { stepNo: 2, title: '그대로', bodyMarkdown: '그대로 본문' },
      { stepNo: 5, title: '새 제목', bodyMarkdown: '새 본문' },
    ],
  }
  render(<DefinitionDiff kind="tc" before={before} after={after} tools={tools} />)

  expect(fieldTitles()).toEqual(['단계', '단계 순서'])
  const stepSection = screen.getByRole('heading', { name: '단계', level: 3 }).closest('div')
  expect(within(stepSection!).getByText('S1 옛 제목').closest('del')).toBeVisible()
  expect(within(stepSection!).getByText('S2 새 제목').closest('ins')).toBeVisible()
})

test('Tool은 바뀐 필드만 정해진 순서로 보여 주고 브라우저 여부를 필요와 불필요로 적는다', () => {
  const after: ToolDetail = {
    ...baseTool,
    name: '주문 API 응답 검증',
    purpose: '주문 콘솔의 주문·재고·결제 API 응답을 확인합니다.',
    requiresBrowserSession: true,
    bodyMarkdown: '주문 키를 확인한다.\n주문 키로 주문·재고·결제 응답을 읽는다.',
  }
  render(<DefinitionDiff kind="tool" before={baseTool} after={after} />)

  expect(fieldTitles()).toEqual(['이름', '용도', '실행에 필요한 브라우저', '사용법'])
  expect(screen.getByText('불필요').closest('del')).toBeVisible()
  expect(screen.getByText('필요').closest('ins')).toBeVisible()
})

test('두 정의가 같으면 변경 없음을 보여 준다', () => {
  const tc = render(<DefinitionDiff kind="tc" before={baseCase} after={baseCase} tools={tools} />)
  expect(screen.getByText('변경 없음')).toBeVisible()
  tc.unmount()

  render(<DefinitionDiff kind="tool" before={baseTool} after={baseTool} />)
  expect(screen.getByText('변경 없음')).toBeVisible()
})
