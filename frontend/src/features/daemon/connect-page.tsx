import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { type ReactNode, useEffect, useRef, useState } from 'react'

import { AccountError } from '@/api/accounts'
import { approvePairing, cancelPairing, pairingQuery } from '@/api/daemon'
import type {
  ApprovalCallback,
  ApprovalCancelled,
  ApprovalConflict,
  ApprovalProgress,
  ApprovalPrompt,
  ApprovalUnavailable,
  CurrentUser,
} from '@/api/schema.gen'
import { Alert } from '@/ui/alert'
import { Button } from '@/ui/button'
import { formatDateTime } from '@/ui/date-time'
import { EntryCard } from '@/ui/entry-card'
import { lockedButtonClass } from '@/ui/form'

import {
  cancelledCopy,
  confirmationCopy,
  confirmationMode,
  conflictCopy,
  endingWork,
  failedCopy,
  pollInterval,
  previousDeviceName,
  unavailableCopy,
  waitingWork,
} from './pairing-copy'

const loopbackCallback =
  /^http:\/\/127\.0\.0\.1:(?:[1-9][0-9]{0,3}|[1-5][0-9]{4}|6[0-4][0-9]{3}|65[0-4][0-9]{2}|655[0-2][0-9]|6553[0-5])\/callback$/

const checks = [
  '연결을 시작한 PC의 이름이 맞는지 확인하세요.',
  '연결하면 이 PC가 내 TC를 실행합니다.',
  '직접 시작하지 않았거나 다른 사람이 보낸 코드라면 취소하세요.',
]

function two(value: number) {
  return value.toString().padStart(2, '0')
}

function clock(value: string, withSeconds = false) {
  const date = new Date(value)
  const base = `${two(date.getHours())}:${two(date.getMinutes())}`
  return withSeconds ? `${base}:${two(date.getSeconds())}` : base
}

function Clock({ value, seconds = false }: { value: string; seconds?: boolean }) {
  return (
    <time dateTime={value} title={formatDateTime(value)} aria-label={formatDateTime(value)}>
      {clock(value, seconds)}
    </time>
  )
}

function StatusTitle({ children }: { children: ReactNode }) {
  return (
    <p role="status" className="text-base leading-6 font-semibold">
      {children}
    </p>
  )
}

function Device({ name, os, arch }: { name: string; os: string; arch: string }) {
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <p className="text-[22px] leading-[30px] font-semibold [overflow-wrap:anywhere]">{name}</p>
      <p className="text-muted-foreground text-sm leading-5 [overflow-wrap:anywhere]">
        {os} · {arch}
      </p>
    </div>
  )
}

function EnvironmentLink() {
  return (
    <Link to="/environment" className="text-link text-sm leading-5 underline underline-offset-4">
      실행 환경 보기
    </Link>
  )
}

function HelpLink({ hash, label = '도움말 보기' }: { hash: string; label?: string }) {
  return (
    <Link to="/settings/help" hash={hash} className="text-link text-sm leading-5 underline underline-offset-4">
      {label}
    </Link>
  )
}

function LinkLine({ children }: { children: ReactNode }) {
  return <div className="flex flex-wrap items-center gap-3">{children}</div>
}

function isSessionFailure(error: unknown) {
  return (
    error instanceof AccountError && (error.code === 'SESSION_EXPIRED' || error.code === 'PASSWORD_CHANGE_REQUIRED')
  )
}

function isTransientFailure(error: unknown) {
  return !(error instanceof AccountError) || error.status === 0 || error.status >= 500
}

function submitCallback(callback: ApprovalCallback) {
  if (!loopbackCallback.test(callback.action)) return false
  const form = document.createElement('form')
  form.method = 'post'
  form.action = callback.action
  form.target = '_top'
  form.style.display = 'none'
  for (const [name, value] of Object.entries(callback.fields)) {
    if (!['state', 'code', 'error'].includes(name) || typeof value !== 'string') continue
    const input = document.createElement('input')
    input.type = 'hidden'
    input.name = name
    input.value = value
    form.append(input)
  }
  document.body.append(form)
  try {
    form.submit()
  } finally {
    form.remove()
  }
  return true
}

