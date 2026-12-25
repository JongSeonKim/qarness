import '@testing-library/jest-dom/vitest'

import { act, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'

import type { ExecutionView, RoundView } from '@/api/schema.gen'
import { endpoint, project, setupCatalogServer, show } from '@/test/catalog-page'
import { roundChanged, streamPosition } from '@/test/event-source'
import { runRound } from '@/test/runs'

const server = setupCatalogServer()

const running = runRound({
  tcCount: 3,
  summary: { ...runRound().summary, running: 2, stopping: 1, unexecuted: 1 },
})
const done = runRound({
  roundNo: 11,
  roundId: 'ffffffff-0000-4000-8000-000000000011',
  name: '회귀',
  phase: 'awaiting_review',
  tcCount: 3,
  summary: {
    ...runRound().summary,
    ended: 3,
    unexecuted: 0,
    verdictCounts: { PASS: 2, FAIL: 0, BLOCKED: 0, INCONCLUSIVE: 0 },
  },
})

/** 서버처럼 검색과 상태로 거른다. `rows`를 바꾸면 다음 조회부터 새 값을 보낸다. */
function list(rows: () => RoundView[], asked: string[] = []) {
  return http.get(endpoint(`/projects/${project.id}/execution-view`), ({ request }) => {
    const params = new URL(request.url).searchParams
    asked.push(params.toString())
    const search = params.get('search') ?? ''
    const filter = params.get('filter')
    return HttpResponse.json<ExecutionView>({
      ...streamPosition,
      canWriteRounds: true,
      screen: 'S4',
      rounds: rows().filter((row) => row.name!.includes(search) && (!filter || row.phase === filter)),
    })
  })
}
const link = (name: string) => screen.queryByRole('link', { name })

test('상태 아래와 결과에 최신 시도의 건수를 적고 끝난 TC가 없으면 결과를 비운다', async () => {
  server.use(list(() => [running, done]))
  show('/rounds')
  const [first, second] = [
    (await screen.findByRole('link', { name: '12회차 · 배포' })).closest('tr')!,
    screen.getByRole('link', { name: '11회차 · 회귀' }).closest('tr')!,
  ]
  expect(within(first).getByText('실행 중 1 · 중단하는 중 1 · 미실행 1')).toBeVisible()
  expect(within(first).getByText('—')).toBeVisible()
  expect(within(second).getByText('실행 끝남')).toBeVisible()
  expect(within(second).getByText('PASS 2 · 판정 없이 끝남 1')).toBeVisible()
})

test('상태 필터를 검색과 함께 적용해 주소에 남긴다', async () => {
  const asked: string[] = []
  server.use(list(() => [running, done], asked))
  const { input, router } = show('/rounds?project=QA')
  await screen.findByRole('link', { name: '12회차 · 배포' })
  await input.click(screen.getByRole('combobox', { name: '회차 상태' }))
  await input.click(await screen.findByRole('option', { name: '실행 끝남' }))
  await waitFor(() => expect(link('12회차 · 배포')).toBeNull())
  await input.type(screen.getByRole('searchbox'), '배포')
  expect(await screen.findByText('조건에 맞는 회차가 없습니다.')).toBeVisible()
  expect(router.state.location.search).toEqual({ project: 'QA', q: '배포', filter: 'awaiting_review' })
  expect(asked).toContain(new URLSearchParams({ screen: 'S4', search: '배포', filter: 'awaiting_review' }).toString())
  await input.clear(screen.getByRole('searchbox'))
  expect(await screen.findByRole('link', { name: '11회차 · 회귀' })).toHaveAttribute(
    'href',
    expect.stringContaining('filter=awaiting_review'),
  )
})

test('필터에서 벗어난 행은 초점이 있는 동안 새 값으로 남고 초점이 나가면 빠진다', async () => {
  let rows = [running]
  server.use(list(() => rows))
  const { input } = show('/rounds?filter=in_progress')
  const row = await screen.findByRole('link', { name: '12회차 · 배포' })
  act(() => row.focus())
  rows = [{ ...running, phase: 'awaiting_review', summary: done.summary }]
  roundChanged(project.id, running.roundId)
  await waitFor(() => expect(within(row.closest('tr')!).getByText('실행 끝남')).toBeVisible())
  expect(row).toHaveFocus()
  await input.click(screen.getByRole('searchbox'))
  expect(await screen.findByText('조건에 맞는 회차가 없습니다.')).toBeVisible()
})
