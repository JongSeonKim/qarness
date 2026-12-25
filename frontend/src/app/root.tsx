import { useQueryClient } from '@tanstack/react-query'
import { Outlet, useRouterState } from '@tanstack/react-router'
import { useEffect, useRef, useState } from 'react'
import { toast } from 'sonner'

import {
  isUnreachable,
  mayRestoreSession,
  onReadRefused,
  onSessionKnown,
  resetTabUserPage,
  tabUser,
  takeUnsent,
  type UnsentAction,
} from '@/api/accounts'
import { HelpPage, HelpProvider } from '@/app/help'
import { clearAccountCaches, isSessionKey, useSession } from '@/app/session'
import { Shell } from '@/app/shell'
import { PasswordForm } from '@/features/accounts/password-form'
import { Relogin } from '@/features/accounts/relogin'
import { SignIn } from '@/features/accounts/sign-in'
import { Alert, AlertDescription } from '@/ui/alert'
import { Button } from '@/ui/button'
import { EntryCard } from '@/ui/entry-card'
import { returnFocus } from '@/ui/return-focus'

const unsentNotices: Record<UnsentAction, string> = {
  save: '저장하지 못했습니다. 다시 시도하세요.',
  create: '만들지 못했습니다. 다시 시도하세요.',
}

/** 덮은 화면 밖에서 마지막으로 초점을 받은 자리다. 저장하며 잠긴 칸은 초점을 잃으므로 받을 때마다 기억한다. */
function useLastFocused() {
  const last = useRef<HTMLElement>(null)
  useEffect(() => {
    function remember({ target }: FocusEvent) {
      if (target instanceof HTMLElement && !target.closest('[data-relogin]')) last.current = target
    }
    document.addEventListener('focusin', remember)
    return () => document.removeEventListener('focusin', remember)
  }, [])
  return last
}

export function Root() {
  const client = useQueryClient()
  const path = useRouterState({ select: (state) => state.location.pathname })
  const [servedPublicHelp] = useState(() => {
    resetTabUserPage()
    return Boolean(document.getElementById('help-fallback')?.querySelector('#public-help'))
  })
  const help = path === '/settings/help'
  const skipSession = help && servedPublicHelp && !mayRestoreSession()
  const { query: session, refresh, reload, expire, resume, discard, signOut } = useSession(!skipSession)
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

  const sessionState = session.data?.state

  useEffect(() => {
    if (sessionState === 'expired') expiredNotice.current?.focus()
  }, [sessionState])

  useEffect(() => onReadRefused(() => void refresh()), [refresh])

  useEffect(() => {
    const restore = (event: PageTransitionEvent) => {
      if (!event.persisted) return
      if (help && !skipSession) {
        void refresh()
        return
      }
      const displayedAccountId = session.data?.state === 'full' ? session.data.user.id : null
      if (displayedAccountId === null || tabUser() === displayedAccountId) return
      void refresh()
    }
    window.addEventListener('pageshow', restore)
    return () => window.removeEventListener('pageshow', restore)
  }, [help, refresh, session.data, skipSession])

  // 서버에 닿지 않을 뿐이면 들어와 있던 화면을 두고, 끊김 안내는 셸이 보인다.
  const keepScreen = session.data?.state === 'full' && isUnreachable(session.error)
  const current = !session.isPending && (!session.isError || keepScreen) ? session.data : undefined
  // 세션의 계정이 이 탭의 계정과 다르면 비공개 화면을 열지 않는다.
  const ended = current?.state === 'full' && current.ended === true
  const user = current?.state === 'full' && (ended || tabUser() === current.user.id) ? current.user : null

  // 이전 계정의 화면이 내려간 뒤에 지운다. 화면이 떠 있을 때 지우면 그 화면이 다시 읽는다.
  const screenGone = current !== undefined && !user
  useEffect(() => {
    if (screenGone) clearAccountCaches(client)
  }, [client, screenGone])

  const lastFocused = useLastFocused()
  const resumed = !!user && !ended
  useEffect(() => {
    if (!ended) return
    // 다른 탭에서 로그인하면 누구인지 읽는다. 같은 계정이면 이어 쓰고, 다른 계정이면 입력을 버린다.
    return onSessionKnown(() => void reload())
  }, [ended, reload])
  const covered = useRef(false)
  useEffect(() => {
    if (covered.current && resumed) {
      returnFocus(lastFocused.current)
      const unsent = takeUnsent()
      if (unsent) toast(unsentNotices[unsent])
      // 그사이 권한이 사라졌을 수 있어 열린 화면을 모두 다시 읽는다.
      void client.invalidateQueries({ predicate: ({ queryKey }) => !isSessionKey(queryKey) }, { cancelRefetch: false })
    }
    covered.current = ended
  }, [client, ended, lastFocused, resumed])

  if (help) {
    if (user) {
      return (
        <HelpProvider>
          <Shell user={user} pathname={path} />
        </HelpProvider>
      )
    }
    return (
      <HelpProvider>
        <HelpPage layout="public" />
      </HelpProvider>
    )
  }

  if (session.isPending && session.errorUpdateCount === 0)
    return (
      <main className="entry-layout">
        <p role="status">세션 확인 중</p>
      </main>
    )
  if (!current) {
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

  if (current.state === 'anonymous') return <SignIn refresh={refresh} />
  if (current.state === 'expired') {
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
  if (current.state === 'restricted') {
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

  if (!user) return <SignIn refresh={refresh} />
  if (path === '/daemon/connect' || path === '/daemon/connect/') return <Outlet />

  return (
    <>
      <Shell user={user} pathname={path} ended={ended} />
      {ended && <Relogin email={user.email} onSignedIn={() => resume(user.id)} onSwitch={() => void discard()} />}
    </>
  )
}
