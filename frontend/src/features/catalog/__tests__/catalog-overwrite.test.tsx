import '@testing-library/jest-dom/vitest'

import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'

import type { ContractError } from '@/api/schema.gen'
import { conflictSavedBy, initialDetail, latestDetail, staleTargets, thirdDetail } from '@/test/catalog-conflict'
import { endpoint, setupCatalogServer, show, user } from '@/test/catalog-page'
import { holdResponse } from '@/test/hold-response'
import { waitForProjects } from '@/test/wait-for-projects'

const server = setupCatalogServer()

function firePointerClick(element: Element, detail: number, pointerId: number) {
  fireEvent(element, new PointerEvent('click', { bubbles: true, cancelable: true, detail, pointerId }))
}

test.each(staleTargets)('$kind 편집은 더블클릭의 두 번째 클릭으로 새로 읽은 버전을 덮어쓰지 않는다', async (target) => {
  type Phase = 'initial' | 'rev2' | 'rev3'
  let phase: Phase = 'initial'
  const savedBodies: { expectedRevision: number }[] = []
  const third = thirdDetail(target)
  server.use(
    http.get(endpoint(target.detailPath), () =>
      HttpResponse.json(phase === 'initial' ? initialDetail(target) : phase === 'rev2' ? latestDetail(target) : third),
    ),
    http.put(endpoint(target.putPath), async ({ request }) => {
      savedBodies.push((await request.json()) as { expectedRevision: number })
      if (savedBodies.length <= 2) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }
      return HttpResponse.json(third)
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
  const firstResolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
  const secondResolved = `second@example.org 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

  phase = 'rev2'
  await input.click(save)
  const alert = await screen.findByRole('alert')
  await waitFor(() => expect(alert).toHaveTextContent(firstResolved))
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  phase = 'rev3'
  await input.click(overwrite)
  await waitFor(() => expect(alert).toHaveTextContent(secondResolved))
  await waitFor(() =>
    expect(within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })).not.toHaveAttribute('aria-disabled'),
  )
  fireEvent.click(within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' }), { detail: 2 })
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
  expect(alert).toHaveTextContent(secondResolved)
  expect(name).toHaveValue('변경한 이름')
  await input.click(within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' }))
  await waitFor(() => expect(savedBodies).toHaveLength(3))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2, 3])
  await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
})

test.each(staleTargets)(
  '$kind 편집은 누르고 있는 Enter의 반복 입력으로 새로 읽은 버전을 덮어쓰지 않는다',
  async (target) => {
    type Phase = 'initial' | 'rev2' | 'rev3'
    let phase: Phase = 'initial'
    const savedBodies: { expectedRevision: number }[] = []
    const third = thirdDetail(target)
    server.use(
      http.get(endpoint(target.detailPath), () =>
        HttpResponse.json(
          phase === 'initial' ? initialDetail(target) : phase === 'rev2' ? latestDetail(target) : third,
        ),
      ),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as { expectedRevision: number })
        if (savedBodies.length <= 2) {
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
        }
        return HttpResponse.json(third)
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
    const firstResolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
    const secondResolved = `second@example.org 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    phase = 'rev2'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await waitFor(() => expect(alert).toHaveTextContent(firstResolved))
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
    overwrite.focus()
    phase = 'rev3'
    fireEvent.keyDown(overwrite, { key: 'Enter' })
    fireEvent.click(overwrite)
    await waitFor(() => expect(alert).toHaveTextContent(secondResolved))
    await waitFor(() =>
      expect(within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })).not.toHaveAttribute('aria-disabled'),
    )
    const current = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    fireEvent.keyDown(current, { key: 'Enter', repeat: true })
    fireEvent.click(current)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
    fireEvent.keyDown(current, { key: 'Enter' })
    fireEvent.click(current)
    await waitFor(() => expect(savedBodies).toHaveLength(3))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2, 3])
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
  },
)

