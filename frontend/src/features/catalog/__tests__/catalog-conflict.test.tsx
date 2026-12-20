import '@testing-library/jest-dom/vitest'

import { screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, test, vi } from 'vitest'

import { catalogDetailQueryKey } from '@/api/catalog'
import type { CaseDetail, ContractError, ToolListItem } from '@/api/schema.gen'
import {
  conflictCase,
  conflictSavedBy,
  conflictToolDetail,
  detailItemId,
  detailPagePath,
  initialDetail,
  latestDetail,
  rev2Tool,
  rev3Case,
  rev3ToolDetail,
  staleNotice,
  staleTargets,
} from '@/test/catalog-conflict'
import {
  caseOutput,
  endpoint,
  item,
  project,
  refocus,
  setupCatalogServer,
  show,
  tool,
  toolDetailOutput,
  user,
} from '@/test/catalog-page'
import { holdResponse } from '@/test/hold-response'
import { waitForProjects } from '@/test/wait-for-projects'

const server = setupCatalogServer()

test.each(staleTargets)(
  '$kind 편집 저장이 STALE_REVISION으로 거절되면 최신 상세의 저장자와 시각을 안내하고 저장을 잠근다',
  async (target) => {
    let phase: 'initial' | 'current' = 'initial'
    let putRequests = 0
    let detailRequests = 0
    let detailRev: string | null = null
    let listRequests = 0
    let saved: unknown
    const detailHeld = holdResponse()
    const listHeld = holdResponse()
    server.use(
      http.get(endpoint(target.listPath), async () => {
        listRequests += 1
        if (target.kind === 'Tool' && phase === 'current') await listHeld.pending
        return HttpResponse.json(
          phase === 'initial' ? (target.kind === 'TC' ? [item] : [tool]) : [target.latestListItem],
        )
      }),
      ...(target.kind === 'TC'
        ? [
            http.get(endpoint(target.detailPath), async ({ request }) => {
              if (phase === 'initial') return HttpResponse.json(caseOutput)
              detailRequests += 1
              detailRev = new URL(request.url).searchParams.get('rev')
              await detailHeld.pending
              return HttpResponse.json(conflictCase)
            }),
          ]
        : [
            http.get(endpoint(target.detailPath), async ({ request }) => {
              if (phase === 'initial') return HttpResponse.json(toolDetailOutput)
              detailRequests += 1
              detailRev = new URL(request.url).searchParams.get('rev')
              await detailHeld.pending
              return HttpResponse.json(conflictToolDetail)
            }),
          ]),
      http.put(endpoint(target.putPath), async ({ request }) => {
        putRequests += 1
        saved = await request.json()
        if (putRequests === 1) {
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
        }
        return HttpResponse.json(target.kind === 'TC' ? conflictCase : conflictToolDetail)
      }),
    )
    const { queryClient, input, router } = show(
      target.kind === 'Tool' ? `${target.listRoute}?project=${project.key}` : target.path,
    )
    await waitForProjects(queryClient, user.id)
    if (target.kind === 'Tool') {
      await input.click(await screen.findByRole('link', { name: tool.name }))
      expect(await screen.findByRole('heading', { name: tool.name, level: 1 })).toBeVisible()
      await input.click(screen.getByRole('link', { name: '편집' }))
    }
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    expect(screen.getByText('기준 rev.1')).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const stepTitle = target.kind === 'TC' ? screen.getByLabelText('제목') : null
    const fallback = '다른 저장이 먼저 반영되었습니다. 입력한 내용은 그대로 남아 있습니다.'
    const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    phase = 'current'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(staleNotice(target.kind))
    expect(alert).toHaveTextContent(fallback)
    expect(alert).toHaveAccessibleName(staleNotice(target.kind))
    expect(alert).toHaveAccessibleDescription(fallback)
    expect(alert).toHaveFocus()
    expect(detailRequests).toBe(1)
    expect(detailRev).toBeNull()
    expect(putRequests).toBe(1)
    expect(saved).toMatchObject({ expectedRevision: 1, name: '변경한 이름' })
    expect(screen.getByText('저장 버전 충돌을 해결하세요.')).toBeVisible()
    expect(save).toHaveAttribute('aria-disabled', 'true')
    expect(save).toHaveAttribute('aria-describedby', alert.id)
    expect(
      screen.queryByText('다른 곳에서 변경했습니다. 입력을 확인하고 최신 내용을 불러오세요.'),
    ).not.toBeInTheDocument()

    await input.click(name)
    await input.type(name, ' 계속')
    expect(name).toHaveValue('변경한 이름 계속')
    if (stepTitle) {
      await input.click(stepTitle)
      await input.type(stepTitle, ' 고침')
      expect(stepTitle).toHaveValue('첫 단계 고침')
      await input.click(name)
    }
    detailHeld.release()
    await waitFor(() => expect(alert).toHaveTextContent(resolved))
    expect(alert).toHaveAccessibleDescription(resolved)
    expect(name).toHaveFocus()

    refocus()
    await waitFor(() => expect(queryClient.getQueryData<{ revision: number }>(target.detailQueryKey)?.revision).toBe(2))
    expect(screen.getByText('기준 rev.1')).toBeVisible()
    expect(name).toHaveValue('변경한 이름 계속')
    expect(alert).toHaveTextContent(resolved)

    await input.click(save)
    await input.click(name)
    await input.keyboard('{Enter}')
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(putRequests).toBe(1)
    expect(name).toHaveValue('변경한 이름 계속')

    await input.click(screen.getByRole('button', { name: '취소' }))
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
    if (target.kind === 'Tool') {
      await waitFor(() => expect(listRequests).toBe(3))
      await input.click(screen.getByRole('link', { name: tool.name }))
    } else {
      await input.click(await screen.findByRole('link', { name: target.latestName }))
    }
    expect(await screen.findByRole('heading', { name: target.latestName, level: 1 })).toBeVisible()
    await input.click(screen.getByRole('link', { name: '편집' }))
    expect(
      await screen.findByRole('heading', {
        name: target.kind === 'TC' ? `${item.key} ${target.latestName} 편집` : `${target.latestName} 편집`,
        level: 1,
      }),
    ).toBeVisible()
    expect(screen.getByText('기준 rev.2')).toBeVisible()
    expect(screen.getByLabelText('이름')).toHaveValue(target.latestName)
    if (target.kind === 'Tool') {
      expect(screen.getByLabelText('용도')).toHaveValue(rev2Tool.purpose)
      expect(screen.getByLabelText('사용법')).toHaveValue(rev2Tool.bodyMarkdown)
      listHeld.release()
    }
    expect(screen.queryByText('저장 버전 충돌을 해결하세요.')).not.toBeInTheDocument()
    const reopenedSave = screen.getByRole('button', { name: '저장' })
    expect(reopenedSave).not.toHaveAttribute('aria-disabled')
    expect(reopenedSave).not.toHaveAttribute('aria-describedby')
    await input.click(reopenedSave)
    await waitFor(() => expect(putRequests).toBe(2))
    expect(saved).toMatchObject({ expectedRevision: 2, name: target.latestName })
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
  },
)

