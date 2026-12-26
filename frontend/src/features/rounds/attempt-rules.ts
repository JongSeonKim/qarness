import type { Attempt, DaemonConnection, RunAbortCause, RunDetail, Step, TcWaitReason } from '@/api/schema.gen'
import { attemptState, neverStartedCauses } from '@/domain/attempt-state'
import {
  effortName,
  type EnvironmentLink,
  helpLink,
  profilesLink,
  providerLabels,
  providersLink,
} from '@/domain/environment'
import { objectParticle, pcObjectParticle } from '@/domain/korean-particle'

export type StepOutcome = NonNullable<Step['outcome']>

export const stepOutcomeLabels: Record<StepOutcome, string> = {
  passed: '통과',
  failed: '실패',
  blocked: '진행 불가',
  not_run: '실행 안 함',
}

const stepOutcomeOrder: StepOutcome[] = ['passed', 'failed', 'blocked', 'not_run']

export function stepCounts(steps: Step[]) {
  return stepOutcomeOrder
    .map((outcome) => [stepOutcomeLabels[outcome], steps.filter((step) => step.outcome === outcome).length] as const)
    .filter(([, count]) => count > 0)
    .map(([label, count]) => `${label} ${count}`)
    .join(' · ')
}

const environmentLink: EnvironmentLink = { to: 'environment', label: '실행 환경 보기' }

type Profile = RunDetail['profiles']['tc']

const providers = (profile: Profile) => providersLink(profile.provider)
const profiles = (profile: Profile) => profilesLink(profile.profileId)

interface Cause {
  noVerdict?: boolean
  what: (profile: Profile) => string
  first?: (profile: Profile) => string
  link?: (profile: Profile) => EnvironmentLink
}

const causes: Partial<Record<RunAbortCause, Cause>> = {
  start_rejected: {
    what: () => 'PC가 실행 요청을 거절했습니다.',
    first: () => 'PC의 실행 환경이 최신인지 확인한 뒤',
    link: () => helpLink('s-update'),
  },
  not_permitted: { what: () => '실행 권한이나 회차 상태가 바뀌어 시작하지 않았습니다.' },
  grant_lost: {
    what: () => '시작하기 직전에 PC와 서버의 연결이 끊겼습니다.',
    first: () => 'PC의 연결을 확인한 뒤',
    link: () => environmentLink,
  },
  config_mismatch: {
    what: () => 'PC의 실행 설정이 요청한 설정과 달랐습니다.',
    first: () => 'Agent 프로필을 확인한 뒤',
    link: profiles,
  },
  spawn_failed: {
    what: () => 'PC에서 실행 Agent를 켜지 못했습니다.',
    first: ({ provider }) => `PC에서 ${providerLabels[provider]}가 실행되는지 확인한 뒤`,
    link: providers,
  },
  login_required: {
    what: ({ provider }) => `실행 중에 ${providerLabels[provider]} 로그인이 만료됐습니다.`,
    first: () => 'PC에서 다시 로그인하고',
    link: providers,
  },
  model_mismatch: {
    what: () => '요청한 모델과 다른 모델로 실행돼 중단됐습니다.',
    first: () => 'Agent 프로필의 모델을 확인하고',
    link: profiles,
  },
  timeout: { what: () => '정해진 시간 안에 끝나지 않았습니다.' },
  output_invalid: { noVerdict: true, what: () => '실행은 끝났지만 실행 Agent가 보낸 결과를 읽을 수 없습니다.' },
  outcome_unknown: { noVerdict: true, what: () => '실행은 끝났지만 결과를 확인하지 못했습니다.' },
  worker_error: { what: () => '실행 Agent에서 오류가 났습니다.' },
  device_replaced: { what: () => '실행 중에 PC를 바꿨습니다.' },
}

const causeOf = (code: RunAbortCause | null | undefined) => (code ? causes[code] : undefined)

export function neverStarted(attempt: Attempt) {
  const state = attemptState(attempt)
  return state === 'not_started' || state === 'cancelled'
}