export function ConnectPage({
  user,
  request,
  refresh,
  reload,
}: {
  user: CurrentUser
  request: string | undefined
  refresh: () => Promise<void>
  reload: () => Promise<string | null>
}) {
  const [busy, setBusy] = useState(false)
  const [changed, setChanged] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [formSent, setFormSent] = useState(false)
  const busyRef = useRef(false)
  const focusAfterAction = useRef(false)
  const heading = useRef<HTMLHeadingElement>(null)
  const view = useQuery({
    ...pairingQuery(user.id, request ?? ''),
    enabled: Boolean(request),
    refetchInterval: (query) => {
      const data = query.state.data
      if (!data) return false
      if (query.state.status === 'error' && !isTransientFailure(query.state.error)) return false
      if (data.phase === 'awaiting_approval') return formSent ? 2000 : false
      return pollInterval(data.phase)
    },
  })
  const { refetch } = view
  const sessionLost = isSessionFailure(view.error)

  useEffect(() => {
    if (!request) return
    const onPageShow = () => {
      void refetch()
    }
    window.addEventListener('pageshow', onPageShow)
    return () => window.removeEventListener('pageshow', onPageShow)
  }, [request, refetch])

  useEffect(() => {
    if (sessionLost) void refresh()
  }, [sessionLost, refresh])

  async function handleAction(kind: 'approve' | 'cancel', generation?: number) {
    if (!request || busyRef.current) return
    busyRef.current = true
    focusAfterAction.current = true
    setBusy(true)
    setActionError(null)
    try {
      const result =
        kind === 'approve'
          ? await approvePairing(request, { expectedGeneration: generation ?? 0 })
          : await cancelPairing(request)
      if (result.callback) {
        if (!submitCallback(result.callback)) {
          setActionError('요청을 완료하지 못했습니다. 다시 시도하세요.')
        } else {
          setFormSent(true)
        }
        // 폼을 보낸 뒤 이동하지 못한 경우(PC 꺼짐 등)에도 서버에 저장된 상태를 다시 읽는다.
        await refetch()
        return
      }
      await refetch()
    } catch (caught) {
      if (isSessionFailure(caught)) {
        await refresh()
        return
      }
      if (caught instanceof AccountError && caught.code === 'FORBIDDEN') {
        if ((await reload()) === user.id) {
          setActionError('요청을 완료하지 못했습니다. 다시 시도하세요.')
          await refetch()
        }
        return
      }
      if (caught instanceof AccountError && caught.code === 'STALE_GENERATION') {
        await refetch()
        setChanged(true)
        return
      }
      if (
        caught instanceof AccountError &&
        ['PAIRING_USED', 'REGISTRATION_CONFLICT', 'PAIRING_EXPIRED', 'NOT_FOUND', 'WRONG_OWNER'].includes(caught.code)
      ) {
        await refetch()
        return
      }
      // 승인 응답을 받지 못했습니다. 성공으로 보이지 않고 요청 상태를 다시 읽습니다.
      setActionError('요청을 완료하지 못했습니다. 다시 시도하세요.')
      await refetch()
    } finally {
      busyRef.current = false
      setBusy(false)
    }
  }

  useEffect(() => {
    if (busy || !focusAfterAction.current) return
    focusAfterAction.current = false
    const active = document.activeElement
    if (active === null || active === document.body || active === document.documentElement) heading.current?.focus()
  }, [busy, view.data, view.error, actionError, changed])

  function card(content: ReactNode) {
    return (
      <EntryCard wide>
        <div className="stack min-w-0">
          <h1 ref={heading} tabIndex={-1} className="outline-none focus-visible:outline-none">
            PC 연결
          </h1>
          {content}
        </div>
      </EntryCard>
    )
  }

  function retryCard(message: string) {
    return card(
      <>
        <p role="alert">{message}</p>
        <Button
          variant="outline"
          type="button"
          aria-disabled={view.isFetching}
          className={lockedButtonClass}
          onClick={() => {
            if (!view.isFetching) void refetch({ cancelRefetch: false })
          }}
        >
          다시 시도
        </Button>
      </>,
    )
  }

  function notFoundCard() {
    return card(
      <>
        <StatusTitle>연결 요청을 찾을 수 없습니다</StatusTitle>
        <p>코드를 확인하거나 PC에서 다시 시작하세요.</p>
        <LinkLine>
          <HelpLink hash="connect-failed" label="연결이 안 될 때" />
        </LinkLine>
      </>,
    )
  }

  if (!request) return notFoundCard()
  if (sessionLost) return card(<p role="status">세션 확인 중</p>)
  if (view.isPending) return card(<p role="status">연결 요청을 확인하는 중</p>)

  const data = view.data
  if (view.isError) {
    const code = view.error instanceof AccountError ? view.error.code : null
    if (code === 'NOT_FOUND') return notFoundCard()
    if (code === 'PAIRING_EXPIRED') {
      return card(
        <>
          <StatusTitle>연결 요청의 기한이 지났습니다</StatusTitle>
          <p>PC에서 연결을 다시 시작하세요.</p>
          <LinkLine>
            <EnvironmentLink />
            <HelpLink hash="connect-failed" label="연결이 안 될 때" />
          </LinkLine>
        </>,
      )
    }
    if (code === 'WRONG_OWNER') {
      return card(
        <>
          <StatusTitle>다른 계정의 PC입니다</StatusTitle>
          <p>지금 {user.email} 계정입니다. 이 PC를 연결한 계정으로 로그인한 뒤 PC에서 다시 시작하세요.</p>
          <LinkLine>
            <EnvironmentLink />
            <HelpLink hash="connect-failed" label="연결이 안 될 때" />
          </LinkLine>
        </>,
      )
    }
    if (!data || !isTransientFailure(view.error)) {
      if (code === 'UNAVAILABLE') return retryCard('서버 상태를 확인할 수 없습니다')
      return retryCard('연결 요청을 불러오지 못했습니다.')
    }
  }

  if (!data) return card(<p role="status">연결 요청을 확인하는 중</p>)

  if (data.phase === 'awaiting_approval') {
    return card(
      <PromptView
        prompt={data}
        user={user}
        busy={busy}
        changed={changed}
        actionError={actionError}
        onAction={handleAction}
      />,
    )
  }
  if (data.phase === 'registration_conflict') {
    return card(
      <ConflictView view={data} busy={busy} actionError={actionError} onCancel={() => void handleAction('cancel')} />,
    )
  }
  if (data.phase === 'resume_unavailable') {
    return card(
      <UnavailableView view={data} busy={busy} actionError={actionError} onClose={() => void handleAction('cancel')} />,
    )
  }
  if (data.phase === 'cancelled') {
    return card(<CancelledView view={data} />)
  }
  return card(<ProgressView view={data} />)
}

