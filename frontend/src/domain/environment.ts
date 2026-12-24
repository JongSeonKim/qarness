// 실행 환경 응답을 화면의 문구·점 색·링크로 바꾸는 순수 함수다. 현황, 상단 칩, 홈이 같이 쓴다.
// 서버가 판정한 사유를 그대로 옮기며 시각이나 다른 값으로 다시 판정하지 않는다.
import type { EnvironmentView, SavedProfile, UnsetProfile } from '@/api/schema.gen'

export type EnvironmentTone = 'success' | 'warning' | 'danger' | 'neutral'

export type EnvironmentLink =
  | { to: 'help'; hash: string; reason?: string; label: string }
  | { to: 'providers'; label: string }
  | { to: 'profiles'; label: string }

export interface EnvironmentState {
  label: string
  tone: EnvironmentTone
}

export const unknownValue = '확인할 수 없음'
export const reviewHeldLabel = 'AI 검토 보류'
export const newRunBlocked = '새 실행 불가'

type TcReason = NonNullable<EnvironmentView['tcExecution']['reason']>
type ReviewReadiness = NonNullable<SavedProfile['reviewReadiness']>
type ProviderName = 'codex' | 'claude'
type Profile = SavedProfile | UnsetProfile

const providerLabels: Record<ProviderName, string> = { codex: 'Codex CLI', claude: 'Claude Code' }
const effortLabels = { low: 'Low', medium: 'Medium', high: 'High', xhigh: 'XHigh' }
const osLabels: Record<string, string> = { macos: 'macOS', darwin: 'macOS', windows: 'Windows', linux: 'Linux' }

export function connectionState(view: EnvironmentView): EnvironmentState {
  switch (view.connection) {
    case 'none':
      return { label: '연결 안 됨', tone: 'neutral' }
    case 'connected':
      return { label: '연결됨', tone: 'success' }
    case 'unconfirmed':
      return view.pendingPairing ? { label: '연결 중', tone: 'neutral' } : { label: '상태 미확인', tone: 'warning' }
    case 'offline':
      return { label: '오프라인', tone: 'danger' }
    case 'update_required':
      return { label: '업데이트 필요', tone: 'warning' }
    case 'reconnect_required':
      return { label: '다시 로그인 필요', tone: 'warning' }
    case 'disconnected':
      return { label: '연결 해제됨', tone: 'neutral' }
  }
}

function isolationProblem(view: EnvironmentView) {
  if (view.connection !== 'connected') return null
  return view.isolation && view.isolation.state !== 'ready' ? view.isolation : null
}

/** 배지와 칩에 올리는 상태다. 연결돼 있어도 새 실행이 막혔으면 막힘을 앞세운다. */
export function runState(view: EnvironmentView): EnvironmentState {
  if (view.connection === 'connected' && (isolationProblem(view) || view.tcExecution.state === 'blocked')) {
    return { label: newRunBlocked, tone: 'warning' }
  }
  return connectionState(view)
}

const isolationCopy = {
  work_dir_unavailable: {
    label: '작업 폴더 문제',
    message: (pc: string) => `${pc}에서 작업 폴더를 쓸 수 없습니다. 디스크 공간과 폴더 권한을 확인하세요.`,
    action: '해결 방법',
  },
  ledger_unavailable: {
    label: '실행 기록 저장 문제',
    message: (pc: string) => `${pc}에 실행 기록을 저장할 수 없습니다. 디스크 공간과 권한을 확인하세요.`,
    action: '해결 방법',
  },
  process_control_unavailable: {
    label: '실행 제어 문제',
    message: (pc: string) => `${pc}에서 실행을 시작하거나 멈출 수 없습니다. 실행 환경을 다시 시작하세요.`,
    action: '해결 방법',
  },
  undetermined: {
    label: '원인 확인 불가',
    message: (pc: string) => `${pc}의 PC 점검에 실패했습니다. 실행 환경을 다시 시작하세요.`,
    action: '점검 방법',
  },
  unknown: {
    label: '미확인',
    message: (pc: string) => `${pc}의 PC 점검 결과를 확인하지 못했습니다. PC의 시계가 맞는지 확인하세요.`,
    action: '점검 방법',
  },
}

