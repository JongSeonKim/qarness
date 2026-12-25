// 시도의 상태 이름, 대기 사유, 판정 없이 끝난 사유를 문장으로 옮긴다.
// 서버가 보낸 값을 그대로 옮기며 다시 판정하지 않는다. 표에 없는 값이 와도 문장을 비울 뿐이다.
import type { Attempt, DaemonConnection, RunAbortCause, RunDetail, Step, TcWaitReason } from '@/api/schema.gen'
import {
  effortName,
  type EnvironmentLink,
  helpLink,
  profilesLink,
  providerLabels,
  providersLink,
} from '@/domain/environment'

import { deviceParticle, objectParticle } from './run-rules'

export type AttemptState =
  | 'waiting'
  | 'starting'
  | 'running'
  | 'stop_requested'
  | 'stop_delivery_pending'
  | 'stop_terminating'
  | 'stop_evidence_pending'
  | 'recorded'
  | 'not_started'
  | 'cancelled'
  | 'aborted'

export const stateLabels: Record<AttemptState, string> = {
  waiting: '실행 대기',
  starting: '시작하는 중',
  running: '실행 중',
  stop_requested: '중단 요청됨',
  stop_delivery_pending: '중단 요청 전달 대기',
  stop_terminating: '중단하는 중',
  stop_evidence_pending: '증거 올리는 중',
  recorded: '판정 제출',
  not_started: '시작 못 함',
  cancelled: '취소',
  aborted: '중단',
}

/** 실행이 끝났는지 확인하지 못했거나 PC와 끊겨 사람이 손대야 한다. */
export const checkPcLabel = 'PC 확인 필요'

export type StepOutcome = NonNullable<Step['outcome']>

/** 단계 결과의 화면 문구다. */
export const stepOutcomeLabels: Record<StepOutcome, string> = {
  passed: '통과',
  failed: '실패',
  blocked: '진행 불가',
  not_run: '실행 안 함',
}

const stepOutcomeOrder: StepOutcome[] = ['passed', 'failed', 'blocked', 'not_run']

/** 끝난 실행의 머리에 쓰는 단계 결과별 건수다. 0건인 결과는 적지 않는다. */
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
  /** TC를 시작하지 않은 것이 확실하다. */
  neverStarted?: boolean
  /** 끝났지만 판정이 없다. */
  noVerdict?: boolean
  what: (profile: Profile) => string
  /** 실행자 본인이 다시 실행하기 전에 할 일이다. */
  first?: (profile: Profile) => string
  link?: (profile: Profile) => EnvironmentLink
}