function PromptView({
  prompt,
  user,
  busy,
  changed,
  actionError,
  onAction,
}: {
  prompt: ApprovalPrompt
  user: CurrentUser
  busy: boolean
  changed: boolean
  actionError: string | null
  onAction: (kind: 'approve' | 'cancel', generation?: number) => Promise<void>
}) {
  const copy = confirmationCopy(prompt)
  const mode = confirmationMode(prompt)
  const unsupported = mode === 'unsupported'
  const ending = endingWork(prompt)
  const waiting = waitingWork(prompt)
  return (
    <>
      {changed && <Alert variant="warning">연결된 PC가 바뀌었습니다. 내용을 확인하고 다시 눌러 주세요.</Alert>}
      {actionError && <Alert variant="danger">{actionError}</Alert>}
      <p className="text-sm leading-5">
        <strong className="font-bold">{copy.question}</strong>
      </p>
      <Device name={prompt.name} os={prompt.os} arch={prompt.arch} />
      <dl className="grid grid-cols-2 gap-x-4">
        <div className="min-w-0">
          <dt className="text-muted-foreground text-xs leading-5">로그인한 계정</dt>
          <dd className="text-sm leading-5 [overflow-wrap:anywhere]">{user.email}</dd>
        </div>
      </dl>
      {(mode === 'same_device' || mode === 'disconnected') && (
        <section className="flex min-w-0 flex-col gap-2">
          <h2 className="text-base leading-6 font-semibold">
            {mode === 'same_device' ? '등록된 PC' : `이전 PC ${previousDeviceName(prompt.previousDevice)}`}
          </h2>
          <p>
            {mode === 'same_device'
              ? '이 PC는 이미 등록돼 있습니다. 연결하면 다시 등록합니다.'
              : '이전 연결은 이미 끝났습니다.'}
          </p>
          {ending > 0 && (
            <p>
              진행 중인 작업 {ending}건은 회차에서 「기기 교체」 사유의 중단으로 기록됩니다. PC에서는 계속 돌 수
              있습니다.
            </p>
          )}
          {waiting > 0 && <p>시작 전 작업 {waiting}건은 새 연결이 이어받습니다.</p>}
          <p>등록된 증거는 남습니다.</p>
        </section>
      )}
      <p className="text-muted-foreground text-xs leading-4">
        <Clock value={prompt.expiresAt} />
        까지 승인할 수 있습니다.
      </p>
      <ul className="list-disc space-y-1 pl-[18px] text-sm leading-5">
        {checks.map((check) => (
          <li key={check}>{check}</li>
        ))}
      </ul>
      <div className="flex flex-wrap items-center gap-2">
        {!unsupported && (
          <Button
            type="button"
            aria-disabled={busy}
            className={lockedButtonClass}
            onClick={() => void onAction('approve', prompt.generation)}
          >
            {copy.approve}
          </Button>
        )}
        <Button
          type="button"
          variant="outline"
          aria-disabled={busy}
          className={lockedButtonClass}
          onClick={() => void onAction('cancel')}
        >
          취소
        </Button>
      </div>
    </>
  )
}