test.each(staleTargets)(
  '$kind 편집 저장이 STALE_REVISION으로 거절되고 최신 상세 조회가 실패해도 안내 상자와 저장 잠금을 보인다',
  async (target) => {
    let phase: 'initial' | 'current' = 'initial'
    let putRequests = 0
    let detailRequests = 0
    server.use(
      http.get(endpoint(target.listPath), () => HttpResponse.json(target.kind === 'TC' ? [item] : [tool])),
      ...(target.kind === 'TC'
        ? [
            http.get(endpoint(target.detailPath), () => {
              if (phase === 'initial') return HttpResponse.json(caseOutput)
              detailRequests += 1
              return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
            }),
          ]
        : [
            http.get(endpoint(target.detailPath), () => {
              if (phase === 'initial') return HttpResponse.json(toolDetailOutput)
              detailRequests += 1
              return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
            }),
          ]),
      http.put(endpoint(target.putPath), () => {
        putRequests += 1
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }),
    )
    const { queryClient, input } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const fallback = '다른 저장이 먼저 반영되었습니다. 입력한 내용은 그대로 남아 있습니다.'

    phase = 'current'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await waitFor(() => expect(detailRequests).toBe(1))
    expect(alert).toHaveTextContent(staleNotice(target.kind))
    expect(alert).toHaveTextContent(fallback)
    expect(alert).toHaveAccessibleName(staleNotice(target.kind))
    expect(alert).toHaveAccessibleDescription(fallback)
    expect(alert).toHaveFocus()
    expect(save).toHaveAttribute('aria-disabled', 'true')
    expect(save).toHaveAttribute('aria-describedby', alert.id)
    expect(screen.getByText('저장 버전 충돌을 해결하세요.')).toBeVisible()

    await input.click(save)
    await input.click(name)
    await input.keyboard('{Enter}')
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(putRequests).toBe(1)
    expect(name).toHaveValue('변경한 이름')
  },
)

