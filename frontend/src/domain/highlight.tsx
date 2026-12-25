import { type ComponentProps, useRef } from 'react'

import { TableCell } from '@/ui/table'

import { useChangeHighlight } from './live-context'

interface Target {
  /** 화면에서 칸을 가리는 이름이다. 이름이 바뀌면 바뀐 값으로 보지 않는다. */
  cell: string
  /** 본인이 바꾼 대상을 가려내는 TC·Run ID다. */
  ids: string[]
}

export function HighlightCell({ cell, ids, ...props }: Target & ComponentProps<typeof TableCell>) {
  const ref = useRef<HTMLTableCellElement>(null)
  useChangeHighlight(ref, cell, ids)
  return <TableCell ref={ref} {...props} />
}

export function Highlight({ cell, ids, ...props }: Target & ComponentProps<'span'>) {
  const ref = useRef<HTMLSpanElement>(null)
  useChangeHighlight(ref, cell, ids)
  return <span ref={ref} {...props} />
}
