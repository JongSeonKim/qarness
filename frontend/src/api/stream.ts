export interface StreamChange {
  scope: 'project' | 'self'
  seq: number
  type: string
  entityId: string
  version: number
  recordedAt: string
  projectId?: string
  generation?: number
  impact?: 'summary' | 'detail'
}

export type ResetReason = 'gap' | 'expired' | 'scope_changed' | 'invalid_cursor'

export interface StreamHandlers {
  open: () => void
  change: (change: StreamChange, cursor: string) => void
  heartbeat: () => void
  reset: (reason: ResetReason) => void
  error: () => void
}

// 브라우저의 자동 재연결을 막으려면 연결이 끝나도 호출자가 close를 불러야 한다.
export function openStream(
  { projectId, after }: { projectId: string | null; after: string | null },
  handlers: StreamHandlers,
) {
  const query = new URLSearchParams()
  if (projectId) query.set('projectId', projectId)
  if (after) query.set('after', after)
  const search = query.toString()
  const source = new EventSource('/api/v1/console/events' + (search ? '?' + search : ''))
  const data = <T>(event: Event) => JSON.parse((event as MessageEvent<string>).data) as T
  source.addEventListener('open', () => handlers.open())
  source.addEventListener('error', () => handlers.error())
  source.addEventListener('heartbeat', () => handlers.heartbeat())
  source.addEventListener('change', (event) =>
    handlers.change(data<StreamChange>(event), (event as MessageEvent<string>).lastEventId),
  )
  source.addEventListener('reset', (event) => handlers.reset(data<{ reason: ResetReason }>(event).reason))
  return () => source.close()
}
