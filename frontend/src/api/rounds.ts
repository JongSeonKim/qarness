import { queryOptions } from '@tanstack/react-query'

import { withAccessBlocked } from './access-blocked'
import { AccountError, consoleRequest } from './accounts'
import type {
  AddCases,
  CasesAdded,
  ExecutionView,
  ReplaceAssignees,
  RoundAssignees,
  RoundCreate,
  RoundCreated,
  RoundOptions,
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
export function detail(user: string, project: string, no: string, id?: string) {
  return queryOptions({
    queryKey: [...roundKey(user, project), 'detail', no, id],
    retry: false,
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

export function createRound(project: string, body: RoundCreate, key: string) {
  return consoleRequest<RoundCreated>(`/projects/${encodeURIComponent(project)}/rounds`, 'POST', body, undefined, key)
}

export function uncertain(error: unknown) {
  return !(error instanceof AccountError) || error.status < 400 || error.status >= 500 || error.status === 408
}
export function modifyRound(round: string, body: AddCases | ReplaceAssignees, key: string) {
  const path = '/rounds/' + encodeURIComponent(round)
  return 'tcIds' in body
    ? consoleRequest<CasesAdded>(path + '/cases', 'POST', body, undefined, key)
    : consoleRequest<RoundAssignees>(path + '/assignees', 'PUT', body, undefined, key)
}
