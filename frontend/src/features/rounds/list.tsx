import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ChevronDown, InboxIcon, Play } from 'lucide-react'
import { Fragment, useEffect, useLayoutEffect, useRef, useState } from 'react'

import { AccountError } from '@/api/accounts'
import { detail, roundList } from '@/api/rounds'
import type { RoundView } from '@/api/schema.gen'
import { useAccessBlocked } from '@/domain/access-blocked'
import { useEnvironment } from '@/domain/environment-context'
import { useListFocus } from '@/domain/list-focus'
import { useFollowProject } from '@/domain/live-context'
import { offlineButton } from '@/domain/offline-button'
import { noWrite } from '@/domain/round-messages'
import { Badge } from '@/ui/badge'
import { Button } from '@/ui/button'
import { formatDateTime, formatRelative } from '@/ui/date-time'
import { EmptyNotice } from '@/ui/empty-notice'
import { EmptyValue } from '@/ui/empty-value'
import { Input } from '@/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

import { RoundAction } from './action'
import { countLine, progressItems, verdictItems } from './round-counts'
import { RoundRuns } from './round-runs'
import { roundTitle } from './round-title'
import { Failure, Loading, RefreshFailure, Refusal, type Scope } from './screen'
import type { RoundFilter } from './search'
import { useLockFocus } from './use-lock-focus'

function Phase({ row }: { row: RoundView }) {
  if (row.phase === 'finalized') return <Badge variant="success">확정</Badge>
  if (row.phase === 'awaiting_review') return <Badge variant="neutral">실행 끝남</Badge>
  return (
    <span className="text-link inline-flex items-center gap-1 text-sm font-medium whitespace-nowrap">
      <Play className="size-4" aria-hidden="true" />
      진행 중
    </span>
  )
}
const filterLabels: Record<RoundFilter, string> = { in_progress: '진행 중', awaiting_review: '실행 끝남' }

/** 초점이 있는 행을 마지막으로 본 값이다. */
interface Held {
  /** 그 행을 본 검색과 필터다. */
  conditions: string
  row: RoundView
}

/**
 * 상태 필터에서 벗어난 행도 초점이 있으면 초점이 나갈 때까지 남긴다.
 * 필터한 응답에는 그 행이 없어, 남긴 동안에는 필터 없는 목록에서 새 값을 읽는다.
 */
function useHeldRow(
  user: string,
  project: string,
  q: string,
  filter: RoundFilter | undefined,
  rows: RoundView[] | undefined,
  readAt: number,
) {
  const conditions = `${filter}\n${q}`
  const [held, setHeld] = useState<Held | null>(null)
  /** 누르는 동안 행을 빼면 누른 자리가 밀려 누름을 잃는다. */
  const pressing = useRef(false)
  const gone =
    !!filter && !!rows && held?.conditions === conditions && !rows.some((row) => row.roundId === held.row.roundId)
  const all = useQuery({ ...roundList(user, project, q), enabled: gone })
  let shown = rows
  if (gone) {
    // 지금의 필터 응답보다 먼저 읽어 둔 값은 마지막으로 본 값보다 옛것일 수 있다.
    const read = all.dataUpdatedAt >= readAt ? all.data?.rounds : undefined
    const row = read?.find((item) => item.roundId === held.row.roundId) ?? held.row
    // 서버는 회차 번호가 큰 것부터 보낸다.
    shown = [...rows, row].sort((a, b) => b.roundNo - a.roundNo)
  }

  /** 초점이 실제로 있는 행만 지금 보이는 값으로 잡는다. */
  function keep() {
    if (pressing.current) return
    const id = document.activeElement?.getAttribute('data-round')
    const row = shown?.find((item) => item.roundId === id)
    if (row !== held?.row || (row && held?.conditions !== conditions)) setHeld(row ? { conditions, row } : null)
  }
  const latest = useRef(keep)
  // 초점이 있는 행은 `blur` 없이도 화면에서 사라지므로 그릴 때마다 확인한다.
  useLayoutEffect(() => {
    latest.current = keep
    // 그린 뒤의 DOM 초점을 읽어 맞추며, 값이 같으면 다시 그리지 않는다.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    keep()
  })
  const release = useRef<() => void>(undefined)
  useEffect(() => () => release.current?.(), [])

  return {
    shown,
    events: {
      onFocus: keep,
      onBlur: keep,
      onPointerDown: () => {
        pressing.current = true
        release.current?.()
        const events = ['pointerup', 'pointercancel']
        const up = () => {
          release.current?.()
          // 누름의 `click`까지 지난 뒤에 정한다.
          window.setTimeout(() => {
            pressing.current = false
            latest.current()
          })
        }
        release.current = () => events.forEach((name) => window.removeEventListener(name, up))
        events.forEach((name) => window.addEventListener(name, up))
      },
    },
  }
}