const causes: Partial<Record<RunAbortCause, Cause>> = {
  start_rejected: {
    neverStarted: true,
    what: () => 'PC가 실행 요청을 거절했습니다.',
    first: () => 'PC의 실행 환경이 최신인지 확인한 뒤',
    link: () => helpLink('s-update'),
  },
  not_permitted: { neverStarted: true, what: () => '실행 권한이나 회차 상태가 바뀌어 시작하지 않았습니다.' },
  grant_lost: {
    neverStarted: true,
    what: () => '시작하기 직전에 PC와 서버의 연결이 끊겼습니다.',
    first: () => 'PC의 연결을 확인한 뒤',
    link: () => environmentLink,
  },
  config_mismatch: {
    neverStarted: true,
    what: () => 'PC의 실행 설정이 요청한 설정과 달랐습니다.',
    first: () => 'Agent 프로필을 확인한 뒤',
    link: profiles,
  },
  spawn_failed: {
    neverStarted: true,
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

export function attemptState(attempt: Attempt): AttemptState {
  switch (attempt.status) {
    case 'waiting':
      return 'waiting'
    case 'running': {
      switch (attempt.stop?.phase) {
        case 'requested':
          return 'stop_requested'
        case 'delivery_pending':
          return 'stop_delivery_pending'
        case 'terminating':
          return 'stop_terminating'
        case 'evidence_pending':
          return 'stop_evidence_pending'
      }
      return attempt.startedAt ? 'running' : 'starting'
    }
    case 'recorded':
      return 'recorded'
    case 'aborted':
      if (attempt.abortCause === 'waiting_cancelled') return 'cancelled'
      return causeOf(attempt.abortCause)?.neverStarted ? 'not_started' : 'aborted'
  }
}

/** 취소했거나 시작하지 못한 시도다. 단계 기록과 증거가 없다. */
export function neverStarted(attempt: Attempt) {
  const state = attemptState(attempt)
  return state === 'not_started' || state === 'cancelled'
}

export interface EndNotice {
  title: string
  /** 사람이 취소·중단한 시도의 행위자다. */
  actor?: string | null
  /** 시도가 끝난 시각이다. */
  at?: string | null
  reason?: string | null
  what?: string | null
  next?: string | null
  link: EnvironmentLink | null
  tone: 'danger' | 'neutral'
}

export const checkBeforeRerun = '이번 실행으로 바뀐 내용이 테스트 대상에 남아 있는지 확인한 뒤 다시 실행하세요.'

/** 판정 없이 끝난 시도의 안내다. 다시 실행하면 누른 사람의 PC에서 돌므로 남에게는 실행자의 할 일을 적지 않는다. */
export function endNotice(detail: RunDetail, mine: boolean): EndNotice {
  const code = detail.abortCause ?? detail.attempt.abortCause
  if (code === 'waiting_cancelled') {
    return {
      title: '실행을 취소했습니다',
      actor: detail.abortActor,
      at: detail.endedAt,
      what: 'TC는 시작되지 않았습니다.',
      link: null,
      tone: 'neutral',
    }
  }
  if (code === 'human_stop') {
    return {
      title: '실행을 중단했습니다',
      actor: detail.abortActor,
      at: detail.endedAt,
      reason: detail.abortReason?.trim() ? detail.abortReason : null,
      next: `TC의 일부가 실행됐을 수 있습니다. ${checkBeforeRerun}`,
      link: null,
      tone: 'danger',
    }
  }
  const cause = causeOf(code)
  const profile = detail.profiles.tc
  const first = mine && cause?.first ? cause.first(profile) : ''
  const notice = {
    title: cause?.neverStarted
      ? '시작하지 못했습니다'
      : cause?.noVerdict
        ? '판정 없이 끝났습니다'
        : '실행이 중단됐습니다',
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
  } else if (cause?.neverStarted) {
    next = `TC는 시작되지 않았습니다. ${first && `${first} `}다시 실행하세요.`
  } else {
    const seen = cause?.noVerdict ? 'TC가 어디까지 실행됐는지 알 수 없습니다.' : 'TC의 일부가 실행됐을 수 있습니다.'
    next = `${seen} ${first && `${first}, `}${checkBeforeRerun}`
  }
  return { ...notice, next, tone: 'danger' }
}

const shortWaits: Partial<Record<TcWaitReason, { text: string; act?: boolean }>> = {
  person_limit: { text: '동시 실행 한도 대기' },
  exclusive: { text: '단독 실행 대기' },
  slot: { text: '슬롯 대기' },
  connection: { text: 'PC 연결 대기', act: true },
  login: { text: '로그인 필요', act: true },
  isolation_not_ready: { text: '실행 환경 문제', act: true },
  isolation_unknown: { text: '실행 환경 상태 미확인', act: true },
  provider_not_installed: { text: '프로바이더 미설치', act: true },
  role_unsupported: { text: 'TC 실행 미지원', act: true },
  model_unavailable: { text: '모델 사용 불가', act: true },
  effort_unsupported: { text: '추론 강도 미지원', act: true },
  cleanup: { text: '이전 실행 종료 대기', act: true },
}

/** 표의 대기 사유다. `act`는 기다려도 시작되지 않는 사유다. */
export function shortWait({ waitReason, waitProvider }: Pick<Attempt, 'waitReason' | 'waitProvider'>) {
  if (waitReason === 'not_ready') {
    return waitProvider && { text: `${providerLabels[waitProvider]} 확인 대기`, act: false }
  }
  return waitReason && shortWaits[waitReason]
}

interface Wait {
  /** 일어난 일이다. */
  what?: string
  /** 요청할 때 고정해 바꿀 수 없는 것이다. */
  note?: string
  /** 본인이 할 일과 언제 시작하는지다. */
  start: string
  link?: EnvironmentLink
  /** 기다리면 풀려 남이 봐도 같은 문장이다. */
  everyone?: boolean
  /** 남의 실행에도 링크를 둔다. */
  linkAll?: boolean
}

function wait(reason: TcWaitReason, profile: Profile, mine: boolean, previousPc: string): Wait | null {
  const provider = providerLabels[profile.provider]
  const model = profile.requestedModel
  const effort = effortName(profile.reasoningEffort)
  // 문제가 있는 쪽을 밝힌다.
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
        start: `${previousPc}${deviceParticle(previousPc)} 켜고 연결해야 합니다. 다시 쓸 수 없는 PC라면 PC 주인이 「실행 환경」에서 연결을 해제해야 합니다.`,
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

/** 실행 대기의 안내다. 남의 실행에는 할 일과 링크 대신 실행자가 해결해야 한다고 적는다. */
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

/** 이 연결 상태면 PC와 끊긴 것이다. 계약의 `pc_cut`이다. */
const pcCut = new Set<DaemonConnection>(['offline', 'reconnect_required', 'disconnected'])

export interface ExitNotice {
  title: string
  /** 마지막으로 PC를 확인한 시각이다. 연결이 끊긴 때에만 있다. */
  since: string | null
  pc: string
  /** 원인과 할 일이다. */
  text: string
  /** 「기록만 중단으로 바꾸기」를 언제 누르는지다. 권한이 없으면 숨긴다. */
  ask: string
}

/** 「PC 확인 필요」 상자다. 연결 끊김과 종료 미확인이 겹치면 연결 끊김을 보인다. */
export function exitNotice(detail: RunDetail, mine: boolean): ExitNotice | null {
  const { status, stop } = detail.attempt
  if (status !== 'running') return null
  const cut = pcCut.has(detail.daemonConnection)
  if (!cut && !detail.exitUnconfirmed) return null
  const pc = detail.deviceName ?? 'PC'
  if (!cut) {
    const todo = mine ? 'PC를 다시 시작하고 연결하세요.' : '실행자에게 PC를 다시 시작하고 연결해 달라고 하세요.'
    return {
      title: '실행이 끝났는지 확인하지 못했습니다',
      since: null,
      pc,
      ask: '다시 시작해도 그대로면 아래 버튼을 누르세요.',
      text: `${pc}에 실행 프로그램이 남아 있을 수 있습니다. ${todo} 종료가 확인되면 이 시도는 「중단」이 됩니다. PC를 다시 시작하면 그 PC의 다른 실행도 멈춥니다.`,
    }
  }
  const todo = mine ? 'PC를 켜고 연결하세요.' : '실행자에게 PC를 켜고 연결해 달라고 하세요.'
  // 파일 수가 남아 있으면 PC에서는 실행이 끝났다.
  const files = detail.pendingEvidence ?? 0
  const text =
    files > 0
      ? `실행은 끝났지만 증거 파일 ${files}개를 아직 받지 못했습니다. ${todo} 다시 연결되면 남은 파일을 자동으로 받습니다.`
      : `실행은 PC에서 계속되고 있을 수 있습니다. ${todo} ${stop ? '연결되면 중단 요청을 전달합니다.' : '다시 연결된 뒤 실행이 끝나면 결과를 확인할 수 있습니다.'}`
  return {
    title: 'PC와 연결이 끊겼습니다',
    since: detail.lastSeenAt,
    pc,
    text,
    ask: 'PC를 다시 쓸 수 없으면 아래 버튼을 누르세요.',
  }
}

/** 시작한 뒤의 경과 시간이고, 끝난 시도는 걸린 시간이다. */
export function elapsedLabel(startedAt: string | null, endedAt: string | undefined, now: number) {
  if (!startedAt) return null
  const minutes = Math.floor(((endedAt ? Date.parse(endedAt) : now) - Date.parse(startedAt)) / 60_000)
  return minutes < 1 ? '1분 미만' : endedAt ? `${minutes}분` : `${minutes}분 경과`
}

/** 결과를 받기 전의 단계 옆 글자다. 시작하지 않은 시도에는 단계 기록이 없다. */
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
