import { type RouterHistory, useRouter } from '@tanstack/react-router'
import { useLayoutEffect, useRef } from 'react'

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
}

const memories = new WeakMap<object, CatalogHistoryMemory>()
const observed = new WeakSet<object>()

function memoryOf(router: CatalogRouter) {
  let memory = memories.get(router)
  if (!memory) {
    memory = { action: null, clicked: new Map() }
    memories.set(router, memory)
  }
  if (!observed.has(router)) {
    observed.add(router)
    router.history.subscribe(({ action }: HistorySubscriber) => {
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
    if (memory.action !== 'back') return
    memory.action = null
    const id = memory.clicked.get(entryKey(router.state.location.state))
    if (id) restoreIdRef.current = id
  }, [router])

  function rememberClicked(id: string) {
    const memory = memoryOf(router)
    memory.clicked.set(entryKey(router.state.location.state), id)
  }

  return { restoreIdRef, rememberClicked }
}
