// S6의 격자와 표가 「TC」 머리에 두는 전체 선택이다.
import { type RefObject, useLayoutEffect, useRef } from 'react'

import type { RoundViewCase } from '@/api/schema.gen'
import { Checkbox } from '@/ui/checkbox'
import { toggleOnEnter } from '@/ui/toggle-on-enter'

import { inFlight } from './run-rules'

export function SelectAll({
  cases,
  selected,
  select,
  fallback,
}: {
  cases: RoundViewCase[]
  selected: string[]
  select: (next: string[]) => void
  /** 초점을 둔 채 꺼지면 초점을 받는다. */
  fallback: RefObject<HTMLElement | null>
}) {
  // 대기·실행 중인 TC는 전체 선택이 고르지 않는다. 하나씩 고를 수는 있다.
  const ready = cases.filter((tc) => !inFlight(tc)).map((tc) => tc.tcId)
  const allReady = ready.every((id) => selected.includes(id))
  const checked = ready.length > 0 && allReady
  const off = !ready.length && !selected.length
  const box = useRef<HTMLButtonElement>(null)
  useLayoutEffect(() => {
    if (off && document.activeElement === box.current) fallback.current?.focus()
  }, [off, fallback])
  return (
    <Checkbox
      ref={box}
      className="relative shrink-0 before:absolute before:-inset-1 before:content-['']"
      onKeyDown={toggleOnEnter}
      aria-label="실행할 수 있는 TC 모두 선택"
      disabled={off}
      checked={checked ? true : selected.length > 0 && 'indeterminate'}
      // 더 고를 것이 없으면 고른 것을 전부 푼다.
      onCheckedChange={() => select(allReady ? [] : [...new Set([...selected, ...ready])])}
    />
  )
}
