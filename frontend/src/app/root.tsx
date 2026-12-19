import { useRouterState } from '@tanstack/react-router'
import { useEffect, useState } from 'react'

import { logout, tabUser } from '@/api/accounts'
import { HelpContent } from '@/app/help'
import { useSession } from '@/app/session'
import { Shell } from '@/app/shell'
import { PasswordForm } from '@/features/accounts/password-form'
import { SignIn } from '@/features/accounts/sign-in'
import { Button } from '@/ui/button'
import { EntryCard } from '@/ui/entry-card'

export function Root() {
  const { query: session, refresh } = useSession()
  const path = useRouterState({ select: (state) => state.location.pathname })
  const [logoutError, setLogoutError] = useState(false)

  async function endSession() {
    try {
      await logout()
      setLogoutError(false)
      await refresh()
    } catch {
      setLogoutError(true)
    }
  }

  const help = path === '/settings/help'
  useEffect(() => {
    if (!help) return
    const restore = (event: PageTransitionEvent) => {
      if (event.persisted) void refresh()
    }
    window.addEventListener('pageshow', restore)
    return () => window.removeEventListener('pageshow', restore)
  }, [help, refresh])

  if (help && (session.isPending || session.isError || session.data.state !== 'full')) {
    return document.getElementById('help-fallback')?.querySelector('#public-help') ? null : <HelpContent />
  }

  if (session.isPending && session.errorUpdateCount === 0)
    return (
      <main className="entry-layout">
        <p role="status">세션 확인 중</p>
      </main>
    )
  if (session.isPending || session.isError) {
    return (
      <EntryCard>
        <h1>서버 상태를 확인할 수 없습니다</h1>
        <p role="status" className="text-muted-foreground">
          {session.isFetching ? '세션 확인 중' : '서버 연결을 확인하세요.'}
        </p>
        <Button variant="outline" className="w-full" onClick={() => void session.refetch({ cancelRefetch: false })}>
          다시 시도
        </Button>
      </EntryCard>
    )
  }

  if (session.data.state === 'anonymous') return <SignIn refresh={refresh} />
  if (session.data.state === 'restricted') {
    return tabUser() ? (
      <PasswordForm restricted refresh={refresh} />
    ) : (
      <EntryCard>
        <h1>암호 변경은 처음 로그인한 탭에서 계속하세요</h1>
        <Button variant="outline" type="button" onClick={() => void endSession()}>
          로그아웃
        </Button>
        {logoutError && <p role="alert">로그아웃하지 못했습니다. 다시 시도하세요.</p>}
      </EntryCard>
    )
  }

  const { user } = session.data
  if (path === '/login' && tabUser() !== user.id) return <SignIn refresh={refresh} />

  return <Shell user={user} refresh={refresh} pathname={path} />
}
