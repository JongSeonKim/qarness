import { createContext, type RefObject, useContext, useEffect, useLayoutEffect, useRef } from 'react'

import type { LiveConnection } from './live-connection'

export const LiveContext = createContext<LiveConnection | null>(null)

export function useLive() {
  const live = useContext(LiveContext)
  if (!live) throw new Error('LiveProvider 안에서 사용해야 합니다.')
  return live
}

/** 이 화면이 보는 프로젝트의 신호를 받는다. 거절된 화면처럼 받을 것이 없으면 `project`를 null로 둔다. */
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

/**
 * 다른 곳에서 바뀐 칸을 1.2초 강조한다. `ids`는 본인이 바꾼 대상을 가려내는 값이다.
 * 다시 그린 글이 달라졌을 때만 바뀐 것으로 본다.
 */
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

/** 바뀐 것을 안 칸을 강조한다. 움직임을 줄였거나 본인이 바꿨거나 방금 강조했으면 넘어간다. */
export function flashChange(live: LiveConnection, node: Element, cell: string, ids: string[], keyframes: Keyframe[]) {
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
  if (!live.takeFlash(cell, ids)) return
  node.animate?.(keyframes, { duration: 1200 })
}