function ConflictView({
  view,
  busy,
  actionError,
  onCancel,
}: {
  view: ApprovalConflict
  busy: boolean
  actionError: string | null
  onCancel: () => void
}) {
  const copy = conflictCopy(view)
  return (
    <>
      <StatusTitle>{copy.title}</StatusTitle>
      {actionError && <Alert variant="danger">{actionError}</Alert>}
      <p>{copy.body}</p>
      <LinkLine>
        <Button type="button" variant="outline" aria-disabled={busy} className={lockedButtonClass} onClick={onCancel}>
          취소
        </Button>
      </LinkLine>
      <LinkLine>
        <EnvironmentLink />
        <HelpLink hash="connect-failed" label="연결이 안 될 때" />
      </LinkLine>
    </>
  )
}

function UnavailableView({
  view,
  busy,
  actionError,
  onClose,
}: {
  view: ApprovalUnavailable
  busy: boolean
  actionError: string | null
  onClose: () => void
}) {
  const copy = unavailableCopy(view)
  return (
    <>
      <StatusTitle>{copy.title}</StatusTitle>
      {actionError && <Alert variant="danger">{actionError}</Alert>}
      <p>{copy.body}</p>
      <LinkLine>
        <Button type="button" variant="outline" aria-disabled={busy} className={lockedButtonClass} onClick={onClose}>
          {copy.action}
        </Button>
      </LinkLine>
      <LinkLine>
        <EnvironmentLink />
        <HelpLink hash="connect-failed" label="연결이 안 될 때" />
      </LinkLine>
    </>
  )
}

function CancelledView({ view }: { view: ApprovalCancelled }) {
  const copy = cancelledCopy(view)
  return (
    <>
      <StatusTitle>{copy.title}</StatusTitle>
      <p>{copy.body}</p>
      <LinkLine>
        <EnvironmentLink />
        <HelpLink hash="connect-failed" label="연결이 안 될 때" />
      </LinkLine>
    </>
  )
}

