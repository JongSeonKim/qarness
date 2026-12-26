import { type QueryClient, type QueryFunction, type QueryKey, queryOptions, skipToken } from '@tanstack/react-query'

import { blockQueries, withAccessBlocked } from './access-blocked'
import { AccountError, consoleFile, consoleRequest, consoleWrite, writeTimeout } from './accounts'
import type {
  AddCases,
  Batch,
  BatchResult,
  CancelWaiting,
  CaseRuns,
  CasesAdded,
  ChooseProfile,
  ChosenProfile,
  Cleanup,
  ExecutionView,
  Reason,
  ReplaceAssignees,
  RoundAssignees,
  RoundCreate,
  RoundCreated,
  RoundOptions,
  RoundPhase,
  RoundView,
  RunDetail,
  RunHistory,
  StopView,
  WaitingCancelled,
} from './schema.gen'

export const roundKey = (user: string, project: string) => ['rounds', user, project] as const

export function discardRounds(client: QueryClient, user: string, project: string) {
  for (const kind of ['rounds', 'round-options', 'run-accepted']) {
    client.removeQueries({ queryKey: [kind, user, project], type: 'inactive' })
  }
}

// 할당이 없을 때의 404와 화면에서 만든 NOT_FOUND(상태 0)를 구별해야 한다.
const isProjectDenied = (error: unknown) =>
  error instanceof AccountError && (error.code === 'FORBIDDEN' || (error.code === 'NOT_FOUND' && error.status === 404))

function discardingOnDenial<TData, TQueryKey extends QueryKey>(
  user: string,
  project: string,
  queryFn: QueryFunction<TData, TQueryKey>,
  denied = isProjectDenied,
): QueryFunction<TData, TQueryKey> {
  return async (context) => {
    try {
      return await queryFn(context)
    } catch (error) {
      if (!context.signal.aborted && denied(error)) discardRounds(context.client, user, project)
      throw error
    }
  }
}

function read<T>(project: string, path: string, signal: AbortSignal) {
  return consoleRequest<T>(`/projects/${encodeURIComponent(project)}/${path}`, 'GET', undefined, signal)
}

export function options(user: string, project: string) {
  return queryOptions({
    queryKey: ['round-options', user, project],
    queryFn: withAccessBlocked(
      discardingOnDenial(user, project, ({ signal }) => read<RoundOptions>(project, 'round-options', signal)),
    ),
    retry: false,
    refetchOnWindowFocus: false,
  })
}
function list(project: string, q: string, signal: AbortSignal, filter?: RoundPhase) {
  const query = (q ? '&search=' + encodeURIComponent(q) : '') + (filter ? '&filter=' + filter : '')
  return read<ExecutionView>(project, 'execution-view?screen=S4' + query, signal)
}
export function roundList(user: string, project: string, q: string, filter?: RoundPhase) {
  return queryOptions({
    queryKey: [...roundKey(user, project), 'list', q, ...(filter ? [filter] : [])],
    queryFn: withAccessBlocked(discardingOnDenial(user, project, ({ signal }) => list(project, q, signal, filter))),
    retry: false,
    refetchOnWindowFocus: false,
  })
}
export function homeView(user: string, project: string) {
  return queryOptions({
    queryKey: [...roundKey(user, project), 'home'],
    queryFn: withAccessBlocked(
      discardingOnDenial(user, project, ({ signal }) =>
        read<ExecutionView>(project, 'execution-view?screen=S3', signal),
      ),
    ),
    retry: false,
    refetchOnWindowFocus: false,
  })
}
type Position = Pick<ExecutionView, 'cursor' | 'projectSeq' | 'selfSeq'>
const position = ({ cursor, projectSeq, selfSeq }: ExecutionView): Position => ({ cursor, projectSeq, selfSeq })

export type RoundDetailRow = RoundView & Position & { canWriteRounds: boolean }

const maxRoundNo = 2_147_483_647

export function detail(user: string, project: string, no: string, id?: string) {
  return queryOptions<RoundDetailRow>({
    queryKey: [...roundKey(user, project), 'detail', no, id],
    retry: false,
    refetchOnWindowFocus: false,
    queryFn: withAccessBlocked(
      discardingOnDenial(user, project, async ({ signal }) => {
        if (!/^[1-9]\d*$/.test(no) || Number(no) > maxRoundNo) throw new AccountError('NOT_FOUND', 0)
        const target = id ? 'roundId=' + encodeURIComponent(id) : 'roundNo=' + no
        const data = await read<ExecutionView>(project, 'execution-view?screen=S6&' + target, signal)
        const row = data.rounds[0]
        if (!row || String(row.roundNo) !== no) throw new AccountError('NOT_FOUND', 0)
        return { ...row, ...position(data), canWriteRounds: data.canWriteRounds }
      }),
    ),
  })
}

