import * as Dialog from '@radix-ui/react-dialog'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'

import {
  AccountError,
  authorKeyStatus,
  issueAuthorKey,
  revokeAuthorKey,
  rotateAuthorKey,
  tabUser,
} from '@/api/accounts'
import type { Issued } from '@/api/schema.gen'

type KeyAction = { type: 'issue' } | { type: 'rotate' | 'revoke'; keyId: string }

function isAuthorAccountDisabled(error: unknown) {
  return error instanceof AccountError && error.code === 'AUTHOR_ACCOUNT_DISABLED'
}

export function AuthorKey({ userId, refreshSession }: { userId: string; refreshSession: () => Promise<void> }) {
  const client = useQueryClient()
  const queryKey = ['author-key-status', userId] as const
  const [disabledOnWrite, setDisabledOnWrite] = useState(false)
  const status = useQuery({
    queryKey,
    queryFn: ({ signal }) => authorKeyStatus(signal),
    enabled: !disabledOnWrite,
    retry: false,
    refetchOnMount: (query) => !isAuthorAccountDisabled(query.state.error),
    refetchOnWindowFocus: (query) => !isAuthorAccountDisabled(query.state.error),
    refetchOnReconnect: (query) => !isAuthorAccountDisabled(query.state.error),
  })
  const [action, setAction] = useState<KeyAction | null>(null)
  const [issued, setIssued] = useState<Issued | null>(null)
  const [pending, setPending] = useState(false)
  const [acknowledged, setAcknowledged] = useState(false)
  const [closeHint, setCloseHint] = useState(false)
  const [copyStatus, setCopyStatus] = useState('')
  const [feedback, setFeedback] = useState('')
  const [notice, setNotice] = useState('')
  const acknowledgement = useRef<HTMLInputElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const canWrite = tabUser() === userId && status.isSuccess && !status.isFetching && !pending
  const canClose = !pending && (!issued || acknowledged)

  function close() {
    setIssued(null)
    setAction(null)
    setAcknowledged(false)
    setCloseHint(false)
    setCopyStatus('')
  }

  function explainAcknowledgement() {
    if (issued && !acknowledged) {
      setCloseHint(true)
      acknowledgement.current?.focus()
    }
  }

  function open(event: React.MouseEvent<HTMLButtonElement>, next: KeyAction) {
    trigger.current = event.currentTarget
    setFeedback('')
    setNotice('')
    setAction(next)
  }

  async function save(next: KeyAction) {
    if (!canWrite || tabUser() !== userId) return
    setPending(true)
    setFeedback('')
    try {
      if (next.type === 'revoke') {
        await revokeAuthorKey(next.keyId)
        close()
        setNotice('작성 Agent 키를 폐기했습니다.')
      } else {
        setIssued(await (next.type === 'issue' ? issueAuthorKey() : rotateAuthorKey(next.keyId)))
      }
      await client.invalidateQueries({ queryKey, exact: true })
    } catch (error) {
      const code = error instanceof AccountError ? error.code : 'UNAVAILABLE'
      close()
      if (code === 'SESSION_EXPIRED' || code === 'PASSWORD_CHANGE_REQUIRED') {
        await refreshSession()
      } else if (code === 'AUTHOR_ACCOUNT_DISABLED') {
        setDisabledOnWrite(true)
      } else {
        setFeedback(
          code === 'STALE_REVISION'
            ? '작성 키 상태를 다시 확인하세요.'
            : code === 'FORBIDDEN'
              ? '이 탭에서 다시 로그인한 뒤 시도하세요.'
              : '작성 키 요청을 완료하지 못했습니다. 상태를 확인한 뒤 다시 시도하세요.',
        )
        await client.invalidateQueries({ queryKey, exact: true })
      }
    } finally {
      setPending(false)
    }
  }

  async function copy(secret: string) {
    try {
      await navigator.clipboard.writeText(secret)
      setCopyStatus('작성 키를 복사했습니다.')
    } catch {
      setCopyStatus('작성 키를 선택해 직접 복사하세요.')
    }
  }

  if (disabledOnWrite || isAuthorAccountDisabled(status.error)) {
    return (
      <section id="author-key" aria-labelledby="author-key-heading" className="account-card stack">
        <h2 ref={heading} id="author-key-heading" tabIndex={-1}>
          작성 Agent 계정이 비활성화되었습니다
        </h2>
        <p role="status">키를 관리하려면 관리자에게 문의하세요.</p>
      </section>
    )
  }

  const current = status.data
  const confirmAction = action?.type === 'rotate' ? '교체' : '폐기'

  return (
    <section id="author-key" aria-labelledby="author-key-heading" className="account-card stack">
      <h2 ref={heading} id="author-key-heading" tabIndex={-1}>
        작성 Agent 키
      </h2>
      {status.isPending && <p role="status">작성 키를 불러오는 중</p>}
      {status.isError && (
        <>
          <p role="alert">작성 키 상태를 불러오지 못했습니다.</p>
          <button type="button" onClick={() => void status.refetch()}>
            다시 시도
          </button>
        </>
      )}
      {notice && <p role="status">{notice}</p>}
      {feedback && <p role="alert">{feedback}</p>}
      {status.isSuccess &&
        (current ? (
          <>
            <dl className="stack">
              <div>
                <dt>키 ID</dt>
                <dd className="font-mono break-all">{current.keyId}</dd>
              </div>
              <div>
                <dt>발급 시각</dt>
                <dd>
                  <time dateTime={current.issuedAt}>{new Date(current.issuedAt).toLocaleString('ko-KR')}</time>
                </dd>
              </div>
            </dl>
            <p>작성 키를 잃어버렸다면 교체해서 새 키를 발급받을 수 있습니다.</p>
            <div className="flex gap-3">
              <button
                type="button"
                disabled={!canWrite}
                onClick={(event) => open(event, { type: 'rotate', keyId: current.keyId })}
              >
                교체
              </button>
              <button
                type="button"
                disabled={!canWrite}
                onClick={(event) => open(event, { type: 'revoke', keyId: current.keyId })}
              >
                폐기
              </button>
            </div>
          </>
        ) : (
          <div className="stack">
            <p>발급한 작성 키가 없습니다.</p>
            <button
              type="button"
              className="primary"
              disabled={!canWrite}
              onClick={(event) => {
                const next = { type: 'issue' } as const
                open(event, next)
                void save(next)
              }}
            >
              작성 키 발급
            </button>
          </div>
        ))}
      {status.isSuccess && tabUser() !== userId && <p>이 탭에서 다시 로그인한 뒤 키를 관리하세요.</p>}
      <Dialog.Root
        open={issued !== null || action?.type === 'rotate' || action?.type === 'revoke'}
        onOpenChange={(active) => {
          if (!active) {
            if (canClose) close()
            else explainAcknowledgement()
          }
        }}
      >
        <Dialog.Portal>
          <Dialog.Overlay className="dialog-overlay" />
          <Dialog.Content
            className="dialog-content stack"
            onCloseAutoFocus={(event) => {
              event.preventDefault()
              const button = trigger.current
              if (button?.isConnected && !button.disabled) button.focus()
              else heading.current?.focus()
            }}
            onEscapeKeyDown={(event) => {
              if (!canClose) {
                event.preventDefault()
                explainAcknowledgement()
              }
            }}
            onInteractOutside={(event) => {
              if (!canClose) {
                event.preventDefault()
                explainAcknowledgement()
              }
            }}
          >
            {issued ? (
              <>
                <div className="flex items-start justify-between gap-3">
                  <Dialog.Title className="text-lg font-semibold">
                    {action?.type === 'rotate' ? '작성 키를 교체했습니다' : '작성 키를 발급했습니다'}
                  </Dialog.Title>
                  <Dialog.Close aria-label="결과 창 닫기" type="button">
                    <span aria-hidden="true">×</span>
                  </Dialog.Close>
                </div>
                <Dialog.Description>
                  이 작성 키는 지금 한 번만 볼 수 있습니다. 작성 Agent 연결에 사용하세요.
                </Dialog.Description>
                {action?.type === 'rotate' && <p>작성 Agent MCP를 다시 연결하세요.</p>}
                <code className="rounded-md bg-zinc-100 p-3 font-mono break-all">{issued.secret}</code>
                <button type="button" onClick={() => void copy(issued.secret)}>
                  작성 키 복사
                </button>
                {copyStatus && <p role="status">{copyStatus}</p>}
                <label className="flex items-center gap-2">
                  <input
                    ref={acknowledgement}
                    type="checkbox"
                    checked={acknowledged}
                    onChange={(event) => {
                      setAcknowledged(event.target.checked)
                      setCloseHint(false)
                    }}
                  />
                  복사했거나 전달했습니다
                </label>
                {closeHint && <p role="status">닫으려면 복사했거나 전달했는지 확인하세요.</p>}
                <Dialog.Close className="primary" disabled={!canClose}>
                  닫기
                </Dialog.Close>
              </>
            ) : action && action.type !== 'issue' ? (
              <>
                <Dialog.Title className="text-lg font-semibold">작성 키를 {confirmAction}할까요?</Dialog.Title>
                <Dialog.Description>
                  이 키로 연결한 작성 Agent는 키를 {confirmAction}하면 사용할 수 없습니다.
                </Dialog.Description>
                <p>
                  키 ID <code className="break-all">{action.keyId}</code>
                </p>
                <div className="flex gap-3">
                  <Dialog.Close disabled={pending}>취소</Dialog.Close>
                  <button type="button" className="primary" disabled={!canWrite} onClick={() => void save(action)}>
                    {confirmAction}
                  </button>
                </div>
              </>
            ) : null}
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </section>
  )
}
