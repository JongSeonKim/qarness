// 실행 취소·중단 확인 창이다. 사유와 대상을 확인해 한 번만 요청하고, 거절은 실행 상세가 안내한다.
import { useRef, useState } from 'react'

import { AccountError, tabUser } from '@/api/accounts'
import { cancelRun, stopRun } from '@/api/rounds'
import type { CancelWaiting, Reason, RunDetail } from '@/api/schema.gen'
import { Button } from '@/ui/button'
import { Dialog, DialogBody, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/ui/dialog'
import { lockedButtonClass } from '@/ui/form'
import { Textarea } from '@/ui/textarea'
import { useMountedRef } from '@/ui/use-mounted-ref'

export type HaltKind = 'cancel' | 'stop'

export interface HaltTarget {
  runId: string
  attemptNo: number
  tcKey: string
  tcName: string
  requesterId: string
  requesterName: string
  deviceName: string | null
}

export interface HaltNotice {
  runId: string
  tone: 'warning' | 'neutral'
  text: string
}

const refusalCodes: Record<HaltKind, Set<string>> = {
  cancel: new Set(['ATTEMPT_CHANGED', 'ALREADY_ENDED', 'USE_STOP']),
  stop: new Set(['ATTEMPT_CHANGED', 'ALREADY_ENDED', 'STOP_REQUESTED']),
}

/** 거절된 요청의 문장이다. 중단은 판정이 먼저 기록됐을 때만 중립이다. */
function refusal(kind: HaltKind, code: string, judged: boolean): Omit<HaltNotice, 'runId'> | null {
  if (code === 'ATTEMPT_CHANGED') {
    return { tone: 'warning', text: '그사이 이 TC의 새 시도가 생겼습니다. 확인한 뒤 다시 요청하세요.' }
  }
  if (kind === 'cancel') {
    if (code === 'USE_STOP') {
      return { tone: 'warning', text: '이미 시작되어 취소하지 않았습니다. 멈추려면 「실행 중단」을 누르세요.' }
    }
    if (code === 'ALREADY_ENDED') {
      return { tone: 'warning', text: '이미 끝난 실행이라 취소하지 않았습니다.' }
    }
    return null
  }
  if (code === 'STOP_REQUESTED') {
    return { tone: 'warning', text: '이미 중단을 요청한 실행입니다.' }
  }
  if (code === 'ALREADY_ENDED') {
    return judged
      ? { tone: 'neutral', text: '이미 판정이 기록되어 중단하지 않았습니다.' }
      : { tone: 'warning', text: '이미 끝난 실행이라 중단하지 않았습니다.' }
  }
  return null
}

export function HaltDialog({
  kind,
  target,
  user,
  reread,
  close,
  accepted,
  rejected,
}: {
  kind: HaltKind
  target: HaltTarget
  user: string
  /** 거절 뒤 최신 실행 상세를 다시 읽는다. */
  reread: () => Promise<RunDetail | null>
  close: () => void
  accepted: () => void
  rejected: (notice: HaltNotice) => void
}) {
  const [reason, setReason] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [failed, setFailed] = useState(false)
  const busy = useRef(false)
  const active = useMountedRef()
  const closeButton = useRef<HTMLButtonElement>(null)
  /** 같은 요청을 다시 보내면 같은 키를 쓴다. */
  const request = useRef<{ fingerprint: string; key: string } | null>(null)
  const other = target.requesterId !== user

  async function submit() {
    if (busy.current || tabUser() !== user) return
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
    setFailed(false)
    try {
      if (kind === 'cancel') await cancelRun(target.runId, body, key)
      else await stopRun(target.runId, body, key)
      if (!active.current || tabUser() !== user) return
      accepted()
    } catch (error) {
      if (!active.current || tabUser() !== user) return
      if (error instanceof AccountError && error.status === 409 && refusalCodes[kind].has(error.code)) {
        const latest = await reread()
        if (!active.current || tabUser() !== user) return
        const refused = refusal(kind, error.code, latest?.attempt.verdict != null)
        if (refused) {
          rejected({ runId: target.runId, ...refused })
          return
        }
      }
      setFailed(true)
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
          {failed && (
            <p role="alert" className="text-destructive text-sm">
              요청하지 못했습니다. 다시 시도하세요.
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
          <Button type="button" variant="destructive" disabled={submitting} onClick={() => void submit()}>
            {submitting ? '요청 중' : kind === 'cancel' ? '실행 취소' : '실행 중단'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