export type HaltKind = 'cancel' | 'stop' | 'cleanup'

// 상세를 닫았다 열어도 접수한 요청이 남도록 조회 캐시에 둔다.
export function acceptedRun(user: string, project: string, round: string, run: string) {
  return queryOptions<HaltKind>({
    queryKey: ['run-accepted', user, project, round, run],
    queryFn: skipToken,
  })
}

// 패널의 시도 목록과 상세가 어긋나지 않도록 같은 응답을 사용한다.
export function runDetail(user: string, project: string, round: string, run: string) {
  return queryOptions<Position & { round: RoundView; detail: RunDetail }>({
    queryKey: [...roundKey(user, project), 'run', round, run],
    retry: false,
    refetchOnWindowFocus: false,
    queryFn: withAccessBlocked(
      discardingOnDenial(
        user,
        project,
        async ({ signal }) => {
          const data = await read<ExecutionView>(
            project,
            `execution-view?screen=S7&roundId=${encodeURIComponent(round)}&runId=${encodeURIComponent(run)}`,
            signal,
          )
          const row = data.rounds[0]
          if (!row || !data.detail) throw new AccountError('NOT_FOUND', 0)
          return { ...position(data), round: row, detail: data.detail }
        },
        // 이 조회의 404는 회차에 없는 시도일 수 있다.
        (error) => error instanceof AccountError && error.code === 'FORBIDDEN',
      ),
      // 상세만 계속 거절될 때 회차를 가리고 다시 읽는 일이 반복되지 않도록 첫 거절에만 처리한다.
      (client, error) => {
        const details = [...roundKey(user, project), 'detail']
        blockQueries(
          client,
          {
            queryKey: details,
            predicate: (query) => (query.state.data as RoundDetailRow | undefined)?.roundId === round,
          },
          error,
        )
        void client.invalidateQueries({ queryKey: details })
      },
    ),
  })
}

function older(next: Position, applied: Position) {
  return next.projectSeq < applied.projectSeq || next.selfSeq < applied.selfSeq
}

export function caseRuns(user: string, project: string) {
  return queryOptions<CaseRuns>({
    queryKey: [...roundKey(user, project), 'case-runs'],
    meta: { liveEvery: 5_000 },
    retry: false,
    refetchOnWindowFocus: false,
    queryFn: withAccessBlocked(
      discardingOnDenial(user, project, async ({ client, queryKey, signal }) => {
        const data = await read<CaseRuns>(project, 'case-runs', signal)
        const applied = client.getQueryData<CaseRuns>(queryKey)
        return applied && older(data, applied) ? applied : data
      }),
    ),
  })
}

const historyPage = 50

export type CaseHistory = RunHistory & {
  anchor: string | null
  pages: number
}

// 새 실행이 앞에 들어와도 보던 행이 밀려나지 않도록 처음 맨 위였던 실행을 기준으로 센다.
export function shownRuns({ items, anchor, pages }: Pick<CaseHistory, 'items' | 'anchor' | 'pages'>) {
  return (
    pages * historyPage +
    Math.max(
      0,
      items.findIndex((item) => item.attempt.runId === anchor),
    )
  )
}

function readHistory(project: string, tc: string, after: string | null, signal?: AbortSignal) {
  const page = after ? '?pageAfter=' + encodeURIComponent(after) : ''
  return consoleRequest<RunHistory>(
    `/projects/${encodeURIComponent(project)}/test-cases/${encodeURIComponent(tc)}/runs${page}`,
    'GET',
    undefined,
    signal,
  )
}

const wantedPages = new WeakMap<object, number>()