/** 연결된 PC의 점검이 실패했거나 확인되지 않았을 때의 안내다. */
export function isolationIssue(view: EnvironmentView) {
  const isolation = isolationProblem(view)
  if (!isolation) return null
  const reason = isolation.state === 'unknown' ? 'unknown' : (isolation.reason ?? 'undetermined')
  const copy = isolationCopy[reason]
  return {
    label: copy.label,
    message: copy.message(view.deviceName ?? 'PC'),
    link: { to: 'help', hash: 'isolation', reason, label: copy.action } satisfies EnvironmentLink,
  }
}

export function isolationLabel(view: EnvironmentView) {
  if (view.connection !== 'connected' || !view.isolation) return unknownValue
  return view.isolation.state === 'ready' ? '정상' : isolationIssue(view)!.label
}

export function defaultProfile(view: EnvironmentView, kind: 'tc_default' | 'review_default'): Profile | undefined {
  return view.profiles.find((profile) => profile.kind === kind)
}

/**
 * 서버가 AI 검토를 보류하는지다. 값을 저장한 검토 프로필이 없으면 응답으로는 알 수 없어 null이다.
 */
export function reviewHeld(view: EnvironmentView): boolean | null {
  const judged = view.profiles.flatMap((profile) =>
    profile.value && profile.reviewReadiness ? [profile.reviewReadiness] : [],
  )
  return judged.length ? judged.includes('review_held') : null
}

function providerOf(profile: Profile | undefined) {
  return profile?.value ? providerLabels[profile.value.provider] : ''
}

function profileFault(
  reason: TcReason | ReviewReadiness,
  profile: Profile | undefined,
  role: '실행' | '검토',
): string | null {
  const provider = providerOf(profile)
  switch (reason) {
    case 'provider_disabled':
      return '프로바이더 사용이 꺼져 있습니다'
    case 'provider_not_installed':
      return '프로바이더를 설치하세요'
    case 'login_required':
      return `${provider} 로그인 필요`
    case 'role_unsupported':
      return `${provider}는 ${role}를 지원하지 않습니다`
    case 'model_unavailable':
      return `${role} 기본 모델 사용 불가`
    case 'effort_unsupported':
      return '추론 강도 미지원'
    case 'tc_unknown':
    case 'unknown':
      return '지원 상태 확인 중'
    default:
      return null
  }
}

/** 현황의 「실행 기본」 칸이다. 연결과 점검이 확인되지 않으면 지원 여부를 말하지 않는다. */
export function tcRoleLabel(view: EnvironmentView) {
  if (view.connection !== 'connected' || isolationProblem(view)) return unknownValue
  const profile = defaultProfile(view, 'tc_default')
  if (!profile) return unknownValue
  if (!profile.value) return '모델 미선택'
  const execution = profile.tcExecution
  if (!execution) return unknownValue
  if (execution.state !== 'blocked') return '준비됨'
  const fault = execution.reason ? profileFault(execution.reason, profile, '실행') : null
  return fault ?? unknownValue
}

/** 현황의 「검토 기본」 칸이다. 검토 보류는 연결 상태와 무관하게 보인다. */
export function reviewRoleLabel(view: EnvironmentView) {
  if (reviewHeld(view)) return reviewHeldLabel
  if (view.connection !== 'connected' || isolationProblem(view)) return unknownValue
  const profile = defaultProfile(view, 'review_default')
  if (!profile) return unknownValue
  if (!profile.value) return '모델 미선택'
  const readiness = profile.reviewReadiness
  if (!readiness) return unknownValue
  if (readiness === 'ready') return '준비됨'
  return profileFault(readiness, profile, '검토') ?? unknownValue
}

