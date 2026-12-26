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

const columnLine = "after:bg-border after:absolute after:inset-y-0 after:right-0 after:w-px after:content-['']"
const fixed = `sticky left-0 z-[1] bg-card group-hover:bg-muted group-data-[state=selected]:bg-muted ${columnLine}`
const head = `sticky top-0 z-[2] bg-card border-b whitespace-normal`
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
  select?: (next: string[]) => void
  press: (tcId: string, range: boolean) => void
  opened: string | null
  covering: boolean
  links: RefObject<Map<string, HTMLAnchorElement>>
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
