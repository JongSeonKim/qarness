import { Link, Outlet, useRouterState } from '@tanstack/react-router'
import { useState } from 'react'

import { logout, tabUser } from '@/api/accounts'
import { useSession } from '@/app/session'
import { PasswordForm } from '@/features/accounts/password-form'
import { SignIn } from '@/features/accounts/sign-in'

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

  if (session.isPending)
    return (
      <main className="entry-layout">
        <p role="status">세션 확인 중</p>
      </main>
    )
  if (session.isError) {
    return (
      <main className="entry-layout">
        <div className="account-card stack">
          <h1>서버 상태를 확인할 수 없습니다</h1>
          <button onClick={() => void session.refetch()}>다시 시도</button>
        </div>
      </main>
    )
  }

  if (session.data.state === 'anonymous') return <SignIn refresh={refresh} />
  if (session.data.state === 'restricted') {
    return tabUser() ? (
      <main className="entry-layout">
        <PasswordForm restricted refresh={refresh} />
      </main>
    ) : (
      <main className="entry-layout">
        <div className="account-card stack">
          <h1>암호 변경은 처음 로그인한 탭에서 계속하세요</h1>
          <button type="button" onClick={() => void endSession()}>
            로그아웃
          </button>
          {logoutError && <p role="alert">로그아웃하지 못했습니다. 다시 시도하세요.</p>}
        </div>
      </main>
    )
  }

  const { user } = session.data
  if (path === '/login' && tabUser() !== user.id) return <SignIn refresh={refresh} />

  return (
    <>
      <header className="top-bar">
        <nav aria-label="콘솔">
          <Link to="/">qarness-web</Link>
          {user.isAdmin && (
            <span className="flex flex-wrap items-center gap-3" role="group" aria-label="관리자">
              <Link to="/admin/users">사용자</Link>
              <Link to="/admin/audit">감사 기록</Link>
              <Link to="/admin/system">시스템 정보</Link>
            </span>
          )}
        </nav>
        <nav aria-label="계정">
          <a href="/settings/help" aria-label="도움말" title="도움말">
            ?
          </a>
          <Link to="/account">{user.email}</Link>
          {tabUser() === user.id ? (
            <button type="button" onClick={() => void endSession()}>
              로그아웃
            </button>
          ) : (
            <Link to="/login">다시 로그인</Link>
          )}
        </nav>
      </header>
      {logoutError && <p role="alert">로그아웃하지 못했습니다. 다시 시도하세요.</p>}
      <main className="content">
        <Outlet />
      </main>
    </>
  )
}
