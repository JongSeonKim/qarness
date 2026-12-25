// 상단 칩 팝오버의 내 작업 목록이다. 모든 프로젝트의 진행 중인 작업과 대기 중인 작업을 보인다.
import { CancelledError, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { cn } from 'cn'
import { ChevronRight } from 'lucide-react'
import { useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'

import type { Attempt, WorkloadPhase } from '@/api/schema.gen'
import { type ListedJob, readNextWorkloadPage, workloadKey, type WorkloadList, workloadListQuery } from '@/api/workload'
import { useProject } from '@/app/project-context'
import { providerLabels } from '@/domain/environment'
import { useEnvironment } from '@/domain/environment-context'
import { useLive } from '@/domain/live-context'
import { checkPcLabel, shortWait, stateLabels } from '@/features/rounds/attempt-rules'
import { Button } from '@/ui/button'

/** 묶음마다 접었을 때 보이는 줄 수다. */
const shownFirst = 3

type State = ListedJob['state']

const groups: { state: State; title: string }[] = [
  { state: 'running', title: '진행 중' },
  { state: 'waiting', title: '대기 중' },
]

// 실행 상세의 상태 이름을 그대로 쓴다. 중단을 요청하지 않은 실행의 파일 정리는 아직 「실행 중」이다.
const phaseLabels: Partial<Record<WorkloadPhase, string>> = {
  starting: stateLabels.starting,
  executing: stateLabels.running,
  stopping: stateLabels.stop_terminating,
  finishing: stateLabels.running,
  exit_unconfirmed: checkPcLabel,
}

function statusLabel(job: ListedJob) {
  if (job.state === 'running') return phaseLabels[job.phase]
  const waitReason = job.waitReason as Attempt['waitReason']
  const wait = shortWait({ waitReason, waitProvider: job.waitProvider })?.text
  // 슬롯 대기는 어느 한도가 찼는지까지 적는다. 알 수 없으면 「대기 중」 묶음의 이름으로 충분하다.
  if (!job.slotWait) return wait
  const { provider, scope } = job.slotWait
  const limit = `${providerLabels[provider]} 동시 실행 한도 도달`
  return { pc: wait, provider: limit, both: `${wait} · ${limit}`, unknown: undefined }[scope]
}

/** 경과 시간만 1초마다 다시 그린다. `stopped`면 마지막으로 보인 값에서 멈춘다. */
function Elapsed({ job, stopped }: { job: ListedJob; stopped: boolean }) {
  // 종료를 확인하지 못한 실행은 읽은 때의 값에 머문다.
  const unconfirmed = job.phase === 'exit_unconfirmed'
  const running = !stopped && !unconfirmed
  const [now, setNow] = useState(() => (running ? performance.now() : job.readAt))
  useEffect(() => {
    if (!running) return
    const tick = () => setNow(performance.now())
    const first = setTimeout(tick)
    const timer = setInterval(tick, 1_000)
    return () => {
      clearTimeout(first)
      clearInterval(timer)
    }
  }, [running])
  const seconds = Math.floor(((unconfirmed ? job.readAt : Math.max(now, job.readAt)) - job.startedAt) / 1_000)
  return (
    <span className="tabular-nums">{seconds < 60 ? `${seconds}초 경과` : `${Math.floor(seconds / 60)}분 경과`}</span>
  )
}

function subscribeVisibility(listener: () => void) {
  document.addEventListener('visibilitychange', listener)
  return () => document.removeEventListener('visibilitychange', listener)
}

const tabHidden = () => document.visibilityState === 'hidden'

function JobRow({ job, stopped }: { job: ListedJob; stopped: boolean }) {
  const { project, projects } = useProject()
  const about = useId()
  const key = projects?.find((item) => item.id === job.projectId)?.key
  const title = `${job.tcKey} · ${job.tcName}`
  const text = [job.projectId !== project?.id && job.projectName, `${job.roundNo}회차`, statusLabel(job)]
    .filter(Boolean)
    .join(' · ')
  return (
    <li className="[overflow-wrap:anywhere]">
      {key ? (
        <Link
          to="/rounds/$no/runs/$tc/$attempt"
          params={{ no: String(job.roundNo), tc: job.tcKey, attempt: String(job.attemptNo) }}
          search={{ project: key }}
          state={{ roundId: job.roundId }}
          data-workload-row={job.jobId}
          aria-describedby={about}
          className="text-link text-sm leading-5 underline underline-offset-4"
        >
          {title}
        </Link>
      ) : (
        <span className="text-sm leading-5">{title}</span>
      )}
      <p id={about} className="text-muted-foreground text-xs leading-4">
        {text}
        {job.state === 'running' && (
          <>
            {' · '}
            <Elapsed job={job} stopped={stopped} />
          </>
        )}
      </p>
    </li>
  )
}

function Group({
  title,
  state,
  jobs,
  total,
  open,
  toggle,
  stopped,
}: {
  title: string
  state: State
  jobs: ListedJob[]
  total: number
  open: boolean
  toggle: () => void
  stopped: boolean
}) {
  const heading = useId()
  const row = (job: ListedJob) => <JobRow key={job.jobId} job={job} stopped={stopped} />
  return (
    <section aria-labelledby={heading} className="flex flex-col gap-2">
      <h3 id={heading} className="text-xs leading-4 font-semibold">
        {title}
      </h3>
      {/* 다시 읽어 줄이 접힌 자리를 넘나들어도 같은 줄로 남게 한 목록에 둔다. */}
      <ul className="flex flex-col gap-2">
        {jobs.slice(0, shownFirst).map(row)}
        {/* 받은 줄이 이미 다 보이면 펼칠 것이 없다. 남은 작업은 다음 페이지로 읽는다. */}
        {jobs.length > shownFirst && (
          <li key="toggle">
            <button
              type="button"
              aria-expanded={open}
              data-workload-row={`toggle-${state}`}
              className="focus-visible:ring-ring flex min-h-7 items-center gap-1 rounded-md text-sm leading-5 outline-none focus-visible:ring-2"
              onClick={toggle}
            >
              <ChevronRight aria-hidden="true" className={cn('size-3.5 shrink-0', open && 'rotate-90')} />
              {open ? '접기' : `${total - shownFirst}건 더 보기`}
            </button>
          </li>
        )}
        {open && jobs.slice(shownFirst).map(row)}
      </ul>
    </section>
  )
}

/** 이미 받은 줄은 두고 다음 페이지를 이어 읽는 버튼이다. */
function NextPage({ failed, loading, read }: { failed: boolean; loading: boolean; read: () => void }) {
  return (
    <div className="flex flex-col items-start gap-2">
      {failed && <p className="text-sm leading-5">다음 작업을 불러오지 못했습니다.</p>}
      <Button variant="outline" size="sm" data-workload-row="next" aria-disabled={loading || undefined} onClick={read}>
        {failed ? '다시 시도' : '다음 작업 보기'}
      </Button>
    </div>
  )
}

/**
 * 목록을 다시 읽어도 초점을 둔 줄에 남긴다. 그 작업이 사라지면 같은 자리의 가까운 줄로 옮긴다.
 * `focusWhenShown`으로 받은 작업은 줄이 나타나는 대로 초점을 옮긴다.
 */
function useRowFocus() {
  const area = useRef<HTMLDivElement>(null)
  const held = useRef<{ key: string; index: number; element: HTMLElement } | null>(null)
  const wanted = useRef<string | null>(null)
  const rows = () => [...(area.current?.querySelectorAll<HTMLElement>('[data-workload-row]') ?? [])]

  useLayoutEffect(() => {
    const target = rows().find((row) => row.dataset.workloadRow === wanted.current)
    if (target) {
      wanted.current = null
      target.focus()
    }
    const last = held.current
    if (!last) return
    if (last.element.isConnected && document.activeElement === last.element) {
      last.index = rows().indexOf(last.element)
      return
    }
    // 사용자가 다른 곳에 둔 초점은 가져오지 않는다.
    if (document.activeElement && document.activeElement !== document.body) return
    const all = rows()
    const next = all.find((row) => row.dataset.workloadRow === last.key) ?? all[Math.min(last.index, all.length - 1)]
    const popover = area.current?.closest<HTMLElement>('[data-slot="popover-content"]')
    if (!next) held.current = null
    ;(next ?? popover)?.focus({ preventScroll: true })
  })

  function keepFocus(event: { target: EventTarget }) {
    const element = (event.target as HTMLElement).closest<HTMLElement>('[data-workload-row]')
    held.current = element && { key: element.dataset.workloadRow!, index: rows().indexOf(element), element }
  }

  function focusWhenShown(key: string) {
    wanted.current = key
  }

  return { areaRef: area, keepFocus, focusWhenShown }
}

export function WorkloadJobs({ userId }: { userId: string }) {
  const client = useQueryClient()
  const live = useLive()
  const { ready } = useSyncExternalStore(live.subscribe, live.state)
  const query = useQuery({ ...workloadListQuery(userId), enabled: ready })
  const [open, setOpen] = useState<Partial<Record<State, boolean>>>({})
  const [loading, setLoading] = useState(false)
  // 다음 페이지를 읽지 못한 때의 목록이다. 목록이 새로 바뀌면 실패 안내를 지운다.
  const [failedOn, setFailedOn] = useState<WorkloadList>()
  const reading = useRef(false)
  const { areaRef, keepFocus, focusWhenShown } = useRowFocus()
  const list = query.data
  const { disconnected } = useEnvironment()
  const hidden = useSyncExternalStore(subscribeVisibility, tabHidden)
  // 숨은 탭, 끊긴 서버, 다시 읽지 못한 목록에서는 마지막 확인에 머문다.
  const stopped = hidden || disconnected || query.isError

  async function readNext() {
    if (reading.current) return
    reading.current = true
    setLoading(true)
    setFailedOn(undefined)
    try {
      const first = await readNextWorkloadPage(client, userId)
      if (first) {
        setOpen((current) => ({ ...current, [first.state]: true }))
        focusWhenShown(first.jobId)
      }
    } catch (error) {
      // 신호나 닫기로 취소한 것은 실패가 아니다.
      if (!(error instanceof CancelledError)) setFailedOn(client.getQueryData(workloadKey(userId, 'jobs')))
    } finally {
      reading.current = false
      setLoading(false)
    }
  }

  function body() {
    if (!list) {
      // 값이 없는 조회는 다시 읽는 동안 오류를 비우므로 실패한 횟수로 본다.
      if (!query.errorUpdateCount) return <p className="text-muted-foreground text-sm leading-5">불러오는 중</p>
      return (
        <div className="flex flex-col items-start gap-2">
          <p className="text-sm leading-5">작업 목록을 불러오지 못했습니다.</p>
          <Button
            variant="outline"
            size="sm"
            data-workload-row="retry"
            aria-disabled={query.isFetching || undefined}
            onClick={() => void query.refetch({ cancelRefetch: false })}
          >
            다시 시도
          </Button>
        </div>
      )
    }
    if (!list.running && !list.waiting) return <p className="text-muted-foreground text-sm leading-5">작업 없음</p>
    const shown = groups
      .map((group) => ({ ...group, jobs: list.items.filter((job) => job.state === group.state) }))
      .filter((group) => group.jobs.length > 0)
    return shown.map((group, index) => {
      const total = list[group.state]
      // 다음 페이지는 마지막 묶음을 펼친 끝에서 읽는다.
      const folded = group.jobs.length > shownFirst && !open[group.state]
      const more = !!list.nextPage && index === shown.length - 1 && !folded
      return (
        <div key={group.state} className="flex flex-col gap-2">
          <Group
            {...group}
            total={total}
            open={!!open[group.state]}
            toggle={() => setOpen((current) => ({ ...current, [group.state]: !current[group.state] }))}
            stopped={stopped}
          />
          {more && <NextPage failed={failedOn === list} loading={loading} read={() => void readNext()} />}
        </div>
      )
    })
  }

  return (
    <div ref={areaRef} className="flex flex-col gap-3" onFocus={keepFocus}>
      {body()}
    </div>
  )
}