test.each(staleTargets)(
  '$kind 편집 경합 안내에서 바뀐 내용을 비교하고 닫으면 입력과 초점을 유지한다',
  async (target) => {
    let phase: 'initial' | 'held' = 'initial'
    let detailReads = 0
    let putRequests = 0
    const readStarted = holdResponse()
    const readHeld = holdResponse()
    server.use(
      http.get(endpoint(target.detailPath), async () => {
        if (phase === 'initial') return HttpResponse.json(initialDetail(target))
        detailReads += 1
        readStarted.release()
        await readHeld.pending
        return HttpResponse.json(latestDetail(target))
      }),
      http.put(endpoint(target.putPath), () => {
        putRequests += 1
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }),
    )
    const { queryClient, input } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '초안 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    phase = 'held'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await readStarted.pending
    expect(alert).toHaveFocus()
    const compare = within(alert).getByRole('button', { name: '바뀐 내용 보기' })
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    const discard = within(alert).getByRole('button', { name: '내 수정 버리기' })
    expect(compare).toHaveAttribute('aria-disabled', 'true')
    expect(overwrite).toHaveAttribute('aria-disabled', 'true')
    expect(discard).not.toHaveAttribute('aria-disabled')
    await input.click(compare)
    await input.click(overwrite)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(putRequests).toBe(1)
    expect(detailReads).toBe(1)

    readHeld.release()
    await waitFor(() => expect(alert).toHaveTextContent(resolved))
    expect(compare).not.toHaveAttribute('aria-disabled')
    expect(overwrite).not.toHaveAttribute('aria-disabled')
    expect(screen.getByText('저장 버전 충돌을 해결하세요.')).toBeVisible()

    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    try {
      await input.click(compare)
      const dialog = await screen.findByRole('dialog')
      expect(within(dialog).getByRole('heading', { name: '바뀐 내용 보기' })).toBeVisible()
      expect(within(dialog).getByText('기준 저장 버전 rev.1 ↔ 현재 저장 버전 rev.2')).toBeVisible()
      expect(within(dialog).getByRole('heading', { name: '이름', level: 3 })).toBeVisible()
      expect(
        within(dialog).getByRole('heading', { name: target.kind === 'TC' ? '단계' : '용도', level: 3 }),
      ).toBeVisible()
      expect(within(dialog).queryByText('초안 이름')).not.toBeInTheDocument()
      expect(putRequests).toBe(1)
      expect(detailReads).toBe(1)
      await input.click(within(dialog).getByRole('button', { name: '닫기' }))
      await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
      expect(compare).toHaveFocus()
      expect(name).toHaveValue('초안 이름')
      expect(fetchSpy).not.toHaveBeenCalled()
    } finally {
      fetchSpy.mockRestore()
    }
  },
)

test.each(staleTargets)(
  '$kind 편집 덮어쓰기는 화면의 값과 안내의 최신 버전을 보내고 요청 중 세 버튼과 입력을 잠근다',
  async (target) => {
    let phase: 'initial' | 'current' = 'initial'
    const putHeld = holdResponse()
    const savedBodies: Record<string, unknown>[] = []
    server.use(
      http.get(endpoint(target.detailPath), () =>
        HttpResponse.json(phase === 'initial' ? initialDetail(target) : latestDetail(target)),
      ),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as Record<string, unknown>)
        if (savedBodies.length === 1) {
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
        }
        await putHeld.pending
        return HttpResponse.json(latestDetail(target))
      }),
    )
    const { queryClient, input, router } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    if (target.kind === 'TC') {
      const outline = screen.getByLabelText('개요')
      await input.clear(outline)
      await input.type(outline, '고친 개요')
      await input.click(screen.getByRole('checkbox', { name: '단독 실행' }))
      const stepTitle = screen.getByLabelText('제목')
      await input.clear(stepTitle)
      await input.type(stepTitle, '고친 단계')
    } else {
      const purpose = screen.getByLabelText('용도')
      await input.clear(purpose)
      await input.type(purpose, '고친 용도')
      const body = screen.getByLabelText('사용법')
      await input.clear(body)
      await input.type(body, '고친 사용법')
      await input.click(screen.getByRole('combobox', { name: '실행에 필요한 브라우저' }))
      await input.click(await screen.findByRole('option', { name: '필요' }))
    }
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
    phase = 'current'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await waitFor(() => expect(alert).toHaveTextContent(resolved))
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))

    await input.dblClick(overwrite)
    await waitFor(() => expect(savedBodies).toHaveLength(2))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    await waitFor(() => expect(name).toHaveAttribute('readonly'))
    for (const label of ['바뀐 내용 보기', '내 수정으로 덮어쓰기', '내 수정 버리기']) {
      expect(within(alert).getByRole('button', { name: label })).toHaveAttribute('aria-disabled', 'true')
    }
    expect(save).toHaveAttribute('aria-disabled', 'true')
    if (target.kind === 'TC') {
      expect(screen.getByLabelText('개요')).toHaveAttribute('readonly')
      expect(screen.getByLabelText('제목')).toHaveAttribute('readonly')
    } else {
      expect(screen.getByLabelText('용도')).toHaveAttribute('readonly')
      expect(screen.getByLabelText('사용법')).toHaveAttribute('readonly')
    }
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(savedBodies).toHaveLength(2)

    putHeld.release()
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
    expect(savedBodies[1]).toMatchObject({ expectedRevision: 2, name: '변경한 이름' })
    if (target.kind === 'TC') {
      expect(savedBodies[1]).toMatchObject({
        outlineMarkdown: '고친 개요',
        exclusiveRun: true,
        steps: [{ title: '고친 단계', bodyMarkdown: '단계 내용', stepNo: 1 }],
      })
    } else {
      expect(savedBodies[1]).toMatchObject({
        purpose: '고친 용도',
        requiresBrowserSession: true,
        bodyMarkdown: '고친 사용법',
      })
    }
  },
)

