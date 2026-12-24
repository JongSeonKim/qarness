// 증거 탭과 단계 탭의 펼친 단계가 함께 쓰는 파일 목록이다.
import { Fragment } from 'react'

import type { Step } from '@/api/schema.gen'

import { fileLabel, fileNotes, fileSize } from './evidence-rules'

const rowClass = 'col-span-full grid min-h-[33px] grid-cols-subgrid items-center border-b'

export function EvidenceList({
  steps,
  numbered,
  open,
}: {
  steps: Step[]
  /** 여러 단계를 한 목록에 보일 때 줄마다 「{n}단계」를 둔다. */
  numbered?: boolean
  open: (evidenceId: string) => void
}) {
  return (
    <ul
      className={`grid gap-x-1.5 ${numbered ? 'grid-cols-[2.5rem_minmax(0,1fr)_auto]' : 'grid-cols-[minmax(0,1fr)_auto]'}`}
    >
      {steps.map((step) => {
        const number = numbered && <span className="text-muted-foreground text-xs leading-4">{step.position}단계</span>
        return (
          <Fragment key={step.stepId}>
            {step.evidence.map((file) => {
              const label = fileLabel(step, file)
              return (
                <li key={file.evidenceId} className={rowClass}>
                  {number}
                  <button
                    type="button"
                    data-evidence={file.evidenceId}
                    aria-label={`${step.position}단계 ${label}`}
                    className="focus-visible:ring-ring/50 min-h-8 min-w-8 cursor-pointer justify-self-start rounded-sm text-left underline underline-offset-4 outline-none focus-visible:ring-3"
                    onClick={() => open(file.evidenceId)}
                  >
                    {label}
                  </button>
                  <span className="text-muted-foreground text-xs leading-4 tabular-nums">{fileSize(file.bytes)}</span>
                </li>
              )
            })}
            {fileNotes(step).map((note, index) => (
              <li key={index} className={rowClass}>
                {number}
                <span
                  className={`text-muted-foreground py-1 text-xs leading-4 ${numbered ? 'col-start-2 -col-end-1' : 'col-span-full'}`}
                >
                  {note}
                </span>
              </li>
            ))}
          </Fragment>
        )
      })}
    </ul>
  )
}
