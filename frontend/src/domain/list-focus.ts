import { type RouterHistory, useRouter } from '@tanstack/react-router'
import { useEffect, useEffectEvent, useLayoutEffect, useRef } from 'react'

import { mainElementSelector } from '@/ui/main-scroll'
import { returnFocus } from '@/ui/return-focus'

declare module '@tanstack/react-router' {
  interface HistoryState {
    catalogFocus?: string
  }
}
interface EntryState {
  __TSR_key?: string
  key?: string
  __TSR_index?: number
}
interface CatalogRouter {
  history: RouterHistory
  state: { location: { state: EntryState } }
}
type HistorySubscriber = Parameters<Parameters<RouterHistory['subscribe']>[0]>[0]

interface CatalogHistoryMemory {
  action: 'back' | 'other' | null
  clicked: Map<string, string>
  entry: string | null
}

const memories = new WeakMap<object, CatalogHistoryMemory>()
const observed = new WeakSet<object>()

function memoryOf(router: CatalogRouter) {
  let memory = memories.get(router)
  if (!memory) {
    memory = { action: null, clicked: new Map(), entry: null }
    memories.set(router, memory)
  }
  if (!observed.has(router)) {
    observed.add(router)
    memory.entry = entryKey(router.state.location.state)
    router.history.subscribe(({ action, location }: HistorySubscriber) => {
      const previous = memory.entry
      const next = entryKey(location.state)
      if (action.type === 'REPLACE' && previous && previous !== next) {
        const id = memory.clicked.get(previous)
        if (id) {
          memory.clicked.delete(previous)
          memory.clicked.set(next, id)
        }
      }
      memory.entry = next
      memory.action = action.type === 'BACK' || (action.type === 'GO' && action.index < 0) ? 'back' : 'other'
    })
  }
  return memory
}

function entryKey(state: EntryState) {
  return state.__TSR_key ?? state.key ?? String(state.__TSR_index ?? 0)
}

function useCatalogHistoryFocus() {
  const router = useRouter() as unknown as CatalogRouter
  const restoreIdRef = useRef<string | null>(null)

  useLayoutEffect(() => {
    const memory = memoryOf(router)
    const key = entryKey(router.state.location.state)
    memory.entry = key
    const { href, state } = router.history.location
    if (state.catalogFocus) {
      restoreIdRef.current = state.catalogFocus
      const next = { ...state }
      delete next.catalogFocus
      router.history.replace(href, next)
    }
    if (memory.action !== 'back') return
    memory.action = null
    const id = memory.clicked.get(key)
    if (id) restoreIdRef.current = id
  }, [router])

  function rememberClicked(id: string) {
    const memory = memoryOf(router)
    const key = entryKey(router.state.location.state)
    memory.entry = key
    memory.clicked.set(key, id)
  }

  return { restoreIdRef, rememberClicked }
}

interface RestoredScroll {
  link: HTMLAnchorElement
  scrollTop: number
  scrollLeft: number
}

export function useListFocus(data: unknown, settled: boolean, focusEmptyTitle = false) {
  const router = useRouter()
  const { restoreIdRef, rememberClicked } = useCatalogHistoryFocus()
  const linkRefs = useRef(new Map<string, HTMLAnchorElement>())
  const searchInputRef = useRef<HTMLInputElement>(null)
  const restoreScrollRef = useRef<RestoredScroll | null>(null)

  const focusWithoutRow = useEffectEvent(() => {
    if (focusEmptyTitle) returnFocus(null)
    else searchInputRef.current?.focus()
  })

  useEffect(() => {
    const id = restoreIdRef.current
    if (!id || data === undefined) return
    restoreIdRef.current = null
    const link = linkRefs.current.get(id)
    if (!link) {
      focusWithoutRow()
      return
    }
    link.focus()
    const box = link.closest<HTMLElement>(mainElementSelector)
    restoreScrollRef.current = {
      link,
      scrollTop: box ? box.scrollTop : window.scrollY,
      scrollLeft: box ? box.scrollLeft : window.scrollX,
    }
    // 재조회가 끝나기 전에 다른 곳으로 옮긴 초점은 복원 대상에서 제외한다.
    function cancelRestore(event: FocusEvent) {
      if (event.target !== link) restoreScrollRef.current = null
    }
    document.addEventListener('focusin', cancelRestore, { once: true })
    return () => document.removeEventListener('focusin', cancelRestore)
  }, [data, restoreIdRef])

  // 캐시된 행에 초점을 둔 뒤 라우터가 스크롤을 초기화하면 해당 행을 다시 보여 준다.
  useEffect(() => {
    const link = restoreScrollRef.current?.link
    if (!link) return
    const unsubscribe = router.subscribe('onRendered', () => {
      cancel()
      if (document.activeElement === link) link.closest('tr, li')?.scrollIntoView({ block: 'nearest' })
    })
    const events = ['wheel', 'touchmove', 'pointerdown', 'keydown', 'focusin']
    function cancel() {
      unsubscribe()
      for (const event of events) document.removeEventListener(event, cancel, true)
    }
    for (const event of events) document.addEventListener(event, cancel, { capture: true, passive: true })
    return cancel
  }, [router])

  useEffect(() => {
    const restored = restoreScrollRef.current
    if (!restored || !settled) return
    restoreScrollRef.current = null
    const { link } = restored
    if (!link.isConnected) {
      if (document.activeElement === document.body) focusWithoutRow()
      return
    }
    if (document.activeElement !== link) return
    const box = link.closest<HTMLElement>(mainElementSelector)
    const scrollTop = box ? box.scrollTop : window.scrollY
    const scrollLeft = box ? box.scrollLeft : window.scrollX
    if (scrollTop !== restored.scrollTop || scrollLeft !== restored.scrollLeft) return
    link.scrollIntoView({ block: 'nearest' })
  }, [settled])

  return { linkRefs, searchInputRef, rememberClicked }
}
