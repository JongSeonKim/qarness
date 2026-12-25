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
  /** 보일 쪽 수다. 읽을 때는 첫 쪽부터 이만큼 읽고, 「다음 작업 보기」가 하나 늘린다. */
  pages: number
  /** `items`에 담은 쪽 수다. */
  read: number
  /** 마지막으로 읽은 쪽의 첫 작업이다. */
  lastPageFirst: string | undefined
  /** 「다음 작업 보기」로 읽지 못했다. */
  failed?: boolean
}

// 한 탭의 `/me/workload` 요청은 요약(summary)과 목록(jobs)을 합쳐 하나만 돈다. 돌던 요청은 끝까지 읽는다.
// 닫거나 숨거나 계정·범위가 바뀔 때, 요약을 읽는 중에 펼칠 때만 취소한다.
export const workloadKey = (userId: string, view: WorkloadView) => ['workload', userId, view] as const

export function cancelWorkloadReads(client: QueryClient, userId: string, view?: WorkloadView) {
  void client.cancelQueries({ queryKey: view ? workloadKey(userId, view) : ['workload', userId] })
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

/** 다음 페이지를 이어 붙인다. 페이지 사이에 순서가 바뀌면 같은 작업이 두 번 올 수 있다. */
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

/** 첫 쪽부터 `wanted`쪽까지 읽는다. 중간에 페이지 키가 거절되면 첫 쪽부터 한 번 다시 읽는다. */
async function readList(client: QueryClient, userId: string, signal: AbortSignal, wanted: () => number) {
  for (let attempt = 1; ; attempt += 1) {
    const required = requiredVersion(client, userId)
    const first = await request('jobs', null, signal)
    // 답이 온 뒤에 취소됐으면 캐시에 쓰지 않는다.
    signal.throwIfAborted()
    const applied = client.getQueryData<WorkloadList>(workloadKey(userId, 'jobs'))
    if (!replaces(required, applied, first)) {
      // 다음 쪽을 기다리고 있었으면 읽지 못한 것이다.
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
      // 읽는 동안 「다음 작업 보기」를 누르면 그 쪽까지 이어 읽는다.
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
    // 펼칠 때는 항상 첫 페이지를 새로 읽는다.
    gcTime: 0,
    queryFn: async ({ client, queryKey, signal }): Promise<WorkloadList> => {
      // 요약을 읽는 중에 펼쳤으면 그 요청은 버린다. 목록이 합계까지 읽는다.
      cancelWorkloadReads(client, userId, 'summary')
      const held = () => client.getQueryData<WorkloadList>(queryKey)
      try {
        return await readList(client, userId, signal, () => held()?.pages ?? 1)
      } catch (error) {
        const list = held()
        // 「다음 작업 보기」로 읽다 실패하면 받은 줄과 앞의 쪽 수를 그대로 둔다.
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

/**
 * 보일 쪽을 하나 늘려 목록을 읽고, 새로 나온 쪽의 첫 작업을 돌려준다. 이미 읽는 중이면 그 읽기가 늘린 쪽까지 읽는다.
 */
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

/** 작업의 구성이나 순서가 바뀌었다. 다음에 첫 페이지부터 읽는다. */
export function restartWorkloadList(client: QueryClient, userId: string) {
  showPages(client, userId, { pages: 1 })
}