const providerReasons = new Set<TcReason | ReviewReadiness>([
  'provider_disabled',
  'provider_not_installed',
  'login_required',
])
const openProviders: EnvironmentLink = { to: 'providers', label: '프로바이더 열기' }
const openProfiles: EnvironmentLink = { to: 'profiles', label: 'Agent 프로필 열기' }
const help = (hash: string, label = '도움말 보기'): EnvironmentLink => ({ to: 'help', hash, label })

function effortMessage(view: EnvironmentView) {
  const value = defaultProfile(view, 'tc_default')?.value
  if (!value) return '실행 기본의 추론 강도를 지원하지 않습니다.'
  const effort = value.reasoningEffort ? effortLabels[value.reasoningEffort] : '기본'
  return `실행 기본의 ${effort} 단계를 ${value.model}에서 지원하지 않습니다.`
}

function blockedVerdict(
  reason: TcReason | null,
  view: EnvironmentView,
): { text: string; link: EnvironmentLink | null } {
  const cannot = (message: string) => `실행할 수 없습니다. ${message}`
  switch (reason) {
    case 'not_connected':
      return { text: '연결된 PC가 없습니다.', link: help('s-install', '설치 안내') }
    case 'pairing_pending':
      return { text: 'PC의 첫 신호를 기다리고 있습니다.', link: help('connect-failed') }
    case 'disconnected':
      return { text: '사용할 PC에서 새로 연결하세요.', link: help('s-install', '설치 안내') }
    case 'reconnect_required':
      return { text: '사용할 PC에서 다시 로그인하세요.', link: help('reconnect-device') }
    case 'update_required':
      return { text: newRunBlocked, link: help('update-required') }
    case 'offline':
      return { text: cannot('오프라인'), link: help('offline') }
    case 'unconfirmed':
      return { text: cannot('연결 상태 확인 중'), link: help('unconfirmed') }
    case 'tc_unset':
      return { text: '실행 기본 모델을 고르세요.', link: openProfiles }
    case 'provider_disabled':
      return { text: cannot('실행 기본 프로필의 프로바이더 사용이 꺼져 있습니다.'), link: openProviders }
    case 'provider_not_installed':
      return { text: cannot('실행 기본 프로필의 프로바이더가 설치되지 않았습니다.'), link: openProviders }
    case 'role_unsupported':
      return { text: cannot('실행 기본 프로필의 프로바이더가 실행을 지원하지 않습니다.'), link: openProviders }
    case 'login_required':
      return { text: cannot('실행 Agent 로그인 필요'), link: openProviders }
    case 'tc_unknown':
      return { text: cannot('실행 Agent 지원 상태 확인 중'), link: help('tc-unknown') }
    case 'model_unavailable':
      return { text: '실행 기본 모델을 사용할 수 없습니다.', link: openProfiles }
    case 'effort_unsupported':
      return { text: effortMessage(view), link: openProfiles }
    default:
      return { text: newRunBlocked, link: null }
  }
}

const waitCopy: Partial<Record<TcReason, string>> = {
  slot: '새 실행은 슬롯이 비면 시작합니다.',
  cleanup: '이전 실행 정리 대기',
  exclusive: '단독 실행 대기',
  person_limit: '개인 실행 한도 도달 · 대기',
}

/** 검토를 보류하지 않는 서버에서 검토 기본만 준비되지 않았을 때의 원인이다. */
function reviewWait(view: EnvironmentView) {
  if (reviewHeld(view) !== false) return null
  const profile = defaultProfile(view, 'review_default')
  if (!profile) return null
  if (!profile.value) return { cause: '검토 기본 모델 미선택', link: openProfiles }
  const readiness = profile.reviewReadiness
  if (!readiness || readiness === 'ready') return null
  const cause = profileFault(readiness, profile, '검토')
  if (!cause) return null
  return { cause, link: providerReasons.has(readiness) ? openProviders : openProfiles }
}

