// S6 선택 실행의 확인 창이다. 창을 열 때 읽은 프로필을 보이고, 그 값을 요청에 실어 보낸다.
import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'
import { toast } from 'sonner'

import { tabUser } from '@/api/accounts'
import type { RoundDetailRow } from '@/api/rounds'
import type { BatchResultItem, EnvironmentView } from '@/api/schema.gen'
import { ConnectionNotice } from '@/domain/connection-notice'
import type { EnvironmentLink } from '@/domain/environment'
import { useEnvironment } from '@/domain/environment-context'
import { useLive } from '@/domain/live-context'
import { noChange } from '@/domain/round-messages'
import { Button } from '@/ui/button'
import { Dialog, DialogBody, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/ui/dialog'
import { lockedButtonClass } from '@/ui/form'
import { useMountedRef } from '@/ui/use-mounted-ref'

import { ImpactTable, LoadFailed, Reason } from './run-parts'
import { freshEnvironment, newRunRequest, presentResult, sendRun } from './run-request'
import {
  accountBlock,
  connectionBlock,
  counts,
  environmentRefusals,
  frozenNotice,
  inFlight,
  itemReason,
  latestAttempt,
  profileBlock,
  profileRefusals,
  type SeenProfile,
  seenProfile,
  waitSentence,
} from './run-rules'
import { Loading, type Scope } from './screen'

/** 창을 열었거나 프로필이 바뀌어 다시 읽은 값이다. */
interface Snapshot {
  row: RoundDetailRow
  view: EnvironmentView
  choice: string | null
  seen: SeenProfile | null
}

interface Refusal {
  title: string
  text: string
  link: EnvironmentLink | null
}

export function RunDialog({
  row,
  user,
  project,
  selected,
  refresh,
  close,
  accept,
  restore,
}: Scope & {
  row: RoundDetailRow
  selected: string[]
  refresh: () => Promise<{ data?: RoundDetailRow; isError: boolean }>
  close: () => void
  /** 대기열에 들어간 시도다. 창을 닫기 전에 알린다. */
  accept: (items: BatchResultItem[]) => void
  restore: () => void
}) {
  const client = useQueryClient()
  const live = useLive()
  const { view: liveView, disconnected, reloadSession } = useEnvironment()
  // 창을 연 때의 대상이다. 접수한 TC를 선택에서 빼도 창의 표는 그대로다.
  const [targets] = useState(selected)
  const [snapshot, setSnapshot] = useState<Snapshot>()
  const [failed, setFailed] = useState(false)
  const [changed, setChanged] = useState(false)
  const [refusal, setRefusal] = useState<Refusal>()
  const [submitting, setSubmitting] = useState(false)
  const busy = useRef(false)
  const activeRef = useMountedRef()
  const title = useRef<HTMLHeadingElement>(null)

  const load = useCallback(async () => {
    const [latest, view] = await Promise.all([refresh(), freshEnvironment(client, user)])
    if (!activeRef.current) return null
    if (latest.isError || !latest.data || !view) {
      setFailed(true)
      return null
    }
    const choice = latest.data.myProfiles?.tc ?? null
    const next = { row: latest.data, view, choice, seen: seenProfile(view, choice) }
    setFailed(false)
    setSnapshot(next)
    return next
  }, [activeRef, client, refresh, user])
  const started = useRef(false)
  useEffect(() => {
    if (started.current) return
    started.current = true
    void load()
  }, [load])

  useEffect(() => {
    if (row.phase === 'finalized' && !submitting) close()
  }, [row.phase, submitting, close])

  const cases = (snapshot?.row.cases ?? []).filter((tc) => targets.includes(tc.tcId))
  const included = cases.filter((tc) => !inFlight(tc))
  const rows = cases.map((tc) => {
    const latest = latestAttempt(tc)
    return {
      id: tc.tcId,
      name: `${tc.tcKey} ${tc.name}`,
      excluded: inFlight(tc),
      action: inFlight(tc) ? '제외 · 대기 또는 실행 중' : latest ? `새 시도 #${latest.attemptNo + 1}` : '첫 시도 #1',
    }
  })
  const first = included.filter((tc) => !latestAttempt(tc)).length
  // PC의 연결은 창을 연 뒤에도 따라간다. 프로필은 창에 보인 값으로 판정하고 바뀐 것은 서버가 거절한다.
  const block = snapshot
    ? (accountBlock(row.accountTargets ?? []) ??
      connectionBlock(liveView ?? snapshot.view) ??
      profileBlock(snapshot.view, snapshot.choice))
    : null
  const wait = snapshot && !block ? waitSentence(snapshot.view, snapshot.choice) : null
  const writable = row.canWriteRounds
  const disabled = failed || !snapshot?.seen || !!block || !included.length || disconnected || !writable
  // 거절 안내가 같은 사유를 말하면 한 번만 적는다.
  const repeated = !!block && block.text === refusal?.text
  const blockId = repeated ? 'run-dialog-refusal' : 'run-dialog-block'

  async function submit() {
    if (disconnected) {
      document.getElementById('run-dialog-connection')?.focus()
      return
    }
    if (disabled || busy.current || !snapshot?.seen || tabUser() !== user) return
    const request = newRunRequest({
      roundId: row.roundId,
      projectId: project.id,
      seen: snapshot.seen,
      items: included.map((tc) => ({ tcId: tc.tcId, expectedAttemptNo: latestAttempt(tc)?.attemptNo ?? 0 })),
      tcKeys: Object.fromEntries(included.map((tc) => [tc.tcId, tc.tcKey])),
      accountTargets: row.accountTargets ?? [],
    })
    busy.current = true
    setSubmitting(true)
    setChanged(false)
    setRefusal(undefined)
    const count = request.body.items.length
    const refused = `실행 ${count}건을 대기열에 추가하지 못했습니다.`
    const sent = live.mute(request.body.items.map((item) => item.tcId))
    try {
      const outcome = await sendRun(client, user, request, reloadSession).finally(sent)
      if (outcome.kind === 'left' || tabUser() !== user) return
      if (outcome.kind === 'settled') {
        const codes = outcome.items.map((item) => item.error?.code)
        // PC나 서버 상태 때문에 하나도 받지 않았으면 창에 남긴다.
        if (activeRef.current && codes.every((code) => code && environmentRefusals.has(code))) {
          const current = await freshEnvironment(client, user)
          const reason = itemReason(
            codes[0]!,
            request.profile,
            request.accountTargets,
            current ? connectionBlock(current) : null,
          )
          setRefusal({ title: refused, ...reason })
          return
        }
        await presentResult(client, user, request, outcome.items)
        if (activeRef.current) accept(outcome.items.filter((item) => item.state === 'accepted'))
      } else if (outcome.kind === 'refused') {
        if (profileRefusals.has(outcome.code)) {
          await load()
          if (activeRef.current) setChanged(true)
          return
        }
        if (outcome.code === 'ROUND_FROZEN') {
          toast(frozenNotice)
          void refresh()
        } else {
          if (outcome.status === 403) void refresh()
          if (activeRef.current) {
            setRefusal({
              title: refused,
              text: outcome.status === 403 ? noChange : '다시 시도하세요.',
              link: null,
            })
          }
          return
        }
      }
      if (activeRef.current) close()
    } finally {
      busy.current = false
      if (activeRef.current) setSubmitting(false)
    }
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy.current) close()
      }}
    >
      <DialogContent
        aria-describedby={undefined}
        className="max-w-[min(36rem,calc(100vw_-_2rem))] [overflow-wrap:anywhere]"
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          restore()
        }}
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          title.current?.focus()
        }}
      >
        <DialogHeader>
          <DialogTitle ref={title} tabIndex={-1} className="outline-none">
            선택한 TC 실행
          </DialogTitle>
        </DialogHeader>
        <ConnectionNotice id="run-dialog-connection" />
        <DialogBody>
          {failed && (
            <LoadFailed
              id="run-dialog-failed"
              retry={() => {
                title.current?.focus()
                void load()
              }}
            />
          )}
          {!snapshot ? (
            !failed && <Loading area="options" />
          ) : (
            <>
              <ImpactTable rows={rows} />
              <p role="status" className="text-sm">
                {counts([
                  ['첫 시도', first],
                  ['새 시도', included.length - first],
                  ['제외', cases.length - included.length],
                ])}
              </p>
              {wait && <p className="text-muted-foreground text-xs leading-4">{wait}</p>}
              {changed && !failed && snapshot.seen && !block?.profile && (
                <p className="text-sm">프로필 · {snapshot.seen.line}</p>
              )}
              {changed && !failed && (
                <p role="alert" className="text-destructive text-sm">
                  그사이 프로필이나 모델이 바뀌어 아직 실행하지 않았습니다.{' '}
                  {block || !snapshot.seen
                    ? '「취소」를 누르고 확인하세요.'
                    : '위 프로필로 실행하려면 실행 버튼을 다시 누르세요.'}
                </p>
              )}
              {block && !repeated && (
                <p id="run-dialog-block" className="text-destructive text-sm">
                  <Reason text={block.text} link={block.link} />
                </p>
              )}
              {!writable && (
                <p id="run-dialog-write" className="text-destructive text-sm">
                  {noChange}
                </p>
              )}
              {refusal && (
                <div id="run-dialog-refusal" role="alert" className="text-destructive text-sm">
                  <p>{refusal.title}</p>
                  <p>
                    <Reason text={refusal.text} link={refusal.link} />
                  </p>
                </div>
              )}
            </>
          )}
        </DialogBody>
        <DialogFooter>
          <Button type="button" variant="outline" disabled={submitting} onClick={close}>
            취소
          </Button>
          <Button
            type="button"
            className={lockedButtonClass}
            aria-disabled={submitting || disabled}
            aria-describedby={
              disconnected
                ? 'run-dialog-connection'
                : failed
                  ? 'run-dialog-failed'
                  : !writable
                    ? 'run-dialog-write'
                    : block
                      ? blockId
                      : undefined
            }
            onClick={() => void submit()}
          >
            {submitting ? '처리 중' : `${included.length}개 실행`}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
