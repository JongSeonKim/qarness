import { Link, Outlet, useRouterState } from '@tanstack/react-router'
import { useEffect, useRef, useState } from 'react'

import { tabUser } from '@/api/accounts'
import { HelpContent } from '@/app/help'
import { useSession } from '@/app/session'
import { PasswordForm } from '@/features/accounts/password-form'
import { SignIn } from '@/features/accounts/sign-in'
import { Alert, AlertDescription } from '@/ui/alert'
import { Button } from '@/ui/button'
import { EntryCard } from '@/ui/entry-card'

export function Root() {
  const { query: session, refresh, expire, signOut } = useSession()
  const path = useRouterState({ select: (state) => state.location.pathname })
  const [logoutError, setLogoutError] = useState(false)
  const [logoutPending, setLogoutPending] = useState(false)
  const expiredNotice = useRef<HTMLDivElement>(null)

  async function endSession() {
    if (logoutPending) return
    setLogoutPending(true)
    setLogoutError(false)
    try {
      await signOut()
    } catch {
      setLogoutError(true)
    } finally {
      setLogoutPending(false)
    }
  }

  const help = path === '/settings/help'
  const sessionState = session.data?.state

  useEffect(() => {
    if (sessionState === 'expired') expiredNotice.current?.focus()
  }, [sessionState])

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
  if (session.data.state === 'expired') {
    return (
      <EntryCard>
        <div className="stack">
          <h1>암호 바꾸기</h1>
          <Alert ref={expiredNotice} tabIndex={-1} variant="warning">
            <AlertDescription>암호 변경 시간이 끝났습니다. 관리자에게 새 임시 암호를 요청하세요.</AlertDescription>
          </Alert>
          {logoutError && <p role="alert">로그아웃하지 못했습니다. 연결 상태를 확인한 뒤 다시 시도하세요.</p>}
          <Button variant="outline" type="button" onClick={() => void endSession()} disabled={logoutPending}>
            로그인으로
          </Button>
        </div>
      </EntryCard>
    )
  }
  if (session.data.state === 'restricted') {
    return tabUser() ? (
      <PasswordForm restricted refresh={refresh} expire={expire} signOut={signOut} />
    ) : (
      <EntryCard>
        <h1>암호 변경은 처음 로그인한 탭에서 계속하세요</h1>
        <Button variant="outline" type="button" onClick={() => void endSession()} disabled={logoutPending}>
          로그아웃
        </Button>
        {logoutError && <p role="alert">로그아웃하지 못했습니다. 다시 시도하세요.</p>}
      </EntryCard>
    )
  }

  const { user } = session.data
  if (path === '/login' && tabUser() !== user.id) return <SignIn refresh={refresh} />

  const fillsHeight = ['/proposals', '/proposals/', '/tcs', '/tcs/', '/tools', '/tools/'].includes(path)

  return (
    <div className={fillsHeight ? 'flex min-h-dvh flex-col' : 'contents'}>
      <header className="top-bar">
        <nav aria-label="콘솔">
          <Link to="/">qarness-web</Link>
        </nav>
        <nav aria-label="계정">
          <Link
            to="/settings/help"
            aria-label="도움말"
            className="group relative"
            aria-current={help ? 'page' : undefined}
          >
            <span aria-hidden="true" className="grid size-6 place-items-center rounded-full border">
              ?
            </span>
            <span
              aria-hidden="true"
              className="absolute top-full right-0 z-10 hidden w-max rounded bg-zinc-900 px-2 py-1 text-white group-hover:block group-focus-visible:block"
            >
              도움말
            </span>
          </Link>
          <Link to="/account">{user.email}</Link>
          {tabUser() === user.id ? (
            <Button variant="outline" type="button" onClick={() => void endSession()} disabled={logoutPending}>
              로그아웃
            </Button>
          ) : (
            <Link to="/login">다시 로그인</Link>
          )}
        </nav>
      </header>
      {logoutError && <p role="alert">로그아웃하지 못했습니다. 다시 시도하세요.</p>}
      <div
        className={[
          'mx-auto grid max-w-[1440px] md:grid-cols-[11rem_minmax(0,1fr)]',
          fillsHeight ? 'w-full flex-1 grid-rows-[auto_1fr] md:grid-rows-1' : '',
        ].join(' ')}
      >
        <nav
          aria-label="사이드바"
          className="flex flex-wrap gap-4 border-b p-4 text-sm md:flex-col md:border-r md:border-b-0"
        >
          <div className="flex flex-wrap gap-3 md:flex-col" role="group" aria-label="작업">
            <Link to="/" activeOptions={{ exact: true }}>
              홈
            </Link>
            <Link to="/inbox">받은 일</Link>
            <Link to="/rounds">회차</Link>
            <Link to="/proposals">제안</Link>
          </div>
          <div className="flex flex-wrap gap-3 md:flex-col" role="group" aria-label="테스트 자산">
            <Link to="/tcs" search={{ project: undefined }}>
              TC
            </Link>
            <Link to="/tools" search={{ project: undefined }}>
              Tool 정의
            </Link>
          </div>
          <div className="flex flex-wrap gap-3 md:flex-col" role="group" aria-label="내 환경">
            <Link to="/environment">실행 환경</Link>
            <Link to="/environment/providers">프로바이더</Link>
            <Link to="/environment/profiles">Agent 프로필</Link>
            <Link to="/account">계정 설정</Link>
          </div>
          {user.isAdmin && (
            <div className="flex flex-wrap gap-3 md:flex-col" role="group" aria-label="관리자">
              <Link to="/admin/projects">프로젝트</Link>
              <Link to="/admin/users">사용자</Link>
              <Link to="/admin/permissions">권한</Link>
              <Link to="/admin/audit">감사 기록</Link>
              <Link to="/admin/system">시스템 정보</Link>
            </div>
          )}
        </nav>
        <main className={['content w-full min-w-0', fillsHeight ? 'flex flex-col' : ''].join(' ')}>
          <Outlet />
        </main>
      </div>
    </div>
  )
}
