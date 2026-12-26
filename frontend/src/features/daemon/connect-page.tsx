import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import { type ReactNode, useEffect, useEffectEvent, useRef, useState } from 'react'

import { AccountError, isSessionFailure, tabUser } from '@/api/accounts'
import { approvePairing, cancelPairing, pairingQuery } from '@/api/daemon'
import type { ApprovalCallback, ApprovalProgress, ApprovalPrompt, CurrentUser } from '@/api/schema.gen'
import { hostLabel } from '@/domain/environment'
import { confirmSession } from '@/domain/environment-context'
import { pcObjectParticle, pcTopicParticle } from '@/domain/korean-particle'
import { rememberPreviousPc } from '@/domain/previous-pc'
import { Alert } from '@/ui/alert'
import { Button } from '@/ui/button'
import { ClockTime } from '@/ui/clock-time'
import { lockedButtonClass } from '@/ui/form'

import { ConnectCard, HelpLink, SwitchAccountLink } from './connect-card'
import {
  actionFailedMessage,
  cancelledCopy,
  confirmationCopy,
  conflictCopy,
  endingWork,
  failedCopy,
  leaveTarget,
  loadFailedMessage,
  pollInterval,
  previousDeviceName,
  unavailableCopy,
  waitingWork,
} from './pairing-copy'
import { markRequest, noteAutoSignIn, noteAwaitingPc, readRequestMark } from './pc-arrival-marks'

const loopbackCallback =
  /^http:\/\/127\.0\.0\.1:(?:[1-9][0-9]{0,3}|[1-5][0-9]{4}|6[0-4][0-9]{3}|65[0-4][0-9]{2}|655[0-2][0-9]|6553[0-5])\/callback$/

const checks = [
  '연결을 시작한 PC의 이름이 맞는지 확인하세요.',
  '연결하면 이 PC가 내 TC를 실행합니다.',
  '직접 시작하지 않았거나 다른 사람이 보낸 코드라면 취소하세요.',
]

function StatusTitle({ children }: { children: ReactNode }) {
  return (
    <p role="status" className="text-sm leading-5 font-bold">
      {children}
    </p>
  )
}

