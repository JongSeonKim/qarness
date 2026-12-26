// S6의 요약 줄, 「실행 끝남」 안내와 격자의 범례다.
import { ChevronDown } from 'lucide-react'
import { useId, useState } from 'react'

import type { RoundView } from '@/api/schema.gen'
import { Alert } from '@/ui/alert'
import { Button } from '@/ui/button'

import { CellIcon } from './cell-face'
import { cellShapes, legend } from './grid-cell'
import { countLine, progressItems, verdictItems } from './round-counts'

export function RoundSummaryLines({ row, grid }: { row: RoundView; grid: boolean }) {
  const [open, setOpen] = useState(false)
  const id = useId()
  const { summary } = row
  const running = row.phase === 'in_progress'
  const progress = running ? countLine(progressItems(summary, { ended: true })) : ''
  const verdicts = countLine(verdictItems(summary))
  return (
    <>
      {row.phase === 'awaiting_review' && summary.verdictCounts.PASS < row.tcCount && (
        <Alert variant="neutral" role="note">
          PASS가 아닌 TC를 확인하고, 필요하면 다시 실행하세요.
        </Alert>
      )}
      <div className="flex min-h-7 items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-muted-foreground text-xs leading-4">
            <strong className="text-foreground">TC {row.tcCount}</strong>
            {progress && ` · ${progress}`}
          </p>
          {verdicts && <p className="text-foreground text-sm leading-5">최신 시도 결과 · {verdicts}</p>}
        </div>
        {grid && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-expanded={open}
            aria-controls={open ? id : undefined}
            onClick={() => setOpen(!open)}
          >
            범례
            <ChevronDown className={open ? 'rotate-180' : ''} aria-hidden="true" />
          </Button>
        )}
      </div>
      {/* 범례를 펼친 채 보기를 바꿔도 목록 높이가 밀리지 않게 자리를 유지한다. */}
      {open && (
        <ul
          id={id}
          aria-label="범례"
          className={`text-muted-foreground flex flex-wrap gap-x-2.5 gap-y-1 text-xs ${grid ? '' : 'invisible'}`}
        >
          {legend.map(([kind, label]) => (
            <li key={kind} className="inline-flex items-center gap-1">
              <span className={`inline-grid size-5 place-items-center rounded border ${cellShapes[kind].tone}`}>
                <CellIcon kind={kind} />
              </span>
              {label}
            </li>
          ))}
        </ul>
      )}
    </>
  )
}