test.each(staleTargets)(
  '$kind 편집은 기록 없이 반복되거나 누르고 있는 Enter의 클릭으로 덮어쓰지 않는다',
  async (target) => {
    type Phase = 'initial' | 'current'
    let phase: Phase = 'initial'
    const savedBodies: { expectedRevision: number }[] = []
    server.use(
      http.get(endpoint(target.detailPath), () =>
        HttpResponse.json(phase === 'initial' ? initialDetail(target) : latestDetail(target)),
      ),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as { expectedRevision: number })
        if (savedBodies.length === 1) {
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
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
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    phase = 'current'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await waitFor(() => expect(alert).toHaveTextContent(resolved))
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
    overwrite.focus()
    fireEvent.keyDown(overwrite, { key: 'Enter', repeat: true })
    fireEvent.click(overwrite)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
    expect(alert).toHaveTextContent(resolved)
    expect(name).toHaveValue('변경한 이름')
    fireEvent.keyDown(overwrite, { key: 'Enter' })
    fireEvent.keyDown(overwrite, { key: 'Enter', repeat: true })
    fireEvent.click(overwrite)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
    expect(alert).toHaveTextContent(resolved)
    fireEvent.keyDown(overwrite, { key: 'Enter' })
    fireEvent.click(overwrite)
    await waitFor(() => expect(savedBodies).toHaveLength(2))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
  },
)

const mouseHeldCases = staleTargets.flatMap((target) =>
  [
    { interrupt: 'none', interruptLabel: '추가 입력 없이' },
    { interrupt: 'tab', interruptLabel: 'Tab을 누른 뒤' },
    { interrupt: 'space', interruptLabel: 'Space를 누른 뒤' },
    { interrupt: 'enter', interruptLabel: 'Enter를 누른 뒤' },
    { interrupt: 'escape', interruptLabel: 'Escape를 누른 뒤' },
  ].map(({ interrupt, interruptLabel }) => ({ ...target, interrupt, interruptLabel })),
)

test.each(mouseHeldCases)(
  '$kind 편집은 최신 버전을 읽는 동안 마우스를 누른 채 $interruptLabel 놓아도 덮어쓰지 않는다',
  async (target) => {
    type Phase = 'initial' | 'current'
    let phase: Phase = 'initial'
    const savedBodies: { expectedRevision: number }[] = []
    const readStarted = holdResponse()
    const readHeld = holdResponse()
    server.use(
      http.get(endpoint(target.detailPath), async () => {
        if (phase === 'initial') return HttpResponse.json(initialDetail(target))
        readStarted.release()
        await readHeld.pending
        return HttpResponse.json(latestDetail(target))
      }),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as { expectedRevision: number })
        if (savedBodies.length === 1) {
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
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
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    phase = 'current'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await readStarted.pending
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    expect(overwrite).toHaveAttribute('aria-disabled', 'true')
    overwrite.focus()
    fireEvent.pointerDown(overwrite, { pointerId: 1, pointerType: 'mouse', button: 0 })
    if (target.interrupt === 'tab') {
      fireEvent.keyDown(overwrite, { key: 'Tab' })
      screen.getByLabelText('이름').focus()
    } else if (target.interrupt === 'space') {
      fireEvent.keyDown(overwrite, { key: ' ' })
      fireEvent.keyUp(overwrite, { key: ' ' })
      fireEvent.click(overwrite)
    } else if (target.interrupt === 'enter') {
      fireEvent.keyDown(overwrite, { key: 'Enter' })
      fireEvent.click(overwrite)
      fireEvent.keyUp(overwrite, { key: 'Enter' })
    } else if (target.interrupt === 'escape') {
      fireEvent.keyDown(overwrite, { key: 'Escape' })
      fireEvent.keyUp(overwrite, { key: 'Escape' })
    }
    readHeld.release()
    await waitFor(() => expect(alert).toHaveTextContent(resolved))
    await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
    fireEvent.pointerUp(overwrite, { pointerType: 'mouse', button: 0 })
    fireEvent.click(overwrite, { detail: 1 })
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
    expect(alert).toHaveTextContent(resolved)
    expect(name).toHaveValue('변경한 이름')
    await input.click(overwrite)
    await waitFor(() => expect(savedBodies).toHaveLength(2))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
  },
)

test.each(staleTargets)('$kind 편집은 최신 버전을 읽는 동안 누르고 있던 Space로 덮어쓰지 않는다', async (target) => {
  type Phase = 'initial' | 'current'
  let phase: Phase = 'initial'
  const savedBodies: { expectedRevision: number }[] = []
  const readStarted = holdResponse()
  const readHeld = holdResponse()
  server.use(
    http.get(endpoint(target.detailPath), async () => {
      if (phase === 'initial') return HttpResponse.json(initialDetail(target))
      readStarted.release()
      await readHeld.pending
      return HttpResponse.json(latestDetail(target))
    }),
    http.put(endpoint(target.putPath), async ({ request }) => {
      savedBodies.push((await request.json()) as { expectedRevision: number })
      if (savedBodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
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
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

  phase = 'current'
  await input.click(save)
  const alert = await screen.findByRole('alert')
  await readStarted.pending
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  expect(overwrite).toHaveAttribute('aria-disabled', 'true')
  overwrite.focus()
  fireEvent.keyDown(overwrite, { key: ' ' })
  readHeld.release()
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  fireEvent.keyUp(overwrite, { key: ' ' })
  await Promise.resolve()
  fireEvent.click(overwrite)
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
  expect(alert).toHaveTextContent(resolved)
  expect(name).toHaveValue('변경한 이름')
  fireEvent.keyDown(overwrite, { key: ' ' })
  fireEvent.keyUp(overwrite, { key: ' ' })
  fireEvent.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(2))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
  await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
})

test.each(staleTargets)('$kind 편집은 pointerdown과 keydown 없이 click만 보낸 조작으로 덮어쓴다', async (target) => {
  type Phase = 'initial' | 'current'
  let phase: Phase = 'initial'
  const savedBodies: { expectedRevision: number }[] = []
  const readStarted = holdResponse()
  const readHeld = holdResponse()
  server.use(
    http.get(endpoint(target.detailPath), async () => {
      if (phase === 'initial') return HttpResponse.json(initialDetail(target))
      readStarted.release()
      await readHeld.pending
      return HttpResponse.json(latestDetail(target))
    }),
    http.put(endpoint(target.putPath), async ({ request }) => {
      savedBodies.push((await request.json()) as { expectedRevision: number })
      if (savedBodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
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
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

  phase = 'current'
  await input.click(save)
  const alert = await screen.findByRole('alert')
  await readStarted.pending
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  fireEvent.pointerDown(overwrite, { pointerId: 1 })
  readHeld.release()
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  fireEvent.pointerUp(overwrite)
  fireEvent.click(overwrite, { detail: 1 })
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
  fireEvent.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(2))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
  await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
})

test.each(staleTargets)(
  '$kind 편집은 새 pointerdown 없이 온 두 번째 포인터 click으로 새로 읽은 버전을 덮어쓰지 않는다',
  async (target) => {
    type Phase = 'initial' | 'rev2' | 'rev3'
    let phase: Phase = 'initial'
    const savedBodies: { expectedRevision: number }[] = []
    const readStarted = holdResponse()
    const readHeld = holdResponse()
    const third = thirdDetail(target)
    server.use(
      http.get(endpoint(target.detailPath), async () => {
        if (phase === 'initial') return HttpResponse.json(initialDetail(target))
        if (phase === 'rev2') return HttpResponse.json(latestDetail(target))
        readStarted.release()
        await readHeld.pending
        return HttpResponse.json(third)
      }),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as { expectedRevision: number })
        if (savedBodies.length === 1) {
          phase = 'rev2'
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
        }
        if (savedBodies.length === 2) {
          phase = 'rev3'
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
        }
        return HttpResponse.json(third)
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
    const firstResolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
    const secondResolved = `second@example.org 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    await input.click(save)
    const alert = await screen.findByRole('alert')
    await waitFor(() => expect(alert).toHaveTextContent(firstResolved))
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
    await input.click(overwrite)
    await readStarted.pending
    const locked = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    await waitFor(() => expect(locked).toHaveAttribute('aria-disabled', 'true'))
    fireEvent.pointerDown(locked, { pointerId: 1, pointerType: 'mouse', button: 1 })
    firePointerClick(locked, 1, 1)
    readHeld.release()
    await waitFor(() => expect(alert).toHaveTextContent(secondResolved))
    await waitFor(() => expect(locked).not.toHaveAttribute('aria-disabled'))
    firePointerClick(locked, 1, 1)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
    expect(alert).toHaveTextContent(secondResolved)
    expect(name).toHaveValue('변경한 이름')
    await input.click(locked)
    await waitFor(() => expect(savedBodies).toHaveLength(3))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2, 3])
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
  },
)

test.each(staleTargets)(
  '$kind 편집은 터치를 누른 채 안내 다른 곳을 마우스로 클릭해도 터치를 놓을 때 덮어쓰지 않는다',
  async (target) => {
    type Phase = 'initial' | 'current'
    let phase: Phase = 'initial'
    const savedBodies: { expectedRevision: number }[] = []
    const readStarted = holdResponse()
    const readHeld = holdResponse()
    server.use(
      http.get(endpoint(target.detailPath), async () => {
        if (phase === 'initial') return HttpResponse.json(initialDetail(target))
        readStarted.release()
        await readHeld.pending
        return HttpResponse.json(latestDetail(target))
      }),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as { expectedRevision: number })
        if (savedBodies.length === 1) {
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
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
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    phase = 'current'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await readStarted.pending
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    expect(overwrite).toHaveAttribute('aria-disabled', 'true')
    fireEvent.pointerDown(overwrite, { pointerId: 2, pointerType: 'touch', button: 0 })
    fireEvent.pointerDown(alert, { pointerId: 1, pointerType: 'mouse', button: 0 })
    fireEvent.pointerUp(alert, { pointerId: 1, pointerType: 'mouse', button: 0 })
    fireEvent.click(alert, { detail: 1 })
    readHeld.release()
    await waitFor(() => expect(alert).toHaveTextContent(resolved))
    await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
    fireEvent.pointerUp(overwrite, { pointerId: 2, pointerType: 'touch', button: 0 })
    firePointerClick(overwrite, 1, 2)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
    expect(alert).toHaveTextContent(resolved)
    expect(name).toHaveValue('변경한 이름')
    await input.click(overwrite)
    await waitFor(() => expect(savedBodies).toHaveLength(2))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
  },
)

test.each(staleTargets)(
  '$kind 편집은 마우스를 누른 채 조회가 끝난 뒤 안내 다른 곳에 터치를 시작해도 마우스를 놓을 때 덮어쓰지 않는다',
  async (target) => {
    type Phase = 'initial' | 'current'
    let phase: Phase = 'initial'
    const savedBodies: { expectedRevision: number }[] = []
    const readStarted = holdResponse()
    const readHeld = holdResponse()
    server.use(
      http.get(endpoint(target.detailPath), async () => {
        if (phase === 'initial') return HttpResponse.json(initialDetail(target))
        readStarted.release()
        await readHeld.pending
        return HttpResponse.json(latestDetail(target))
      }),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as { expectedRevision: number })
        if (savedBodies.length === 1) {
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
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
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    phase = 'current'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await readStarted.pending
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    expect(overwrite).toHaveAttribute('aria-disabled', 'true')
    fireEvent.pointerDown(overwrite, { pointerId: 1, pointerType: 'mouse', button: 0 })
    readHeld.release()
    await waitFor(() => expect(alert).toHaveTextContent(resolved))
    await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
    fireEvent.pointerDown(alert, { pointerId: 2, pointerType: 'touch', button: 0 })
    fireEvent.pointerUp(overwrite, { pointerId: 1, pointerType: 'mouse', button: 0 })
    firePointerClick(overwrite, 1, 1)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
    expect(alert).toHaveTextContent(resolved)
    expect(name).toHaveValue('변경한 이름')
    await input.click(overwrite)
    await waitFor(() => expect(savedBodies).toHaveLength(2))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
  },
)

test.each(staleTargets)('$kind 편집은 pointercancel과 blur가 누르기 기록을 지우지 않는다', async (target) => {
  type Phase = 'initial' | 'current'
  let phase: Phase = 'initial'
  const savedBodies: { expectedRevision: number }[] = []
  const readStarted = holdResponse()
  const readHeld = holdResponse()
  server.use(
    http.get(endpoint(target.detailPath), async () => {
      if (phase === 'initial') return HttpResponse.json(initialDetail(target))
      readStarted.release()
      await readHeld.pending
      return HttpResponse.json(latestDetail(target))
    }),
    http.put(endpoint(target.putPath), async ({ request }) => {
      savedBodies.push((await request.json()) as { expectedRevision: number })
      if (savedBodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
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
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

  phase = 'current'
  await input.click(save)
  const alert = await screen.findByRole('alert')
  await readStarted.pending
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  expect(overwrite).toHaveAttribute('aria-disabled', 'true')
  fireEvent.pointerDown(overwrite, { pointerId: 1, pointerType: 'mouse', button: 0 })
  fireEvent.pointerCancel(overwrite, { pointerType: 'mouse' })
  fireEvent.blur(overwrite)
  readHeld.release()
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  fireEvent.click(overwrite, { detail: 1 })
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
  expect(alert).toHaveTextContent(resolved)
  await input.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(2))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
  await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
})

const pendingPressCases = staleTargets.flatMap((target) =>
  [
    { pointerLabel: '마우스로', pointerType: 'mouse' },
    { pointerLabel: '터치로', pointerType: 'touch' },
  ].map(({ pointerLabel, pointerType }) => ({ ...target, pointerLabel, pointerType })),
)

test.each(pendingPressCases)(
  '$kind 편집은 덮어쓰기 요청 중 잠긴 버튼을 $pointerLabel 누른 채 놓아도 보지 못한 버전을 덮어쓰지 않는다',
  async (target) => {
    type Phase = 'initial' | 'rev2' | 'rev3'
    let phase: Phase = 'initial'
    const savedBodies: { expectedRevision: number }[] = []
    const put2Started = holdResponse()
    const put2Held = holdResponse()
    const third = thirdDetail(target)
    server.use(
      http.get(endpoint(target.detailPath), () =>
        HttpResponse.json(
          phase === 'initial' ? initialDetail(target) : phase === 'rev2' ? latestDetail(target) : third,
        ),
      ),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as { expectedRevision: number })
        if (savedBodies.length === 1) {
          phase = 'rev2'
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
        }
        if (savedBodies.length === 2) {
          phase = 'rev3'
          put2Started.release()
          await put2Held.pending
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
        }
        return HttpResponse.json(third)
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
    const firstResolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
    const secondResolved = `second@example.org 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    await input.click(save)
    const alert = await screen.findByRole('alert')
    await waitFor(() => expect(alert).toHaveTextContent(firstResolved))
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
    await input.click(overwrite)
    await put2Started.pending
    const locked = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    expect(locked).toHaveAttribute('aria-disabled', 'true')
    locked.focus()
    fireEvent.pointerDown(locked, { pointerType: target.pointerType, button: 0, pointerId: 1 })
    put2Held.release()
    await waitFor(() => expect(alert).toHaveTextContent(secondResolved))
    await waitFor(() => expect(alert).toHaveFocus())
    fireEvent.blur(locked)
    await waitFor(() => expect(locked).not.toHaveAttribute('aria-disabled'))
    fireEvent.pointerUp(locked, { pointerType: target.pointerType, button: 0, pointerId: 1 })
    fireEvent.click(locked, { detail: 1 })
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
    expect(alert).toHaveTextContent(secondResolved)
    expect(name).toHaveValue('변경한 이름')
    await input.click(locked)
    await waitFor(() => expect(savedBodies).toHaveLength(3))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2, 3])
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
  },
)

const lockedClickOnlyCases = staleTargets.flatMap((target) =>
  [
    { mode: 'mouse', modeLabel: '마우스 누르기를 끝낸 뒤' },
    { mode: 'touch', modeLabel: '터치 누르기를 끝낸 뒤' },
    { mode: 'space', modeLabel: 'Space를 누른 뒤' },
    { mode: 'enter', modeLabel: 'Enter를 누른 뒤' },
    { mode: 'right', modeLabel: '우클릭한 뒤' },
    { mode: 'middle', modeLabel: '가운데 클릭한 뒤' },
    { mode: 'focus', modeLabel: 'Space keyup을 놓친 창으로 돌아온 뒤' },
    { mode: 'focus-enter', modeLabel: 'Enter keyup을 놓친 창으로 돌아온 뒤' },
  ].map(({ mode, modeLabel }) => ({ ...target, mode, modeLabel })),
)

test.each(lockedClickOnlyCases)('$kind 편집은 잠긴 동안 $modeLabel click만 보내면 한 번에 저장한다', async (target) => {
  type Phase = 'initial' | 'current'
  let phase: Phase = 'initial'
  const savedBodies: { expectedRevision: number }[] = []
  const readStarted = holdResponse()
  const readHeld = holdResponse()
  server.use(
    http.get(endpoint(target.detailPath), async () => {
      if (phase === 'initial') return HttpResponse.json(initialDetail(target))
      readStarted.release()
      await readHeld.pending
      return HttpResponse.json(latestDetail(target))
    }),
    http.put(endpoint(target.putPath), async ({ request }) => {
      savedBodies.push((await request.json()) as { expectedRevision: number })
      if (savedBodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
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
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

  phase = 'current'
  await input.click(save)
  const alert = await screen.findByRole('alert')
  await readStarted.pending
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  expect(overwrite).toHaveAttribute('aria-disabled', 'true')
  overwrite.focus()
  if (target.mode === 'mouse' || target.mode === 'touch') {
    const pointerType = target.mode === 'touch' ? 'touch' : 'mouse'
    fireEvent.pointerDown(overwrite, { pointerType, button: 0, pointerId: 1 })
    fireEvent.pointerUp(overwrite, { pointerType, button: 0, pointerId: 1 })
  } else if (target.mode === 'space') {
    fireEvent.keyDown(overwrite, { key: ' ' })
    fireEvent.keyUp(overwrite, { key: ' ' })
  } else if (target.mode === 'enter') {
    fireEvent.keyDown(overwrite, { key: 'Enter' })
    fireEvent.keyUp(overwrite, { key: 'Enter' })
  } else if (target.mode === 'right') {
    fireEvent.pointerDown(overwrite, { pointerId: 1, button: 2 })
    fireEvent.pointerUp(overwrite, { button: 2 })
  } else if (target.mode === 'focus') {
    fireEvent.keyDown(overwrite, { key: ' ' })
    fireEvent(window, new Event('focus'))
  } else if (target.mode === 'focus-enter') {
    fireEvent.keyDown(overwrite, { key: 'Enter' })
    fireEvent(window, new Event('focus'))
  } else {
    fireEvent.pointerDown(overwrite, { pointerId: 1, button: 1 })
    fireEvent.pointerUp(overwrite, { button: 1 })
  }
  readHeld.release()
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  fireEvent.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(2))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
  await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
})
