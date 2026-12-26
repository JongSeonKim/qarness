import { focusManager } from '@tanstack/react-query'
import { useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from 'react'

import { readProposals } from '@/api/proposals'
import type { ProposalSummary } from '@/api/schema.gen'
import { useServerConnection } from '@/domain/environment-context'
import { objectParticle } from '@/domain/korean-particle'

import type { CatalogKind } from './catalog-notice'
import { isCatalogAccessDenied } from './catalog-refusal'

export interface PendingProposals {
  items: ProposalSummary[]
  // 저장이 거절된 뒤에 시작한 조회가 성공하기 전에는 건수를 모른 채 저장을 막는다.
  rejection: 'reading' | 'unread' | null
}

export type PendingSource = 'enter' | 'return' | 'reconnect' | 'rejected'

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
  projectId,
  kind,
  itemId,
  onRead,
  onRefused,
}: {
  projectId: string
  kind: CatalogKind
  itemId: string | undefined
  onRead: (previous: PendingProposals, next: PendingProposals, source: PendingSource, failed: boolean) => void
  onRefused: (error: unknown) => void
}) {
  const [state, setState] = useState(NONE)
  const latest = useRef(NONE)
  const request = useRef<{ controller: AbortController; source: PendingSource } | null>(null)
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

  // 앞선 요청의 응답은 그 뒤에 결정되거나 생긴 제안을 모를 수 있어 버린다.
  function read(cause: PendingSource) {
    if (!itemId) return
    // 탭에 돌아오면 초점과 연결 복구가 겹친다. 복귀 조회를 대신하는 조회는 복귀 조회의 규칙을 잇는다.
    const source = cause === 'reconnect' && request.current?.source === 'return' ? 'return' : cause
    request.current?.controller.abort()
    const controller = new AbortController()
    request.current = { controller, source }
    readProposals(projectId, { tab: 'pending', entity: kind, targetId: itemId }, controller.signal).then(
      ({ items }) => {
        if (controller.signal.aborted) return
        request.current = null
        apply({ items, rejection: null }, source)
      },
      (error: unknown) => {
        if (controller.signal.aborted) return
        request.current = null
        if (isCatalogAccessDenied(error)) handlers.current.onRefused(error)
        // 실패로 저장을 여는 것은 창에 돌아와 읽은 조회뿐이다.
        const { items, rejection } = latest.current
        const kept: PendingProposals = { items, rejection: rejection && 'unread' }
        const opened: PendingProposals = { items: [], rejection: source === 'rejected' ? 'unread' : null }
        apply(source === 'reconnect' ? kept : opened, source, true)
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
      request.current?.controller.abort()
      request.current = null
      unsubscribe()
      window.removeEventListener('focus', returned)
    }
  }, [itemId])

  // 끊긴 동안 실패한 조회는 초점 이동 없이 연결이 돌아온 것만으로는 다시 읽히지 않는다.
  const { writeBlocked } = useServerConnection()
  const wasBlocked = useRef(writeBlocked)
  useEffect(() => {
    if (wasBlocked.current && !writeBlocked) readOnEvent('reconnect')
    wasBlocked.current = writeBlocked
  }, [writeBlocked])

  function reject() {
    apply({ items: [], rejection: 'reading' }, 'rejected')
    read('rejected')
  }

  return { state, reject }
}