test.each(staleTargets)('$kind 편집 덮어쓰기 중 다시 경합하면 새로 읽은 버전으로만 저장한다', async (target) => {
  type Phase = 'initial' | 'rev2' | 'rev3'
  let phase: Phase = 'initial'
  let holdNextRead = false
  let detailReads = 0
  const read3Started = holdResponse()
  const read3Held = holdResponse()
  const savedBodies: Record<string, unknown>[] = []
  const rev3 = target.kind === 'TC' ? rev3Case : rev3ToolDetail
  const rev2 = target.kind === 'TC' ? conflictCase : conflictToolDetail
  server.use(
    http.get(endpoint(target.detailPath), async () => {
      if (phase === 'initial') return HttpResponse.json(initialDetail(target))
      detailReads += 1
      if (phase === 'rev3' && holdNextRead) {
        read3Started.release()
        await read3Held.pending
        return HttpResponse.json(rev3)
      }
      return HttpResponse.json(phase === 'rev2' ? rev2 : rev3)
    }),
    http.put(endpoint(target.putPath), async ({ request }) => {
      savedBodies.push((await request.json()) as Record<string, unknown>)
      if (savedBodies.length <= 2) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }
      return HttpResponse.json(rev3)
    }),
  )
  const { queryClient, input, router } = show(target.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

  phase = 'rev2'
  await input.click(save)
  const alert = await screen.findByRole('alert')
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  phase = 'rev3'
  refocus()
  await waitFor(() => expect(queryClient.getQueryData<{ revision: number }>(target.detailQueryKey)?.revision).toBe(3))
  await input.click(within(alert).getByRole('button', { name: '바뀐 내용 보기' }))
  const firstDialog = await screen.findByRole('dialog')
  expect(within(firstDialog).getByText('기준 저장 버전 rev.1 ↔ 현재 저장 버전 rev.2')).toBeVisible()
  await input.click(within(firstDialog).getByRole('button', { name: '닫기' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(within(alert).getByRole('button', { name: '바뀐 내용 보기' })).toHaveFocus()

  holdNextRead = true
  await input.click(within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' }))
  await waitFor(() => expect(savedBodies).toHaveLength(2))
  expect(savedBodies[1]).toMatchObject({ expectedRevision: 2 })
  await read3Started.pending
  await waitFor(() => expect(alert).toHaveFocus())
  const compareAfterStale = within(alert).getByRole('button', { name: '바뀐 내용 보기' })
  const overwriteAfterStale = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  expect(compareAfterStale).toHaveAttribute('aria-disabled', 'true')
  expect(overwriteAfterStale).toHaveAttribute('aria-disabled', 'true')
  await input.click(compareAfterStale)
  await input.click(overwriteAfterStale)
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(savedBodies).toHaveLength(2)

  read3Held.release()
  await waitFor(() => expect(compareAfterStale).not.toHaveAttribute('aria-disabled'))
  await input.click(compareAfterStale)
  const secondDialog = await screen.findByRole('dialog')
  expect(within(secondDialog).getByText('기준 저장 버전 rev.1 ↔ 현재 저장 버전 rev.3')).toBeVisible()
  await input.click(within(secondDialog).getByRole('button', { name: '닫기' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(detailReads).toBeGreaterThanOrEqual(3)

  await input.click(within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' }))
  await waitFor(() => expect(savedBodies).toHaveLength(3))
  expect(savedBodies[2]).toMatchObject({ expectedRevision: 3, name: '변경한 이름' })
  await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2, 3])
})

test('TC 덮어쓰기는 최신 버전에 없는 단계의 stepNo를 빼고 나머지는 유지한다', async () => {
  const initial: CaseDetail = {
    ...caseOutput,
    steps: [
      { stepNo: 1, title: '첫 단계', bodyMarkdown: '본문1' },
      { stepNo: 2, title: '둘째 단계', bodyMarkdown: '본문2' },
    ],
  }
  const latest: CaseDetail = {
    ...conflictCase,
    steps: [
      { stepNo: 1, title: '새 단계', bodyMarkdown: '새 단계 내용' },
      { stepNo: 3, title: '셋째 단계', bodyMarkdown: '본문3' },
    ],
  }
  let phase: 'initial' | 'current' = 'initial'
  const savedBodies: { expectedRevision: number; steps: Record<string, unknown>[] }[] = []
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json(phase === 'initial' ? initial : latest),
    ),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      savedBodies.push((await request.json()) as { expectedRevision: number; steps: Record<string, unknown>[] })
      if (savedBodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }
      return HttpResponse.json(latest)
    }),
  )
  const { queryClient, input, router } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).toBeVisible()
  expect(await screen.findByRole('button', { name: '둘째 단계' })).toBeVisible()
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
  phase = 'current'
  await input.click(screen.getByRole('button', { name: '저장' }))
  const alert = await screen.findByRole('alert')
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  await input.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(2))
  expect(savedBodies[1]?.expectedRevision).toBe(2)
  expect(savedBodies[1]?.steps).toEqual([
    { title: '첫 단계', bodyMarkdown: '본문1', stepNo: 1 },
    { title: '둘째 단계', bodyMarkdown: '본문2' },
  ])
  expect(savedBodies[1]?.steps[1]).not.toHaveProperty('stepNo')
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test('TC 덮어쓰기 요청은 화면의 참조 Tool 칩 ID만 담고 저장 중에는 선택을 잠근다', async () => {
  const otherTool: ToolListItem = {
    ...tool,
    id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    key: 'QA-009',
    name: '결제 확인',
  }
  const thirdTool: ToolListItem = {
    ...tool,
    id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
    key: 'QA-010',
    name: '주문 조회',
  }
  const initial: CaseDetail = { ...caseOutput, toolIds: [tool.id] }
  const latest: CaseDetail = { ...conflictCase, toolIds: [tool.id] }
  let phase: 'initial' | 'current' = 'initial'
  const putHeld = holdResponse()
  const savedBodies: { expectedRevision: number; toolIds?: string[] }[] = []
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool, otherTool, thirdTool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json(phase === 'initial' ? initial : latest),
    ),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      savedBodies.push((await request.json()) as { expectedRevision: number; toolIds?: string[] })
      if (savedBodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }
      await putHeld.pending
      return HttpResponse.json(latest)
    }),
  )
  const { queryClient, input, router } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).toBeVisible()
  expect(await screen.findByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  await input.click(screen.getByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  await input.click(await screen.findByRole('option', { name: new RegExp(otherTool.name) }))
  await input.keyboard('{Escape}')
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  expect(screen.getByRole('button', { name: `${otherTool.name} 빼기` })).toBeVisible()
  expect(screen.queryByRole('button', { name: `${thirdTool.name} 빼기` })).not.toBeInTheDocument()
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
  phase = 'current'
  await input.click(screen.getByRole('button', { name: '저장' }))
  const alert = await screen.findByRole('alert')
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  await input.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(2))
  expect(savedBodies[1]).toMatchObject({ expectedRevision: 2 })
  expect(savedBodies[1]?.toolIds).toEqual([tool.id, otherTool.id])

  const trigger = screen.getByRole('button', { name: 'Tool 이름으로 찾아 더하기' })
  const chip = screen.getByRole('button', { name: `${tool.name} 빼기` })
  const otherChip = screen.getByRole('button', { name: `${otherTool.name} 빼기` })
  await waitFor(() => expect(trigger).toHaveAttribute('aria-disabled', 'true'))
  expect(chip).toHaveAttribute('aria-disabled', 'true')
  expect(otherChip).toHaveAttribute('aria-disabled', 'true')
  await input.click(trigger)
  await input.click(chip)
  expect(screen.queryByRole('listbox', { name: '참조 Tool' })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  expect(screen.getByRole('button', { name: `${otherTool.name} 빼기` })).toBeVisible()

  putHeld.release()
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

const discardReadCases = staleTargets.flatMap((target) =>
  [
    { outcome: '성공', readFailed: false },
    { outcome: '실패', readFailed: true },
  ].map(({ outcome, readFailed }) => ({ ...target, outcome, readFailed })),
)

test.each(discardReadCases)(
  '$kind 내 수정 버리기는 상세 캐시의 최신 버전을 보여 다시 읽기 $outcome 뒤에도 남기고 다시 편집하면 최신 값과 기준으로 채운다',
  async (target) => {
    type Phase = 'initial' | 'conflict' | 'after-discard' | 'recovered'
    let phase: Phase = 'initial'
    const afterDiscardStarted = holdResponse()
    const afterDiscardHeld = holdResponse()
    const savedBodies: { expectedRevision: number }[] = []
    server.use(
      http.get(endpoint(target.detailPath), async ({ request }) => {
        const rev = new URL(request.url).searchParams.get('rev')
        if (rev === '1') return HttpResponse.json(initialDetail(target))
        if (rev === '2') return HttpResponse.json(latestDetail(target))
        if (phase === 'initial') return HttpResponse.json(initialDetail(target))
        if (phase === 'conflict') return HttpResponse.json(latestDetail(target))
        if (phase === 'recovered') return HttpResponse.json(latestDetail(target))
        afterDiscardStarted.release()
        await afterDiscardHeld.pending
        if (target.readFailed) {
          return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
        }
        return HttpResponse.json(latestDetail(target))
      }),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as { expectedRevision: number })
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }),
    )
    const { queryClient, input, router } = show(detailPagePath(target))
    await waitForProjects(queryClient, user.id)
    const initialName = initialDetail(target).name
    expect(await screen.findByRole('heading', { name: initialName, level: 1 })).toBeVisible()
    await input.click(screen.getByRole('link', { name: '편집' }))
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '버릴 이름')
    const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
    phase = 'conflict'
    await input.click(screen.getByRole('button', { name: '저장' }))
    const alert = await screen.findByRole('alert')
    await waitFor(() => expect(alert).toHaveTextContent(resolved))
    phase = 'after-discard'
    const discard = within(alert).getByRole('button', { name: '내 수정 버리기' })
    expect(discard).not.toHaveAttribute('aria-disabled')
    await input.click(discard)
    const detailPathname = target.kind === 'TC' ? `/tcs/${item.id}` : `/tools/${tool.id}`
    await waitFor(() => expect(router.state.location.pathname).toBe(detailPathname))
    await afterDiscardStarted.pending
    const latestName = target.kind === 'TC' ? conflictCase.name : conflictToolDetail.name
    const detailKey = catalogDetailQueryKey(
      user.id,
      project.id,
      target.kind === 'TC' ? 'tc' : 'tool',
      detailItemId(target),
    )
    expect(queryClient.getQueryData<{ revision: number }>(detailKey)?.revision).toBe(2)
    expect(await screen.findByRole('heading', { name: latestName, level: 1 })).toBeVisible()
    expect(new URLSearchParams(router.state.location.searchStr).get('rev')).toBeNull()
    expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(project.key)
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
    afterDiscardHeld.release()
    await waitFor(() =>
      expect(queryClient.getQueryState(detailKey)?.status).toBe(target.readFailed ? 'error' : 'success'),
    )
    expect(await screen.findByRole('heading', { name: latestName, level: 1 })).toBeVisible()
    expect(screen.getByText(/rev\.2 · 저장/)).toBeVisible()
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
    phase = 'recovered'
    await input.click(screen.getByRole('link', { name: '편집' }))
    const editHeading = target.kind === 'TC' ? `${item.key} ${latestName} 편집` : `${latestName} 편집`
    expect(await screen.findByRole('heading', { name: editHeading, level: 1 })).toBeVisible()
    expect(screen.getByText('기준 rev.2')).toBeVisible()
    expect(screen.getByLabelText('이름')).toHaveValue(latestName)
    if (target.kind === 'TC') {
      expect(screen.getByLabelText('개요')).toHaveValue(conflictCase.outlineMarkdown)
    } else {
      expect(screen.getByLabelText('용도')).toHaveValue(conflictToolDetail.purpose)
      expect(screen.getByLabelText('사용법')).toHaveValue(conflictToolDetail.bodyMarkdown)
    }
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
  },
)

