import { useLayoutEffect, useRef } from 'react'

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