export function RoundList({
  user,
  project,
  q,
  filter,
  change,
}: Scope & { q: string; filter?: RoundFilter; change: (next: { q: string; filter?: RoundFilter }) => void }) {
  const [text, setText] = useState(q)
  const composing = useRef(false)
  const [previous, setPrevious] = useState(q)
  if (previous !== q) {
    setPrevious(q)
    setText(q)
  }
  const config = roundList(user, project.id, q, filter)
  const query = useQuery(config)
  const { blocked, refusal } = useAccessBlocked(config.queryKey, query)
  useFollowProject(blocked ? null : project.id, query.data, query.isFetchedAfterMount)
  const { linkRefs, searchInputRef, rememberClicked } = useListFocus(query.data, query.isSuccess && !query.isFetching)
  const held = useHeldRow(user, project.id, q, filter, query.data?.rounds, query.dataUpdatedAt)
  const search = { project: project.key, q: q || undefined, filter }
  const { disconnected } = useEnvironment()
  if (blocked) return <Refusal error={refusal} focusable />
  const rows = held.shown
  return (
    <>
      <div className="flex items-center justify-between gap-3">
        <h1>회차</h1>
        {query.data?.canWriteRounds ? (
          <Button asChild {...(disconnected ? offlineButton() : undefined)}>
            <Link to="/rounds/new" search={search}>
              새 회차
            </Link>
          </Button>
        ) : (
          <Button disabled aria-describedby="write-info">
            새 회차
          </Button>
        )}
      </div>
      {query.data?.canWriteRounds === false && <p id="write-info">{noWrite}</p>}
      <div className="flex flex-wrap items-center gap-2">
        <Input
          ref={searchInputRef}
          type="search"
          className="max-w-sm"
          placeholder="회차 이름 또는 번호"
          aria-label="회차 이름 또는 번호"
          value={text}
          onCompositionStart={() => {
            composing.current = true
          }}
          onCompositionEnd={(event) => {
            composing.current = false
            change({ q: event.currentTarget.value, filter })
          }}
          onChange={(event) => {
            setText(event.target.value)
            if (!composing.current) change({ q: event.target.value, filter })
          }}
        />
        <Select
          value={filter ?? 'all'}
          onValueChange={(value) => change({ q, filter: value === 'all' ? undefined : (value as RoundFilter) })}
        >
          <SelectTrigger aria-label="회차 상태" className="w-32">
            <SelectValue />
          </SelectTrigger>
          <SelectContent aria-label="회차 상태">
            <SelectItem value="all">전체</SelectItem>
            {Object.entries(filterLabels).map(([value, label]) => (
              <SelectItem key={value} value={value}>
                {label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      {query.isError &&
        (!query.data ? (
          <Failure area="list" retry={() => void query.refetch()} />
        ) : (
          !disconnected && (
            <RefreshFailure
              area="list"
              busy={query.isFetching}
              retry={() => void query.refetch({ cancelRefetch: false })}
            />
          )
        ))}
      {!rows ? (
        !query.isError && <Loading area="list" />
      ) : !rows.length ? (
        filter ? (
          <EmptyNotice icon={InboxIcon} title="조건에 맞는 회차가 없습니다." />
        ) : q.trim() ? (
          <EmptyNotice
            icon={InboxIcon}
            title="검색 결과가 없습니다"
            action={
              <Button
                variant="outline"
                onClick={() => {
                  change({ q: '' })
                  searchInputRef.current?.focus()
                }}
              >
                검색어 지우기
              </Button>
            }
          />
        ) : (
          <EmptyNotice
            icon={InboxIcon}
            title="회차가 없습니다."
            description="새 회차를 만들고 테스트할 대상과 버전을 정하세요."
          />
        )
      ) : (
        <div className="bg-card min-w-0 overflow-hidden rounded-[14px] border" {...held.events}>
          <Table aria-label="회차 목록" className="min-w-[760px] table-fixed">
            <TableHeader>
              <TableRow>
                <TableHead>회차</TableHead>
                <TableHead className="w-44">상태</TableHead>
                <TableHead className="w-44">결과</TableHead>
                <TableHead className="w-24">SUT 버전</TableHead>
                <TableHead className="w-14 text-center">TC</TableHead>
                <TableHead className="w-24">만든 날짜</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row) => {
                const progress = countLine(progressItems(row.summary))
                return (
                  <TableRow key={row.roundId}>
                    <TableCell className="whitespace-normal">
                      <Link
                        aria-label={roundTitle(row)}
                        className="inline-flex flex-wrap items-baseline gap-x-2 font-medium"
                        to="/rounds/$no"
                        params={{ no: String(row.roundNo) }}
                        search={search}
                        state={{ roundId: row.roundId }}
                        data-round={row.roundId}
                        ref={(link) => {
                          if (link) linkRefs.current.set(row.roundId, link)
                          else linkRefs.current.delete(row.roundId)
                        }}
                        onClick={() => rememberClicked(row.roundId)}
                      >
                        <span className="font-mono">{row.roundNo}회차</span>
                        {row.name && <span className="text-foreground">{row.name}</span>}
                      </Link>
                    </TableCell>
                    <TableCell className="whitespace-normal">
                      <Phase row={row} />
                      {progress && <p className="text-muted-foreground text-xs leading-4">{progress}</p>}
                    </TableCell>
                    <TableCell className="text-xs whitespace-normal">
                      {row.summary.ended ? countLine(verdictItems(row.summary)) : <EmptyValue />}
                    </TableCell>
                    <TableCell className="whitespace-normal">{row.sutVersion}</TableCell>
                    <TableCell className="text-center">{row.tcCount}</TableCell>
                    <TableCell>
                      <time
                        title={formatDateTime(row.createdAt)}
                        aria-label={formatDateTime(row.createdAt)}
                        dateTime={row.createdAt}
                      >
                        {formatRelative(row.createdAt)}
                      </time>
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        </div>
      )}
    </>
  )
}

export function RoundDetail({ user, project, no, id, run }: Scope & { no: string; id?: string; run?: boolean }) {
  const config = detail(user, project.id, no, id)
  const query = useQuery(config)
  const { blocked, refusal: refused } = useAccessBlocked(config.queryKey, query)
  const { disconnected } = useEnvironment()
  useFollowProject(blocked ? null : project.id, query.data, query.isFetchedAfterMount)
  const [frozenId, setFrozenId] = useState<string>()
  const row = blocked ? undefined : query.data
  const refusal = useRef<HTMLDivElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const lockFocus = useLockFocus(`${row?.phase}/${row?.canWriteRounds}`, heading)
  // 실행 상세의 주소로 바로 열었으면 초점은 상세 제목이 받는다.
  const [openedRun] = useState(run)
  useEffect(() => {
    if (row?.roundId && !openedRun) heading.current?.focus()
    if (blocked && document.activeElement === document.body) refusal.current?.focus()
  }, [blocked, openedRun, row?.roundId])
  const missing = refused instanceof AccountError && refused.code === 'NOT_FOUND'
  const message = blocked ? (
    <div
      tabIndex={-1}
      ref={refusal}
      className={`outline-none focus-visible:outline-none ${missing ? 'flex flex-1 flex-col' : ''}`}
    >
      <Refusal error={refused} />
    </div>
  ) : !row ? (
    query.isError ? (
      <Failure area="detail" retry={() => void query.refetch()} />
    ) : (
      <Loading area="detail" />
    )
  ) : null
  return (
    <>
      {message && <div className={`stack px-6 py-6 ${missing ? 'flex-1' : ''}`}>{message}</div>}
      {row && (
        <RoundRuns
          key={row.roundId}
          row={row}
          user={user}
          project={project}
          config={config}
          roundHeading={heading}
          refresh={query.refetch}
          head={
            <>
              <div>
                <Phase row={row} />
              </div>
              <h1
                className="min-w-0 text-xl leading-7 outline-none focus-visible:outline-none"
                tabIndex={-1}
                ref={heading}
              >
                {row.name ?? `${row.roundNo}회차`}
              </h1>
              <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1" {...lockFocus}>
                <p className="min-w-0 text-xs leading-4">
                  <strong>담당자</strong> {row.assignees.map((a) => a.email).join(', ')}
                </p>
                <RoundAction
                  key={row.roundId + 'team'}
                  row={row}
                  user={user}
                  project={project}
                  kind="team"
                  frozen={frozenId === row.roundId}
                  freeze={() => setFrozenId(row.roundId)}
                  refresh={query.refetch}
                />
              </div>
              {row.assigneeReplacement && (
                <p role="status" className="text-sm">
                  {row.assigneeReplacement === 'account_disabled'
                    ? '기존 담당자 계정이 비활성화되어'
                    : '기존 담당자의 접근 권한이 회수되어'}{' '}
                  {row.assignees[0]?.email}님이 담당자로 자동 지정됐습니다.
                </p>
              )}
              <details className="group text-muted-foreground text-xs leading-4">
                <summary className="flex w-fit cursor-pointer list-none items-center gap-1 [&::-webkit-details-marker]:hidden">
                  <ChevronDown className="size-3.5 -rotate-90 group-open:rotate-0" aria-hidden="true" />
                  회차 정보 · SUT 주소
                </summary>
                <dl className="[&_dd]:text-foreground mt-1 grid max-w-2xl grid-cols-[minmax(82px,max-content)_minmax(0,1fr)] gap-x-3 gap-y-1.5">
                  <dt>SUT 버전</dt>
                  <dd>{row.sutVersion}</dd>
                  <dt>TC</dt>
                  <dd>{row.tcCount}개</dd>
                  <dt>생성자</dt>
                  <dd>{row.createdByEmail}</dd>
                  {Object.entries(row.sutUrls).map(([name, url]) => (
                    <Fragment key={name}>
                      <dt>{name}</dt>
                      <dd className="font-mono">{url}</dd>
                    </Fragment>
                  ))}
                </dl>
              </details>
              {query.isError && !disconnected && (
                <RefreshFailure
                  area="detail"
                  busy={query.isFetching}
                  retry={() => void query.refetch({ cancelRefetch: false })}
                />
              )}
            </>
          }
          add={
            <RoundAction
              key={row.roundId + 'cases'}
              row={row}
              user={user}
              project={project}
              kind="cases"
              frozen={frozenId === row.roundId}
              freeze={() => setFrozenId(row.roundId)}
              refresh={query.refetch}
            />
          }
        />
      )}
    </>
  )
}
