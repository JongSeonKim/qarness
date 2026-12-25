import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'

import { isAccessDenied } from '@/api/accounts'
import { caseHistory, shownRuns, showOlderRuns } from '@/api/rounds'
import type { Attempt, ProjectView, RunHistory } from '@/api/schema.gen'
import { useAccessBlocked } from '@/domain/access-blocked'
import { ActionLine, exitUnconfirmedText, StateMark, VerdictMark } from '@/domain/attempt-marks'
import { attemptState } from '@/domain/attempt-state'
import { providerLabels } from '@/domain/environment'
import { HighlightCell } from '@/domain/highlight'
import { useFollowProject } from '@/domain/live-context'
import { Button } from '@/ui/button'
import { formatDateTime, formatShortDateTime } from '@/ui/date-time'
import { SectionCard } from '@/ui/section-card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

import { RunReadFailure } from './run-read-failure'

type Item = RunHistory['items'][number]

const definitionLink = 'text-link underline underline-offset-4'

/** 누른 뒤 다른 곳으로 옮긴 초점은 그대로 둔다. */
function focusStayed(area: HTMLElement | null) {
  return document.activeElement === area || document.activeElement === document.body
}

/** 판정이 없으면 상태를 보인다. 중단을 요청한 뒤의 단계는 나누지 않는다. */
function Result({ attempt }: { attempt: Attempt }) {
  if (attempt.verdict) return <VerdictMark verdict={attempt.verdict} />
  const found = attemptState(attempt)
  const stopping = found.startsWith('stop_')
  return (
    <div className="flex flex-col items-start gap-1">
      {(stopping || !attempt.exitUnconfirmed) && <StateMark state={stopping ? 'stop_terminating' : found} />}
      {attempt.exitUnconfirmed && <ActionLine text={exitUnconfirmedText} />}
    </div>
  )
}

/** 시작하지 않은 시도에는 모델을 적지 않는다. */
function Model({ item }: { item: Item }) {
  if (!item.attempt.startedAt) return null
  const observed = item.observations.find((seen) => seen.observedModel)
  if (!observed) return null
  return (
    <span className="text-muted-foreground text-xs leading-4">
      {providerLabels[observed.provider]} · {observed.observedModel}
    </span>
  )
}

