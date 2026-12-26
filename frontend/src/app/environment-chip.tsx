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

// 기기가 바뀌면 이전 PC의 페이지 키로 목록을 이어 읽을 수 없다.
function useDropListOnNewDevice(userId: string, generation: number | undefined) {
  const client = useQueryClient()
  const seen = useRef(generation)
  useEffect(() => {
    if (generation === undefined) return
    if (seen.current !== undefined && seen.current !== generation) {
      void client.resetQueries({ queryKey: workloadKey(userId, 'jobs'), exact: true })
    }
    seen.current = generation
  }, [client, userId, generation])
}

// 끊김(null)은 띠에서 알린다. 첫 조회 중(undefined)과 구별해야 복구된 상태를 읽어 준다.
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
  const none = !disconnected && view?.connection === 'none'
  if (none && open) setOpen(false)
  const { data: work } = useQuery({ ...workloadSummaryQuery(userId), enabled: ready && !open })
  useDropListOnNewDevice(userId, view?.generation)
  const client = useQueryClient()
  useEffect(() => {
    if (!open) return
    return () => cancelWorkloadReads(client, userId)
  }, [client, userId, open])
  const content = chipContent(view, { disconnected, reconnecting }, work)
  // 줄을 숨기면 초점이 본문으로 빠지거나 숨은 줄에 남을 수 있다.
  const popover = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const active = document.activeElement
    if (active === document.body || active?.closest('[hidden]')) popover.current?.focus()
  }, [disconnected])
  const known = !!view && !disconnected
  const inside = (
    <>
      <span aria-hidden="true" className={cn('size-2 shrink-0 rounded-full', toneDotClass[content.tone])} />
      <span aria-hidden="true" className="max-[641px]:hidden">
        {content.long}
      </span>
      <span aria-hidden="true" className="hidden max-[641px]:inline">
        {content.short}
      </span>
    </>
  )
  const name = `실행 환경 · ${content.long}`

  // 이동할 화면이 받을 초점을 팝오버가 닫히며 빼앗지 않게 한다.
  const leaving = useRef(false)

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
              {/* 다시 연결할 때 펼쳐 둔 페이지까지 갱신할 수 있도록 목록을 유지한다. */}
              <div hidden={!known}>
                <WorkloadJobs userId={userId} />
              </div>
            </div>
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