/** 현황 첫 줄의 새 실행 판정이다. 해결 링크는 하나만 돌려준다. PC 점검 안내는 `isolationIssue`가 맡는다. */
export function runVerdict(view: EnvironmentView): { text: string; link: EnvironmentLink | null } {
  const { state, reason } = view.tcExecution
  if (state === 'blocked') return blockedVerdict(reason, view)
  const text = (state === 'wait' && reason ? waitCopy[reason] : undefined) ?? '실행 가능'
  const review = reviewWait(view)
  if (!review) return { text, link: null }
  return { text: `${text.replace(/\.$/, '')} · 검토 대기: ${review.cause}`, link: review.link }
}

/** 홈의 「실행 환경」 줄에 적는 현재 상태다. 덧붙일 것이 없으면 null이다. */
export function setupNote(view: EnvironmentView): string | null {
  const complete = view.setupCompletedAt !== null
  const { label } = connectionState(view)
  switch (view.connection) {
    case 'none':
      return complete ? null : '내 PC의 실행 환경을 연결하면 실행할 수 있습니다.'
    case 'offline':
    case 'unconfirmed':
      return view.pendingPairing ? 'PC의 첫 신호를 기다리고 있습니다.' : `${label} · 실행 환경 연결을 확인하세요.`
    case 'reconnect_required':
      return '사용할 PC에서 다시 로그인하세요.'
    case 'disconnected':
      return '사용할 PC에서 새로 연결하세요.'
    case 'update_required':
      return label
    case 'connected':
      break
  }
  const issue = isolationIssue(view)
  if (issue) return issue.message
  const tc = defaultProfile(view, 'tc_default')
  if (tc && !tc.value) return '실행 기본 모델을 고르세요.'
  const review = defaultProfile(view, 'review_default')
  if (!complete && review && !review.value && !reviewHeld(view)) return '검토 기본 모델을 고르세요.'
  if (view.tcExecution.state === 'blocked') return runVerdict(view).text
  if (complete) return null
  const wait = reviewWait(view)
  return wait ? `검토 기본 · ${wait.cause}` : null
}

export function updateNotice(view: EnvironmentView) {
  if (view.connection !== 'update_required') return null
  return view.updateReason === 'capability'
    ? '이 PC의 실행 환경에 필요한 기능이 없습니다. PC에서 직접 업데이트하세요.'
    : '이 PC의 실행 환경 버전을 지원하지 않습니다. PC에서 직접 업데이트하세요.'
}

export function versionLabel(view: EnvironmentView) {
  const connecting = connectionState(view).label === '연결 중'
  const mismatched = view.connection === 'update_required' && view.updateReason !== 'capability'
  return connecting || mismatched ? unknownValue : (view.environmentVersion ?? unknownValue)
}

export function platformLabel(view: EnvironmentView) {
  if (!view.os || !view.arch) return unknownValue
  return `${osLabels[view.os] ?? view.os} · ${view.arch}`
}

const two = (value: number) => value.toString().padStart(2, '0')

export function clockLabel(value: string | number) {
  const date = new Date(value)
  return `${two(date.getHours())}:${two(date.getMinutes())}`
}

export interface ChipContent {
  tone: EnvironmentTone
  /** 넓은 화면의 글자이자 낭독 이름이다. */
  long: string
  short: string
  /** 바뀌었을 때 낭독할 상태 이름이다. 숫자만 바뀌는 상태에는 없다. */
  announcement: string
}

export function chipContent(view: EnvironmentView | undefined, disconnected: boolean): ChipContent {
  const same = (tone: EnvironmentTone, text: string, announcement = '') => ({
    tone,
    long: text,
    short: text,
    announcement,
  })
  if (disconnected) return same('warning', '슬롯 미확인')
  if (!view) return same('neutral', unknownValue)
  const { label, tone } = runState(view)
  if (label === '연결됨') return same(tone, view.slots ? `슬롯 ${view.slots.used}/${view.slots.total}` : '슬롯 미확인')
  const timed = (view.connection === 'offline' || label === '상태 미확인') && view.lastSeenAt
  return {
    tone,
    long: timed ? `${label} · ${clockLabel(view.lastSeenAt!)}` : label,
    short: label,
    announcement: label === newRunBlocked || view.connection === 'offline' ? label : '',
  }
}
