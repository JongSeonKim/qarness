import { useQuery, useQueryClient } from '@tanstack/react-query'
import { type FocusEvent, type FormEvent, useCallback, useEffect, useId, useRef, useState } from 'react'
import { toast } from 'sonner'

import {
  AccountError,
  authorKeyStatus,
  issueAuthorKey,
  revokeAuthorKey,
  rotateAuthorKey,
  tabUser,
} from '@/api/accounts'
import type { Issued } from '@/api/schema.gen'
import { ConnectionNotice } from '@/domain/connection-notice'
import { confirmSession, useEnvironment, useServerConnection } from '@/domain/environment-context'
import { offlineButton } from '@/domain/offline-button'
import { AccountCard, cardTitleClass } from '@/features/accounts/account-card'
import { Button } from '@/ui/button'
import { formatShortDateTime } from '@/ui/date-time'
import { Dialog, DialogBody, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/ui/dialog'
import { lockedButtonClass } from '@/ui/form'

import { ConfirmFooter } from './confirm-footer'
import { SecretResult } from './secret-result'
import { useSecretResult } from './use-secret-result'

type ConfirmAction = 'rotate' | 'revoke'
type Intent =
  | { type: 'confirm'; action: ConfirmAction; keyId: string }
  | { type: 'result'; action: 'issue' | 'rotate'; issued: Issued }

function writeFailureMessage(code: string) {
  return code === 'STALE_REVISION'
    ? '작성 키 상태를 다시 확인하세요.'
    : code === 'FORBIDDEN'
      ? '이 탭에서 다시 로그인한 뒤 시도하세요.'
      : '작성 키 요청을 완료하지 못했습니다. 상태를 확인한 뒤 다시 시도하세요.'
}

export function AuthorKey({
  userId,
  refreshSession,
  reloadSession,
  currentSessionUserId,
}: {
  userId: string
  refreshSession: () => Promise<void>
  reloadSession: () => Promise<void>
  currentSessionUserId: () => string | null
}) {
  const client = useQueryClient()
  const queryKey = ['author-key-status', userId] as const
  const status = useQuery({ queryKey, queryFn: ({ signal }) => authorKeyStatus(signal), retry: false })
  const [intent, setIntent] = useState<Intent | null>(null)
  const [pending, setPending] = useState(false)
  const [feedback, setFeedback] = useState('')
  const [notice, setNotice] = useState('')
  const pendingRef = useRef(false)
  const mountedRef = useRef(false)
  const { reloadSession: confirmUserId } = useEnvironment()
  const noticeId = useId()
  const { writeBlocked, blockWrite: blockConfirm } = useServerConnection(noticeId)
  const sessionErrorRef = useRef<unknown>(null)
  const focusedWriteButton = useRef<HTMLButtonElement | null>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const { resetResult, allowClose, onInteractOutside, result } = useSecretResult(intent?.type === 'result', pendingRef)
  // 다시 읽는 동안에도 읽어 둔 값으로 연다. 그사이 바뀐 키는 서버가 거절한다.
  const canWrite = tabUser() === userId && status.isSuccess && !pending

  const open = useCallback(
    (next: Intent | null) => {
      resetResult()
      setIntent(next)
      setFeedback('')
      setNotice('')
    },
    [resetResult],
  )

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  useEffect(() => {
    const error = status.error
    if (!(error instanceof AccountError)) return
    if (error.code !== 'PASSWORD_CHANGE_REQUIRED') return
    if (sessionErrorRef.current === error) return
    sessionErrorRef.current = error
    open(null)
    void reloadSession().catch(() => undefined)
  }, [open, reloadSession, status.error])

  useEffect(() => {
    if (intent) return
    const button = focusedWriteButton.current
    if (!button || button.isConnected) return
    focusedWriteButton.current = null
    if (document.activeElement && document.activeElement !== document.body) return
    heading.current?.focus()
  })

  function restoreFocus(event: Event) {
    const button = trigger.current
    const target = button?.isConnected ? button : heading.current
    if (!target) return
    event.preventDefault()
    target.focus()
  }

  function handleOpenChange(active: boolean) {
    if (active || !allowClose()) return
    open(null)
  }

  function revalidateStatus() {
    void client.invalidateQueries({ queryKey, exact: true }).catch(() => undefined)
  }

  function trackWriteFocus(event: FocusEvent<HTMLButtonElement>) {
    focusedWriteButton.current = event.currentTarget
  }

  function releaseWriteFocus(event: FocusEvent<HTMLButtonElement>) {
    if (focusedWriteButton.current === event.currentTarget) focusedWriteButton.current = null
  }

  async function run(action: 'issue' | ConfirmAction, keyId?: string) {
    if (pendingRef.current) return
    if (action === 'issue') {
      if (!canWrite || tabUser() !== userId) return
    } else {
      if (tabUser() !== userId) {
        open(null)
        setFeedback('이 탭에서 다시 로그인한 뒤 시도하세요.')
        return
      }
      if (!keyId) return
    }
    pendingRef.current = true
    setPending(true)
    setFeedback('')
    setNotice('')
    try {
      if (action === 'revoke' && keyId) {
        await revokeAuthorKey(keyId)
        pendingRef.current = false
        setPending(false)
        const mounted = mountedRef.current
        if (mounted) {
          const sameUser = tabUser() === userId
          if (sameUser) {
            await client.cancelQueries({ queryKey, exact: true })
            client.setQueryData(queryKey, null)
          }
          trigger.current = null
          open(null)
          if (sameUser) setNotice('작성 Agent 키를 폐기했습니다.')
          revalidateStatus()
        } else if (currentSessionUserId() === userId) {
          client.removeQueries({ queryKey, exact: true, type: 'inactive' })
          toast('작성 Agent 키를 폐기했습니다.')
          revalidateStatus()
        }
        return
      }
      const issued = action === 'rotate' && keyId ? await rotateAuthorKey(keyId) : await issueAuthorKey()
      pendingRef.current = false
      setPending(false)
      const mounted = mountedRef.current
      if (mounted) {
        const sameUser = tabUser() === userId
        if (sameUser) {
          await client.cancelQueries({ queryKey, exact: true })
          client.setQueryData(queryKey, { keyId: issued.keyId, issuedAt: issued.issuedAt })
          open({ type: 'result', action: action === 'rotate' ? 'rotate' : 'issue', issued })
          if (action === 'issue') trigger.current = null
        } else {
          open(null)
        }
        revalidateStatus()
      } else if (currentSessionUserId() === userId) {
        client.removeQueries({ queryKey, exact: true, type: 'inactive' })
        toast('작성 키 원문을 표시하지 못했습니다. 키를 교체해 새 원문을 받으세요.')
        revalidateStatus()
      }
    } catch (error) {
      const session = await confirmSession(error, userId, confirmUserId)
      if (session.state === 'left') return
      const code = error instanceof AccountError ? error.code : 'UNAVAILABLE'
      if (code === 'SESSION_EXPIRED') {
        if (mountedRef.current || currentSessionUserId() === userId) {
          open(null)
          await refreshSession()
        }
      } else {
        const message = writeFailureMessage(session.state === 'failed' ? 'UNAVAILABLE' : code)
        if (mountedRef.current) {
          open(null)
          setFeedback(message)
          if (session.state !== 'failed') revalidateStatus()
        } else if (currentSessionUserId() === userId) {
          toast(message)
          if (session.state !== 'failed') revalidateStatus()
        }
      }
    } finally {
      pendingRef.current = false
      setPending(false)
    }
  }

  async function submitConfirm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (blockConfirm() || intent?.type !== 'confirm') return
    await run(intent.action, intent.keyId)
  }

  const current = status.data
  const confirmLabel = intent?.type === 'confirm' ? (intent.action === 'rotate' ? '교체' : '폐기') : ''

  return (
    <AccountCard id="author-key" aria-labelledby="author-key-heading">
      <h2 ref={heading} id="author-key-heading" tabIndex={-1} className={cardTitleClass}>
        작성 Agent 키
      </h2>
      {status.isPending && <p role="status">작성 키를 불러오는 중</p>}
      {status.isError && (
        <>
          <p role="alert">작성 키 상태를 불러오지 못했습니다.</p>
          <Button
            variant="outline"
            type="button"
            onFocus={trackWriteFocus}
            onBlur={releaseWriteFocus}
            onClick={() => void status.refetch()}
          >
            다시 시도
          </Button>
        </>
      )}
      {notice && <p role="status">{notice}</p>}
      {feedback && <p role="alert">{feedback}</p>}
      {status.isSuccess &&
        (current ? (
          <>
            <p className="text-sm leading-5 break-words">
              키 ID {current.keyId} · 발급{' '}
              <time dateTime={current.issuedAt}>{formatShortDateTime(current.issuedAt)}</time>
            </p>
            <div className="flex flex-wrap gap-2">
              <Button
                variant="outline"
                type="button"
                aria-disabled={!canWrite}
                className={lockedButtonClass}
                onFocus={trackWriteFocus}
                onBlur={releaseWriteFocus}
                onClick={(event) => {
                  if (!canWrite) return
                  trigger.current = event.currentTarget
                  open({ type: 'confirm', action: 'rotate', keyId: current.keyId })
                }}
                {...(writeBlocked && canWrite ? offlineButton('outline') : undefined)}
              >
                교체
              </Button>
              <Button
                variant="outline"
                type="button"
                aria-disabled={!canWrite}
                className={lockedButtonClass}
                onFocus={trackWriteFocus}
                onBlur={releaseWriteFocus}
                onClick={(event) => {
                  if (!canWrite) return
                  trigger.current = event.currentTarget
                  open({ type: 'confirm', action: 'revoke', keyId: current.keyId })
                }}
                {...(writeBlocked && canWrite ? offlineButton('outline') : undefined)}
              >
                폐기
              </Button>
            </div>
          </>
        ) : (
          <div className="stack">
            <p>발급한 작성 키가 없습니다.</p>
            <Button
              type="button"
              aria-disabled={!canWrite}
              className={`self-start ${lockedButtonClass}`}
              onFocus={trackWriteFocus}
              onBlur={releaseWriteFocus}
              onClick={(event) => {
                if (!canWrite) return
                trigger.current = event.currentTarget
                void run('issue')
              }}
              {...(writeBlocked && canWrite ? offlineButton('default', undefined, 'self-start') : undefined)}
            >
              작성 키 발급
            </Button>
          </div>
        ))}
      {status.isSuccess && tabUser() !== userId && <p>이 탭에서 다시 로그인한 뒤 키를 관리하세요.</p>}
      <Dialog open={intent !== null} onOpenChange={handleOpenChange}>
        {intent && (
          <DialogContent
            onCloseAutoFocus={restoreFocus}
            onEscapeKeyDown={allowClose}
            onInteractOutside={onInteractOutside}
          >
            {intent.type === 'result' ? (
              <SecretResult
                state={result}
                title={intent.action === 'rotate' ? '작성 키를 교체했습니다' : '작성 키를 발급했습니다'}
                description="한 번만 볼 수 있는 작성 키이므로 MCP 설정의 비밀값 칸에 등록하세요."
                value={intent.issued.secret}
                copyLabel="작성 키 복사"
                copiedMessage="작성 키를 복사했습니다."
                copyErrorMessage="작성 키를 선택해 직접 복사하세요."
                afterCopy={<p className="text-muted-foreground text-xs leading-4">잃어버리면 작성 키를 교체하세요.</p>}
              >
                {intent.action === 'rotate' && <p className="text-sm leading-5">작성 Agent MCP를 다시 연결하세요.</p>}
                <code className="bg-muted rounded-[10px] p-[10px] font-mono text-sm leading-5 break-all">
                  {intent.issued.secret}
                </code>
              </SecretResult>
            ) : (
              <>
                <DialogHeader>
                  <DialogTitle>작성 키를 {confirmLabel}할까요?</DialogTitle>
                  <DialogDescription>
                    이 키로 연결한 작성 Agent는 키를 {confirmLabel}하면 사용할 수 없습니다.
                  </DialogDescription>
                </DialogHeader>
                <ConnectionNotice id={noticeId} />
                <form onSubmit={submitConfirm}>
                  <DialogBody>
                    <p className="text-sm leading-5 break-words">
                      키 ID <code className="break-all">{intent.keyId}</code>
                    </p>
                  </DialogBody>
                  <ConfirmFooter
                    pending={pending}
                    pendingRef={pendingRef}
                    label={confirmLabel}
                    offlineNoticeId={writeBlocked ? noticeId : undefined}
                  />
                </form>
              </>
            )}
          </DialogContent>
        )}
      </Dialog>
    </AccountCard>
  )
}
