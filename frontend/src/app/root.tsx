import { useQueryClient } from '@tanstack/react-query'
import { Outlet, useRouterState } from '@tanstack/react-router'
import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { toast } from 'sonner'

import {
  isUnreachable,
  mayRestoreSession,
  onLogin,
  onReadRefused,
  onUnsent,
  resetTabUserPage,
  tabUser,
  takeUnsent,
  type UnsentAction,
} from '@/api/accounts'
import { useBrowserTitle } from '@/app/browser-title'
import { HelpPage, HelpProvider } from '@/app/help'
import { clearAccountCaches, isScreenAccess, isSessionKey, SessionErrorDuringEdit, useSession } from '@/app/session'
import { Shell } from '@/app/shell'
import { SessionCovered } from '@/domain/unsent'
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

/** 만료로 보내지 못한 쓰기를 알린다. */
function notifyUnsent() {
  const unsent = takeUnsent()
  if (unsent) toast(unsentNotices[unsent.action], { id: unsent.id })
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
  useBrowserTitle()
  const client = useQueryClient()
  const path = useRouterState({ select: (state) => state.location.pathname })
  const [servedPublicHelp] = useState(() => {
    resetTabUserPage()
    return Boolean(document.getElementById('help-fallback')?.querySelector('#public-help'))
  })
  const help = path === '/settings/help'
  const skipSession = help && servedPublicHelp && !mayRestoreSession()
  const {
    query: session,
    refresh,
    recheckLogin,
    expire,
    resume,
    confirmUserId,
    confirmAccess,
    readAgain,
    discard,
    signOut,
  } = useSession(!skipSession)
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

  useEffect(() => onUnsent(notifyUnsent), [])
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

  // 덮은 화면은 그대로 둔다. 편집 중에는 서버가 5xx로 답해도 쓰던 입력을 지킨다.
  const keepScreen =
    session.data?.state === 'full' &&
    (!!session.data.ended || isUnreachable(session.error) || session.error instanceof SessionErrorDuringEdit)
  const current = !session.isPending && (!session.isError || keepScreen) ? session.data : undefined
  // 세션의 계정이 이 탭의 계정과 다르면 비공개 화면을 열지 않는다.
  const cover = current?.state === 'full' ? current.ended : undefined
  const ended = cover !== undefined
  const user = current?.state === 'full' && (cover === 'expired' || tabUser() === current.user.id) ? current.user : null

  // 이전 계정의 화면이 내려간 뒤에 지운다. 화면이 떠 있을 때 지우면 그 화면이 다시 읽는다.
  const screenGone = current !== undefined && !user
  useEffect(() => {
    if (screenGone) clearAccountCaches(client)
  }, [client, screenGone])

  const lastFocused = useLastFocused()
  const resumed = !!user && !ended
  const checkLogin = useEffectEvent(recheckLogin)
  useEffect(() => {
    if (skipSession) return
    return onLogin((userId) => void checkLogin(userId))
  }, [skipSession])
  const confirming = cover === 'confirming' && !!user
  const [accessUnread, setAccessUnread] = useState(false)
  const readAccess = useEffectEvent(confirmAccess)
  useEffect(() => {
    if (!confirming) return
    let left = false
    void readAccess().then((read) => {
      if (!left) setAccessUnread(!read)
    })
    return () => {
      left = true
      setAccessUnread(false)
    }
  }, [confirming])
  // 로그인은 됐지만 세션이나 권한을 읽지 못했다.
  const unread = confirming ? accessUnread : session.isError && !!user && tabUser() === user.id
  const covered = useRef(false)
  useEffect(() => {
    if (covered.current && resumed) {
      returnFocus(lastFocused.current)
      notifyUnsent()
      // 덮은 동안 바뀌었을 수 있어 열린 화면을 다시 읽는다. 접근을 정하는 조회는 방금 읽었다.
      void client.invalidateQueries(
        { predicate: (query) => !isSessionKey(query.queryKey) && !isScreenAccess(query) },
        { cancelRefetch: false },
      )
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
        <p role="status" data-screen-message="">
          세션 확인 중
        </p>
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

  if (current.state === 'anonymous' || current.state === 'switched') return <SignIn refresh={refresh} />
  if (current.state === 'expired') {
    return (
      <EntryCard>
        <div className="stack">
          <h1>암호 변경</h1>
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
      <PasswordForm reloadSession={confirmUserId} restricted refresh={refresh} expire={expire} signOut={signOut} />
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
      <SessionCovered value={ended}>
        <Shell user={user} pathname={path} ended={ended} />
      </SessionCovered>
      {ended && (
        <Relogin
          email={user.email}
          confirming={confirming}
          unread={unread}
          onSignedIn={() => resume(user.id)}
          onSwitch={() => void discard()}
          onRetry={async () => {
            const read = await readAgain()
            if (confirming) setAccessUnread(!read)
          }}
        />
      )}
    </>
  )
}