export interface EndNotice {
  title?: string
  action?: '취소했습니다.' | '중단했습니다.'
  actor?: string | null
  at?: string | null
  reason?: string | null
  what?: string | null
  next?: string | null
  link: EnvironmentLink | null
  tone: 'danger' | 'neutral'
}

export const checkBeforeRerun = '이번 실행으로 바뀐 내용이 테스트 대상에 남아 있는지 확인한 뒤 다시 실행하세요.'

// 다시 실행하면 누른 사람의 PC에서 돌기 때문에 다른 사람에게 실행자의 할 일을 안내하지 않는다.
export function endNotice(detail: RunDetail, mine: boolean): EndNotice {
  const code = detail.abortCause ?? detail.attempt.abortCause
  if (code === 'waiting_cancelled') {
    return {
      action: '취소했습니다.',
      actor: detail.abortActor,
      at: detail.endedAt,
      link: null,
      tone: 'neutral',
    }
  }
  if (code === 'human_stop') {
    return {
      action: '중단했습니다.',
      actor: detail.abortActor,
      at: detail.endedAt,
      reason: detail.abortReason?.trim() ? detail.abortReason : null,
      next: `TC의 일부가 실행됐을 수 있습니다. ${checkBeforeRerun}`,
      link: null,
      tone: 'danger',
    }
  }
  const cause = causeOf(code)
  const notStarted = !!code && neverStartedCauses.has(code)
  const profile = detail.profiles.tc
  const first = mine && cause?.first ? cause.first(profile) : ''
  const notice = {
    title: notStarted ? '시작하지 못했습니다' : cause?.noVerdict ? '판정 없이 끝났습니다' : '실행이 중단됐습니다',
    what: cause?.what(profile) ?? null,
    link: mine ? (cause?.link?.(profile) ?? null) : null,
  }
  let next: string
  if (code === 'device_replaced') {
    next = mine
      ? `이전 PC에서 아직 실행 중일 수 있으니 이전 PC를 끄고, ${checkBeforeRerun}`
      : `이전 PC에서 아직 실행 중일 수 있습니다. 실행자에게 실행이 끝났는지 물어보고, ${checkBeforeRerun}`
  } else if (code === 'not_permitted') {
    next = mine ? '실행 권한이 있는지, 회차가 확정됐는지 확인하세요.' : 'TC는 시작되지 않았습니다.'
  } else if (notStarted) {
    next = `TC는 시작되지 않았습니다. ${first && `${first} `}다시 실행하세요.`
  } else {
    const seen = cause?.noVerdict ? 'TC가 어디까지 실행됐는지 알 수 없습니다.' : 'TC의 일부가 실행됐을 수 있습니다.'
    next = `${seen} ${first && `${first}, `}${checkBeforeRerun}`
  }
  return { ...notice, next, tone: 'danger' }
}

const shortWaits: Partial<Record<Exclude<TcWaitReason, 'login'>, { text: string; act?: boolean }>> = {
  person_limit: { text: '동시 실행 한도 대기' },
  exclusive: { text: '단독 실행 대기' },
  slot: { text: '슬롯 대기' },
  connection: { text: 'PC 연결 대기', act: true },
  isolation_not_ready: { text: '실행 환경 문제', act: true },
  isolation_unknown: { text: '실행 환경 상태 미확인', act: true },
  provider_not_installed: { text: '프로바이더 미설치', act: true },
  role_unsupported: { text: 'TC 실행 미지원', act: true },
  model_unavailable: { text: '모델 사용 불가', act: true },
  effort_unsupported: { text: '추론 강도 미지원', act: true },
  cleanup: { text: '이전 실행 종료 대기', act: true },
}

export const actorName = (name: string, mine: boolean) => (mine ? name : `실행자 ${name}`)

export function shortWait({ waitReason, waitProvider }: Pick<Attempt, 'waitReason' | 'waitProvider'>, mine: boolean) {
  if (waitReason === 'login') return { text: actorName('로그인 필요', mine), act: true }
  if (waitReason === 'not_ready') {
    return waitProvider && { text: `${providerLabels[waitProvider]} 확인 대기`, act: false }
  }
  return waitReason && shortWaits[waitReason]
}