test.each(staleTargets)('$kind 내 수정 버리기는 최신 버전을 읽지 못했으면 예전 상세 캐시를 지운다', async (target) => {
  type Phase = 'initial' | 'conflict' | 'after-discard'
  let phase: Phase = 'initial'
  const afterDiscardStarted = holdResponse()
  const afterDiscardHeld = holdResponse()
  const savedBodies: { expectedRevision: number }[] = []
  server.use(
    http.get(endpoint(target.detailPath), async ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      if (rev === '1') return HttpResponse.json(initialDetail(target))
      if (phase === 'initial') return HttpResponse.json(initialDetail(target))
      if (phase === 'conflict') {
        return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      }
      afterDiscardStarted.release()
      await afterDiscardHeld.pending
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
    http.put(endpoint(target.putPath), async ({ request }) => {
      savedBodies.push((await request.json()) as { expectedRevision: number })
      return HttpResponse.json<ContractError>(
        { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
        { status: 409 },
      )
    }),
  )
  const { queryClient, input, router } = show(detailPagePath(target))
  await waitForProjects(queryClient, user.id)
  const initialName = initialDetail(target).name
  expect(await screen.findByRole('heading', { name: initialName, level: 1 })).toBeVisible()
  await input.click(screen.getByRole('link', { name: '편집' }))
  expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '버릴 이름')
  phase = 'conflict'
  await input.click(screen.getByRole('button', { name: '저장' }))
  const alert = await screen.findByRole('alert')
  expect(await screen.findByText('최신 저장 버전을 불러오지 못했습니다.')).toBeVisible()
  phase = 'after-discard'
  await input.click(within(alert).getByRole('button', { name: '내 수정 버리기' }))
  await afterDiscardStarted.pending
  const detailKey = catalogDetailQueryKey(
    user.id,
    project.id,
    target.kind === 'TC' ? 'tc' : 'tool',
    detailItemId(target),
  )
  expect(queryClient.getQueryData(detailKey)).toBeUndefined()
  expect(await screen.findByText('불러오는 중')).toBeVisible()
  expect(screen.queryByText(/rev\.1/)).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: initialName, level: 1 })).not.toBeInTheDocument()
  afterDiscardHeld.release()
  expect(await screen.findByText('불러오지 못했습니다.')).toBeVisible()
  expect(screen.queryByText(/rev\.1/)).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: initialName, level: 1 })).not.toBeInTheDocument()
  expect(queryClient.getQueryData(detailKey)).toBeUndefined()
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
  expect(new URLSearchParams(router.state.location.searchStr).get('rev')).toBeNull()
})

