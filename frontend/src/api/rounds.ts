import { type QueryClient, type QueryFunction, type QueryKey, queryOptions, skipToken } from '@tanstack/react-query'

import { blockQueries, withAccessBlocked } from './access-blocked'
import { AccountError, consoleFile, consoleRequest } from './accounts'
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
  RoundView,
  RunDetail,
  RunHistory,
  StopView,
  WaitingCancelled,
} from './schema.gen'

export const roundKey = (user: string, project: string) => ['rounds', user, project] as const

/** 그 프로젝트에서 읽어 둔 회차 값을 버린다. 보고 있는 조회는 스스로 거절을 보인다. */
export function discardRounds(client: QueryClient, user: string, project: string) {
  for (const kind of ['rounds', 'round-options', 'run-accepted']) {
    client.removeQueries({ queryKey: [kind, user, project], type: 'inactive' })
  }
}

/**
 * 프로젝트 접근이 거절됐는지다. 권한이 없으면 403, 할당이 없으면 404로 답한다.
 * 주소의 회차를 찾지 못해 여기서 만든 `NOT_FOUND`는 상태가 0이다.
 */
const isProjectDenied = (error: unknown) =>
  error instanceof AccountError &&
  (error.code === 'SCOPE_DENIED' || (error.code === 'NOT_FOUND' && error.status === 404))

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
function list(project: string, q: string, signal: AbortSignal) {
  return read<ExecutionView>(
    project,
    'execution-view?screen=S4' + (q ? '&search=' + encodeURIComponent(q) : ''),
    signal,
  )
}
export function roundList(user: string, project: string, q: string) {
  return queryOptions({
    queryKey: [...roundKey(user, project), 'list', q],
    queryFn: withAccessBlocked(discardingOnDenial(user, project, ({ signal }) => list(project, q, signal))),
    retry: false,
    refetchOnWindowFocus: false,
  })
}
/** 신호를 이어받을 위치와, 이 값이 반영한 순번이다. */
type Position = Pick<ExecutionView, 'cursor' | 'projectSeq' | 'selfSeq'>
const position = ({ cursor, projectSeq, selfSeq }: ExecutionView): Position => ({ cursor, projectSeq, selfSeq })

export type RoundDetailRow = RoundView & Position & { canWriteRounds: boolean }

export function detail(user: string, project: string, no: string, id?: string) {
  return queryOptions<RoundDetailRow>({
    queryKey: [...roundKey(user, project), 'detail', no, id],
    retry: false,
    refetchOnWindowFocus: false,
    queryFn: withAccessBlocked(
      discardingOnDenial(user, project, async ({ signal }) => {
        if (!/^[1-9]\d*$/.test(no)) throw new AccountError('NOT_FOUND', 0)
        const key = id ?? (await list(project, no, signal)).rounds.find((row) => String(row.roundNo) === no)?.roundId
        if (!key) throw new AccountError('NOT_FOUND', 0)
        const data = await read<ExecutionView>(
          project,
          'execution-view?screen=S6&roundId=' + encodeURIComponent(key),
          signal,
        )
        const row = data.rounds[0]
        if (!row || String(row.roundNo) !== no) throw new AccountError('NOT_FOUND', 0)
        return { ...row, ...position(data), canWriteRounds: data.canWriteRounds }
      }),
    ),
  })
}

export type HaltKind = 'cancel' | 'stop' | 'cleanup'

/**
 * 취소·중단·기록 바꾸기를 접수한 시도에 남기는 요청의 종류다.
 * 옛 상세처럼 캐시에 남아 상세를 닫았다 열어도 따라간다.
 */
export function acceptedRun(user: string, project: string, round: string, run: string) {
  return queryOptions<HaltKind>({
    queryKey: ['run-accepted', user, project, round, run],
    queryFn: skipToken,
  })
}

/** 실행 상세의 시도 한 건이다. 시도 목록도 같은 응답에서 읽어 패널 안의 값이 서로 어긋나지 않게 한다. */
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
        (error) => error instanceof AccountError && error.code === 'SCOPE_DENIED',
      ),
      // 실행 상세가 거절되면 회차의 값도 바로 가리고, 회차를 다시 읽는 데 성공해야 보인다.
      // 새 거절에만 가려야 상세만 거절되는 동안 가리기와 다시 읽기가 되풀이되지 않는다.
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

/** 이미 적용한 값보다 앞서 읽은 응답이다. 버리고 적용한 값을 둔다. */
function older(next: Position, applied: Position) {
  return next.projectSeq < applied.projectSeq || next.selfSeq < applied.selfSeq
}

/** 실행한 적이 있는 TC마다의 최근 실행이다. 신호가 와도 5초에 한 번만 다시 읽는다. */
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

/** 한 번에 더 보이는 실행 수이며 서버의 한 쪽과 같다. */
const historyPage = 50

