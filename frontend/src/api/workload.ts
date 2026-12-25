// 상단 칩이 읽는 내 작업이다. 닫힌 칩은 합계만, 펼친 팝오버는 목록까지 읽는다.
import { type QueryClient, queryOptions } from '@tanstack/react-query'

import { AccountError, consoleRequest } from './accounts'
import type { Workload, WorkloadJob, WorkloadView } from './schema.gen'

const workloadTimeout = 10_000

/** `startedAt`과 `readAt`은 화면의 단조 시계 값이다. 둘의 차가 서버가 센 경과 시간이다. */
export type ListedJob = WorkloadJob & { startedAt: number; readAt: number }

/** 첫 페이지의 합계에 불러온 페이지의 작업을 이어 붙인 것이다. */
export interface WorkloadList extends Omit<Workload, 'items' | 'nextPage'> {
  items: ListedJob[]
  nextPage: string | null
  /** 다시 읽을 때도 이만큼 읽는다. */
  pages: number
  /** 마지막으로 읽은 페이지의 첫 작업이다. */
  lastPageFirst: string | undefined
}

type Kind = WorkloadView | 'next'

// 한 탭의 `/me/workload` 요청은 요약(summary)·목록(jobs)·다음 페이지(next)를 합쳐 하나만 돈다. 돌던 요청은 끝까지 읽고
// 다음 읽기가 기다린다. 닫거나 숨거나 계정·범위가 바뀔 때, 요약을 읽는 중에 펼칠 때만 취소한다.
export const workloadKey = (userId: string, view: Kind) => ['workload', userId, view] as const

const keyOf = (userId: string, kind?: Kind) => (kind ? workloadKey(userId, kind) : (['workload', userId] as const))

export function cancelWorkloadReads(client: QueryClient, userId: string, kind?: Kind) {
  void client.cancelQueries({ queryKey: keyOf(userId, kind) })
}

/**
 * 돌고 있는 요청이 있으면 그것이 끝나는 약속이다. 없어질 때까지 되풀이해 기다린 뒤,
 * 다른 읽기가 끼어들지 않게 다음 요청을 바로 보낸다.
 */
export function workloadReading(client: QueryClient, userId: string, kind?: Kind) {
  const reading = client.getQueryCache().findAll({ queryKey: keyOf(userId, kind), fetchStatus: 'fetching' })
  return reading.length ? Promise.allSettled(reading.map(async (query) => void (await query.promise))) : undefined
}

/** 늦게 온 답을 반영하는지다. 같은 계정·접근 범위이고, 적용한 값과 신호가 알린 버전보다 앞서지 않아야 한다. */
export function applies(applied: number, required: number, response: number, sameScope: boolean) {
  return sameScope && response >= applied && response >= required
}

/** 신호가 알린 버전이다. 계정마다 따로 센다. 답은 요청을 보낼 때의 값과 비교한다. */
const requiredVersions = new WeakMap<QueryClient, Map<string, number>>()
const requiredVersion = (client: QueryClient, userId: string) => requiredVersions.get(client)?.get(userId) ?? 0

export function requireWorkload(client: QueryClient, userId: string, version: number) {
  const versions = requiredVersions.get(client) ?? new Map<string, number>()
  requiredVersions.set(client, versions.set(userId, Math.max(requiredVersion(client, userId), version)))
}

/** 계정이 바뀌면 앞 계정에서 받은 버전을 지운다. */
export function forgetWorkload(client: QueryClient) {
  requiredVersions.delete(client)
}

type Read = Pick<Workload, 'version' | 'asOf'>

function replaces(required: number, applied: Read | undefined, response: Read) {
  // 계정과 접근 범위가 바뀌면 값을 지우고 다시 읽으므로, 남아 있는 값은 같은 범위다.
  if (!applies(applied?.version ?? 0, required, response.version, true)) return false
  // 같은 버전이면 더 오래전에 센 값으로 돌아가지 않는다.
  return !applied || response.version > applied.version || Date.parse(response.asOf) >= Date.parse(applied.asOf)
}