test.each(staleTargets)(
  '$kind 편집은 최신 버전 읽기 실패 뒤 다시 시도로 읽고 읽는 동안 덮어쓰기를 막는다',
  async (target) => {
    let phase: 'initial' | 'fail' | 'retry' = 'initial'
    let reads = 0
    let putRequests = 0
    const retryStarted = holdResponse()
    const retryHeld = holdResponse()
    server.use(
      http.get(endpoint(target.detailPath), async () => {
        if (phase === 'initial') return HttpResponse.json(initialDetail(target))
        reads += 1
        if (phase === 'fail') {
          return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
        }
        retryStarted.release()
        await retryHeld.pending
        return HttpResponse.json(latestDetail(target))
      }),
      http.put(endpoint(target.putPath), () => {
        putRequests += 1
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }),
    )
    const { queryClient, input } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const fallback = '다른 저장이 먼저 반영되었습니다. 입력한 내용은 그대로 남아 있습니다.'
    const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    phase = 'fail'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await waitFor(() => expect(reads).toBe(1))
    expect(alert).toHaveTextContent(fallback)
    expect(alert).toHaveAccessibleDescription(fallback)
    expect(alert).toHaveFocus()
    expect(await screen.findByText('최신 저장 버전을 불러오지 못했습니다.')).toBeVisible()
    expect(within(alert).queryByRole('button', { name: '바뀐 내용 보기' })).not.toBeInTheDocument()
    const retry = within(alert).getByRole('button', { name: '다시 시도' })
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    expect(overwrite).toHaveAttribute('aria-disabled', 'true')
    expect(within(alert).getByRole('button', { name: '내 수정 버리기' })).not.toHaveAttribute('aria-disabled')
    await input.click(overwrite)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(putRequests).toBe(1)

    phase = 'retry'
    await input.click(retry)
    await retryStarted.pending
    expect(reads).toBe(2)
    await waitFor(() => expect(retry).toHaveAttribute('aria-disabled', 'true'))
    await input.click(retry)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(reads).toBe(2)
    retryHeld.release()
    await waitFor(() => expect(alert).toHaveTextContent(resolved))
    expect(screen.queryByText('최신 저장 버전을 불러오지 못했습니다.')).not.toBeInTheDocument()
    expect(within(alert).getByRole('button', { name: '바뀐 내용 보기' })).not.toHaveAttribute('aria-disabled')
    expect(overwrite).not.toHaveAttribute('aria-disabled')
  },
)

