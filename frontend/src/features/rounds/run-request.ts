// 이동 후에도 접수 결과를 확인하고 계정을 바꾸면 함께 지울 수 있도록 계정과 회차별로 캐시에 둔다.
import { type QueryClient, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'

import { AccountError, keepsAccount, tabUser } from '@/api/accounts'
import { environmentQuery } from '@/api/daemon'
import { refusedResend, requestResult, requestRuns, roundKey, uncertain } from '@/api/rounds'
import type { Batch, BatchResultItem } from '@/api/schema.gen'
import type { EnvironmentLink } from '@/domain/environment'
import { confirmSession } from '@/domain/environment-context'
import { noChange } from '@/domain/round-messages'

import {
  connectionBlock,
  environmentRefusals,
  frozenNotice,
  itemReason,
  profileRefusals,
  type RejectedProfile,
  type SeenProfile,
} from './run-rules'

export interface RunRequest {
  roundId: string
  projectId: string
  key: string
  body: Batch
  tcKeys: Record<string, string>
  profile: RejectedProfile
  accountTargets: string[]
  release?: string[]
}

export interface RejectedGroup {
  keys: string[]
  text: string
  link: EnvironmentLink | null
  code: string
}

export interface RunNotice {
  title: string
  groups: RejectedGroup[]
}

export interface RunState {
  selected: string[]
  settledKey: string | null
  pending: RunRequest | null
  sending: boolean
  notice: RunNotice | null
}

export type RunOutcome =
  | { kind: 'settled'; items: BatchResultItem[] }
  | { kind: 'unknown' }
  | { kind: 'refused'; code: string; status: number }
  // 이전 계정의 결과로 새 계정의 화면을 갱신하거나 알림을 띄우면 안 된다.
  | { kind: 'left' }

const empty: RunState = { selected: [], settledKey: null, pending: null, sending: false, notice: null }
const runKey = (user: string, round: string) => ['run-request', user, round] as const

export function updateRunState(client: QueryClient, user: string, round: string, change: Partial<RunState>) {
  if (!keepsAccount(user)) return
  client.setQueryDefaults(['run-request'], { gcTime: Infinity })
  client.setQueryData<RunState>(runKey(user, round), (current) => ({ ...(current ?? empty), ...change }))
}

export function useRunState(user: string, round: string) {
  const client = useQueryClient()
  const { data } = useQuery<RunState>({
    queryKey: runKey(user, round),
    queryFn: () => client.getQueryData<RunState>(runKey(user, round)) ?? empty,
    enabled: false,
    gcTime: Infinity,
  })
  const state = data ?? empty
  return {
    ...state,
    update: (change: Partial<RunState>) => updateRunState(client, user, round, change),
  }
}

export function newRunRequest({
  seen,
  items,
  ...request
}: Pick<RunRequest, 'roundId' | 'projectId' | 'tcKeys' | 'accountTargets' | 'release'> & {
  seen: SeenProfile
  items: { tcId: string; expectedAttemptNo: number }[]
}): RunRequest {
  return {
    ...request,
    key: crypto.randomUUID(),
    body: {
      expectedProfiles: { tc: seen.ref },
      items: items.map(({ tcId, expectedAttemptNo }) => ({ tcId, itemKey: crypto.randomUUID(), expectedAttemptNo })),
    },
    profile: seen.rejected,
  }
}

function settled(items: BatchResultItem[]) {
  return items.every((item) => item.state !== 'pending')
}

async function recorded(key: string) {
  try {
    const result = await requestResult(key)
    return settled(result.items) ? result.items : null
  } catch {
    return null
  }
}

// 첫 접수가 처리됐을 수 있어 결과를 모를 때도 요청 키와 TC별 키를 포함한 본문을 그대로 재사용한다.
export async function sendRun(
  client: QueryClient,
  user: string,
  request: RunRequest,
  reloadSession: () => Promise<string | null>,
  resend = false,
): Promise<RunOutcome> {
  const set = (change: Partial<RunState>) => updateRunState(client, user, request.roundId, change)
  const reread = () => void client.invalidateQueries({ queryKey: roundKey(user, request.projectId) })
  set({ pending: request, sending: true, notice: null })
  let outcome: RunOutcome
  try {
    const { items } = await requestRuns(request.roundId, request.body, request.key)
    outcome = settled(items) ? { kind: 'settled', items } : { kind: 'unknown' }
  } catch (error) {
    const session = await confirmSession(error, user, reloadSession)
    if (session.state === 'left') return { kind: 'left' }
    // 다시 보낸 요청이 로그인·권한·빈도로 거절되면 처음 요청이 어떻게 됐는지는 여전히 모른다.
    const stillUnknown = uncertain(error) || (resend && refusedResend(error))
    if (stillUnknown) {
      const items = tabUser() === user ? await recorded(request.key) : null
      outcome = items ? { kind: 'settled', items } : { kind: 'unknown' }
    } else {
      // 세션을 다시 읽지 못했으면 권한 때문인지 알 수 없어 일반 실패로 알린다.
      const refusal = session.state === 'failed' ? new AccountError('UNAVAILABLE', 0) : (error as AccountError)
      outcome = { kind: 'refused', code: refusal.code, status: refusal.status }
    }
  }
  if (tabUser() !== null && tabUser() !== user) return { kind: 'left' }
  set({ pending: outcome.kind === 'unknown' ? request : null, sending: false })
  reread()
  if (outcome.kind === 'refused' && profileRefusals.has(outcome.code)) rereadEnvironment(client, user)
  return outcome
}

export function rereadEnvironment(client: QueryClient, user: string) {
  if (tabUser() === user) void client.invalidateQueries({ queryKey: environmentQuery(user).queryKey })
}

export async function freshEnvironment(client: QueryClient, user: string) {
  try {
    return await client.fetchQuery({ ...environmentQuery(user), staleTime: 0 })
  } catch {
    return undefined
  }
}

function keptSelection(client: QueryClient, user: string, round: string, ids: string[]) {
  const current = client.getQueryData<RunState>(runKey(user, round))?.selected ?? []
  return [...new Set([...current, ...ids])]
}

export async function presentResult(client: QueryClient, user: string, request: RunRequest, items: BatchResultItem[]) {
  const accepted = items.filter((item) => item.state === 'accepted')
  const rejected = items.filter((item) => item.state === 'rejected')
  const dropped = new Set([...(request.release ?? []), ...accepted.map((item) => item.tcId)])
  for (const item of rejected) dropped.delete(item.tcId)
  const selected = keptSelection(
    client,
    user,
    request.roundId,
    rejected.map((item) => item.tcId),
  ).filter((id) => !dropped.has(id))
  if (!rejected.length) {
    updateRunState(client, user, request.roundId, { selected, notice: null, settledKey: request.key })
    if (tabUser() === user) toast(`실행 ${accepted.length}건을 대기열에 추가했습니다.`)
    return
  }
  const view = rejected.some((item) => environmentRefusals.has(item.error!.code))
    ? await freshEnvironment(client, user)
    : undefined
  const current = view ? connectionBlock(view) : null
  const groups: RejectedGroup[] = []
  for (const item of rejected) {
    const code = item.error!.code
    const reason = itemReason(code, request.profile, request.accountTargets, current)
    const key = request.tcKeys[item.tcId] ?? item.tcId
    const group = groups.find((other) => other.text === reason.text)
    if (group) group.keys.push(key)
    else groups.push({ keys: [key], text: reason.text, link: reason.link, code })
  }
  const title = accepted.length
    ? `실행 ${accepted.length}건을 대기열에 추가했습니다. ${rejected.length}건은 추가하지 못했습니다.`
    : `실행 ${rejected.length}건을 대기열에 추가하지 못했습니다.`
  updateRunState(client, user, request.roundId, { selected, notice: { title, groups }, settledKey: request.key })
}

export function presentRefusal(client: QueryClient, user: string, request: RunRequest, code?: string) {
  const title =
    code === 'PROFILE_CHANGED' || code === 'PROFILE_REQUIRED'
      ? '그사이 프로필이나 모델이 바뀌었습니다. 확인하고 다시 실행하세요.'
      : code === 'PROFILE_UNAVAILABLE'
        ? '이 회차에서 고른 프로필이 삭제됐습니다. 「내 회차 프로필」을 확인한 뒤 다시 실행하세요.'
        : code === 'ROUND_FROZEN'
          ? frozenNotice
          : code === 'FORBIDDEN'
            ? `실행하지 않았습니다. ${noChange}`
            : '실행하지 못했습니다. 다시 시도하세요.'
  updateRunState(client, user, request.roundId, {
    selected: keptSelection(
      client,
      user,
      request.roundId,
      request.body.items.map((item) => item.tcId),
    ),
    notice: { title, groups: [] },
    settledKey: request.key,
  })
}

export async function sendAndPresent(
  client: QueryClient,
  user: string,
  request: RunRequest,
  reloadSession: () => Promise<string | null>,
  resend = false,
): Promise<BatchResultItem[] | undefined> {
  // 다시 그리기 전에 두 번 누를 수 있어 캐시에서 전송 중인지 확인한다.
  if (resend && client.getQueryData<RunState>(runKey(user, request.roundId))?.sending) return undefined
  const outcome = await sendRun(client, user, request, reloadSession, resend)
  if (outcome.kind === 'settled') {
    await presentResult(client, user, request, outcome.items)
    return outcome.items.filter((item) => item.state === 'accepted')
  }
  if (outcome.kind === 'refused') presentRefusal(client, user, request, outcome.code)
  return undefined
}
