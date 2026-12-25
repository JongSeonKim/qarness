// S6의 TC 표다. TC마다 최신 시도 한 줄을 보이고, 이름을 누르면 그 시도의 상세를 연다.
import { Link, useNavigate } from '@tanstack/react-router'
import type { RefObject } from 'react'

import type { RoundViewCase } from '@/api/schema.gen'
import { StatusMark, VerdictMark } from '@/domain/attempt-marks'
import { HighlightCell } from '@/domain/highlight'
import { Checkbox } from '@/ui/checkbox'
import { EmptyValue } from '@/ui/empty-value'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'
import { toggleOnEnter } from '@/ui/toggle-on-enter'

import { WaitLine } from './attempt-marks'
import { runLink } from './run-route'
import { latestAttempt } from './run-rules'
import { toggle } from './search'
import { SelectAll } from './select-all'
import { useTip } from './use-tip'

// 칸을 붙여 두면 표의 테두리가 따라오지 않아 구분선을 칸 안에 그린다.
const columnLine = "after:bg-border after:absolute after:inset-y-0 after:right-0 after:w-px after:content-['']"
const headLine = "before:bg-border before:absolute before:inset-x-0 before:bottom-0 before:h-px before:content-['']"
// TC 열은 가로로 넘겨도 남는다.
const fixed = `sticky left-0 z-[1] bg-card group-hover:bg-muted group-data-[state=selected]:bg-muted ${columnLine}`
// 세로로 넘겨도 열 이름이 남는다.
const head = `sticky top-0 z-[2] bg-card whitespace-normal ${headLine}`
// 상세를 열어 목록이 좁으면(560px 미만) TC 이름을 말줄임한다. 다른 세 열은 머리에 정한 폭을 쓴다.
const truncated = '@max-[560px]:block @max-[560px]:truncate'

export function RunTable({
  no,
  cases,
  selected,
  select,
  opened,
  links,
  heading,
  user,
}: {
  no: number
  cases: RoundViewCase[]
  selected: string[]
  /** 확정된 회차에는 선택이 없다. */
  select?: (next: string[]) => void
  /** 상세를 연 TC다. */
  opened: string | null
  /** 상세를 닫거나 접수한 뒤 초점을 둘 TC 이름이다. */
  links: RefObject<Map<string, HTMLAnchorElement>>
  /** 전체 선택이 꺼지며 초점을 맡기는 목록 제목이다. */
  heading: RefObject<HTMLElement | null>
  /** 내 실행과 다른 사람의 실행을 가른다. */
  user: string
}) {
  const navigate = useNavigate()
  const tip = useTip()
  const table = (
    <Table aria-label="TC 목록" className="table-fixed">
      <TableHeader className="[&_tr]:border-b-0">
        <TableRow>
          <TableHead
            className={`bg-card sticky top-0 left-0 z-[3] w-2/5 @max-[560px]:w-auto ${columnLine} ${headLine}`}
          >
            <div className="flex items-center gap-2">
              {select && <SelectAll cases={cases} selected={selected} select={select} fallback={heading} />}
              TC
            </div>
          </TableHead>
          <TableHead className={`${head} w-[12%] pl-4 text-center @max-[560px]:w-14 @max-[560px]:pl-2`}>
            시도 수
          </TableHead>
          <TableHead className={`${head} w-[28%] @max-[560px]:w-33`}>실행 상태</TableHead>
          <TableHead className={`${head} w-1/5 @max-[560px]:w-23`}>1차 판정</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody {...tip.handlers}>
        {cases.map((tc) => {
          const latest = latestAttempt(tc)
          const own = latest ? [tc.tcId, latest.runId] : [tc.tcId]
          const name = (
            <>
              <span className="font-mono">{tc.tcKey}</span> <span className="text-foreground">{tc.name}</span>
            </>
          )
          return (
            <TableRow
              key={tc.tcId}
              data-state={(select && selected.includes(tc.tcId)) || opened === tc.tcId ? 'selected' : undefined}
              className={`group hover:bg-muted ${latest ? 'cursor-pointer' : ''}`}
              onClick={(event) => {
                // 이름과 체크박스는 제 동작을 하고, 글자를 끌어 고른 것은 누른 것이 아니다.
                if (!latest || (event.target as Element).closest('a, button, input, label')) return
                if (window.getSelection()?.toString()) return
                void navigate(runLink(no, tc.tcKey, latest.attemptNo))
              }}
            >
              <TableCell className={fixed}>
                <div className="flex items-start gap-2 whitespace-normal">
                  {select && (
                    <Checkbox
                      className="relative mt-0.5 shrink-0 before:absolute before:-inset-1 before:content-['']"
                      onKeyDown={toggleOnEnter}
                      aria-label={`${tc.tcKey} ${tc.name}`}
                      checked={selected.includes(tc.tcId)}
                      onCheckedChange={() => select(toggle(selected, tc.tcId))}
                    />
                  )}
                  <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                    {latest ? (
                      <Link
                        {...runLink(no, tc.tcKey, latest.attemptNo)}
                        className={`font-medium ${truncated}`}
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
                      <span className={truncated} data-tip={`${tc.tcKey} ${tc.name}`} data-tip-truncated="">
                        {name}
                      </span>
                    )}
                  </span>
                </div>
              </TableCell>
              <TableCell className="pl-4 text-center @max-[560px]:pl-2">{tc.attempts.length}</TableCell>
              {/* 실행자는 경고 줄을 포함한 상태 칸 전체에서 알린다. */}
              <HighlightCell
                cell={`status:${tc.tcId}`}
                ids={own}
                className="whitespace-normal"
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
              <HighlightCell cell={`verdict:${tc.tcId}`} ids={own}>
                {latest?.verdict ? <VerdictMark verdict={latest.verdict} /> : <EmptyValue />}
              </HighlightCell>
            </TableRow>
          )
        })}
      </TableBody>
    </Table>
  )
  return (
    <div className="@container">
      {table}
      {tip.node}
    </div>
  )
}
