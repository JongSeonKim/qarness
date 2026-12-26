import { type QueryClient, queryOptions } from '@tanstack/react-query'

import { AccountError, consoleRequest } from './accounts'
import type { Workload, WorkloadJob, WorkloadView } from './schema.gen'

const workloadTimeout = 10_000

/** `startedAt`과 `readAt`은 화면의 단조 시계 값이다. 둘의 차가 서버가 센 경과 시간이다. */
export type ListedJob = WorkloadJob & { startedAt: number; readAt: number }

export interface WorkloadList extends Omit<Workload, 'items' | 'nextPage'> {
  items: ListedJob[]
  nextPage: string | null
  pages: number
  read: number
  lastPageFirst: string | undefined
  failed?: boolean
}

// 요약과 목록이 같은 합계를 갱신하므로 한 탭에서 두 요청을 동시에 보내지 않는다.
export const workloadKey = (userId: string, view: WorkloadView) => ['workload', userId, view] as const

export function cancelWorkloadReads(client: QueryClient, userId: string, view?: WorkloadView) {
  void client.cancelQueries({ queryKey: view ? workloadKey(userId, view) : ['workload', userId] })
}

export function applies(applied: number, required: number, response: number, sameScope: boolean) {
  return sameScope && response >= applied && response >= required
}

// 읽는 도중에 온 신호는 다음 조회가 반영하므로 요청 시점의 버전과 비교한다.
const requiredVersions = new WeakMap<QueryClient, Map<string, number>>()
const requiredVersion = (client: QueryClient, userId: string) => requiredVersions.get(client)?.get(userId) ?? 0

export function requireWorkload(client: QueryClient, userId: string, version: number) {
  const versions = requiredVersions.get(client) ?? new Map<string, number>()
  requiredVersions.set(client, versions.set(userId, Math.max(requiredVersion(client, userId), version)))
}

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

/** 답은 왔지만 알던 버전보다 낮아 쓸 수 없다. 서버에 닿지 않은 것은 아니다. */
const staleResponse = () => new AccountError('STALE_RESPONSE', 0, 200)

function request(view: WorkloadView, pageAfter: string | null, signal: AbortSignal | undefined) {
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
      const response = await request('summary', null, signal)
      const applied = client.getQueryData<Workload>(queryKey)
      if (replaces(required, applied, response)) return response
      if (!applied) throw staleResponse()
      return applied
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

// 페이지 사이에 순서가 바뀌면 같은 작업이 두 번 올 수 있다.
function appended(list: WorkloadList, response: Workload): WorkloadList {
  const known = new Set(list.items.map((job) => job.jobId))
  const added = listed(response).filter((job) => !known.has(job.jobId))
  return {
    ...list,
    items: [...list.items, ...added],
    nextPage: response.nextPage ?? null,
    read: list.read + 1,
    lastPageFirst: added[0]?.jobId,
  }
}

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

async function readList(client: QueryClient, userId: string, signal: AbortSignal, wanted: () => number) {
  for (let attempt = 1; ; attempt += 1) {
    const required = requiredVersion(client, userId)
    const first = await request('jobs', null, signal)
    // 응답 직후 취소된 요청이 지운 합계를 캐시에 다시 쓰지 못하게 한다.
    signal.throwIfAborted()
    const applied = client.getQueryData<WorkloadList>(workloadKey(userId, 'jobs'))
    if (!replaces(required, applied, first)) {
      if (applied && applied.pages <= applied.read) return applied
      throw staleResponse()
    }
    shareTotals(client, userId, first)
    const items = listed(first)
    let list: WorkloadList = {
      ...first,
      items,
      nextPage: first.nextPage ?? null,
      pages: 1,
      read: 1,
      lastPageFirst: items[0]?.jobId,
    }
    try {
      while (list.read < wanted() && list.nextPage) {
        list = appended(list, await request('jobs', list.nextPage, signal))
      }
      return { ...list, pages: list.read }
    } catch (error) {
      if (attempt > 1 || !rejectedPage(error)) throw error
    }
  }
}

export const workloadListQuery = (userId: string) =>
  queryOptions({
    ...onSignalOnly,
    queryKey: workloadKey(userId, 'jobs'),
    // 펼칠 때마다 첫 페이지를 새로 읽도록 닫으면 캐시를 버린다.
    gcTime: 0,
    queryFn: async ({ client, queryKey, signal }): Promise<WorkloadList> => {
      // 목록도 합계를 읽으므로 진행 중인 요약과 경합하지 않게 한다.
      cancelWorkloadReads(client, userId, 'summary')
      const held = () => client.getQueryData<WorkloadList>(queryKey)
      try {
        return await readList(client, userId, signal, () => held()?.pages ?? 1)
      } catch (error) {
        const list = held()
        if (!signal.aborted && list && list.pages > list.read) return { ...list, pages: list.read, failed: true }
        throw error
      }
    },
  })

function showPages(client: QueryClient, userId: string, change: Pick<WorkloadList, 'pages'> & { failed?: boolean }) {
  const queryKey = workloadKey(userId, 'jobs')
  const state = client.getQueryState<WorkloadList>(queryKey)
  if (!state?.data) return
  client.setQueryData<WorkloadList>(queryKey, { ...state.data, ...change }, { updatedAt: state.dataUpdatedAt })
}

export async function readNextWorkloadPage(client: QueryClient, userId: string): Promise<ListedJob | undefined> {
  const queryKey = workloadKey(userId, 'jobs')
  const before = client.getQueryData<WorkloadList>(queryKey)
  if (!before?.nextPage) return undefined
  showPages(client, userId, { pages: before.read + 1, failed: false })
  await client.refetchQueries({ queryKey, exact: true }, { cancelRefetch: false })
  const list = client.getQueryData<WorkloadList>(queryKey)
  if (!list || list.read <= before.read) return undefined
  return list.items.find((job) => job.jobId === list.lastPageFirst)
}

export function restartWorkloadList(client: QueryClient, userId: string) {
  showPages(client, userId, { pages: 1 })
}