/** 쓸 수 없는 답이면 읽어 둔 값을 둔다. 받은 값이 없으면 읽지 못한 것이다. */
function kept<T>(applied: T | undefined): T {
  if (applied === undefined) throw new Error('stale workload')
  return applied
}

function read(view: WorkloadView, pageAfter: string | null, signal: AbortSignal | undefined) {
  const search = new URLSearchParams({ view })
  if (pageAfter) search.set('pageAfter', pageAfter)
  const limit = AbortSignal.timeout(workloadTimeout)
  return consoleRequest<Workload>(
    `/me/workload?${search.toString()}`,
    'GET',
    undefined,
    signal ? AbortSignal.any([signal, limit]) : limit,
  )
}

// 닫힌 칩과 펼친 팝오버는 신호를 받을 때만 다시 읽는다.
const onSignalOnly = {
  staleTime: Infinity,
  retry: false,
  // 브라우저가 오프라인이어도 요청해야 서버에 닿는지 알 수 있다.
  networkMode: 'always',
  refetchOnWindowFocus: false,
  refetchOnReconnect: false,
} as const

export const workloadSummaryQuery = (userId: string) =>
  queryOptions({
    ...onSignalOnly,
    queryKey: workloadKey(userId, 'summary'),
    queryFn: async ({ client, queryKey, signal }): Promise<Workload> => {
      const required = requiredVersion(client, userId)
      const response = await read('summary', null, signal)
      const applied = client.getQueryData<Workload>(queryKey)
      return replaces(required, applied, response) ? response : kept(applied)
    },
  })

function listed(response: Workload): ListedJob[] {
  const readAt = performance.now()
  const asOf = Date.parse(response.asOf)
  return (response.items ?? []).map((job) => ({
    ...job,
    readAt,
    startedAt: readAt - Math.max(0, asOf - Date.parse(job.since)),
  }))
}

/** 다음 페이지를 이어 붙인다. 페이지 사이에 순서가 바뀌면 같은 작업이 두 번 올 수 있다. */
function appended(list: WorkloadList, response: Workload): WorkloadList {
  const known = new Set(list.items.map((job) => job.jobId))
  const added = listed(response).filter((job) => !known.has(job.jobId))
  return {
    ...list,
    items: [...list.items, ...added],
    nextPage: response.nextPage ?? null,
    pages: list.pages + 1,
    lastPageFirst: added[0]?.jobId,
  }
}

/** 목록에서 읽은 합계는 닫힌 칩의 값이기도 하다. */
function shareTotals(client: QueryClient, userId: string, response: Workload) {
  client.setQueryData<Workload>(workloadKey(userId, 'summary'), (applied) => {
    // 요청을 보낼 때의 버전은 목록을 받으며 이미 확인했다.
    if (applied && !replaces(0, applied, response)) return applied
    const totals: Workload = { ...response, view: 'summary' }
    delete totals.items
    delete totals.nextPage
    return totals
  })
}

const rejectedPage = (error: unknown) => error instanceof AccountError && error.code === 'INVALID_PAYLOAD'

/** 첫 페이지부터 `pages`쪽까지 읽는다. 중간에 페이지 키가 거절되면 첫 페이지부터 한 번 다시 읽는다. */
async function readList(client: QueryClient, userId: string, signal: AbortSignal, pages: number) {
  for (let attempt = 1; ; attempt += 1) {
    const required = requiredVersion(client, userId)
    const first = await read('jobs', null, signal)
    const applied = client.getQueryData<WorkloadList>(workloadKey(userId, 'jobs'))
    if (!replaces(required, applied, first)) return kept(applied)
    shareTotals(client, userId, first)
    const items = listed(first)
    let list: WorkloadList = {
      ...first,
      items,
      nextPage: first.nextPage ?? null,
      pages: 1,
      lastPageFirst: items[0]?.jobId,
    }
    try {
      while (list.pages < pages && list.nextPage) list = appended(list, await read('jobs', list.nextPage, signal))
      return list
    } catch (error) {
      if (attempt > 1 || !rejectedPage(error)) throw error
    }
  }
}