interface Wait {
  what?: string
  note?: string
  start: string
  link?: EnvironmentLink
  everyone?: boolean
  linkAll?: boolean
}

function wait(reason: TcWaitReason, profile: Profile, mine: boolean, previousPc: string): Wait | null {
  const provider = providerLabels[profile.provider]
  const model = profile.requestedModel
  const effort = effortName(profile.reasoningEffort)
  const thisPc = mine ? '이 PC' : '실행자의 PC'
  const pc = mine ? 'PC' : '실행자의 PC'
  const environmentOf = mine ? 'PC의 실행 환경' : '실행자 PC의 실행 환경'
  const fixed = '이미 요청한 실행의 모델과 추론 강도는 바꿀 수 없습니다.'
  const again = '다시 사용할 수 있게 되면 시작합니다.'
  switch (reason) {
    case 'person_limit':
      return { what: '동시 실행 한도가 찼습니다.', start: '앞선 실행이 끝나면 시작합니다.', everyone: true }
    case 'exclusive':
      return { what: '다른 TC와 함께 실행할 수 없어,', start: '앞선 실행이 끝나면 시작합니다.', everyone: true }
    case 'slot':
      return { start: '슬롯이 비면 시작합니다.', everyone: true }
    case 'cleanup':
      return {
        what: `${previousPc}에서 이전 실행이 끝난 것을 확인하면 시작합니다.`,
        start: `${previousPc}${pcObjectParticle(previousPc)} 켜고 연결해야 합니다. 다시 쓸 수 없는 PC라면 PC 주인이 「실행 환경」에서 연결을 해제해야 합니다.`,
        link: helpLink('exit-unconfirmed'),
        everyone: true,
        linkAll: true,
      }
    case 'not_ready':
      return {
        what: `PC에서 ${provider}의 상태를 확인하고 있습니다.`,
        start: '확인이 끝나면 시작합니다.',
        everyone: true,
      }
    case 'connection':
      return {
        what: `${pc}가 연결돼 있지 않습니다.`,
        start: '실행 환경에서 연결 상태를 확인하세요. 연결되면 시작합니다.',
        link: environmentLink,
      }
    case 'login':
      return {
        what: `${mine ? '' : `${pc}에서 `}${provider} 로그인이 필요합니다.`,
        start: 'PC에서 로그인하면 시작합니다.',
        link: providers(profile),
      }
    case 'isolation_not_ready':
      return {
        what: `${environmentOf}에 문제가 있습니다.`,
        start: '도움말을 보고 문제를 해결하면 시작합니다.',
        link: helpLink('isolation'),
      }
    case 'isolation_unknown':
      return {
        what: `${environmentOf} 상태를 확인하지 못했습니다.`,
        start: '도움말에서 해결 방법을 확인하세요. 상태가 확인되면 시작합니다.',
        link: helpLink('isolation-unknown'),
      }
    case 'provider_not_installed':
      return {
        what: `${pc}에 ${provider}가 설치돼 있지 않습니다.`,
        start: '설치하면 시작합니다.',
        link: providers(profile),
      }
    case 'role_unsupported':
      return {
        what: `${thisPc}의 ${provider}가 TC 실행을 지원하지 않아 시작하지 못하고 있습니다.`,
        note: '이미 요청한 실행의 프로바이더는 바꿀 수 없습니다.',
        start: `${provider}가 TC 실행을 지원하면 시작합니다.`,
      }
    case 'model_unavailable':
      return {
        what: `${thisPc}에서 ${model}${objectParticle(model)} 사용할 수 없어 시작하지 못하고 있습니다.`,
        note: fixed,
        start: again,
      }
    case 'effort_unsupported':
      return {
        what: `${thisPc}에서 ${model}의 추론 강도 「${effort}」${objectParticle(effort)} 사용할 수 없어 시작하지 못하고 있습니다.`,
        note: fixed,
        start: again,
      }
    default:
      return null
  }
}

export interface WaitNotice {
  text: string
  link: EnvironmentLink | null
}

