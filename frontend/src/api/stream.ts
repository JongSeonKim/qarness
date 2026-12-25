// 변경 신호의 SSE 연결이다. 이벤트 형식은 OpenAPI에 없어 서버 계약대로 적는다.

export interface StreamChange {
  scope: 'project' | 'self'
  seq: number
  type: string
  /** 프로젝트 신호는 바뀐 회차·Run·제안이고, 개인 신호는 본인 계정이다. */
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
  /** `cursor`는 이 신호까지 받았을 때 이어받을 위치다. */
  change: (change: StreamChange, cursor: string) => void
  heartbeat: () => void
  reset: (reason: ResetReason) => void
  error: () => void
}

/** 한 번 연결한다. 끝나도 브라우저가 다시 잇지 않게, 받은 쪽이 `close`를 부른다. */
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