export const workloadListQuery = (userId: string) =>
  queryOptions({
    ...onSignalOnly,
    queryKey: workloadKey(userId, 'jobs'),
    // 펼칠 때는 항상 첫 페이지를 새로 읽는다.
    gcTime: 0,
    queryFn: async ({ client, queryKey, signal }): Promise<WorkloadList> => {
      // 요약을 읽는 중에 펼쳤으면 그 요청은 버린다. 목록이 합계까지 읽는다.
      cancelWorkloadReads(client, userId, 'summary')
      // 다음 페이지를 읽는 중이면 그 페이지를 붙인 뒤의 쪽수로 읽는다.
      await workloadReading(client, userId, 'next')
      signal.throwIfAborted()
      return readList(client, userId, signal, client.getQueryData<WorkloadList>(queryKey)?.pages ?? 1)
    },
  })

/**
 * 다음 페이지를 이어 붙이고 그 페이지의 첫 작업을 돌려준다. 이어 붙일 첫 페이지가 그사이 바뀌었으면 붙이지 않는다.
 * 페이지 키가 거절되면 첫 페이지부터 같은 쪽까지 다시 읽는다. 실패하면 읽어 둔 목록은 그대로다.
 */
export async function readNextWorkloadPage(client: QueryClient, userId: string): Promise<ListedJob | undefined> {
  const listKey = workloadKey(userId, 'jobs')
  // 돌던 읽기가 있으면 끝난 뒤의 목록에 이어 붙인다.
  for (let busy = workloadReading(client, userId); busy; busy = workloadReading(client, userId)) await busy
  const before = client.getQueryData<WorkloadList>(listKey)
  // 기다리는 사이에 닫았거나 읽을 수 없게 됐으면 보내지 않는다.
  if (!before?.nextPage || !client.getQueryCache().find({ queryKey: listKey, exact: true })?.isActive())
    return undefined
  // 취소된 요청이 앞 답을 돌려주지 않게 비운다.
  client.removeQueries({ queryKey: workloadKey(userId, 'next') })
  const first = await client.fetchQuery({
    queryKey: [...workloadKey(userId, 'next'), before.nextPage, before.pages] as const,
    gcTime: 0,
    staleTime: 0,
    retry: false,
    networkMode: 'always',
    queryFn: async ({ client, queryKey: [, , , pageAfter, pages], signal }): Promise<ListedJob | null> => {
      // 요청을 보내는 지금의 목록이 이어 붙일 첫 페이지다.
      const list = kept(client.getQueryData<WorkloadList>(workloadKey(userId, 'jobs')))
      const required = requiredVersion(client, userId)
      let next: WorkloadList
      try {
        const response = await read('jobs', pageAfter, signal)
        next = replaces(required, list, response) ? appended(list, response) : list
      } catch (error) {
        if (!rejectedPage(error)) throw error
        next = await readList(client, userId, signal, pages + 1)
      }
      if (client.getQueryData(workloadKey(userId, 'jobs')) !== list) return null
      // 이 요청을 기다리던 읽기가 붙인 쪽까지 읽도록 여기서 반영한다.
      client.setQueryData<WorkloadList>(workloadKey(userId, 'jobs'), next)
      const added = next.pages > pages ? next.items.find((job) => job.jobId === next.lastPageFirst) : undefined
      return added ?? null
    },
  })
  return first ?? undefined
}

/** 작업의 구성이나 순서가 바뀌었다. 다음에 첫 페이지부터 읽는다. */
export function restartWorkloadList(client: QueryClient, userId: string) {
  const queryKey = workloadKey(userId, 'jobs')
  const state = client.getQueryState<WorkloadList>(queryKey)
  if (!state?.data) return
  client.setQueryData<WorkloadList>(queryKey, { ...state.data, pages: 1 }, { updatedAt: state.dataUpdatedAt })
}
