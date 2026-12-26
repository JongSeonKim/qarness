import { focusManager, useQueryClient } from '@tanstack/react-query'
import { useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from 'react'

import { proposalList } from '@/api/proposals'
import type { ProposalSummary } from '@/api/schema.gen'
import { objectParticle } from '@/domain/korean-particle'

import type { CatalogKind } from './catalog-notice'
import { isCatalogAccessDenied } from './catalog-refusal'

export interface PendingProposals {
  items: ProposalSummary[]
  // 저장이 거절된 뒤에 시작한 조회가 성공하기 전에는 건수를 모른 채 저장을 막는다.
  rejection: 'reading' | 'unread' | null
}

export type PendingSource = 'enter' | 'return' | 'rejected'

const NONE: PendingProposals = { items: [], rejection: null }

export function blocksSave({ items, rejection }: PendingProposals) {
  return rejection !== null || items.length > 0
}

export function pendingMessage({ items, rejection }: PendingProposals) {
  if (rejection !== null) return '제안을 결정해야 저장할 수 있습니다.'
  const only = items.length === 1 ? items[0] : undefined
  if (!only) return `제안 ${items.length}건을 결정해야 저장할 수 있습니다.`
  return `제안 ${only.proposalKey}${objectParticle(only.proposalKey)} 결정해야 저장할 수 있습니다.`
}

export function usePendingProposals({
  userId,
  projectId,
  kind,
  itemId,
  onRead,
  onRefused,
}: {
  userId: string
  projectId: string
  kind: CatalogKind
  itemId: string | undefined
  onRead: (previous: PendingProposals, next: PendingProposals, source: PendingSource, failed: boolean) => void
  onRefused: () => void
}) {
  const client = useQueryClient()
  const [state, setState] = useState(NONE)
  const latest = useRef(NONE)
  const sequence = useRef(0)
  const handlers = useRef({ onRead, onRefused })
  useLayoutEffect(() => {
    handlers.current = { onRead, onRefused }
  })

  function apply(next: PendingProposals, source: PendingSource, failed = false) {
    const previous = latest.current
    latest.current = next
    handlers.current.onRead(previous, next, source, failed)
    setState(next)
  }

  function pendingOptions() {
    return proposalList(userId, projectId, { tab: 'pending', entity: kind, targetId: itemId })
  }

  function read(source: PendingSource) {
    if (!itemId || (source === 'return' && latest.current.rejection === 'reading')) return
    const request = ++sequence.current
    client.fetchQuery({ ...pendingOptions(), staleTime: 0, gcTime: 0, retry: false }).then(
      ({ items }) => {
        if (request === sequence.current) apply({ items, rejection: null }, source)
      },
      (error: unknown) => {
        if (request !== sequence.current) return
        if (isCatalogAccessDenied(error)) handlers.current.onRefused()
        apply({ items: [], rejection: source === 'rejected' ? 'unread' : null }, source, true)
      },
    )
  }

  const readOnEvent = useEffectEvent(read)
  useEffect(() => {
    readOnEvent('enter')
    const returned = () => readOnEvent('return')
    // TanStack Query의 초점 관리는 `visibilitychange`만 들어, 나란히 둔 창을 오가는 경우를 놓친다.
    const unsubscribe = focusManager.subscribe((focused) => {
      if (focused) returned()
    })
    window.addEventListener('focus', returned)
    return () => {
      sequence.current += 1
      unsubscribe()
      window.removeEventListener('focus', returned)
    }
  }, [itemId])

  function reject() {
    apply({ items: [], rejection: 'reading' }, 'rejected')
    // 거절 전에 시작한 조회는 거절의 원인이 된 제안을 모를 수 있다.
    void client.cancelQueries({ queryKey: pendingOptions().queryKey, exact: true }).then(() => read('rejected'))
  }

  return { state, reject }
}
