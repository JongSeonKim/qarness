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
}

export const workloadKey = (userId: string, view: WorkloadView) => ['workload', userId, view] as const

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

type Read = Pick<Workload, 'version' | 'asOf'>

function replaces(client: QueryClient, userId: string, applied: Read | undefined, response: Read) {
  if (!applied) return true
  // 계정과 접근 범위가 바뀌면 값을 지우고 다시 읽으므로, 남아 있는 값은 같은 범위다.
  if (!applies(applied.version, requiredVersion(client, userId), response.version, true)) return false
  // 같은 버전이면 더 오래전에 센 값으로 돌아가지 않는다.
  return response.version > applied.version || Date.parse(response.asOf) >= Date.parse(applied.asOf)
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
      const response = await read('summary', null, signal)
      const applied = client.getQueryData<Workload>(queryKey)
      return applied && !replaces(client, userId, applied, response) ? applied : response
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

/** 페이지 사이에 순서가 바뀌면 같은 작업이 두 번 올 수 있다. */
function joined(items: ListedJob[], more: ListedJob[]) {
  const known = new Set(items.map((job) => job.jobId))
  return [...items, ...more.filter((job) => !known.has(job.jobId))]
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

export const workloadListQuery = (userId: string) =>
  queryOptions({
    ...onSignalOnly,
    queryKey: workloadKey(userId, 'jobs'),
    // 펼칠 때는 항상 첫 페이지를 새로 읽는다.
    gcTime: 0,
    queryFn: async ({ client, queryKey, signal }): Promise<WorkloadList> => {
      const first = await read('jobs', null, signal)
      const applied = client.getQueryData<WorkloadList>(queryKey)
      if (applied && !replaces(client, userId, applied, first)) return applied
      shareTotals(client, userId, first)
      let items = listed(first)
      let nextPage = first.nextPage ?? null
      let pages = 1
      // 첫 페이지를 읽는 동안 더 불러온 페이지까지 읽는다.
      const wanted = client.getQueryData<WorkloadList>(queryKey)?.pages ?? 1
      while (pages < wanted && nextPage) {
        let page: Workload
        try {
          page = await read('jobs', nextPage, signal)
        } catch (error) {
          if (rejectedPage(error)) break
          throw error
        }
        items = joined(items, listed(page))
        nextPage = page.nextPage ?? null
        pages += 1
      }
      return { ...first, items, nextPage, pages }
    },
  })

/** 다음 페이지를 이어 붙인다. 페이지 키가 거절되면 첫 페이지부터 같은 만큼 다시 읽는다. */
export async function readNextWorkloadPage(client: QueryClient, userId: string) {
  const queryKey = workloadKey(userId, 'jobs')
  const before = client.getQueryData<WorkloadList>(queryKey)
  if (!before?.nextPage) return
  let page: Workload | undefined
  try {
    page = await read('jobs', before.nextPage, undefined)
  } catch (error) {
    if (!rejectedPage(error)) throw error
  }
  const now = client.getQueryData<WorkloadList>(queryKey)
  if (!now) return
  const pages = before.pages + 1
  // 그사이 목록을 다시 읽었으면 앞 목록의 키로 받은 페이지를 붙이지 않는다.
  if (page && now.asOf === before.asOf) {
    client.setQueryData<WorkloadList>(queryKey, {
      ...now,
      items: joined(now.items, listed(page)),
      nextPage: page.nextPage ?? null,
      pages,
    })
    return
  }
  client.setQueryData<WorkloadList>(queryKey, { ...now, pages })
  await client.refetchQueries({ queryKey, exact: true }, { throwOnError: true })
}

/** 작업의 구성이나 순서가 바뀌었다. 다음에 첫 페이지부터 읽는다. */
export function restartWorkloadList(client: QueryClient, userId: string) {
  const queryKey = workloadKey(userId, 'jobs')
  const state = client.getQueryState<WorkloadList>(queryKey)
  if (!state?.data) return
  client.setQueryData<WorkloadList>(queryKey, { ...state.data, pages: 1 }, { updatedAt: state.dataUpdatedAt })
}
