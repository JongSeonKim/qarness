import { screen } from '@testing-library/react'
import type { UserEvent } from '@testing-library/user-event'

import type { CurrentUser } from '@/api/schema.gen'

export const owner: CurrentUser = {
  id: '2bfb72c0-e61f-434a-b00a-afc512a1c1c9',
  email: 'owner@example.org',
  role: 'admin',
  isAdmin: true,
  allProjectsAccess: true,
  accessibleProjects: [],
  adminCounts: { activeAdminCount: 1 },
}

/** 다른 탭에서 로그인한 계정의 ID를 알린다. */
export function signedInElsewhere(userId: string) {
  const channel = new BroadcastChannel('qarness-web:login')
  channel.postMessage(userId)
  channel.close()
}

/** 열려 있는 로그인 화면에서 로그인한다. */
export async function signIn(input: UserEvent, email = owner.email, password = 'fixture-pass') {
  await input.type(await screen.findByLabelText('이메일'), email)
  await input.type(screen.getByLabelText('암호'), password)
  await input.click(screen.getByRole('button', { name: '로그인' }))
}
