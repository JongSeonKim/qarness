// S6의 TC 표다. TC마다 최신 시도 한 줄을 보이고, 이름을 누르면 그 시도의 상세를 연다.
import { Link, useNavigate } from '@tanstack/react-router'
import type { RefObject } from 'react'

import type { RoundViewCase } from '@/api/schema.gen'
import { StatusMark, VerdictMark } from '@/domain/attempt-marks'
import { HighlightCell } from '@/domain/highlight'
import { EmptyValue } from '@/ui/empty-value'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

import { WaitLine } from './attempt-marks'
import { RangeCheckbox } from './range-checkbox'
import { runCaseCell, RunCaseLabel, runCaseLink } from './run-case-label'
import { isRunCaseClick, runLink } from './run-route'
import { latestAttempt } from './run-rules'
import { SelectAll } from './select-all'
import { useTip } from './use-tip'

// 고정 열의 오른쪽 구분선을 칸 안에 그린다.
const columnLine = "after:bg-border after:absolute after:inset-y-0 after:right-0 after:w-px after:content-['']"
// TC 열은 가로로 넘겨도 남는다.
const fixed = `sticky left-0 z-[1] bg-card group-hover:bg-muted group-data-[state=selected]:bg-muted ${columnLine}`
// 세로로 넘겨도 열 이름이 남는다.
const head = `sticky top-0 z-[2] bg-card border-b whitespace-normal`
// 분할 화면의 좁은 목록에서는 말줄임하고, 휴대폰에서 목록만 보면 줄을 바꾼다.
const caseLabel =
  '@max-[560px]:block @max-[560px]:truncate @max-[448px]/round-table:overflow-visible @max-[448px]/round-table:whitespace-normal'
const attemptCount = '@max-[448px]/round-table:hidden'

export function RunTable({
  no,
  cases,
  selected,
  select,
  press,
  opened,
  covering,
  links,
  user,
}: {
  no: number
  cases: RoundViewCase[]
  selected: string[]
  /** 확정된 회차에는 선택이 없다. */
  select?: (next: string[]) => void
  /** TC 하나의 체크박스를 누른 것이다. `range`면 범위를 고른다. */
  press: (tcId: string, range: boolean) => void
  /** 상세를 연 TC다. */
  opened: string | null
  /** 상세가 목록을 덮고 있다. */
  covering: boolean
  /** 상세를 닫거나 접수한 뒤 초점을 둘 TC 이름이다. */
  links: RefObject<Map<string, HTMLAnchorElement>>
  /** 내 실행과 다른 사람의 실행을 가른다. */
  user: string
}) {
  const navigate = useNavigate()
  const tip = useTip()
  const table = (
    <Table aria-label="TC 목록" className="table-fixed border-separate border-spacing-0">
      <TableHeader className="[&_tr]:border-b-0">
        <TableRow>
          <TableHead className={`bg-card sticky top-0 left-0 z-[3] w-2/5 border-b @max-[560px]:w-auto ${columnLine}`}>
            <div className="flex items-center gap-2">
              {select && <SelectAll cases={cases} selected={selected} select={select} />}
              TC
            </div>
          </TableHead>
          <TableHead
            className={`${head} w-[28%] pl-4 @max-[560px]:w-35 @max-[448px]/round-table:w-25 @max-[448px]/round-table:pl-2`}
          >
            실행 상태
          </TableHead>
          <TableHead
            className={`${head} w-1/5 @max-[560px]:w-21 @max-[448px]/round-table:pr-4 @max-[448px]/round-table:pl-1`}
          >
            1차 판정
          </TableHead>
          <TableHead className={`${head} w-[12%] text-center @max-[560px]:w-16 ${attemptCount}`}>시도 수</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody className="[&_td]:border-b" {...tip.handlers}>
        {cases.map((tc) => {
          const latest = latestAttempt(tc)
          const own = latest ? [tc.tcId, latest.runId] : [tc.tcId]
          const name = <RunCaseLabel tcKey={tc.tcKey} name={tc.name} />
          return (
            <TableRow
              key={tc.tcId}
              data-state={(select && selected.includes(tc.tcId)) || opened === tc.tcId ? 'selected' : undefined}
              className={`group hover:bg-muted h-10 ${latest ? 'cursor-pointer' : ''}`}
              onClick={(event) => {
                if (!latest || !isRunCaseClick(event.target as Element)) return
                void navigate(runLink(no, tc.tcKey, latest.attemptNo))
              }}
            >
              <TableCell className={`${fixed} ${runCaseCell}`}>
                <div className="flex items-start gap-2 whitespace-normal">
                  {select && (
                    <RangeCheckbox
                      className="relative mt-0.5 shrink-0 before:absolute before:-inset-1 before:content-['']"
                      aria-label={`${tc.tcKey} ${tc.name}`}
                      checked={selected.includes(tc.tcId)}
                      press={(shift) => press(tc.tcId, shift)}
                    />
                  )}
                  <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                    {latest ? (
                      <Link
                        {...runLink(no, tc.tcKey, latest.attemptNo)}
                        className={`${caseLabel} ${runCaseLink}`}
                        data-tip={`${tc.tcKey} ${tc.name}`}
                        data-tip-truncated=""
                        aria-current={opened === tc.tcId ? 'true' : undefined}
                        ref={(link) => {
                          if (link) links.current.set(tc.tcId, link)
                          return () => void links.current.delete(tc.tcId)
                        }}
                      >
                        {name}
                      </Link>
                    ) : (
                      <span className={caseLabel} data-tip={`${tc.tcKey} ${tc.name}`} data-tip-truncated="">
                        {name}
                      </span>
                    )}
                  </span>
                </div>
              </TableCell>
              {/* 실행자는 경고 줄을 포함한 상태 칸 전체에서 알린다. */}
              <HighlightCell
                cell={`status:${tc.tcId}`}
                ids={own}
                className="pl-4 whitespace-normal @max-[448px]/round-table:pl-2 @max-[448px]/round-table:[&>span]:whitespace-normal @max-[448px]/round-table:[&>span>svg]:shrink-0"
                data-tip={latest && `실행자 ${latest.requesterName}`}
              >
                {latest ? (
                  <>
                    <StatusMark attempt={latest} />
                    <WaitLine attempt={latest} mine={latest.requesterId === user} />
                  </>
                ) : (
                  <span className="text-muted-foreground">미실행</span>
                )}
              </HighlightCell>
              <HighlightCell
                cell={`verdict:${tc.tcId}`}
                ids={own}
                className="@max-[448px]/round-table:pr-4 @max-[448px]/round-table:pl-1 @max-[448px]/round-table:[&>[data-slot=badge]]:px-0.5"
              >
                {latest?.verdict ? <VerdictMark verdict={latest.verdict} /> : <EmptyValue />}
              </HighlightCell>
              <TableCell className={`text-center ${attemptCount}`}>{tc.attempts.length}</TableCell>
            </TableRow>
          )
        })}
      </TableBody>
    </Table>
  )
  return (
    <div className={opened && !covering ? '@container' : '@container/round-table'}>
      {table}
      {tip.node}
    </div>
  )
}
