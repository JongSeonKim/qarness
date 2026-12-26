// 시작 체크리스트를 마친 뒤의 홈이다. 카드 셋을 한 번의 읽기로 채운다.
import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { TriangleAlert } from 'lucide-react'
import { type ReactNode, useId, useRef } from 'react'

import { homeView } from '@/api/rounds'
import type { InboxSummary, Kind, ProjectView, RoundView } from '@/api/schema.gen'
import { useAccessBlocked } from '@/domain/access-blocked'
import { verdictLabels } from '@/domain/attempt-state'
import { useEnvironment } from '@/domain/environment-context'
import { useListFocus } from '@/domain/list-focus'
import { useFollowProject } from '@/domain/live-context'
import { PreviousPcNotice } from '@/domain/previous-pc-notice'
import { Button } from '@/ui/button'
import { formatDateTime, formatLongDate } from '@/ui/date-time'
import { EmptyNotice } from '@/ui/empty-notice'
import { RetryError } from '@/ui/retry-error'

import { countLine, nonZero, noVerdictLabel, progressItems, verdictItems } from './round-counts'
import { roundTitle } from './round-title'
import { Refusal, type Scope } from './screen'
import { useLockFocus } from './use-lock-focus'

/** 미리보기 한 줄에 적는 종류의 이름이다. 적는 순서이기도 하다. */
const kindLabels: [Kind, string][] = [
  ['execution_failed', '판정 없이 끝난 실행'],
  ['wait_stalled', 'PC 연결 대기'],
]

const readFailure = '불러오지 못했습니다.'

const verdictColors: Record<string, string> = {
  [verdictLabels.PASS]: 'bg-(--success-dot)',
  [verdictLabels.FAIL]: 'bg-(--danger-dot)',
  [verdictLabels.BLOCKED]: 'bg-(--neutral-dot)',
  [verdictLabels.INCONCLUSIVE]: 'bg-(--inconclusive-dot)',
  [noVerdictLabel]: 'bg-[repeating-linear-gradient(135deg,var(--neutral-dot)_0_2px,transparent_2px_4px)]',
}

const cardClass = 'bg-card min-w-0 rounded-[14px] border p-4'

function ActionCard({ inbox }: { inbox: InboxSummary }) {
  const id = useId()
  const counts = kindLabels.flatMap(([kind, label]) => {
    const count = inbox.preview.filter((item) => item.kind === kind).length
    return count ? [`${label} ${count}건`] : []
  })
  // 미리보기는 3건까지라, 더 있으면 종류별 건수가 전체가 아니다.
  if (inbox.actionRequiredCount > 3) counts.unshift('최근 3건')
  return (
    <section aria-labelledby={id} className={`${cardClass} flex flex-wrap items-center justify-between gap-3`}>
      <div className="min-w-0">
        <h2 id={id} className="text-lg font-semibold">
          내 처리할 일 {inbox.actionRequiredCount}건
        </h2>
        {counts.length > 0 && <p className="text-muted-foreground text-xs leading-4">{counts.join(' · ')}</p>}
      </div>
      <Button asChild variant="outline">
        <Link to="/inbox">받은 일 열기</Link>
      </Button>
    </section>
  )
}

type RoundLinkFocus = Pick<ReturnType<typeof useListFocus>, 'linkRefs' | 'rememberClicked'>

function RoundItem({
  row,
  project,
  card,
  focus,
  children,
}: {
  row: RoundView
  project: ProjectView
  card: 'open' | 'recent'
  focus: RoundLinkFocus
  children: ReactNode
}) {
  // 같은 회차가 두 카드에 있어도 실제로 누른 링크로 돌아간다.
  const id = `${card}:${row.roundId}`
  return (
    <li className="flex flex-col gap-1.5 py-2.5 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-baseline justify-between gap-x-2">
        <Link
          className="min-w-0 font-semibold"
          to="/rounds/$no"
          params={{ no: String(row.roundNo) }}
          search={{ project: project.key }}
          state={{ roundId: row.roundId }}
          ref={(link) => {
            if (link) focus.linkRefs.current.set(id, link)
            else focus.linkRefs.current.delete(id)
          }}
          onClick={() => focus.rememberClicked(id)}
        >
          {roundTitle(row)}
        </Link>
        <time
          className="text-muted-foreground text-xs"
          dateTime={row.createdAt}
          title={formatDateTime(row.createdAt)}
          aria-label={formatDateTime(row.createdAt)}
        >
          {formatLongDate(row.createdAt)}
        </time>
      </div>
      {children}
    </li>
  )
}

function RoundCard({
  title,
  rows,
  action,
  children,
}: {
  title: string
  rows: RoundView[]
  action?: ReactNode
  children: ReactNode
}) {
  const id = useId()
  const heading = useRef<HTMLHeadingElement>(null)
  // 갱신으로 초점을 둔 링크가 사라지면 그 카드의 제목으로 옮긴다.
  const keepFocus = useLockFocus(`${rows.map((row) => row.roundId).join()}/${Boolean(action)}`, heading)
  return (
    <section aria-labelledby={id} className={`${cardClass} flex flex-col gap-3`} {...keepFocus}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id={id} ref={heading} tabIndex={-1} className="text-base font-semibold">
          {title}
        </h2>
        {action}
      </div>
      {children}
    </section>
  )
}

