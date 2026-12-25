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

// 한 탭의 `/me/workload` 요청은 요약(summary)·목록(jobs)·다음 페이지(next)를 합쳐 하나만 돈다.
// 새로 읽기 시작하거나 신호를 받거나, 닫거나 숨거나, 계정·범위가 바뀌면 돌던 요청을 취소한다.
export const workloadKey = (userId: string, view: WorkloadView | 'next') => ['workload', userId, view] as const

export function cancelWorkloadReads(client: QueryClient, userId: string, except?: WorkloadView | 'next') {
  void client.cancelQueries({ queryKey: ['workload', userId], predicate: (query) => query.queryKey[2] !== except })
}

/** 늦게 온 답을 반영하는지다. 같은 계정·접근 범위이고, 적용한 값과 신호가 알린 버전보다 앞서지 않아야 한다. */
export function applies(applied: number, required: number, response: number, sameScope: boolean) {
  return sameScope && response >= applied && response >= required
}

/** 신호가 알린 버전이다. 계정마다 따로 센다. */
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

function replaces(client: QueryClient, userId: string, applied: Read | undefined, response: Read) {
  // 계정과 접근 범위가 바뀌면 값을 지우고 다시 읽으므로, 남아 있는 값은 같은 범위다.
  if (!applies(applied?.version ?? 0, requiredVersion(client, userId), response.version, true)) return false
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
      cancelWorkloadReads(client, userId, 'summary')
      const response = await read('summary', null, signal)
      const applied = client.getQueryData<Workload>(queryKey)
      return replaces(client, userId, applied, response) ? response : kept(applied)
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
    if (applied && !replaces(client, userId, applied, response)) return applied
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
    const first = await read('jobs', null, signal)
    const applied = client.getQueryData<WorkloadList>(workloadKey(userId, 'jobs'))
    if (!replaces(client, userId, applied, first)) return kept(applied)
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
    queryFn: ({ client, queryKey, signal }): Promise<WorkloadList> => {
      cancelWorkloadReads(client, userId, 'jobs')
      return readList(client, userId, signal, client.getQueryData<WorkloadList>(queryKey)?.pages ?? 1)
    },
  })

/**
 * 다음 페이지를 이어 붙이고 그 페이지의 첫 작업을 돌려준다. 이어 붙일 첫 페이지가 그사이 바뀌었으면 붙이지 않는다.
 * 페이지 키가 거절되면 첫 페이지부터 같은 쪽까지 다시 읽는다. 실패하면 읽어 둔 목록은 그대로다.
 */
export async function readNextWorkloadPage(client: QueryClient, userId: string): Promise<ListedJob | undefined> {
  const listKey = workloadKey(userId, 'jobs')
  // 목록을 다시 읽는 중이면 그 답에 이어 붙인다.
  await client.refetchQueries({ queryKey: listKey, exact: true, fetchStatus: 'fetching' }, { cancelRefetch: false })
  const before = client.getQueryData<WorkloadList>(listKey)
  if (!before?.nextPage) return undefined
  // 취소된 요청이 앞 답을 돌려주지 않게 비운다.
  client.removeQueries({ queryKey: workloadKey(userId, 'next') })
  const next = await client.fetchQuery({
    queryKey: [...workloadKey(userId, 'next'), before.nextPage, before.pages] as const,
    gcTime: 0,
    staleTime: 0,
    retry: false,
    networkMode: 'always',
    queryFn: async ({ client, queryKey: [, , , pageAfter, pages], signal }): Promise<WorkloadList> => {
      cancelWorkloadReads(client, userId, 'next')
      // 요청을 보내는 지금의 목록이 이어 붙일 첫 페이지다.
      const list = kept(client.getQueryData<WorkloadList>(workloadKey(userId, 'jobs')))
      try {
        const response = await read('jobs', pageAfter, signal)
        return replaces(client, userId, list, response) ? appended(list, response) : list
      } catch (error) {
        if (!rejectedPage(error)) throw error
        return readList(client, userId, signal, pages + 1)
      }
    },
  })
  if (client.getQueryData(listKey) !== before) return undefined
  client.setQueryData<WorkloadList>(listKey, next)
  return next.pages > before.pages ? next.items.find((job) => job.jobId === next.lastPageFirst) : undefined
}

/** 작업의 구성이나 순서가 바뀌었다. 다음에 첫 페이지부터 읽는다. */
export function restartWorkloadList(client: QueryClient, userId: string) {
  const queryKey = workloadKey(userId, 'jobs')
  const state = client.getQueryState<WorkloadList>(queryKey)
  if (!state?.data) return
  client.setQueryData<WorkloadList>(queryKey, { ...state.data, pages: 1 }, { updatedAt: state.dataUpdatedAt })
}
