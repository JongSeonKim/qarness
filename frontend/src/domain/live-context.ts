import { createContext, type RefObject, useContext, useEffect, useLayoutEffect, useRef } from 'react'

import type { LiveConnection } from './live-connection'

export const LiveContext = createContext<LiveConnection | null>(null)

export function useLive() {
  const live = useContext(LiveContext)
  if (!live) throw new Error('LiveProvider 안에서 사용해야 합니다.')
  return live
}

export function useFollowProject(
  project: string | null,
  position: { cursor: string; projectSeq: number; selfSeq: number } | undefined,
  settled: boolean,
) {
  const live = useLive()
  const cursor = position?.cursor
  const seq = position?.projectSeq
  const self = position?.selfSeq
  useEffect(() => {
    if (!project) return
    return live.follow({ project, cursor, seq, self, settled })
  }, [live, project, cursor, seq, self, settled])
}

export function useChangeHighlight(target: RefObject<HTMLElement | null>, cell: string, ids: string[]) {
  const live = useLive()
  const shown = useRef<{ cell: string; text: string } | null>(null)
  useLayoutEffect(() => {
    const node = target.current
    if (!node) return
    const text = node.textContent
    const before = shown.current
    shown.current = { cell, text }
    if (before?.cell !== cell || before.text === text) return
    flashChange(live, node, cell, ids, [{ backgroundColor: 'var(--info)' }, { backgroundColor: 'transparent' }])
  })
}

export function flashChange(live: LiveConnection, node: Element, cell: string, ids: string[], keyframes: Keyframe[]) {
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
  if (!live.takeFlash(cell, ids)) return
  node.animate?.(keyframes, { duration: 1200 })
}