function OpenRounds({
  rows,
  total,
  project,
  focus,
}: {
  rows: RoundView[]
  total: number
  project: ProjectView
  focus: RoundLinkFocus
}) {
  return (
    <RoundCard
      title="진행 중인 회차"
      rows={rows}
      action={
        total > 2 && (
          <Link className="text-xs" to="/rounds" search={{ project: project.key, filter: 'in_progress' }}>
            진행 중 {total}개 · 목록 열기
          </Link>
        )
      }
    >
      {rows.length === 0 ? (
        <p className="text-muted-foreground">진행 중인 회차가 없습니다.</p>
      ) : (
        <ul className="divide-border divide-y">
          {rows.map((row) => {
            const work = countLine(progressItems(row.summary))
            return (
              <RoundItem key={row.roundId} row={row} project={project} card="open" focus={focus}>
                <p>
                  TC {row.tcCount}개 중 {row.summary.ended}개 끝남
                </p>
                <progress
                  className="accent-foreground h-2 w-full"
                  value={row.summary.ended}
                  // 0은 최댓값이 될 수 없다.
                  max={row.tcCount || 1}
                  aria-label={`${roundTitle(row)} 끝난 TC`}
                />
                {work && <p className="text-muted-foreground text-xs leading-4">{work}</p>}
              </RoundItem>
            )
          })}
        </ul>
      )}
    </RoundCard>
  )
}

function RecentRounds({ rows, project, focus }: { rows: RoundView[]; project: ProjectView; focus: RoundLinkFocus }) {
  return (
    <RoundCard title="최근 3회차" rows={rows}>
      {rows.length === 0 ? (
        <p className="text-muted-foreground">아직 회차가 없습니다.</p>
      ) : (
        <ul className="divide-border divide-y">
          {rows.map((row) => {
            const counts = nonZero(verdictItems(row.summary))
            return (
              <RoundItem key={row.roundId} row={row} project={project} card="recent" focus={focus}>
                <div className="bg-muted flex h-2 gap-px overflow-hidden rounded-[3px]" aria-hidden="true">
                  {counts.map(([label, count]) => (
                    <span key={label} className={`basis-0 ${verdictColors[label]}`} style={{ flexGrow: count }} />
                  ))}
                </div>
                {counts.length === 0 ? (
                  <p className="text-xs leading-4">아직 판정이 없습니다.</p>
                ) : (
                  <p className="flex flex-wrap gap-x-2 gap-y-1 text-xs leading-4">
                    {counts.map(([label, count]) => (
                      <span key={label}>
                        {label} <strong>{count}</strong>
                      </span>
                    ))}
                  </p>
                )}
              </RoundItem>
            )
          })}
        </ul>
      )}
    </RoundCard>
  )
}

export function HomeDashboard({ user, project }: Scope) {
  const config = homeView(user, project.id)
  const query = useQuery(config)
  const { blocked, refusal } = useAccessBlocked(config.queryKey, query)
  const { disconnected } = useEnvironment()
  useFollowProject(blocked ? null : project.id, query.data, query.isFetchedAfterMount)
  const title = useRef<HTMLHeadingElement>(null)
  const view = blocked ? undefined : query.data
  const focus = useListFocus(view, query.isSuccess && !query.isFetching, true)
  // 서버는 회차 번호가 큰 것부터, 최근 회차와 진행 중인 회차를 함께 보낸다.
  const rows = view?.rounds ?? []
  return (
    <section className="stack @container">
      <h1 ref={title} tabIndex={-1}>
        홈
      </h1>
      <PreviousPcNotice userId={user} title={title} />
      {blocked ? (
        <Refusal error={refusal} focusable />
      ) : query.isError && !view ? (
        <EmptyNotice
          icon={TriangleAlert}
          title={readFailure}
          role="alert"
          titleClassName="text-red-700"
          action={
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                title.current?.focus()
                void query.refetch()
              }}
            >
              다시 시도
            </Button>
          }
        />
      ) : (
        !view && <p role="status">불러오는 중</p>
      )}
      {view && (
        <>
          {query.isError && !disconnected && (
            <RetryError
              message={readFailure}
              busy={query.isFetching}
              onRetry={() => void query.refetch({ cancelRefetch: false })}
              restoreFocusWithin="section"
            />
          )}
          {view.inbox && <ActionCard inbox={view.inbox} />}
          <div className="grid gap-3 @min-[821px]:grid-cols-[minmax(0,1.18fr)_minmax(0,1fr)] @min-[821px]:items-start">
            <OpenRounds
              rows={rows.filter((row) => row.phase === 'in_progress').slice(0, 2)}
              total={view.openRoundCount ?? 0}
              focus={focus}
              project={project}
            />
            <RecentRounds rows={rows.slice(0, 3)} project={project} focus={focus} />
          </div>
        </>
      )}
    </section>
  )
}
