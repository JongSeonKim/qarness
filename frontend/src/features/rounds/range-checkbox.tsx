// TC 목록의 선택 체크박스다. 눌렀을 때 Shift를 누른 채였는지 알린다.
import type { ComponentProps } from 'react'

import { Checkbox } from '@/ui/checkbox'
import { toggleOnEnter } from '@/ui/toggle-on-enter'

export function RangeCheckbox({
  press,
  ...props
}: Omit<ComponentProps<typeof Checkbox>, 'onClick' | 'onMouseDown' | 'onKeyDown' | 'onCheckedChange'> & {
  /** `range`는 Shift를 누른 채 눌렀는지다. */
  press: (range: boolean) => void
}) {
  return (
    <Checkbox
      {...props}
      onKeyDown={toggleOnEnter}
      onMouseDown={(event) => {
        if (!event.shiftKey) return
        // 글자가 선택되지 않게 막으면 초점 이동도 막혀 직접 옮긴다.
        event.preventDefault()
        event.currentTarget.focus()
      }}
      onClick={(event) => press(event.shiftKey)}
    />
  )
}
