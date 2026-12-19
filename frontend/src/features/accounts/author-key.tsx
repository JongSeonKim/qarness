import { useQuery, useQueryClient } from '@tanstack/react-query'
import { X } from 'lucide-react'
import {
  type FocusEvent,
  type FormEvent,
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react'

import {
  AccountError,
  authorKeyStatus,
  issueAuthorKey,
  revokeAuthorKey,
  rotateAuthorKey,
  tabUser,
} from '@/api/accounts'
import type { Issued } from '@/api/schema.gen'
import { AccountCard, cardTitleClass } from '@/features/accounts/account-card'
import {
  adoptAuthorKeyMemory,
  beginAuthorKeyWrite,
  consumeMissedAuthorKeySecret,
  endAuthorKeyWrite,
  getAuthorKeyMemorySnapshot,
  isAuthorKeyMemoryCurrent,
  isAuthorKeyWritePending,
  subscribeAuthorKeyMemory,
  subscribeMissedAuthorKeySecret,
} from '@/features/accounts/author-key-memory'
import { Button } from '@/ui/button'
import { Checkbox } from '@/ui/checkbox'
import { formatShortDateTime } from '@/ui/date-time'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/ui/dialog'

type ConfirmAction = 'rotate' | 'revoke'
type Intent =
  | { type: 'confirm'; action: ConfirmAction; keyId: string }
  | { type: 'result'; action: 'issue' | 'rotate'; issued: Issued }

const lockedButtonClass = 'aria-disabled:opacity-50'

export function AuthorKey({ userId, refreshSession }: { userId: string; refreshSession: () => Promise<void> }) {
  const client = useQueryClient()
  const queryKey = ['author-key-status', userId] as const
  const status = useQuery({ queryKey, queryFn: ({ signal }) => authorKeyStatus(signal), retry: false })
  const memory = useSyncExternalStore(subscribeAuthorKeyMemory, getAuthorKeyMemorySnapshot)
  const [intent, setIntent] = useState<Intent | null>(null)
  const [pending, setPending] = useState(false)
  const [acknowledged, setAcknowledged] = useState(false)
  const [copyStatus, setCopyStatus] = useState('')
  const [closeHint, setCloseHint] = useState('')
  const [feedback, setFeedback] = useState('')
  const [notice, setNotice] = useState('')
  const pendingRef = useRef(false)
  const mountedRef = useRef(false)
  const sessionErrorRef = useRef<unknown>(null)
  const focusedWriteButton = useRef<HTMLButtonElement | null>(null)
  const copyToken = useRef(0)
  const acknowledgement = useRef<HTMLButtonElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const acknowledgementId = useId()
  const memoryValid = memory.userId === userId && tabUser() === userId
  const memoryPending = memoryValid && memory.pending
  const canWrite = tabUser() === userId && status.isSuccess && !status.isFetching && !pending && !memoryPending

  const open = useCallback((next: Intent | null) => {
    copyToken.current += 1
    setIntent(next)
    setAcknowledged(false)
    setCopyStatus('')
    setCloseHint('')
    setFeedback('')
    setNotice('')
  }, [])

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  useEffect(() => {
    adoptAuthorKeyMemory(userId)
  }, [userId])

  const announceMissedSecret = useCallback(() => {
    if (consumeMissedAuthorKeySecret(userId)) {
      setFeedback('작성 키 원문을 표시하지 못했습니다. 키를 교체해 새 원문을 받으세요.')
    }
  }, [userId])

  useEffect(() => subscribeMissedAuthorKeySecret(announceMissedSecret), [announceMissedSecret])

  useEffect(() => {
    const error = status.error
    if (!(error instanceof AccountError)) return
    if (error.code !== 'SESSION_EXPIRED' && error.code !== 'PASSWORD_CHANGE_REQUIRED') return
    if (sessionErrorRef.current === error) return
    sessionErrorRef.current = error
    open(null)
    void refreshSession().catch(() => undefined)
  }, [open, refreshSession, status.error])

  useEffect(() => {
    if (!status.isError) return
    const button = focusedWriteButton.current
    if (!button || button.isConnected) return
    focusedWriteButton.current = null
    if (document.activeElement && document.activeElement !== document.body) return
    heading.current?.focus()
  }, [status.isError])

  function restoreFocus(event: Event) {
    const button = trigger.current
    const target = button?.isConnected ? button : heading.current
    if (!target) return
    event.preventDefault()
    target.focus()
  }

  function explainAcknowledgement() {
    if (intent?.type !== 'result' || acknowledged) return
    setCloseHint('닫으려면 복사했거나 전달했는지 확인하세요.')
    acknowledgement.current?.focus()
  }

  function handleOpenChange(active: boolean) {
    if (active) return
    if (pendingRef.current) return
    if (intent?.type === 'result') {
      if (!acknowledged) {
        explainAcknowledgement()
        return
      }
      open(null)
      return
    }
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
    if (pendingRef.current || isAuthorKeyWritePending(userId)) return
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
    const token = beginAuthorKeyWrite(userId)
    setFeedback('')
    setNotice('')
    try {
      if (action === 'revoke' && keyId) {
        await revokeAuthorKey(keyId)
        pendingRef.current = false
        setPending(false)
        const active = endAuthorKeyWrite(userId, token, false)
        if (!active) return
        await client.cancelQueries({ queryKey, exact: true })
        client.setQueryData(queryKey, null)
        trigger.current = null
        open(null)
        setNotice('작성 Agent 키를 폐기했습니다.')
        revalidateStatus()
        return
      }
      const issued = action === 'rotate' && keyId ? await rotateAuthorKey(keyId) : await issueAuthorKey()
      const visible = mountedRef.current && tabUser() === userId
      pendingRef.current = false
      setPending(false)
      const active = endAuthorKeyWrite(userId, token, !visible)
      if (!active) return
      await client.cancelQueries({ queryKey, exact: true })
      client.setQueryData(queryKey, { keyId: issued.keyId, issuedAt: issued.issuedAt })
      if (visible && mountedRef.current) {
        open({ type: 'result', action: action === 'rotate' ? 'rotate' : 'issue', issued })
        if (action === 'issue') trigger.current = null
      }
      revalidateStatus()
    } catch (error) {
      pendingRef.current = false
      setPending(false)
      const memoryCurrent = isAuthorKeyMemoryCurrent(token)
      const active = endAuthorKeyWrite(userId, token, false)
      const code = error instanceof AccountError ? error.code : 'UNAVAILABLE'
      if (code === 'SESSION_EXPIRED' || code === 'PASSWORD_CHANGE_REQUIRED') {
        if (memoryCurrent) {
          open(null)
          await refreshSession()
        }
      } else if (active) {
        open(null)
        setFeedback(
          code === 'STALE_REVISION'
            ? '작성 키 상태를 다시 확인하세요.'
            : code === 'FORBIDDEN'
              ? '이 탭에서 다시 로그인한 뒤 시도하세요.'
              : '작성 키 요청을 완료하지 못했습니다. 상태를 확인한 뒤 다시 시도하세요.',
        )
        revalidateStatus()
      }
    } finally {
      pendingRef.current = false
      setPending(false)
    }
  }

  async function submitConfirm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (intent?.type !== 'confirm') return
    await run(intent.action, intent.keyId)
  }

  async function copy(secret: string) {
    const token = ++copyToken.current
    let status: string
    try {
      await navigator.clipboard.writeText(secret)
      status = '작성 키를 복사했습니다.'
    } catch {
      status = '작성 키를 선택해 직접 복사하세요.'
    }
    if (token === copyToken.current) setCopyStatus(status)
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
          <Button variant="outline" type="button" onClick={() => void status.refetch()}>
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
            onEscapeKeyDown={(event) => {
              if (pendingRef.current) {
                event.preventDefault()
                return
              }
              if (intent.type === 'result' && !acknowledged) {
                event.preventDefault()
                explainAcknowledgement()
              }
            }}
            onInteractOutside={(event) => {
              if (pendingRef.current) {
                event.preventDefault()
                return
              }
              if (intent.type === 'result' && !acknowledged) {
                event.preventDefault()
                explainAcknowledgement()
              }
            }}
          >
            {intent.type === 'result' ? (
              <>
                <DialogHeader>
                  <DialogTitle>
                    {intent.action === 'rotate' ? '작성 키를 교체했습니다' : '작성 키를 발급했습니다'}
                  </DialogTitle>
                  <DialogDescription>
                    한 번만 볼 수 있는 작성 키이므로 MCP 설정의 비밀값 칸에 등록하세요.
                  </DialogDescription>
                </DialogHeader>
                <DialogClose asChild>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    aria-label="결과 창 닫기"
                    className="absolute top-3.5 right-2"
                  >
                    <X aria-hidden="true" />
                  </Button>
                </DialogClose>
                <DialogBody>
                  {intent.action === 'rotate' && <p className="text-sm leading-5">작성 Agent MCP를 다시 연결하세요.</p>}
                  <code className="bg-muted rounded-[10px] p-[10px] font-mono text-sm leading-5 break-all">
                    {intent.issued.secret}
                  </code>
                  <Button
                    variant="outline"
                    type="button"
                    className="self-start"
                    onClick={() => void copy(intent.issued.secret)}
                  >
                    작성 키 복사
                  </Button>
                  <p role="status" className={copyStatus ? undefined : 'sr-only'}>
                    {copyStatus}
                  </p>
                  <p className="text-muted-foreground text-xs leading-4">잃어버리면 작성 키를 교체하세요.</p>
                  <div className="flex items-center gap-2">
                    <Checkbox
                      ref={acknowledgement}
                      id={acknowledgementId}
                      checked={acknowledged}
                      onCheckedChange={(checked) => {
                        const next = checked === true
                        setAcknowledged(next)
                        if (next) setCloseHint('')
                      }}
                    />
                    <label htmlFor={acknowledgementId} className="cursor-pointer text-sm leading-5 font-normal">
                      복사했거나 전달했습니다
                    </label>
                  </div>
                  <p role="status" className={closeHint ? undefined : 'sr-only'}>
                    {closeHint}
                  </p>
                </DialogBody>
                <DialogFooter>
                  <DialogClose asChild>
                    <Button type="button" disabled={!acknowledged}>
                      닫기
                    </Button>
                  </DialogClose>
                </DialogFooter>
              </>
            ) : (
              <>
                <DialogHeader>
                  <DialogTitle>작성 키를 {confirmLabel}할까요?</DialogTitle>
                  <DialogDescription>
                    이 키로 연결한 작성 Agent는 키를 {confirmLabel}하면 사용할 수 없습니다.
                  </DialogDescription>
                </DialogHeader>
                <form onSubmit={submitConfirm}>
                  <DialogBody>
                    <p className="text-sm leading-5 break-words">
                      키 ID <code className="break-all">{intent.keyId}</code>
                    </p>
                  </DialogBody>
                  <DialogFooter>
                    <DialogClose asChild>
                      <Button
                        variant="outline"
                        type="button"
                        aria-disabled={pending}
                        className={lockedButtonClass}
                        onClick={(event) => {
                          if (pendingRef.current) event.preventDefault()
                        }}
                      >
                        취소
                      </Button>
                    </DialogClose>
                    <Button type="submit" aria-disabled={pending} className={lockedButtonClass}>
                      {confirmLabel}
                    </Button>
                  </DialogFooter>
                </form>
              </>
            )}
          </DialogContent>
        )}
      </Dialog>
    </AccountCard>
  )
}
