// 실행 취소·중단 확인 창이다. 사유와 대상을 확인해 한 번만 요청하고, 거절은 실행 상세가 안내한다.
import { useRef, useState } from 'react'

import { AccountError, isSessionFailure, tabUser } from '@/api/accounts'
import { cancelRun, stopRun } from '@/api/rounds'
import type { CancelWaiting, Reason } from '@/api/schema.gen'
import { ConnectionNotice } from '@/domain/connection-notice'
import { useEnvironment } from '@/domain/environment-context'
import { Button } from '@/ui/button'
import { Dialog, DialogBody, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/ui/dialog'
import { lockedButtonClass } from '@/ui/form'
import { Textarea } from '@/ui/textarea'
import { useMountedRef } from '@/ui/use-mounted-ref'

import { type HaltKind, haltRefusalCodes, type HaltRejection, type HaltTarget } from './run-halt-rules'

const loginLostMessage = '이 계정으로 다시 로그인한 뒤 시도하세요.'
const failedMessage = '요청하지 못했습니다. 다시 시도하세요.'

export function HaltDialog({
  kind,
  target,
  user,
  close,
  accepted,
  rejected,
}: {
  kind: HaltKind
  target: HaltTarget
  user: string
  close: () => void
  accepted: () => void
  rejected: (rejection: HaltRejection) => void
}) {
  const { disconnected, reloadSession } = useEnvironment()
  const [reason, setReason] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [problem, setProblem] = useState('')
  const busy = useRef(false)
  const active = useMountedRef()
  const closeButton = useRef<HTMLButtonElement>(null)
  /** 같은 요청을 다시 보내면 같은 키를 쓴다. */
  const request = useRef<{ fingerprint: string; key: string } | null>(null)
  const other = target.requesterId !== user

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
    try {
      if (kind === 'cancel') await cancelRun(target.runId, body, key)
      else await stopRun(target.runId, body, key)
      if (!active.current || tabUser() !== user) return
      accepted()
    } catch (error) {
      if (!active.current) return
      if (isSessionFailure(error) || (error instanceof AccountError && error.status === 401)) {
        setProblem(loginLostMessage)
        await reloadSession().catch(() => null)
        return
      }
      if (tabUser() !== user) {
        setProblem(loginLostMessage)
        await reloadSession().catch(() => null)
        return
      }
      if (error instanceof AccountError && error.status === 409 && haltRefusalCodes[kind].has(error.code)) {
        rejected({ runId: target.runId, kind, code: error.code })
        return
      }
      if (error instanceof AccountError && error.code === 'WRONG_OWNER') {
        setProblem(loginLostMessage)
        await reloadSession().catch(() => null)
        return
      }
      setProblem(failedMessage)
    } finally {
      busy.current = false
      if (active.current) setSubmitting(false)
    }
  }

  const title = kind === 'cancel' ? '대기 중인 실행을 취소할까요?' : '실행을 중단할까요?'
  const body =
    kind === 'cancel'
      ? '아직 시작하지 않아 단계 기록과 증거가 남지 않습니다. 이 시도는 「취소」로 남습니다.'
      : 'PC에 중단을 요청합니다. 이미 실행한 내용은 되돌리지 않습니다. 저장한 증거는 남고, 판정 없이 「중단」이 됩니다.'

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
          kind === 'stop'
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
          <p className="text-sm leading-5">{body}</p>
          {kind === 'stop' && (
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
            {submitting ? '요청 중' : kind === 'cancel' ? '실행 취소' : '실행 중단'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
