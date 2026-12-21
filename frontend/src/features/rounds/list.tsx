import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useEffect, useRef, useState } from 'react'

import { AccountError } from '@/api/accounts'
import { detail, roundList } from '@/api/rounds'
import type { RoundView } from '@/api/schema.gen'
import { useListFocus } from '@/domain/list-focus'
import { Badge } from '@/ui/badge'
import { Button } from '@/ui/button'
import { formatDateTime } from '@/ui/date-time'
import { Input } from '@/ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

import { card, Failure, noWrite, type Scope } from './screen'

function title(row: RoundView) {
  return [row.roundNo + '회차', row.name].filter(Boolean).join(' · ')
}
function Phase({ row }: { row: RoundView }) {
  return <Badge variant="neutral">{row.phase === 'finalized' ? '확정' : '진행 중'}</Badge>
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
  const query = useQuery(roundList(user, project.id, q))
  const { linkRefs, searchInputRef, rememberClicked } = useListFocus(query.data, query.isSuccess && !query.isFetching)
  const search = { project: project.key, q: q || undefined }
  const rows = query.data?.data.rounds
  return (
    <>
      <div className="flex items-center justify-between gap-3">
        <h1>회차</h1>
        {query.data?.writable && !query.isError ? (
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
      {query.data?.writable === false && <p id="write-info">{noWrite}</p>}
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
      {query.isError ? (
        <Failure retry={() => void query.refetch()} />
      ) : !rows ? (
        <p role="status">불러오는 중</p>
      ) : !rows.length ? (
        <div className={card + ' justify-items-center py-10'}>
          {q.trim() ? (
            <>
              <h2>검색 결과가 없습니다</h2>
              <Button
                variant="outline"
                onClick={() => {
                  change('')
                  searchInputRef.current?.focus()
                }}
              >
                검색어 지우기
              </Button>
            </>
          ) : (
            <>
              <h2>회차가 없습니다.</h2>
              <p>새 회차를 만들고 테스트할 대상과 버전을 정하세요.</p>
            </>
          )}
        </div>
      ) : (
        <div className="bg-card min-w-0 overflow-hidden rounded-[14px] border">
          <Table aria-label="회차 목록" className="min-w-[520px] table-fixed">
            <TableHeader>
              <TableRow>
                <TableHead>회차</TableHead>
                <TableHead className="w-20">상태</TableHead>
                <TableHead>SUT·버전</TableHead>
                <TableHead className="w-14">TC</TableHead>
                <TableHead className="w-28">만든 날짜</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row) => (
                <TableRow key={row.roundId}>
                  <TableCell className="whitespace-normal">
                    <Link
                      className="font-medium"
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
                      {title(row)}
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
  const query = useQuery(detail(user, project.id, no, id))
  const row = query.data
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    if (row?.roundId) heading.current?.focus()
  }, [row?.roundId])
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
      {query.isError ? (
        query.error instanceof AccountError && query.error.code === 'NOT_FOUND' ? (
          <h1>회차를 찾을 수 없습니다.</h1>
        ) : (
          <Failure retry={() => void query.refetch()} />
        )
      ) : !row ? (
        <p>불러오는 중</p>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <h1 tabIndex={-1} ref={heading}>
              {title(row)}
            </h1>
            <Phase row={row} />
          </div>
          <dl className={card + ' [&_dt]:text-muted-foreground grid-cols-[auto_minmax(0,1fr)] text-sm'}>
            <dt>SUT</dt>
            <dd>
              {Object.entries(row.sutUrls).map(([name, url]) => (
                <p key={name}>
                  <strong>{name}</strong> · {url}
                </p>
              ))}
            </dd>
            <dt>버전</dt>
            <dd>{row.sutVersion}</dd>
            <dt>생성자</dt>
            <dd>{row.createdByEmail}</dd>
            <dt>회차 담당자</dt>
            <dd>{row.assignees.map((a) => a.email).join(', ')}</dd>
            <dt>TC</dt>
            <dd>{row.tcCount}개</dd>
          </dl>
          <div className={card}>
            <h2>TC 목록</h2>
            {row.cases?.length ? (
              <Table aria-label="TC 목록" className="table-fixed">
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
              <p>회차에 추가된 TC가 없습니다.</p>
            )}
          </div>
        </>
      )}
    </>
  )
}