export function caseHistory(user: string, project: string, tc: string) {
  return queryOptions<CaseHistory>({
    queryKey: [...roundKey(user, project), 'case-history', tc],
    meta: { liveEvery: 1_000 },
    retry: false,
    refetchOnWindowFocus: false,
    queryFn: withAccessBlocked(
      discardingOnDenial(user, project, async ({ client, queryKey, signal }) => {
        // 읽는 동안 「더 보기」를 누를 수 있어 쓸 때마다 다시 꺼낸다.
        const held = () => client.getQueryData<CaseHistory>(queryKey)
        const pages = () => {
          const query = client.getQueryCache().find({ queryKey, exact: true })
          return (query && wantedPages.get(query)) ?? held()?.pages ?? 1
        }
        async function readShown(): Promise<CaseHistory> {
          const first = await readHistory(project, tc, null, signal)
          const applied = held()
          if (applied && older(first, applied)) return applied
          const items = [...first.items]
          let { nextPage } = first
          while (nextPage) {
            const anchor = held()?.anchor
            const reached = !anchor || items.some((item) => item.attempt.runId === anchor)
            if (reached && items.length >= shownRuns({ items, anchor: anchor ?? null, pages: pages() })) break
            const page = await readHistory(project, tc, nextPage, signal)
            items.push(...page.items)
            nextPage = page.nextPage
          }
          const anchor = held()?.anchor ?? items[0]?.attempt.runId ?? null
          return { ...first, items, nextPage, anchor, pages: pages() }
        }
        return readShown().catch((error: unknown) => {
          // 다음 쪽의 커서가 거절되면 새 커서를 받도록 첫 쪽부터 한 번 다시 읽는다.
          if (error instanceof AccountError && error.status === 422) return readShown()
          throw error
        })
      }),
    ),
  })
}

export async function showOlderRuns(client: QueryClient, user: string, project: string, tc: string) {
  const config = caseHistory(user, project, tc)
  const query = client.getQueryCache().find({ queryKey: config.queryKey, exact: true })
  const held = client.getQueryData(config.queryKey)
  if (!query || !held) return
  const pages = held.pages + 1
  if (!held.nextPage || held.items.length >= shownRuns({ ...held, pages })) {
    // 읽지 않았으므로 다시 읽는 간격은 앞 읽기부터 센다.
    client.setQueryData(config.queryKey, { ...held, pages }, { updatedAt: query.state.dataUpdatedAt })
    return
  }
  wantedPages.set(query, pages)
  try {
    const data = await client.fetchQuery({ ...config, staleTime: 0 })
    // 앞선 값이라 버린 답이면 쪽이 늘지 않는다.
    if (data.pages < pages) throw new Error('older response')
  } finally {
    wantedPages.delete(query)
  }
}

export function evidenceFile(runId: string, evidenceId: string, signal: AbortSignal) {
  return consoleFile(`/runs/${encodeURIComponent(runId)}/evidence/${encodeURIComponent(evidenceId)}`, signal)
}

export function createRound(project: string, body: RoundCreate, key: string) {
  return consoleWrite<RoundCreated>(
    `/projects/${encodeURIComponent(project)}/rounds`,
    'POST',
    body,
    AbortSignal.timeout(writeTimeout),
    key,
  )
}

export function uncertain(error: unknown) {
  return !(error instanceof AccountError) || error.status < 400 || error.status >= 500 || error.status === 408
}
/** 결과를 모르는 요청을 다시 보냈을 때 이 거절은 처음 요청이 어떻게 됐는지 알려 주지 않는다. */
export function refusedResend(error: unknown): error is AccountError {
  return error instanceof AccountError && [401, 403, 429].includes(error.status)
}
export function modifyRound(round: string, body: AddCases | ReplaceAssignees, key: string) {
  const path = '/rounds/' + encodeURIComponent(round)
  return 'tcIds' in body
    ? consoleWrite<CasesAdded>(path + '/cases', 'POST', body, AbortSignal.timeout(writeTimeout), key)
    : consoleWrite<RoundAssignees>(path + '/assignees', 'PUT', body, AbortSignal.timeout(writeTimeout), key)
}

/** 일괄 접수는 TC마다 따로 저장하므로 다른 저장보다 오래 기다린다. */
const runTimeout = 30_000

export function requestRuns(round: string, body: Batch, key: string) {
  return consoleWrite<BatchResult>(
    `/rounds/${encodeURIComponent(round)}/runs`,
    'POST',
    body,
    AbortSignal.timeout(runTimeout),
    key,
  )
}

export function haltRun(kind: HaltKind, run: string, body: CancelWaiting | Reason, key: string) {
  return consoleRequest<WaitingCancelled | StopView | Cleanup>(
    `/runs/${encodeURIComponent(run)}/${kind}`,
    'POST',
    body,
    AbortSignal.timeout(writeTimeout),
    key,
  )
}

export function requestResult(key: string) {
  return consoleRequest<BatchResult>(
    `/me/requests/${encodeURIComponent(key)}`,
    'GET',
    undefined,
    AbortSignal.timeout(writeTimeout),
  )
}

export function chooseRunProfile(round: string, body: ChooseProfile, key: string) {
  return consoleRequest<ChosenProfile>(
    `/rounds/${encodeURIComponent(round)}/my-profiles/tc`,
    'PUT',
    body,
    AbortSignal.timeout(writeTimeout),
    key,
  )
}
