import { type ComponentProps, useRef } from 'react'

import { TableCell } from '@/ui/table'

import { useChangeHighlight } from './live-context'

interface Target {
  cell: string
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
