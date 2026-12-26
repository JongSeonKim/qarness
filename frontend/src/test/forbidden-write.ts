import { screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import type { SetupServer } from 'msw/node'
import { expect } from 'vitest'

import { tabUser } from '@/api/accounts'
import type { CurrentUser } from '@/api/schema.gen'

import { refusal } from './contract-error'

export const sessions = ['다른 계정', '같은 계정', '조회 실패', '서버 오류', '암호 변경 전용'] as const

export const sessionsWithExpiry = [...sessions, '세션 만료'] as const

/** 쓰기 거절 뒤의 세션만 바꾼다. 다른 조회가 계정 변경을 대신 알려 주지 않는다. */
export function forbidWrite(server: SetupServer, user: CurrentUser, session: (typeof sessionsWithExpiry)[number]) {
  const writers: (string | null)[] = []
  const expired = session === '세션 만료'
  const restricted = session === '암호 변경 전용'
  let reads = 0
  function deny({ request }: { request: Request }) {
    writers.push(request.headers.get('X-QA-User'))
    server.use(
      http.get('*/api/v1/console/me', () => {
        reads++
        if (expired) return refusal('SESSION_EXPIRED', 401)
        if (session === '조회 실패') return HttpResponse.error()
        if (session === '서버 오류') return refusal('UNAVAILABLE', 503)
        if (restricted) return refusal('PASSWORD_CHANGE_REQUIRED', 403)
        return HttpResponse.json<CurrentUser>(
          session === '같은 계정'
            ? user
            : { ...user, id: 'aa05d3ab-1510-4882-86bb-552cc8ecbdd0', email: 'other@example.org' },
        )
      }),
    )
    if (expired) return refusal('SESSION_EXPIRED', 401)
    return refusal(restricted ? 'PASSWORD_CHANGE_REQUIRED' : 'FORBIDDEN', 403)
  }

  async function check(same: string | RegExp, failed = same) {
    await waitFor(() => expect(reads).toBeGreaterThan(0))
    if (session === '다른 계정' || restricted || expired) {
      expect(await screen.findByRole('heading', { name: restricted ? '암호 변경' : '로그인' })).toBeVisible()
      expect(screen.queryByRole('navigation', { name: '사이드바', hidden: true })).toBeNull()
      expect(screen.queryByRole('dialog')).toBeNull()
      expect(document.body).not.toHaveTextContent(user.email)
    } else {
      expect(await screen.findByText(session === '같은 계정' ? same : failed)).toBeVisible()
    }
    expect(reads).toBe(1)
    expect(writers).toEqual([user.id])
    expect(tabUser()).toBe(expired ? null : user.id)
  }
  return { deny, check }
}