export function waitNotice(detail: RunDetail, mine: boolean): WaitNotice | null {
  const reason = detail.attempt.waitReason
  if (!reason) {
    return {
      text: detail.deviceName
        ? `${detail.deviceName}에 작업을 전달했습니다. PC가 준비되면 시작합니다.`
        : '차례가 되면 시작합니다.',
      link: null,
    }
  }
  const found = wait(reason, detail.profiles.tc, mine, detail.attempt.waitDeviceName ?? 'PC')
  if (!found) return null
  const own = mine || found.everyone
  return {
    text: [found.what, found.note, own ? found.start : '실행자가 해결해야 합니다.'].filter(Boolean).join(' '),
    link: mine || found.linkAll ? (found.link ?? null) : null,
  }
}

export function runEvidenceUpload({ attempt, pendingEvidence, steps }: RunDetail): number | null | undefined {
  if (attempt.stop?.phase === 'evidence_pending') return attempt.stop.pendingEvidence ?? pendingEvidence
  if (pendingEvidence !== null && pendingEvidence > 0) return pendingEvidence
  if (pendingEvidence === null && steps.some((step) => step.outcome)) return null
  return undefined
}

export function connectionLostText(detail: RunDetail, mine: boolean) {
  const todo = mine ? 'PC를 켜고 연결하세요.' : '실행자에게 PC를 켜고 연결해 달라고 하세요.'
  const files = runEvidenceUpload(detail)
  if (files !== undefined) {
    const evidence = files === null ? '증거 파일을' : `증거 파일 ${files}개를`
    return `실행은 끝났지만 ${evidence} 아직 받지 못했습니다. ${todo} 다시 연결되면 남은 파일을 자동으로 받습니다.`
  }
  const stop = detail.attempt.stop
  const next =
    stop && stop.phase !== 'evidence_pending'
      ? '연결되면 중단 요청을 전달합니다.'
      : '다시 연결된 뒤 실행이 끝나면 결과를 확인할 수 있습니다.'
  return `실행은 PC에서 계속되고 있을 수 있습니다. ${todo} ${next}`
}

const pcCut = new Set<DaemonConnection>(['offline', 'reconnect_required', 'disconnected'])

export interface ExitNotice {
  title: string
  lastContact: { since: string | null; pc: string } | null
  text: string
  ask: string
}

export function exitNotice(detail: RunDetail, mine: boolean): ExitNotice | null {
  if (detail.attempt.status !== 'running') return null
  const cut = pcCut.has(detail.daemonConnection)
  if (!cut && !detail.exitUnconfirmed) return null
  const pc = detail.deviceName ?? 'PC'
  if (!cut) {
    const todo = mine ? 'PC를 다시 시작하고 연결하세요.' : '실행자에게 PC를 다시 시작하고 연결해 달라고 하세요.'
    return {
      title: '실행이 끝났는지 확인하지 못했습니다',
      lastContact: null,
      ask: '다시 시작해도 그대로면 아래 버튼을 누르세요.',
      text: `${pc}에 실행 프로그램이 남아 있을 수 있습니다. ${todo} 종료가 확인되면 이 시도는 「중단」이 됩니다. PC를 다시 시작하면 그 PC의 다른 실행도 멈춥니다.`,
    }
  }
  return {
    title: 'PC와 연결이 끊겼습니다',
    lastContact: { since: detail.lastSeenAt, pc },
    text: connectionLostText(detail, mine),
    ask: 'PC를 다시 쓸 수 없으면 아래 버튼을 누르세요.',
  }
}

export function elapsedLabel(startedAt: string | null, endedAt: string | undefined, now: number) {
  if (!startedAt) return null
  const minutes = Math.floor(((endedAt ? Date.parse(endedAt) : now) - Date.parse(startedAt)) / 60_000)
  return minutes < 1 ? '1분 미만' : endedAt ? `${minutes}분` : `${minutes}분 경과`
}

export function stepMark(attempt: Attempt) {
  switch (attempt.status) {
    case 'waiting':
    case 'running':
      return '기록 대기'
    case 'aborted':
      return attempt.abortCause === 'cleanup' || causeOf(attempt.abortCause)?.noVerdict
        ? '기록 없음'
        : '중단되어 기록이 없음'
    case 'recorded':
      return null
  }
}
