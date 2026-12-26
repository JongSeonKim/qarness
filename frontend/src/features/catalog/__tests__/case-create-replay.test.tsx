import '@testing-library/jest-dom/vitest'

import { act, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'

import type { CaseChange, CaseDetail, CaseInput, ContractError, LoginResult } from '@/api/schema.gen'
import {
  caseDetailResponse,
  caseEditor,
  caseOutput,
  endpoint,
  item,
  project,
  projectB,
  setupCatalogServer,
  show,
  user,
} from '@/test/catalog-page'
import { forbidWrite, sessions } from '@/test/forbidden-write'

const server = setupCatalogServer()
const failureMessage = '요청을 완료하지 못했습니다. 다시 시도하세요.'
const rejected = (code: string, status: number) =>
  HttpResponse.json<ContractError>({ code, reason: code, retryable: false }, { status })

async function startDraft() {
  const page = show(`/tcs/new?project=${project.key}`)
  await fillDraft(page.input)
  return page
}

async function fillDraft(input: ReturnType<typeof show>['input']) {
  await input.type(await screen.findByLabelText('이름'), caseOutput.name)
  await input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
  await input.type(screen.getByLabelText('제목'), caseOutput.steps[0]!.title)
}

function dropFirstCreateResponse({
  failReplay = false,
  refuseReplay,
}: { failReplay?: boolean; refuseReplay?: (args: { request: Request }) => Response } = {}) {
  const requests: { key: string | null; body: CaseInput; actor: string | null }[] = []
  const created = new Map<string, CaseInput>()
  server.use(
    http.post(endpoint(caseEditor.listPath), async ({ request }) => {
      const key = request.headers.get('Idempotency-Key')
      const body = (await request.json()) as CaseInput
      requests.push({ key, body, actor: request.headers.get('X-QA-User') })
      if (!key) return rejected('INVALID_PAYLOAD', 422)
      if (!created.has(key)) {
        created.set(key, body)
        return HttpResponse.error()
      }
      if (JSON.stringify(body) !== JSON.stringify(created.get(key))) return rejected('REQUEST_CHANGED', 409)
      if (refuseReplay) return refuseReplay({ request })
      return failReplay ? HttpResponse.error() : HttpResponse.json<CaseDetail>(caseOutput, { status: 201 })
    }),
    caseDetailResponse(),
  )
  return { requests, created }
}

test('만들기 응답을 잃고 같은 내용을 재전송하면 같은 키로 만든 TC 하나의 상세를 연다', async () => {
  const { requests, created } = dropFirstCreateResponse()
  const { input, router } = await startDraft()
  const save = screen.getByRole('button', { name: '만들기' })
  await input.click(save)
  expect(await screen.findByText(failureMessage)).toBeVisible()
  expect(screen.getByLabelText('이름')).toHaveValue(caseOutput.name)
  await input.click(save)
  await waitFor(() => expect(router.state.location.pathname).toBe(`/tcs/${item.id}`))
  expect(requests).toHaveLength(2)
  expect(requests[0]?.key).toMatch(/^[0-9a-f-]{36}$/)
  expect(requests[0]?.actor).toBe(user.id)
  expect(requests[1]).toEqual(requests[0])
  expect(created.size).toBe(1)
})

test.each([false, true])(
  '바꿔 보낸 요청이 거절되면 만들기를 잠그고 지금 입력을 유지한다 (번호 확인 실패 %s)',
  async (failReplay) => {
    const { requests, created } = dropFirstCreateResponse({ failReplay })
    const edits: CaseChange[] = []
    server.use(
      http.put(endpoint(caseEditor.detailPath), async ({ request }) => {
        const body = (await request.json()) as CaseChange
        edits.push(body)
        return HttpResponse.json<CaseDetail>({ ...caseOutput, name: body.name, revision: 2 })
      }),
    )
    const { input, router } = await startDraft()
    const name = screen.getByLabelText('이름')
    const save = screen.getByRole('button', { name: '만들기' })
    await input.click(save)
    await screen.findByText(failureMessage)
    await input.type(name, ' 수정')
    await input.click(save)
    const action = await screen.findByRole('button', {
      name: failReplay ? 'TC 목록 보기' : `${item.key} 편집에서 이어 쓰기`,
    })
    const notice = action.closest('[role=alert]')
    expect(notice).toHaveFocus()
    expect(notice).toHaveTextContent(
      failReplay
        ? '필요한 내용을 먼저 복사하세요.'
        : `앞서 보낸 내용으로 이미 만들었습니다(${item.key}). 고친 내용은 저장하지 않았습니다.`,
    )
    await waitFor(() => expect(screen.queryByText(failureMessage)).not.toBeInTheDocument())
    expect(save).toHaveAttribute('aria-disabled', 'true')
    await input.type(name, ' 추가')
    const finalName = `${caseOutput.name} 수정 추가`
    expect(name).toHaveValue(finalName)
    expect(action).toBeVisible()
    expect(requests).toHaveLength(3)
    expect(requests[1]).toMatchObject({ key: requests[0]?.key, body: { name: `${caseOutput.name} 수정` } })
    expect(requests[2]).toEqual(requests[0])
    expect(created.size).toBe(1)

    await input.click(action)
    if (failReplay) {
      await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
      await act(() => router.navigate({ to: '/tcs/new', search: { project: project.key } }))
      expect(await screen.findByLabelText('이름')).toHaveValue('')
    } else {
      await screen.findByRole('heading', { name: caseEditor.heading })
      expect(screen.getByLabelText('이름')).toHaveValue(finalName)
      expect(router.history.location.href).not.toContain(encodeURIComponent(finalName))
      await input.click(screen.getByRole('button', { name: '취소' }))
      await input.click(await screen.findByRole('button', { name: '머무르기' }))
      expect(screen.getByLabelText('이름')).toHaveValue(finalName)
      await input.click(screen.getByRole('button', { name: '저장' }))
      await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
      expect(edits).toEqual([
        expect.objectContaining({
          name: finalName,
          expectedRevision: 1,
          steps: [{ stepNo: 1, title: caseOutput.steps[0]!.title, bodyMarkdown: '' }],
        }),
      ])
    }
    expect(screen.queryByRole('button', { name: '떠나기' })).not.toBeInTheDocument()
  },
)

test('거절 뒤 입력을 고쳐도 같은 키를 쓰고 프로젝트를 바꾸면 새 만들기 키를 쓴다', async () => {
  const keys: { projectId: string; key: string | null }[] = []
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json([project, projectB])),
    http.get(endpoint(`/projects/${projectB.id}/tools`), () => HttpResponse.json([])),
    http.post(endpoint('/projects/:projectId/test-cases'), ({ params, request }) => {
      keys.push({ projectId: String(params.projectId), key: request.headers.get('Idempotency-Key') })
      return rejected('INVALID_PAYLOAD', 422)
    }),
  )
  const { input, router } = await startDraft()
  await input.click(screen.getByRole('button', { name: '만들기' }))
  await screen.findByText('입력한 값을 확인하세요.')
  await input.type(screen.getByLabelText('이름'), ' 고침')
  await input.click(screen.getByRole('button', { name: '만들기' }))
  await screen.findByText('입력한 값을 확인하세요.')
  act(() => {
    void router.navigate({ to: '/tcs/new', search: { project: projectB.key } })
  })
  await input.click(await screen.findByRole('button', { name: '떠나기' }))
  await waitFor(() => expect(screen.getByLabelText('이름')).toHaveValue(''))
  await fillDraft(input)
  await input.click(screen.getByRole('button', { name: '만들기' }))
  await screen.findByText('입력한 값을 확인하세요.')
  expect(keys.map(({ projectId }) => projectId)).toEqual([project.id, project.id, projectB.id])
  expect(keys[0]?.key).toMatch(/^[0-9a-f-]{36}$/)
  expect(keys[1]?.key).toBe(keys[0]?.key)
  expect(keys[2]?.key).toMatch(/^[0-9a-f-]{36}$/)
  expect(keys[2]?.key).not.toBe(keys[0]?.key)
})