/** TC의 모든 회차·시도다. 열어 둔 저장 버전과 관계없이 같고, 고정값은 실행 당시의 것이다. */
export function CaseHistoryCard({
  userId,
  project,
  tcId,
  tcKey,
}: {
  userId: string
  project: ProjectView
  tcId: string
  tcKey: string
}) {
  const client = useQueryClient()
  const config = caseHistory(userId, project.id, tcId)
  const query = useQuery(config)
  const { blocked } = useAccessBlocked(config.queryKey, query)
  useFollowProject(blocked ? null : project.id, query.data, query.isFetchedAfterMount)
  const more = useMutation({
    mutationFn: () => showOlderRuns(client, userId, project.id, tcId),
    onError: (error) => {
      if (isAccessDenied(error)) void query.refetch({ cancelRefetch: false })
    },
  })
  const data = blocked ? undefined : query.data
  // 다시 읽는 동안에도 안내를 두어, 누른 버튼이 사라지지 않게 한다.
  const failed = blocked || (!data && query.errorUpdateCount > 0)
  const rows = data?.items.slice(0, shownRuns(data)) ?? []
  const hasMore = !!data && (data.items.length > rows.length || data.nextPage !== null)

  const area = useRef<HTMLDivElement>(null)
  const retryMore = useRef<HTMLDivElement>(null)
  const links = useRef(new Map<string, HTMLAnchorElement>())
  /** 「더 보기」를 누를 때 마지막이던 실행이다. 그 다음 행에 초점을 둔다. */
  const after = useRef<string>(undefined)

  useEffect(() => {
    if (!more.isError || !after.current) return
    after.current = undefined
    if (focusStayed(area.current)) retryMore.current?.querySelector('button')?.focus()
  }, [more.isError])

  useEffect(() => {
    if (!after.current) return
    const next = rows[rows.findIndex((item) => item.attempt.runId === after.current) + 1]
    // 새 행이 아직 그려지지 않았으면 기다린다.
    if (!next) return
    after.current = undefined
    if (focusStayed(area.current)) links.current.get(next.attempt.runId)?.focus()
  })

  function showMore() {
    after.current = rows.at(-1)?.attempt.runId
    // 누른 버튼이 사라지므로 카드 안에 초점을 둔다.
    area.current?.focus()
    more.mutate()
  }

  // 읽지 못한 때의 그림에서 잡은 함수라, 행은 다 그려진 표에서 찾는다.
  const focusFirst = () => area.current?.querySelector<HTMLAnchorElement>('tbody a')?.focus()

  return (
    <SectionCard>
      <div className="flex flex-col">
        <h2 className="text-sm leading-5 font-semibold">실행 이력</h2>
        <p className="text-muted-foreground text-xs leading-4">실행 당시 저장 버전 기준</p>
      </div>
      <div ref={area} tabIndex={-1} className="flex min-w-0 flex-col gap-4 outline-none focus-visible:outline-none">
        {failed ? (
          <RunReadFailure onRetry={() => void query.refetch({ cancelRefetch: false })} onRecovered={focusFirst}>
            실행 이력을 불러오지 못했습니다.
          </RunReadFailure>
        ) : !data ? (
          <p role="status" className="text-muted-foreground text-sm leading-5">
            불러오는 중
          </p>
        ) : !rows.length ? (
          <p className="text-muted-foreground text-sm leading-5">실행 이력이 없습니다.</p>
        ) : (
          <>
            <div className="min-w-0 overflow-hidden rounded-[14px] border">
              <Table aria-label="실행 이력" className="min-w-[715px]">
                <TableHeader>
                  <TableRow>
                    <TableHead scope="col">회차</TableHead>
                    <TableHead scope="col">시도</TableHead>
                    <TableHead scope="col">저장 버전</TableHead>
                    <TableHead scope="col">실행 결과</TableHead>
                    <TableHead scope="col">실행 일시 · 모델</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((item) => {
                    const { runId, attemptNo, startedAt } = item.attempt
                    const at = startedAt ?? item.requestedAt
                    return (
                      <TableRow key={runId}>
                        <TableCell>
                          <Link
                            to="/rounds/$no/runs/$tc/$attempt"
                            params={{ no: String(item.roundNo), tc: tcKey, attempt: String(attemptNo) }}
                            search={{ project: project.key }}
                            state={{ roundId: item.roundId }}
                            className={definitionLink}
                            ref={(node) => {
                              if (node) links.current.set(runId, node)
                              else links.current.delete(runId)
                            }}
                          >
                            {item.roundNo}회차
                          </Link>
                        </TableCell>
                        <TableCell>#{attemptNo}</TableCell>
                        <TableCell>
                          <div className="flex flex-col items-start gap-1">
                            <Link
                              to="/tcs/$caseId"
                              params={{ caseId: tcId }}
                              search={(previous) => ({
                                ...previous,
                                project: project.key,
                                rev: item.tcRevision,
                              })}
                              className={definitionLink}
                            >
                              rev.{item.tcRevision}
                            </Link>
                            {item.tools.map((tool) => (
                              <Link
                                key={tool.toolId}
                                to="/tools/$toolId"
                                params={{ toolId: tool.toolId }}
                                search={{ project: project.key, rev: tool.revision }}
                                className={definitionLink}
                              >
                                {tool.name} rev.{tool.revision}
                              </Link>
                            ))}
                          </div>
                        </TableCell>
                        <HighlightCell cell={`history:${runId}`} ids={[runId, tcId]}>
                          <Result attempt={item.attempt} />
                        </HighlightCell>
                        <TableCell>
                          <div className="flex flex-col items-start gap-1">
                            <time dateTime={at} title={formatDateTime(at)} className="tabular-nums">
                              {formatShortDateTime(at)}
                            </time>
                            <Model item={item} />
                          </div>
                        </TableCell>
                      </TableRow>
                    )
                  })}
                </TableBody>
              </Table>
            </div>
            {more.isPending ? (
              <p role="status" className="text-muted-foreground text-sm leading-5">
                불러오는 중
              </p>
            ) : more.isError ? (
              <div ref={retryMore}>
                <RunReadFailure onRetry={showMore}>이전 실행을 불러오지 못했습니다.</RunReadFailure>
              </div>
            ) : (
              hasMore && (
                <Button variant="outline" type="button" className="self-start" onClick={showMore}>
                  더 보기
                </Button>
              )
            )}
          </>
        )}
      </div>
    </SectionCard>
  )
}