/** 읽어 둔 TC 한 건의 실행 이력이다. */
export type CaseHistory = RunHistory & {
  /** 처음 읽었을 때 맨 위였던 실행이다. 그 위에 새로 생긴 만큼 더 보인다. */
  anchor: string | null
  /** 「더 보기」로 고른 데까지의 쪽 수다. */
  pages: number
}

/** 화면에 보일 실행 수다. 새 실행이 앞에 더해져도 보던 행은 밀려나지 않는다. */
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

/**
 * 신호가 와도 1초에 한 번만 다시 읽는다. 다시 읽을 때는 보이던 데까지 앞에서부터 이어 읽어,
 * 새 실행이 생겨도 행이 사라지거나 겹치지 않는다.
 */
export function caseHistory(user: string, project: string, tc: string) {
  return queryOptions<CaseHistory>({
    queryKey: [...roundKey(user, project), 'case-history', tc],
    meta: { liveEvery: 1_000 },
    retry: false,
    refetchOnWindowFocus: false,
    queryFn: withAccessBlocked(
      discardingOnDenial(user, project, async ({ client, queryKey, signal }) => {
        // 읽는 동안 「더 보기」가 끝날 수 있어 쓸 때마다 다시 꺼낸다.
        const held = () => client.getQueryData<CaseHistory>(queryKey)
        const first = await readHistory(project, tc, null, signal)
        const applied = held()
        if (applied && older(first, applied)) return applied
        const items = [...first.items]
        let { nextPage } = first
        while (nextPage) {
          const { anchor = null, pages = 1 } = held() ?? {}
          const reached = !anchor || items.some((item) => item.attempt.runId === anchor)
          if (reached && items.length >= shownRuns({ items, anchor, pages })) break
          const page = await readHistory(project, tc, nextPage, signal)
          items.push(...page.items)
          nextPage = page.nextPage
        }
        const now = held()
        const anchor = now?.anchor ?? items[0]?.attempt.runId ?? null
        return { ...first, items, nextPage, anchor, pages: now?.pages ?? 1 }
      }),
    ),
  })
}

/** 「더 보기」다. 이미 읽은 행으로 모자랄 때만 다음 쪽을 읽는다. */
export async function showOlderRuns(client: QueryClient, user: string, project: string, tc: string) {
  const { queryKey } = caseHistory(user, project, tc)
  const held = client.getQueryData(queryKey)
  if (!held) return
  const pages = held.pages + 1
  const short = held.items.length < shownRuns({ ...held, pages })
  const page = short && held.nextPage ? await readHistory(project, tc, held.nextPage) : undefined
  client.setQueryData(queryKey, (current) => {
    if (!current) return current
    const known = new Set(current.items.map((item) => item.attempt.runId))
    const added = page?.items.filter((item) => !known.has(item.attempt.runId)) ?? []
    // 더해진 것이 없으면 그사이 다시 읽은 값이 더 멀리까지 읽은 것이다.
    const nextPage = page && added.length ? page.nextPage : current.nextPage
    return { ...current, pages, items: [...current.items, ...added], nextPage }
  })
}

/** 등록된 증거의 원본이다. 서버는 읽을 때마다 권한을 확인한다. */
export function evidenceFile(runId: string, evidenceId: string, signal: AbortSignal) {
  return consoleFile(`/runs/${encodeURIComponent(runId)}/evidence/${encodeURIComponent(evidenceId)}`, signal)
}

export function createRound(project: string, body: RoundCreate, key: string) {
  return consoleRequest<RoundCreated>(`/projects/${encodeURIComponent(project)}/rounds`, 'POST', body, undefined, key)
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
    ? consoleRequest<CasesAdded>(path + '/cases', 'POST', body, undefined, key)
    : consoleRequest<RoundAssignees>(path + '/assignees', 'PUT', body, undefined, key)
}

/** 일괄 접수는 TC마다 따로 저장하므로 다른 저장보다 오래 기다린다. */
const runTimeout = 30_000
const writeTimeout = 10_000

export function requestRuns(round: string, body: Batch, key: string) {
  return consoleRequest<BatchResult>(
    `/rounds/${encodeURIComponent(round)}/runs`,
    'POST',
    body,
    AbortSignal.timeout(runTimeout),
    key,
  )
}

/** 대기 실행 취소, 실행 중단, 기록만 중단으로 바꾸기를 요청한다. `kind`가 경로다. */
export function haltRun(kind: HaltKind, run: string, body: CancelWaiting | Reason, key: string) {
  return consoleRequest<WaitingCancelled | StopView | Cleanup>(
    `/runs/${encodeURIComponent(run)}/${kind}`,
    'POST',
    body,
    AbortSignal.timeout(writeTimeout),
    key,
  )
}

/** 같은 요청 키로 처리한 결과다. 서버에 남지 않았으면 NOT_FOUND다. */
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