const refusalCases = staleTargets.flatMap((target) =>
  [
    { status: 403, code: 'FORBIDDEN', message: '이 화면에 접근할 권한이 없습니다.' },
    { status: 404, code: 'NOT_FOUND', message: '프로젝트 또는 항목을 찾을 수 없습니다.' },
  ].map((refusal) => ({ ...target, ...refusal })),
)

test.each(refusalCases)(
  '$kind 편집의 최신 버전 읽기 $status 응답은 권한 안내만 보이고 다시 시도와 덮어쓰기를 막는다',
  async (target) => {
    let phase: 'initial' | 'refused' = 'initial'
    let reads = 0
    let putRequests = 0
    server.use(
      http.get(endpoint(target.detailPath), () => {
        if (phase === 'initial') return HttpResponse.json(initialDetail(target))
        reads += 1
        return HttpResponse.json<ContractError>(
          { code: target.code, reason: target.code, retryable: false },
          { status: target.status },
        )
      }),
      http.put(endpoint(target.putPath), () => {
        putRequests += 1
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }),
    )
    const { queryClient, input } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))

    phase = 'refused'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await waitFor(() => expect(reads).toBe(1))
    expect(await within(alert).findByText(target.message)).toBeVisible()
    expect(within(alert).queryByText('최신 저장 버전을 불러오지 못했습니다.')).not.toBeInTheDocument()
    expect(within(alert).queryByRole('button', { name: '다시 시도' })).not.toBeInTheDocument()
    expect(within(alert).queryByRole('button', { name: '바뀐 내용 보기' })).not.toBeInTheDocument()
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    expect(overwrite).toHaveAttribute('aria-disabled', 'true')
    expect(within(alert).getByRole('button', { name: '내 수정 버리기' })).not.toHaveAttribute('aria-disabled')
    expect(save).toHaveAttribute('aria-disabled', 'true')
    await input.click(overwrite)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(putRequests).toBe(1)
    expect(name).toHaveValue('변경한 이름')
  },
)

test.each(refusalCases)(
  '$kind 편집의 다시 시도가 $status 응답으로 끝나면 초점이 경합 안내로 돌아온다',
  async (target) => {
    let phase: 'initial' | 'fail' | 'retry' = 'initial'
    const savedBodies: { expectedRevision: number }[] = []
    server.use(
      http.get(endpoint(target.detailPath), () => {
        if (phase === 'initial') return HttpResponse.json(initialDetail(target))
        if (phase === 'fail') {
          return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
        }
        return HttpResponse.json<ContractError>(
          { code: target.code, reason: target.code, retryable: false },
          { status: target.status },
        )
      }),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as { expectedRevision: number })
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }),
    )
    const { queryClient, input } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))

    phase = 'fail'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    expect(await screen.findByText('최신 저장 버전을 불러오지 못했습니다.')).toBeVisible()
    const retry = within(alert).getByRole('button', { name: '다시 시도' })
    retry.focus()
    expect(retry).toHaveFocus()
    phase = 'retry'
    await input.click(retry)
    expect(await within(alert).findByText(target.message)).toBeVisible()
    expect(within(alert).queryByRole('button', { name: '다시 시도' })).not.toBeInTheDocument()
    await waitFor(() => expect(alert).toHaveFocus())
    expect(save).toHaveAttribute('aria-disabled', 'true')
    expect(name).toHaveValue('변경한 이름')
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
  },
)

