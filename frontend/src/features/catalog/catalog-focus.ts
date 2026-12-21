import { type RouterHistory, useRouter } from '@tanstack/react-router'
import { useLayoutEffect, useRef } from 'react'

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

export function useCatalogHistoryFocus() {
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