function Device({ name, os, arch }: { name: string; os: string; arch: string }) {
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <p className="text-[22px] leading-[30px] font-semibold [overflow-wrap:anywhere]">{name}</p>
      <p className="text-muted-foreground text-sm leading-5 [overflow-wrap:anywhere]">{hostLabel(os, arch)}</p>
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

function LinkLine({ children }: { children: ReactNode }) {
  return <div className="flex flex-wrap items-center gap-2">{children}</div>
}

const troubleLinks = (
  <LinkLine>
    <EnvironmentLink />
    <HelpLink hash="connect-failed" label="연결이 안 될 때" />
  </LinkLine>
)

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
  signOut,
}: {
  user: CurrentUser
  request: string
  refresh: () => Promise<void>
  reload: () => Promise<string | null>
  signOut: () => Promise<void>
}) {
  const [busy, setBusy] = useState(false)
  const [changed, setChanged] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [formSent, setFormSent] = useState(false)
  // 확인을 건너뛰는 승인은 요청마다 한 번이다. 콜백을 보내지 못했거나 새로 고친 화면에는 확인 화면을 보인다.
  // 저장이 막힌 브라우저에서는 한 화면에 한 번이다.
  const [sentBefore] = useState(() => readRequestMark(user.id, request) !== null)
  const [unaskedFailed, setUnaskedFailed] = useState(sentBefore)
  const unaskedTried = useRef(sentBefore)
  const navigate = useNavigate()
  const busyRef = useRef(false)
  const focusAfterAction = useRef(false)
  const heading = useRef<HTMLHeadingElement>(null)
  const view = useQuery({
    ...pairingQuery(user.id, request),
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
    const onPageShow = () => {
      void refetch()
    }
    window.addEventListener('pageshow', onPageShow)
    return () => window.removeEventListener('pageshow', onPageShow)
  }, [refetch])

  useEffect(() => {
    if (sessionLost) void refresh()
  }, [sessionLost, refresh])

  async function handleAction(kind: 'approve' | 'cancel', generation?: number, unasked?: { name: string }) {
    if (busyRef.current) return
    busyRef.current = true
    focusAfterAction.current = true
    setBusy(true)
    setActionError(null)
    setChanged(false)
    // 사람이 확인한 연결은 알림에 PC 이름을 적지 않는다.
    noteAutoSignIn(user.id, unasked?.name ?? null)
    if (kind === 'approve') markRequest(user.id, request, 'sent')
    let sent = false
    // 자동 승인의 실패에는 오류 문장을 더하지 않고 확인 화면만 보인다.
    const fail = () => {
      if (!unasked) setActionError(actionFailedMessage)
    }
    try {
      const result =
        kind === 'approve'
          ? await approvePairing(request, { expectedGeneration: generation ?? 0, ...(unasked && { automatic: true }) })
          : await cancelPairing(request)
      if (tabUser() !== user.id) return
      if (result.callback) {
        sent = submitCallback(result.callback)
        if (sent) setFormSent(true)
        else fail()
      }
      // 폼을 보낸 뒤 이동하지 못한 경우(PC 꺼짐 등)에도 서버에 저장된 상태를 다시 읽는다.
      await refetch()
    } catch (caught) {
      const session = await confirmSession(caught, user.id, reload)
      if (session.state === 'left') return
      if (session.state === 'other' && isSessionFailure(caught)) {
        await refresh()
        return
      }
      if (session.state !== 'other') {
        fail()
        if (session.state === 'same') await refetch()
        return
      }
      if (caught instanceof AccountError && caught.code === 'STALE_GENERATION') {
        // 다시 읽은 내용 위에서만 바뀌었다고 알린다. 못 읽었으면 화면은 옛 PC의 것이다.
        if ((await refetch()).isSuccess) setChanged(true)
        else fail()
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
      fail()
      await refetch()
    } finally {
      busyRef.current = false
      setBusy(false)
      if (unasked && !sent) setUnaskedFailed(true)
    }
  }

  // 캐시에 남은 값이 아니라 이 화면이 방금 읽은 값으로만 묻지 않고 승인하거나 화면을 떠난다.
  const justRead = view.isFetchedAfterMount && !view.isError
  const unaskedPrompt = justRead && view.data?.phase === 'awaiting_approval' && view.data.autoApprove ? view.data : null
  const approveUnasked = useEffectEvent((prompt: ApprovalPrompt) => {
    if (unaskedTried.current) return
    unaskedTried.current = true
    void handleAction('approve', prompt.generation, { name: prompt.name })
  })
  useEffect(() => {
    if (unaskedPrompt) approveUnasked(unaskedPrompt)
  }, [unaskedPrompt])

  const target = leaveTarget(view.data?.phase)
  const leaveTo = justRead && !sessionLost ? target : null
  const connecting = view.data?.phase === 'connecting'
  const previousPc =
    view.data && 'previousName' in view.data && view.data.replaces === 'other_device' ? view.data.previousName : null
  useEffect(() => {
    if (!leaveTo) return
    // 이 탭이 승인했거나 「연결 중」을 읽은 요청을 처음 떠날 때만 연결 알림과 이전 PC 안내를 남긴다.
    // 다시 연 주소와 처리한 적 없는 끝난 요청은 옮기기만 한다.
    const mark = readRequestMark(user.id, request)
    const first = mark !== 'left' && (mark === 'sent' || connecting)
    if (first && previousPc) rememberPreviousPc(user.id, previousPc)
    if (first && leaveTo === '/') noteAwaitingPc(user.id)
    markRequest(user.id, request, 'left')
    void navigate({ to: leaveTo, replace: true })
  }, [leaveTo, previousPc, connecting, user.id, request, navigate])

  useEffect(() => {
    if (busy || !focusAfterAction.current) return
    focusAfterAction.current = false
    const active = document.activeElement
    if (active === null || active === document.body || active === document.documentElement) heading.current?.focus()
  }, [busy, view.data, view.error, actionError, changed])

  function card(content: ReactNode) {
    return <ConnectCard headingRef={heading}>{content}</ConnectCard>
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
          <Link to="/daemon/connect" search={{}} className="text-link text-sm leading-5 underline underline-offset-4">
            코드 입력
          </Link>
          <HelpLink hash="connect-failed" label="연결이 안 될 때" />
        </LinkLine>
      </>,
    )
  }

  if (sessionLost) return card(<p role="status">세션 확인 중</p>)
  const data = view.data
  if (view.isError) {
    const code = view.error instanceof AccountError ? view.error.code : null
    if (code === 'NOT_FOUND') return notFoundCard()
    if (code === 'PAIRING_EXPIRED') {
      return card(
        <>
          <StatusTitle>연결 요청의 기한이 지났습니다</StatusTitle>
          <p>PC에서 연결을 다시 시작하세요.</p>
          {troubleLinks}
        </>,
      )
    }
    if (code === 'WRONG_OWNER') {
      return card(
        <>
          <StatusTitle>다른 계정의 PC입니다</StatusTitle>
          <p className="[overflow-wrap:anywhere]">
            지금 {user.email} 계정으로 로그인했습니다. 이 PC를 연결한 계정으로 로그인하세요.
          </p>
          <SwitchAccountLink signOut={signOut} />
          {troubleLinks}
        </>,
      )
    }
    if (!data || !isTransientFailure(view.error)) {
      if (code === 'UNAVAILABLE') return retryCard('서버 상태를 확인할 수 없습니다')
      return retryCard(loadFailedMessage)
    }
  }

  // 떠나는 상태는 그리지 않는다. 다시 읽은 뒤에 다음 화면으로 넘어간다.
  if (!data || target) {
    if (target && view.isError) return retryCard(loadFailedMessage)
    return card(<p role="status">연결 요청을 확인하는 중</p>)
  }

  if (data.phase === 'awaiting_approval') {
    // 읽지 못했으면 아직 승인 전인지 알 수 없다. 버튼 없는 화면에 머물지 않는다.
    if (data.autoApprove && view.isError && !formSent) return retryCard(loadFailedMessage)
    if (data.autoApprove && !unaskedFailed) {
      return card(<StatusTitle>{data.name}에서 다시 로그인하는 중입니다</StatusTitle>)
    }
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
      <BlockedView
        {...conflictCopy(data)}
        action="취소"
        busy={busy}
        actionError={actionError}
        onAction={() => void handleAction('cancel')}
      />,
    )
  }
  if (data.phase === 'resume_unavailable') {
    return card(
      <BlockedView
        {...unavailableCopy(data)}
        action="닫기"
        busy={busy}
        actionError={actionError}
        onAction={() => void handleAction('cancel')}
      />,
    )
  }
  if (data.phase === 'cancelled') {
    return card(<CancelledView />)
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
      {prompt.kind === 'resume' && <p>같은 PC의 로그인을 새로 합니다. 진행 중인 작업과 기록은 그대로입니다.</p>}
      {prompt.replaces && <ReplacementImpact prompt={prompt} replaces={prompt.replaces} />}
      <p className="text-muted-foreground text-xs leading-4">
        <ClockTime value={prompt.expiresAt} />
        까지 승인할 수 있습니다.
      </p>
      <ul className="list-disc space-y-1 pl-[18px] text-sm leading-5">
        {checks.map((check) => (
          <li key={check}>{check}</li>
        ))}
      </ul>
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          aria-disabled={busy}
          className={lockedButtonClass}
          onClick={() => void onAction('approve', prompt.generation)}
        >
          {copy.approve}
        </Button>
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

/** 교체하면 이전 연결과 그 작업이 어떻게 되는지다. 이전 PC를 끄라는 안내는 다른 PC일 때만 한다. */
function ReplacementImpact({
  prompt,
  replaces,
}: {
  prompt: ApprovalPrompt
  replaces: NonNullable<ApprovalPrompt['replaces']>
}) {
  const other = replaces === 'other_device'
  const previous = `이전 PC ${previousDeviceName(prompt.previousDevice)}`
  const ending = endingWork(prompt)
  const waiting = waitingWork(prompt)
  const lead = {
    other_device: '새 PC의 연결이 끝나면 이전 PC의 연결이 끊깁니다.',
    same_device: '이 PC는 이미 등록돼 있습니다. 연결하면 다시 등록합니다.',
    disconnected: '이전 연결은 이미 끝났습니다.',
  }[replaces]
  return (
    <section className="flex min-w-0 flex-col gap-2">
      <h2 className="text-base leading-6 font-semibold [overflow-wrap:anywhere]">
        {replaces === 'same_device' ? '등록된 PC' : previous}
      </h2>
      <p>{lead}</p>
      {ending > 0 && (
        <p>
          진행 중인 작업 {ending}건은 회차에서 「기기 교체」 사유의 중단으로 기록됩니다.{' '}
          {other ? '이전 PC에서는 계속 돌 수 있으니 바꾼 뒤 이전 PC를 끄세요.' : 'PC에서는 계속 돌 수 있습니다.'}
        </p>
      )}
      {waiting > 0 && <p>시작 전 작업 {waiting}건은 새 연결이 이어받습니다.</p>}
      <p>{other && ending === 0 && '바꾼 뒤 이전 PC를 끄세요. '}등록된 증거는 남습니다.</p>
    </section>
  )
}

function BlockedView({
  title,
  body,
  action,
  busy,
  actionError,
  onAction,
}: {
  title: string
  body: string
  action: string
  busy: boolean
  actionError: string | null
  onAction: () => void
}) {
  return (
    <>
      <StatusTitle>{title}</StatusTitle>
      {actionError && <Alert variant="danger">{actionError}</Alert>}
      <p>{body}</p>
      <LinkLine>
        <Button type="button" variant="outline" aria-disabled={busy} className={lockedButtonClass} onClick={onAction}>
          {action}
        </Button>
      </LinkLine>
      {troubleLinks}
    </>
  )
}

function CancelledView() {
  return (
    <>
      <StatusTitle>{cancelledCopy.title}</StatusTitle>
      <p>{cancelledCopy.body}</p>
      {troubleLinks}
    </>
  )
}

function ProgressView({ view }: { view: ApprovalProgress }) {
  const previous = view.replaces === 'other_device' ? view.previousName : null
  if (view.phase === 'approved') {
    return (
      <>
        <StatusTitle>PC가 연결을 마무리하고 있습니다</StatusTitle>
        <p className="[overflow-wrap:anywhere]">{view.name}</p>
        {previous && (
          <p>
            이전 PC {previous}
            {pcTopicParticle(previous)} 아직 연결돼 있습니다. 새 PC의 연결이 끝나면 끊깁니다.
          </p>
        )}
        {view.expiresAt && (
          <p className="text-muted-foreground text-xs leading-4">
            <ClockTime value={view.expiresAt} seconds />
            까지 마치지 못하면 PC에서 다시 시작해야 합니다.
          </p>
        )}
      </>
    )
  }
  if (view.phase === 'disconnected') {
    return (
      <>
        <StatusTitle>이 PC의 연결은 끝났습니다</StatusTitle>
        <p className="[overflow-wrap:anywhere]">
          {view.name}
          {pcObjectParticle(view.name)} 다시 쓰려면 PC에서 새로 연결하세요.
        </p>
        {troubleLinks}
      </>
    )
  }
  return (
    <>
      <StatusTitle>연결하지 못했습니다</StatusTitle>
      <p>{failedCopy(view.reason)}</p>
      {troubleLinks}
    </>
  )
}
