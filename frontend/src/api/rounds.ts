import { queryOptions } from '@tanstack/react-query'

import { AccountError, consoleRequest } from './accounts'
import type { ExecutionView, RoundCreate, RoundCreated, RoundOptions } from './schema.gen'

export const roundKey = (user: string, project: string) => ['rounds', user, project] as const

async function read<T>(project: string, path: string, signal: AbortSignal) {
  let writable = false
  const data = await consoleRequest<T>(
    `/projects/${encodeURIComponent(project)}/${path}`,
    'GET',
    undefined,
    signal,
    undefined,
    (headers) => {
      writable = headers.get('X-QA-Can-Create-Round') === 'true'
    },
  )
  return { data, writable }
}

export function options(user: string, project: string) {
  return queryOptions({
    queryKey: ['round-options', user, project],
    queryFn: ({ signal }) => read<RoundOptions>(project, 'round-options', signal),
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
    queryFn: ({ signal }) => list(project, q, signal),
    retry: false,
  })
}
export function detail(user: string, project: string, no: string, id?: string) {
  return queryOptions({
    queryKey: [...roundKey(user, project), 'detail', no, id],
    retry: false,
    queryFn: async ({ signal }) => {
      if (!/^[1-9]\d*$/.test(no)) throw new AccountError('NOT_FOUND', 0)
      const key = id ?? (await list(project, no, signal)).data.rounds.find((row) => String(row.roundNo) === no)?.roundId
      if (!key) throw new AccountError('NOT_FOUND', 0)
      const { data } = await read<ExecutionView>(
        project,
        'execution-view?screen=S6&roundId=' + encodeURIComponent(key),
        signal,
      )
      const row = data.rounds[0]
      if (!row || String(row.roundNo) !== no) throw new AccountError('NOT_FOUND', 0)
      return row
    },
  })
}

export function createRound(project: string, body: RoundCreate, key: string) {
  return consoleRequest<RoundCreated>(`/projects/${encodeURIComponent(project)}/rounds`, 'POST', body, undefined, key)
}
