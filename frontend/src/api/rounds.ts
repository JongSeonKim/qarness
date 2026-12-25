import { queryOptions, skipToken } from '@tanstack/react-query'

import { blockQueries, withAccessBlocked } from './access-blocked'
import { AccountError, consoleFile, consoleRequest, isAccessDenied } from './accounts'
import type {
  AddCases,
  Batch,
  BatchResult,
  CancelWaiting,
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
  StopView,
  WaitingCancelled,
} from './schema.gen'

export const roundKey = (user: string, project: string) => ['rounds', user, project] as const

function read<T>(project: string, path: string, signal: AbortSignal) {
  return consoleRequest<T>(`/projects/${encodeURIComponent(project)}/${path}`, 'GET', undefined, signal)
}

export function options(user: string, project: string) {
  return queryOptions({
    queryKey: ['round-options', user, project],
    queryFn: withAccessBlocked(({ signal }) => read<RoundOptions>(project, 'round-options', signal)),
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
    queryFn: withAccessBlocked(({ signal }) => list(project, q, signal)),
    retry: false,
  })
}
/** 실시간 신호가 없는 동안 상세를 다시 읽는 간격이다. 대기·실행 중인 시도가 있으면 더 자주 읽는다. */
const activeInterval = 5_000
const openInterval = 15_000

// 확정과 권한 회수도 다시 읽어야 알 수 있으므로 확정 전에는 계속 읽는다.
function refetchEvery(row: RoundView | undefined, error: unknown) {
  if (isAccessDenied(error) || !row || row.phase === 'finalized') return false
  const active = row.cases?.some((item) =>
    item.attempts.some((attempt) => attempt.status === 'waiting' || attempt.status === 'running'),
  )
  return active ? activeInterval : openInterval
}

export type RoundDetailRow = RoundView & { canWriteRounds: boolean }

export function detail(user: string, project: string, no: string, id?: string) {
  return queryOptions<RoundDetailRow>({
    queryKey: [...roundKey(user, project), 'detail', no, id],
    retry: false,
    refetchOnWindowFocus: 'always',
    refetchInterval: (query) => refetchEvery(query.state.data, query.state.error),
    queryFn: withAccessBlocked(async ({ signal }) => {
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
      return { ...row, canWriteRounds: data.canWriteRounds }
    }),
  })
}

/**
 * 취소·중단·기록 바꾸기를 접수한 시도에 남기는 요청의 종류다.
 * 옛 상세처럼 캐시에 남아 상세를 닫았다 열어도 따라간다.
 */
export function acceptedRun(user: string, project: string, round: string, run: string) {
  return queryOptions<'cancel' | 'stop' | 'cleanup'>({
    queryKey: ['run-accepted', user, project, round, run],
    queryFn: skipToken,
  })
}

/** 실행 상세의 시도 한 건이다. 시도 목록도 같은 응답에서 읽어 패널 안의 값이 서로 어긋나지 않게 한다. */
export function runDetail(user: string, project: string, round: string, run: string) {
  return queryOptions<{ round: RoundView; detail: RunDetail }>({
    queryKey: [...roundKey(user, project), 'run', round, run],
    retry: false,
    refetchOnWindowFocus: 'always',
    refetchInterval: (query) => refetchEvery(query.state.data?.round, query.state.error),
    queryFn: withAccessBlocked(
      async ({ signal }) => {
        const data = await read<ExecutionView>(
          project,
          `execution-view?screen=S7&roundId=${encodeURIComponent(round)}&runId=${encodeURIComponent(run)}`,
          signal,
        )
        const row = data.rounds[0]
        if (!row || !data.detail) throw new AccountError('NOT_FOUND', 0)
        return { round: row, detail: data.detail }
      },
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

export function cancelRun(run: string, body: CancelWaiting, key: string) {
  return consoleRequest<WaitingCancelled>(
    `/runs/${encodeURIComponent(run)}/cancel`,
    'POST',
    body,
    AbortSignal.timeout(writeTimeout),
    key,
  )
}

export function stopRun(run: string, body: Reason, key: string) {
  return consoleRequest<StopView>(
    `/runs/${encodeURIComponent(run)}/stop`,
    'POST',
    body,
    AbortSignal.timeout(writeTimeout),
    key,
  )
}

export function cleanUpRun(run: string, body: Reason, key: string) {
  return consoleRequest<Cleanup>(
    `/runs/${encodeURIComponent(run)}/cleanup`,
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