test.each(staleTargets)('$kind 편집 덮어쓰기의 빈칸 검사는 요청하지 않고 안내와 다른 입력을 남긴다', async (target) => {
  let phase: 'initial' | 'current' = 'initial'
  const savedBodies: Record<string, unknown>[] = []
  server.use(
    http.get(endpoint(target.detailPath), () =>
      HttpResponse.json(phase === 'initial' ? initialDetail(target) : latestDetail(target)),
    ),
    http.put(endpoint(target.putPath), async ({ request }) => {
      savedBodies.push((await request.json()) as Record<string, unknown>)
      if (savedBodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }
      return HttpResponse.json(latestDetail(target))
    }),
  )
  const { queryClient, input } = show(target.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  if (target.kind === 'TC') {
    await input.clear(screen.getByLabelText('개요'))
    await input.type(screen.getByLabelText('개요'), '고친 개요')
  } else {
    await input.clear(screen.getByLabelText('용도'))
    await input.type(screen.getByLabelText('용도'), '고친 용도')
  }
  phase = 'current'
  await input.click(screen.getByRole('button', { name: '저장' }))
  const alert = await screen.findByRole('alert')
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  await input.clear(name)
  await input.click(overwrite)
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(savedBodies).toHaveLength(1)
  expect(name).toHaveFocus()
  expect(screen.getByText('이름을 입력하세요')).toBeVisible()
  expect(alert).toHaveTextContent(resolved)
  expect(screen.getByText('저장 버전 충돌을 해결하세요.')).toBeVisible()
  expect(overwrite).not.toHaveAttribute('aria-disabled')
  if (target.kind === 'TC') {
    expect(screen.getByLabelText('개요')).toHaveValue('고친 개요')
  } else {
    expect(screen.getByLabelText('용도')).toHaveValue('고친 용도')
  }
})

test.each(staleTargets)('$kind 편집 덮어쓰기가 503이면 안내와 입력을 남기고 다시 누를 수 있다', async (target) => {
  let phase: 'initial' | 'current' = 'initial'
  const savedBodies: Record<string, unknown>[] = []
  server.use(
    http.get(endpoint(target.detailPath), () =>
      HttpResponse.json(phase === 'initial' ? initialDetail(target) : latestDetail(target)),
    ),
    http.put(endpoint(target.putPath), async ({ request }) => {
      savedBodies.push((await request.json()) as Record<string, unknown>)
      if (savedBodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }
      if (savedBodies.length === 2) {
        return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      }
      return HttpResponse.json(latestDetail(target))
    }),
  )
  const { queryClient, input, router } = show(target.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  phase = 'current'
  await input.click(screen.getByRole('button', { name: '저장' }))
  const alert = await screen.findByRole('alert')
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  await input.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(2))
  expect(await screen.findByText('요청을 완료하지 못했습니다. 다시 시도하세요.')).toBeVisible()
  expect(alert).toHaveTextContent(resolved)
  expect(screen.getByText('저장 버전 충돌을 해결하세요.')).toBeVisible()
  expect(name).toHaveValue('변경한 이름')
  expect(savedBodies[1]).toMatchObject({ expectedRevision: 2, name: '변경한 이름' })
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  await input.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(3))
  expect(savedBodies[2]).toMatchObject({ expectedRevision: 2, name: '변경한 이름' })
  await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
})

test('Tool 편집 덮어쓰기의 이름 중복은 이름 칸에 붙이고 안내를 남긴 채 다시 누를 수 있다', async () => {
  let phase: 'initial' | 'current' = 'initial'
  const savedBodies: Record<string, unknown>[] = []
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools/${tool.id}`), () =>
      HttpResponse.json(phase === 'initial' ? toolDetailOutput : conflictToolDetail),
    ),
    http.put(endpoint(`/projects/${project.id}/tools/${tool.id}`), async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>
      savedBodies.push(body)
      if (savedBodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }
      if (body.name === '이미 있는 이름') {
        return HttpResponse.json<ContractError>(
          { code: 'TOOL_NAME_TAKEN', reason: 'Tool name taken', retryable: false },
          { status: 409 },
        )
      }
      return HttpResponse.json(conflictToolDetail)
    }),
  )
  const { queryClient, input, router } = show(`/tools/${tool.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '이미 있는 이름')
  phase = 'current'
  await input.click(screen.getByRole('button', { name: '저장' }))
  const alert = await screen.findByRole('alert')
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))

  await input.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(2))
  expect(await screen.findByText('이 프로젝트에 같은 이름의 Tool 정의가 있습니다.')).toBeVisible()
  expect(name).toHaveAttribute('aria-invalid', 'true')
  expect(name).toHaveAttribute('aria-describedby', 'tool-name-error')
  await waitFor(() => expect(name).toHaveFocus())
  expect(alert).toHaveTextContent(resolved)
  expect(screen.getByText('저장 버전 충돌을 해결하세요.')).toBeVisible()
  expect(screen.queryByText('요청을 완료하지 못했습니다. 다시 시도하세요.')).not.toBeInTheDocument()
  expect(overwrite).not.toHaveAttribute('aria-disabled')

  await input.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(3))
  expect(savedBodies[2]).toMatchObject({ expectedRevision: 2, name: '이미 있는 이름' })
  await input.clear(name)
  await input.type(name, '고친 이름')
  await input.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(4))
  expect(savedBodies[3]).toMatchObject({ expectedRevision: 2, name: '고친 이름' })
  await waitFor(() => expect(router.state.location.pathname).toBe('/tools'))
})