function ProgressView({ view }: { view: ApprovalProgress }) {
  if (view.phase === 'approved') {
    return (
      <>
        <StatusTitle>PC가 연결을 마무리하고 있습니다</StatusTitle>
        <p className="[overflow-wrap:anywhere]">{view.name}</p>
        <p>따로 할 일은 없습니다.</p>
        {view.replaces === 'other_device' && view.previousName && (
          <p>이전 PC {view.previousName}은 아직 연결돼 있습니다. 새 PC의 연결이 끝나면 끊깁니다.</p>
        )}
        {view.expiresAt && (
          <p className="text-muted-foreground text-xs leading-4">
            <Clock value={view.expiresAt} seconds />
            까지 마치지 못하면 PC에서 다시 시작해야 합니다.
          </p>
        )}
      </>
    )
  }
  if (view.phase === 'connecting') {
    return (
      <>
        <StatusTitle>연결 중</StatusTitle>
        <p className="[overflow-wrap:anywhere]">{view.name}의 첫 신호를 기다리고 있습니다.</p>
        {view.replaces === 'other_device' && view.previousName && (
          <p>이전 PC {view.previousName}의 연결을 끊었습니다. 이전 PC를 끄세요.</p>
        )}
        <LinkLine>
          <EnvironmentLink />
        </LinkLine>
      </>
    )
  }
  if (view.phase === 'activated') {
    return (
      <>
        <StatusTitle>연결 완료</StatusTitle>
        <p className="[overflow-wrap:anywhere]">{view.name}이 연결됐습니다.</p>
        {view.replaces === 'other_device' && view.previousName && (
          <p>이전 PC {view.previousName}의 연결을 끊었습니다. 이전 PC를 끄세요.</p>
        )}
        <LinkLine>
          <EnvironmentLink />
        </LinkLine>
      </>
    )
  }
  if (view.phase === 'reconnect_required') {
    return (
      <>
        <StatusTitle>PC의 신호가 없습니다</StatusTitle>
        <p className="[overflow-wrap:anywhere]">{view.name}은 등록됐습니다. PC에서 다시 로그인하세요.</p>
        {view.replaces === 'other_device' && view.previousName && (
          <p>이전 PC {view.previousName}의 연결은 끝났습니다.</p>
        )}
        <LinkLine>
          <EnvironmentLink />
          <HelpLink hash="reconnect-device" />
        </LinkLine>
      </>
    )
  }
  if (view.phase === 'update_required') {
    return (
      <>
        <StatusTitle>PC를 업데이트하세요</StatusTitle>
        <p className="[overflow-wrap:anywhere]">
          {view.name}은 등록됐습니다. PC에서 업데이트해야 새 실행을 시작할 수 있습니다.
        </p>
        {view.replaces === 'other_device' && view.previousName && (
          <p>이전 PC {view.previousName}의 연결은 끝났습니다.</p>
        )}
        <LinkLine>
          <EnvironmentLink />
          <HelpLink hash="update-required" />
        </LinkLine>
      </>
    )
  }
  if (view.phase === 'disconnected') {
    return (
      <>
        <StatusTitle>이 PC의 연결은 끝났습니다</StatusTitle>
        <p className="[overflow-wrap:anywhere]">{view.name}을 다시 쓰려면 PC에서 새로 연결하세요.</p>
        <LinkLine>
          <EnvironmentLink />
          <HelpLink hash="connect-failed" label="연결이 안 될 때" />
        </LinkLine>
      </>
    )
  }
  return (
    <>
      <StatusTitle>연결하지 못했습니다</StatusTitle>
      <p>{failedCopy(view.reason)}</p>
      <LinkLine>
        <EnvironmentLink />
        <HelpLink hash="connect-failed" label="연결이 안 될 때" />
      </LinkLine>
    </>
  )
}
