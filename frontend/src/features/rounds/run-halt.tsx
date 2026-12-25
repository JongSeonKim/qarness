// 실행 취소·중단·기록만 바꾸기 확인 창이다. 사유와 대상을 확인해 한 번만 요청하고, 거절은 실행 상세가 안내한다.
import { useRef, useState } from 'react'

import { AccountError, isSessionFailure, tabUser } from '@/api/accounts'
import { type HaltKind, haltRun } from '@/api/rounds'
import type { CancelWaiting, Reason } from '@/api/schema.gen'
import { ConnectionNotice } from '@/domain/connection-notice'
import { useEnvironment } from '@/domain/environment-context'
import { failedMessage, loginLostMessage } from '@/domain/failure-messages'
import { useLive } from '@/domain/live-context'
import { Alert } from '@/ui/alert'
import { Button } from '@/ui/button'
import { Dialog, DialogBody, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/ui/dialog'
import { lockedButtonClass } from '@/ui/form'
import { Textarea } from '@/ui/textarea'
import { useMountedRef } from '@/ui/use-mounted-ref'

import { haltRefusalCodes, type HaltRejection, type HaltTarget } from './run-halt-rules'
import { restartToEnd } from './run-rules'

const copy: Record<HaltKind, { title: string; submit: string; body: string }> = {
  cancel: {
    title: '대기 중인 실행을 취소할까요?',
    submit: '실행 취소',
    body: '아직 시작하지 않아 단계 기록과 증거가 남지 않습니다. 이 시도는 「취소」로 남습니다.',
  },
  stop: {
    title: '실행을 중단할까요?',
    submit: '실행 중단',
    body: 'PC에 중단을 요청합니다. 이미 실행한 내용은 되돌리지 않습니다. 저장한 증거는 남고, 판정 없이 「중단」이 됩니다.',
  },
  cleanup: {
    title: '기록만 중단으로 바꿀까요?',
    submit: '기록만 중단으로 바꾸기',
    body: '지금까지 저장한 증거만 남고, PC가 나중에 보내는 결과는 받지 않습니다. 같은 TC의 새 실행은 이전 실행이 끝난 것을 확인한 뒤 시작합니다.',
  },
}

export function HaltDialog({
  kind,
  target,
  user,
  close,
  succeeded,
  accepted,
  rejected,
}: {
  kind: HaltKind
  target: HaltTarget
  user: string
  close: () => void
  /** 서버가 접수했다. 창이 이미 지워졌어도 부른다. */
  succeeded: (runId: string) => void
  accepted: () => void
  rejected: (rejection: HaltRejection) => void
}) {
  const { disconnected, reloadSession } = useEnvironment()
  const live = useLive()
  const [reason, setReason] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [problem, setProblem] = useState('')
  const busy = useRef(false)
  const active = useMountedRef()
  const closeButton = useRef<HTMLButtonElement>(null)
  /** 같은 요청을 다시 보내면 같은 키를 쓴다. */
  const request = useRef<{ fingerprint: string; key: string } | null>(null)
  const other = target.requesterId !== user
  const pc = target.deviceName ?? 'PC'

  async function submit() {
    if (busy.current) return
    if (disconnected) {
      document.getElementById('run-halt-connection')?.focus()
      return
    }
    if (tabUser() !== user) {
      setProblem(loginLostMessage)
      void reloadSession().catch(() => null)
      return
    }
    const written = reason.trim()
    const body: CancelWaiting | Reason =
      kind === 'cancel'
        ? { expectedAttemptNo: target.attemptNo }
        : { expectedAttemptNo: target.attemptNo, ...(written ? { reason: written } : {}) }
    const fingerprint = JSON.stringify({ kind, runId: target.runId, attemptNo: target.attemptNo, body })
    if (request.current?.fingerprint !== fingerprint) {
      request.current = { fingerprint, key: crypto.randomUUID() }
    }
    const key = request.current.key
    busy.current = true
    setSubmitting(true)
    setProblem('')
    // 요청한 본인의 변경은 강조하지 않는다. 답보다 신호가 먼저 올 수 있어 보내기 전에 적는다.
    const sent = live.mute([target.runId])
    try {
      await haltRun(kind, target.runId, body, key)
      if (tabUser() !== user) return
      succeeded(target.runId)
      if (active.current) accepted()
    } catch (error) {
      if (!active.current) return
      if (
        isSessionFailure(error) ||
        (error instanceof AccountError && (error.status === 401 || error.code === 'WRONG_OWNER')) ||
        tabUser() !== user
      ) {
        setProblem(loginLostMessage)
        await reloadSession().catch(() => null)
        return
      }
      // 서버는 권한이 없어도, 탭의 계정이 세션과 달라도 FORBIDDEN으로 답한다.
      if (error instanceof AccountError && error.code === 'FORBIDDEN') {
        const current = await reloadSession().catch(() => undefined)
        // 계정이 바뀌었거나 세션이 끝났으면 앱이 로그인 화면을 보이므로 따로 알리지 않는다.
        if (current === user || current === undefined) setProblem(failedMessage)
        return
      }
      if (error instanceof AccountError && error.status === 409 && haltRefusalCodes[kind].has(error.code)) {
        rejected({ runId: target.runId, kind, code: error.code })
        return
      }
      setProblem(failedMessage)
    } finally {
      sent()
      busy.current = false
      if (active.current) setSubmitting(false)
    }
  }

  const { title, submit: label, body } = copy[kind]

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy.current) close()
      }}
    >
      <DialogContent
        role="alertdialog"
        aria-describedby={undefined}
        className={
          kind !== 'cancel'
            ? 'max-w-[min(440px,calc(100vw_-_2rem))] [overflow-wrap:anywhere]'
            : '[overflow-wrap:anywhere]'
        }
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          closeButton.current?.focus()
        }}
        onCloseAutoFocus={(event) => event.preventDefault()}
        onEscapeKeyDown={(event) => {
          if (busy.current) event.preventDefault()
        }}
        onInteractOutside={(event) => event.preventDefault()}
      >
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
        </DialogHeader>
        <ConnectionNotice id="run-halt-connection" />
        <DialogBody>
          <p className="text-sm leading-5">
            <span className="font-mono">{target.tcKey}</span> {target.tcName} · 시도 #{target.attemptNo}
            {target.deviceName ? ` · ${target.deviceName}` : ''}
          </p>
          {other && <p className="text-sm leading-5 font-semibold">{target.requesterName} 님이 실행한 TC입니다.</p>}
          {kind === 'cleanup' && (
            <Alert variant="warning" role={undefined}>
              <p>
                <strong>프로그램이 PC에서 아직 돌고 있을 수 있습니다.</strong> 이 버튼은 프로그램을 끝내지 않습니다.{' '}
                {restartToEnd(pc)}
              </p>
            </Alert>
          )}
          <p className="text-sm leading-5">{body}</p>
          {kind !== 'cancel' && (
            <label>
              사유(선택)
              <Textarea value={reason} readOnly={submitting} onChange={(event) => setReason(event.target.value)} />
            </label>
          )}
          {problem && (
            <p id="run-halt-problem" role="alert" className="text-destructive text-sm">
              {problem}
            </p>
          )}
        </DialogBody>
        <DialogFooter>
          <Button
            ref={closeButton}
            type="button"
            variant="outline"
            aria-disabled={submitting}
            className={lockedButtonClass}
            onClick={() => {
              if (!busy.current) close()
            }}
          >
            닫기
          </Button>
          <Button
            type="button"
            variant="destructive"
            aria-disabled={submitting || disconnected}
            aria-describedby={disconnected ? 'run-halt-connection' : problem ? 'run-halt-problem' : undefined}
            className={lockedButtonClass}
            onClick={() => void submit()}
          >
            {submitting ? '요청 중' : label}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
