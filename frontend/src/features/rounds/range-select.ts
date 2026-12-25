// Shift 범위 선택의 규칙이다. 회차의 표·격자, 회차 만들기와 TC 추가의 목록이 함께 쓴다.
import { useLayoutEffect, useRef } from 'react'

/**
 * `order`는 화면에 보이는 순서대로의, 고를 수 있는 TC다. 마지막에 누른 TC를 기준으로 기억한다.
 * `order`나 `resetOn`이 바뀌면 기준을 지운다. 전체 선택과 「선택 해제」는 `reset`으로 지운다.
 */
export function useRangeSelect(order: string[], resetOn: unknown[]) {
  const anchor = useRef<string>(null)
  const signature = JSON.stringify([order, ...resetOn])
  useLayoutEffect(() => {
    anchor.current = null
  }, [signature])
  return {
    reset() {
      anchor.current = null
    },
    /** `id`를 누른 뒤의 선택이다. `range`면 기준부터 `id`까지를 `id`와 같은 상태로 바꾼다. */
    press(id: string, selected: string[], range: boolean) {
      const from = range && anchor.current ? order.indexOf(anchor.current) : -1
      const to = order.indexOf(id)
      const ids = from < 0 || to < 0 ? [id] : order.slice(Math.min(from, to), Math.max(from, to) + 1)
      anchor.current = id
      if (selected.includes(id)) return selected.filter((value) => !ids.includes(value))
      return [...new Set([...selected, ...ids])]
    },
  }
}
