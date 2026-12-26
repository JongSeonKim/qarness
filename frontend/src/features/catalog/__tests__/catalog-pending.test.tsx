import '@testing-library/jest-dom/vitest'

import { screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'

import type { ContractError, ProposalSummary } from '@/api/schema.gen'
import {
  conflictMessage,
  editName,
  findConflict,
  initialDetail,
  latestDetail,
  staleRevision,
  staleTargets,
} from '@/test/catalog-conflict'
import { endpoint, openEditor, project, refocus, setupCatalogServer } from '@/test/catalog-page'

const server = setupCatalogServer()
const proposalsPath = endpoint(`/projects/${project.id}/proposals`)

function summary(proposalKey: string, revision?: number): ProposalSummary {
  return {
    proposalId: `id-${proposalKey}`,
    proposalKey,
    state: revision === undefined ? 'pending' : 'approved',
    applied: revision === undefined ? null : { id: 'target', revision },
  } as ProposalSummary
}

function unavailable() {
  return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
}

test.each(staleTargets)(
  '$kind 저장이 대기 제안으로 거절되면 입력과 기준 버전을 두고 안내로 초점을 옮긴다',
  async (target) => {
    let waiting: ProposalSummary[] = []
    const saved: unknown[] = []
    server.use(
      http.get(endpoint(target.detailPath), () => HttpResponse.json(initialDetail(target))),
      http.get(proposalsPath, () => HttpResponse.json({ items: waiting })),
      http.put(endpoint(target.detailPath), async ({ request }) => {
        saved.push(await request.json())
        waiting = [summary('P-18')]
        return HttpResponse.json<ContractError>(
          { code: 'PROPOSAL_PENDING', reason: 'Pending', retryable: false },
          { status: 409 },
        )
      }),
    )
    const { input, name, save } = await editName(target)

    await input.click(save)
    const notice = await screen.findByRole('group', { name: '제안 P-18을 결정해야 저장할 수 있습니다.' })
    expect(notice).toHaveFocus()
    expect(within(notice).getByRole('link', { name: '제안 보기 (새 탭)' })).toHaveAttribute('target', '_blank')
    expect(name).toHaveValue('변경한 이름')
    expect(screen.getByText('기준 rev.1')).toBeVisible()
    expect(save).toHaveAttribute('aria-disabled', 'true')
    expect(save).toHaveAttribute('aria-describedby', notice.id)

    name.focus()
    await input.keyboard('{Control>}{Enter}{/Control}')
    expect(notice).toHaveFocus()
    expect(saved).toHaveLength(1)
  },
)

test('대기 제안 목록을 읽지 못하면 저장을 막지 않고, 거절 뒤에는 돌아와 다시 읽기에 실패할 때까지만 막는다', async () => {
  const target = staleTargets[0]
  let reads = 0
  server.use(
    http.get(endpoint(target.detailPath), () => HttpResponse.json(initialDetail(target))),
    http.get(proposalsPath, () => {
      reads += 1
      return unavailable()
    }),
    http.put(endpoint(target.detailPath), () =>
      HttpResponse.json<ContractError>(
        { code: 'PROPOSAL_PENDING', reason: 'Pending', retryable: false },
        { status: 409 },
      ),
    ),
  )
  const { input, save } = await editName(target)
  await waitFor(() => expect(reads).toBeGreaterThan(0))
  expect(save).not.toHaveAttribute('aria-disabled')

  await input.click(save)
  const notice = await screen.findByRole('group', { name: '제안을 결정해야 저장할 수 있습니다.' })
  expect(within(notice).getByRole('link', { name: '제안 보기 (새 탭)' }).getAttribute('href')).toContain(
    `targetId=${target.path.split('/')[2]}`,
  )
  expect(save).toHaveAttribute('aria-disabled', 'true')

  refocus()
  await waitFor(() => expect(notice).not.toBeInTheDocument())
  expect(save).not.toHaveAttribute('aria-disabled')
})

test.each([
  {
    saves: '승인',
    approved: [summary('P-1', 2)],
    title: '제안이 승인되어 이 TC가 바뀌었습니다.',
    body: '덮어쓰면 승인된 내용이 빠집니다.',
  },
  {
    saves: '승인 전 버전의 승인 기록만 있는 저장',
    approved: [summary('P-1', 1)],
    title: conflictMessage,
    body: '덮어쓰면 그 내용이 빠집니다.',
  },
  {
    saves: '승인과 저장',
    approved: [summary('P-1', 3)],
    title: '제안이 승인되어 이 TC가 바뀌었습니다.',
    body: '덮어쓰면 승인된 내용과 먼저 저장된 내용이 빠집니다.',
  },
])('최신 버전을 읽은 뒤에 읽은 결정 목록으로 $saves 충돌을 안내한다', async ({ approved, title, body }) => {
  const target = staleTargets[0]
  let stale = false
  const reads: string[] = []
  server.use(
    http.get(endpoint(target.detailPath), async () => {
      if (!stale) return HttpResponse.json(initialDetail(target))
      await new Promise((resolve) => setTimeout(resolve, 20))
      reads.push('latest')
      return HttpResponse.json({ ...latestDetail(target), revision: approved[0]?.applied?.revision === 3 ? 3 : 2 })
    }),
    http.get(proposalsPath, ({ request }) => {
      const query = new URL(request.url).searchParams
      if (query.get('tab') !== 'decided') return HttpResponse.json({ items: [] })
      reads.push(`decided ${query.get('entity')}`)
      return HttpResponse.json({ items: approved })
    }),
    http.put(endpoint(target.detailPath), () => {
      stale = true
      return staleRevision()
    }),
  )
  const { input, save } = await editName(target)

  await input.click(save)
  const notice = await screen.findByRole('group', { name: title })
  expect(notice).toHaveAccessibleDescription(body)
  expect(reads).toEqual(['latest', 'decided tc'])
})

test.each(staleTargets)('$kind 결정 목록을 읽지 못하면 다시 읽을 때까지 덮어쓰기를 막는다', async (target) => {
  let stale = false
  let failing = true
  let puts = 0
  server.use(
    http.get(endpoint(target.detailPath), () =>
      HttpResponse.json(stale ? latestDetail(target) : initialDetail(target)),
    ),
    http.get(proposalsPath, ({ request }) =>
      new URL(request.url).searchParams.get('tab') === 'decided' && failing
        ? unavailable()
        : HttpResponse.json({ items: [] }),
    ),
    http.put(endpoint(target.detailPath), () => {
      puts += 1
      stale = true
      return staleRevision()
    }),
  )
  const { input, save } = await editName(target)

  await input.click(save)
  const notice = await findConflict()
  await waitFor(() => expect(notice).toHaveAccessibleDescription('바뀐 내용을 불러오지 못했습니다.'))
  const overwrite = within(notice).getByRole('button', { name: '덮어쓰기' })
  expect(overwrite).toHaveAttribute('aria-disabled', 'true')
  await input.click(overwrite)
  expect(puts).toBe(1)

  failing = false
  await input.click(within(notice).getByRole('button', { name: '다시 시도' }))
  await waitFor(() => expect(notice).toHaveAccessibleName(conflictMessage))
  expect(overwrite).not.toHaveAttribute('aria-disabled')
})

test('대기 제안이 결정되고 돌아오면 저장을 열기 전에 바뀐 버전의 충돌을 안내한다', async () => {
  const target = staleTargets[0]
  let waiting = [summary('P-18')]
  let decided = false
  server.use(
    http.get(endpoint(target.detailPath), () =>
      HttpResponse.json(decided ? latestDetail(target) : initialDetail(target)),
    ),
    http.get(proposalsPath, ({ request }) =>
      HttpResponse.json({
        items:
          new URL(request.url).searchParams.get('tab') === 'decided' ? (decided ? [summary('P-18', 2)] : []) : waiting,
      }),
    ),
  )
  const { input, name, save } = await openWithPending(target)
  const link = screen.getByRole('link', { name: '제안 보기 (새 탭)' })
  link.focus()

  decided = true
  waiting = []
  refocus()
  const notice = await screen.findByRole('group', { name: '제안이 승인되어 이 TC가 바뀌었습니다.' })
  await waitFor(() => expect(notice).toHaveFocus())
  expect(name).toHaveValue('변경한 이름')
  expect(save).toHaveAttribute('aria-disabled', 'true')
  await input.click(save)
  expect(notice).toHaveFocus()
})

async function openWithPending(target: (typeof staleTargets)[number]) {
  const page = await openEditor(target)
  const name = screen.getByLabelText('이름')
  await page.input.clear(name)
  await page.input.type(name, '변경한 이름')
  await screen.findByRole('group', { name: '제안 P-18을 결정해야 저장할 수 있습니다.' })
  return { ...page, name, save: screen.getByRole('button', { name: '저장' }) }
}
