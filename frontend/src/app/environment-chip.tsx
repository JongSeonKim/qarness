import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { cn } from 'cn'
import { type MouseEvent, useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'

import type { EnvironmentView, Workload } from '@/api/schema.gen'
import { cancelWorkloadReads, workloadKey, workloadSummaryQuery } from '@/api/workload'
import { WorkloadJobs } from '@/app/workload-list'
import {
  chipContent,
  isolationIssue,
  lastSeenLabel,
  runState,
  runVerdict,
  toneDotClass,
  unknownValue,
} from '@/domain/environment'
import { useEnvironment } from '@/domain/environment-context'
import { EnvironmentLinkView } from '@/domain/environment-link'
import { useLive } from '@/domain/live-context'
import { Button } from '@/ui/button'
import { Popover, PopoverContent, PopoverTrigger } from '@/ui/popover'

const noDevice = '연결된 실행 환경이 없습니다.'

/** 연결된 PC에서 새 실행을 막는 원인과 그 해결 링크다. */
function Blocked({ view }: { view: EnvironmentView }) {
  const issue = isolationIssue(view)
  if (!issue && (view.connection !== 'connected' || view.tcExecution.state !== 'blocked')) return null
  const { text, link } = issue
    ? { text: `새로 실행할 수 없습니다. ${issue.message}`, link: issue.link }
    : runVerdict(view)
  return (
    <p className="text-sm leading-5">
      {text} {link && <EnvironmentLinkView link={link} />}
    </p>
  )
}

function Status({ view, work }: { view: EnvironmentView; work: Workload | undefined }) {
  return (
    <>
      <p className="text-sm leading-5 [overflow-wrap:anywhere]">
        {view.deviceName ?? unknownValue} · {runState(view).label}
      </p>
      {view.connection !== 'none' && (
        <p className="text-muted-foreground text-xs leading-4">마지막 확인 {lastSeenLabel(view)}</p>
      )}
      <Blocked view={view} />
      {!!work?.reserved && (
        <p className="text-muted-foreground text-xs leading-4">예약 {work.reserved}건 · 실행 시작 대기</p>
      )}
    </>
  )
}

/** 기기가 바뀌면 이전 PC의 목록과 페이지 키를 지운다. */
function useDropListOnNewDevice(userId: string, generation: number | undefined) {
  const client = useQueryClient()
  const seen = useRef(generation)
  useEffect(() => {
    if (generation === undefined) return
    if (seen.current !== undefined && seen.current !== generation) {
      cancelWorkloadReads(client, userId)
      void client.resetQueries({ queryKey: workloadKey(userId, 'jobs'), exact: true })
    }
    seen.current = generation
  }, [client, userId, generation])
}

/**
 * 상태 이름이 바뀔 때만 읽는다. 처음 읽어 온 상태는 읽지 않고, 끊김은 띠가 알리므로 돌아왔을 때의 상태만 읽는다.
 * `name`은 아직 읽는 중이면 undefined, 서버에 닿지 않으면 null이다.
 */
function useStateAnnouncement(name: string | null | undefined) {
  const [heard, setHeard] = useState<{ name: string | null | undefined; spoken: string }>({
    name: undefined,
    spoken: '',
  })
  if (name !== undefined && name !== heard.name) {
    setHeard({ name, spoken: heard.name === undefined ? '' : (name ?? '') })
  }
  return heard.spoken
}

export function EnvironmentChip() {
  const { view, pending, disconnected } = useEnvironment()
  const loading = pending && !disconnected
  const spoken = useStateAnnouncement(
    disconnected ? null : loading ? undefined : view ? runState(view).label : unknownValue,
  )
  return (
    <>
      {/* 읽는 영역은 내용이 바뀌기 전부터 있어야 하므로 칩이 없을 때도 둔다. */}
      <span aria-live="polite" className="sr-only">
        {spoken}
      </span>
      {!loading && <Chip />}
    </>
  )
}

function Chip() {
  const { userId, view, disconnected, reconnecting } = useEnvironment()
  const live = useLive()
  const { ready } = useSyncExternalStore(live.subscribe, live.state)
  const [open, setOpen] = useState(false)
  const title = useId()
  // 연결한 PC가 없으면 펼쳐 보일 것이 없으므로 칩이 실행 환경 화면을 연다.
  const none = !disconnected && view?.connection === 'none'
  if (none && open) setOpen(false)
  // 펼친 동안에는 목록이 합계까지 읽는다.
  const { data: work } = useQuery({ ...workloadSummaryQuery(userId), enabled: ready && !open })
  useDropListOnNewDevice(userId, view?.generation)
  const client = useQueryClient()
  useEffect(() => {
    if (!open) return
    // 닫으면 목록을 읽던 요청을 취소한다.
    return () => cancelWorkloadReads(client, userId)
  }, [client, userId, open])
  const content = chipContent(view, { disconnected, reconnecting }, work)
  // 서버가 끊겨 팝오버의 줄을 감추면 초점을 팝오버에 둔다.
  const popover = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const active = document.activeElement
    if (active === document.body || active?.closest('[hidden]')) popover.current?.focus()
  }, [disconnected])
  const known = !!view && !disconnected
  const inside = (
    <>
      <span aria-hidden="true" className={cn('size-2 shrink-0 rounded-full', toneDotClass[content.tone])} />
      {/* 640px 이하에서는 짧게 보이고 전체 문구는 낭독 이름에 둔다. */}
      <span aria-hidden="true" className="max-[641px]:hidden">
        {content.long}
      </span>
      <span aria-hidden="true" className="hidden max-[641px]:inline">
        {content.short}
      </span>
    </>
  )
  const name = `실행 환경 · ${content.long}`

  // 화면을 옮기며 닫을 때는 초점을 칩으로 돌리지 않는다.
  const leaving = useRef(false)

  /** 팝오버의 링크를 따라가면 닫는다. 새 탭으로 여는 누름은 그대로 둔다. */
  function closeOnLink(event: MouseEvent) {
    if (event.metaKey || event.ctrlKey || event.shiftKey) return
    if (!(event.target as Element).closest('a')) return
    leaving.current = true
    setOpen(false)
  }

  return (
    <>
      {none ? (
        <Button asChild variant="outline" size="sm" className="text-foreground no-underline hover:no-underline">
          <Link to="/environment" aria-label={name} title={noDevice}>
            {inside}
          </Link>
        </Button>
      ) : (
        <Popover open={open} onOpenChange={setOpen}>
          <PopoverTrigger asChild>
            <Button variant="outline" size="sm" aria-label={name}>
              {inside}
            </Button>
          </PopoverTrigger>
          <PopoverContent
            ref={popover}
            align="end"
            sideOffset={8}
            collisionPadding={8}
            aria-labelledby={title}
            className="flex max-h-[min(570px,75dvh,var(--radix-popover-content-available-height))] w-[340px] max-w-[calc(100vw-24px)] flex-col p-0"
            onClick={closeOnLink}
            onCloseAutoFocus={(event) => {
              if (leaving.current) event.preventDefault()
              leaving.current = false
            }}
          >
            <div className="flex min-h-0 flex-col gap-3 overflow-y-auto p-4">
              <h2 id={title} className="text-sm leading-5 font-semibold">
                내 PC 작업
              </h2>
              {known ? <Status view={view} work={work} /> : <p className="text-sm leading-5">{content.long}</p>}
              {/* 끊긴 동안에도 펼친 상태와 불러온 페이지를 두고, 다시 연결하며 함께 읽는다. */}
              <div hidden={!known}>
                <WorkloadJobs userId={userId} />
              </div>
            </div>
            {/* 목록을 스크롤해도 아래에 남는다. */}
            <div className="shrink-0 border-t p-2">
              <Button asChild variant="outline" className="text-foreground w-full no-underline hover:no-underline">
                <Link to="/environment">실행 환경 자세히 보기</Link>
              </Button>
            </div>
          </PopoverContent>
        </Popover>
      )}
    </>
  )
}
