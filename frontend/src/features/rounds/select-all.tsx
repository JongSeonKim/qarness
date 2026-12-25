// S6의 격자와 표가 「TC」 머리에 두는 전체 선택이다.
import type { RoundViewCase } from '@/api/schema.gen'
import { Checkbox } from '@/ui/checkbox'
import { toggleOnEnter } from '@/ui/toggle-on-enter'

export function SelectAll({
  cases,
  selected,
  select,
}: {
  cases: RoundViewCase[]
  selected: string[]
  select: (next: string[]) => void
}) {
  // 대기·실행 중인 TC도 고른다. 실행에서 빼는 것은 확인 창이다.
  const all = cases.every((tc) => selected.includes(tc.tcId))
  return (
    <Checkbox
      className="relative shrink-0 before:absolute before:-inset-1 before:content-['']"
      onKeyDown={toggleOnEnter}
      aria-label="TC 모두 선택"
      checked={all ? true : selected.length > 0 && 'indeterminate'}
      onCheckedChange={() => select(all ? [] : cases.map((tc) => tc.tcId))}
    />
  )
}
