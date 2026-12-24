import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { InboxIcon, Play } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import { detail, roundList } from '@/api/rounds'
import type { RoundView } from '@/api/schema.gen'
import { useAccessBlocked } from '@/domain/access-blocked'
import { useListFocus } from '@/domain/list-focus'
import { noWrite } from '@/domain/round-messages'
import { Badge } from '@/ui/badge'
import { Button } from '@/ui/button'
import { formatDateTime } from '@/ui/date-time'
import { EmptyNotice } from '@/ui/empty-notice'
import { Input } from '@/ui/input'
import { SectionCard } from '@/ui/section-card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

import { RoundAction } from './action'
import { Failure, Loading, Refusal, type Scope } from './screen'

function title(row: RoundView) {
  return [row.roundNo + '회차', row.name].filter(Boolean).join(' · ')
}
function Phase({ row }: { row: RoundView }) {
  return row.phase === 'finalized' ? (
    <Badge variant="success">확정</Badge>
  ) : (
    <span className="text-link inline-flex items-center gap-1 text-sm font-medium whitespace-nowrap">
      <Play className="size-4" aria-hidden="true" />
      진행 중
    </span>
  )
}
function created(value: string) {
  const minutes = Math.floor((Date.now() - Date.parse(value)) / 60000)
  return minutes < 1
    ? '방금 전'
    : minutes < 60
      ? minutes + '분 전'
      : minutes < 1440
        ? Math.floor(minutes / 60) + '시간 전'
        : Math.floor(minutes / 1440) + '일 전'
}
export function RoundList({ user, project, q, change }: Scope & { q: string; change: (v: string) => void }) {
  const [text, setText] = useState(q)
  const composing = useRef(false)
  const [previous, setPrevious] = useState(q)
  if (previous !== q) {
    setPrevious(q)
    setText(q)
  }
  const config = roundList(user, project.id, q)
  const query = useQuery(config)
  const { blocked } = useAccessBlocked(config.queryKey, query)
  const { linkRefs, searchInputRef, rememberClicked } = useListFocus(query.data, query.isSuccess && !query.isFetching)
  const search = { project: project.key, q: q || undefined }
  if (blocked) return <Refusal error={query.error} />
  const rows = query.data?.rounds
  return (
    <>
      <div className="flex items-center justify-between gap-3">
        <h1>회차</h1>
        {query.data?.canWriteRounds ? (
          <Button asChild>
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
          change(event.currentTarget.value)
        }}
        onChange={(event) => {
          setText(event.target.value)
          if (!composing.current) change(event.target.value)
        }}
      />
      {query.isError && <Failure area="list" retry={() => void query.refetch()} />}
      {!rows ? (
        !query.isError && <Loading area="list" />
      ) : !rows.length ? (
        q.trim() ? (
          <EmptyNotice
            icon={InboxIcon}
            title="검색 결과가 없습니다"
            action={
              <Button
                variant="outline"
                onClick={() => {
                  change('')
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
        <div className="bg-card min-w-0 overflow-hidden rounded-[14px] border">
          <Table aria-label="회차 목록" className="min-w-[520px] table-fixed">
            <TableHeader>
              <TableRow>
                <TableHead>회차</TableHead>
                <TableHead className="w-20">상태</TableHead>
                <TableHead>SUT·버전</TableHead>
                <TableHead className="w-14">TC</TableHead>
                <TableHead className="w-24">만든 날짜</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row) => (
                <TableRow key={row.roundId}>
                  <TableCell className="whitespace-normal">
                    <Link
                      aria-label={title(row)}
                      className="inline-flex flex-wrap items-baseline gap-x-2 font-medium"
                      to="/rounds/$no"
                      params={{ no: String(row.roundNo) }}
                      search={search}
                      state={{ roundId: row.roundId }}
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
                  <TableCell>
                    <Phase row={row} />
                  </TableCell>
                  <TableCell className="whitespace-normal">
                    {Object.keys(row.sutUrls).join(', ')} · {row.sutVersion}
                  </TableCell>
                  <TableCell>{row.tcCount}</TableCell>
                  <TableCell>
                    <time
                      title={formatDateTime(row.createdAt)}
                      aria-label={formatDateTime(row.createdAt)}
                      dateTime={row.createdAt}
                    >
                      {created(row.createdAt)}
                    </time>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </>
  )
}

export function RoundDetail({ user, project, no, id, q }: Scope & { no: string; id?: string; q?: string }) {
  const config = detail(user, project.id, no, id)
  const query = useQuery(config)
  const { blocked } = useAccessBlocked(config.queryKey, query)
  const [frozenId, setFrozenId] = useState<string>()
  const row = blocked ? undefined : query.data
  const refusal = useRef<HTMLDivElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    if (row?.roundId) heading.current?.focus()
    if (blocked && document.activeElement === document.body) refusal.current?.focus()
  }, [blocked, row?.roundId])
  return (
    <>
      <Link
        className="self-start"
        to="/rounds"
        search={{ project: project.key, q }}
        state={{ catalogFocus: row?.roundId }}
      >
        회차 목록
      </Link>
      {blocked ? (
        <div tabIndex={-1} ref={refusal} className="outline-none focus-visible:outline-none">
          <Refusal error={query.error} />
        </div>
      ) : query.isError ? (
        <Failure area="detail" retry={() => void query.refetch()} />
      ) : !row ? (
        <Loading area="detail" />
      ) : null}
      {row && (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="min-w-0 outline-none focus-visible:outline-none" tabIndex={-1} ref={heading}>
              {title(row)}
            </h1>
            <Phase row={row} />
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
            <p role="status" className="[overflow-wrap:anywhere]">
              {row.assigneeReplacement === 'account_disabled'
                ? '기존 담당자 계정이 비활성화되어'
                : '기존 담당자의 접근 권한이 회수되어'}{' '}
              {row.assignees[0]?.email}님이 담당자로 자동 지정됐습니다.
            </p>
          )}
          <SectionCard>
            <dl className="[&_dt]:text-muted-foreground grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-3 text-sm [overflow-wrap:anywhere]">
              <dt>SUT</dt>
              <dd>
                {Object.entries(row.sutUrls).map(([name, url]) => (
                  <p key={name}>
                    <strong>{name}</strong> · {url}
                  </p>
                ))}
              </dd>
              <dt>SUT 버전</dt>
              <dd>{row.sutVersion}</dd>
              <dt>생성자</dt>
              <dd>{row.createdByEmail}</dd>
              <dt>회차 담당자</dt>
              <dd>{row.assignees.map((a) => a.email).join(', ')}</dd>
              <dt>TC</dt>
              <dd>{row.tcCount}개</dd>
            </dl>
          </SectionCard>
          <SectionCard>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 tabIndex={-1} className="text-sm leading-5 font-semibold">
                TC 목록
              </h2>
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
            </div>
            {row.cases?.length ? (
              <Table flush aria-label="TC 목록" className="table-fixed">
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-1/3">TC 키</TableHead>
                    <TableHead>이름</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {row.cases.map((tc) => (
                    <TableRow key={tc.tcId}>
                      <TableCell className="whitespace-normal">{tc.tcKey}</TableCell>
                      <TableCell className="whitespace-normal">{tc.name}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ) : (
              <EmptyNotice
                icon={InboxIcon}
                title="회차에 추가된 TC가 없습니다."
                description="테스트할 TC를 추가하세요."
                bordered={false}
              />
            )}
          </SectionCard>
        </>
      )}
    </>
  )
}