test('편집으로 옮긴 미저장 입력은 계정을 바꾸면 사라진다', async () => {
  dropFirstCreateResponse()
  let account = user
  const nextUser = { ...user, id: 'a3cfa240-84e3-4990-83e6-e9fb4f89d528', email: 'next@example.org' }
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(account)),
    http.post(endpoint('/login'), () =>
      HttpResponse.json<LoginResult>({ userId: nextUser.id, mustChangePassword: false }),
    ),
  )
  const { input, queryClient, router } = await startDraft()
  const save = screen.getByRole('button', { name: '만들기' })
  await input.click(save)
  await screen.findByText(failureMessage)
  await input.type(screen.getByLabelText('이름'), ' 미저장')
  await input.click(save)
  await input.click(await screen.findByRole('button', { name: `${item.key} 편집에서 이어 쓰기` }))
  expect(await screen.findByLabelText('이름')).toHaveValue(`${caseOutput.name} 미저장`)

  account = nextUser
  await act(() => queryClient.refetchQueries({ queryKey: ['console-session'] }))
  await screen.findByRole('heading', { name: '로그인' })
  await input.type(screen.getByLabelText('이메일'), nextUser.email)
  await input.type(screen.getByLabelText('암호'), 'test-password')
  await input.click(screen.getByRole('button', { name: '로그인' }))
  expect(await screen.findByLabelText('이름')).toHaveValue(caseOutput.name)
  expect(router.state.location.pathname).toBe(`/tcs/${item.id}/edit`)
})

test.each(sessions)('이미 만든 TC의 번호 확인이 거절되면 세션을 확인한다 · %s', async (session) => {
  const { deny, check } = forbidWrite(server, user, session)
  const { requests } = dropFirstCreateResponse({ refuseReplay: deny })
  const { input } = await startDraft()
  const save = screen.getByRole('button', { name: '만들기' })
  await input.click(save)
  await screen.findByText(failureMessage)
  await input.type(screen.getByLabelText('이름'), ' 수정')
  await input.click(save)
  await check('TC 목록 보기')
  expect(requests).toHaveLength(3)
  expect(requests[2]).toEqual(requests[0])
})

test.each(sessions)('TC 만들기가 거절되면 세션을 확인한다 · %s', async (session) => {
  const { deny, check } = forbidWrite(server, user, session)
  server.use(http.post(endpoint(caseEditor.listPath), deny))
  const { input } = await startDraft()
  await input.click(screen.getByRole('button', { name: '만들기' }))
  await check('이 화면에 접근할 권한이 없습니다.', failureMessage)
})
