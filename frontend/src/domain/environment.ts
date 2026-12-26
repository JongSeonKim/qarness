// 실행 환경 응답을 화면의 문구·점 색·링크로 바꾸는 순수 함수다. 현황, 상단 칩, 홈이 같이 쓴다.
// 서버가 판정한 사유를 그대로 옮기며 시각이나 다른 값으로 다시 판정하지 않는다.
import type { EnvironmentView, SavedProfile, UnsetProfile } from '@/api/schema.gen'
import { type Effort, effortSupported, modelOptions, profileRoles } from '@/domain/model-options'
import { formatDateTime, formatTime } from '@/ui/date-time'

export type EnvironmentTone = 'success' | 'warning' | 'danger' | 'neutral'

export type EnvironmentLink =
  | { to: 'help'; hash: string; reason?: string; label: string }
  | { to: 'providers'; label: string; provider?: ProviderName }
  | { to: 'profiles'; label: string; profile?: string }
  | { to: 'environment'; label: string }

export const providersLink = (provider?: ProviderName): EnvironmentLink => ({
  to: 'providers',
  label: '프로바이더 열기',
  provider,
})
export const profilesLink = (profile?: string): EnvironmentLink => ({
  to: 'profiles',
  label: 'Agent 프로필 열기',
  profile,
})
export const helpLink = (hash: string, label = '도움말 보기'): EnvironmentLink => ({ to: 'help', hash, label })

export interface EnvironmentState {
  label: string
  tone: EnvironmentTone
}

export const toneDotClass: Record<EnvironmentTone, string> = {
  success: 'bg-[var(--success-dot)]',
  warning: 'bg-[var(--warning-dot)]',
  danger: 'bg-[var(--danger-dot)]',
  neutral: 'bg-[var(--neutral-dot)]',
}

export const unknownValue = '확인할 수 없음'
const defaultNames = { 실행: 'TC 실행 기본', 검토: 'AI 검토 기본' }
const newRunBlocked = '새 실행 불가'
const defaultNeedsCheck = '기본 프로필 확인 필요'

type TcReason = NonNullable<EnvironmentView['tcExecution']['reason']>
type ReviewReadiness = NonNullable<SavedProfile['reviewReadiness']>
export type ProviderName = 'codex' | 'claude'
type Profile = SavedProfile | UnsetProfile

export const providerIds: ProviderName[] = ['claude', 'codex']
export const providerLabels: Record<ProviderName, string> = { claude: 'Claude Code', codex: 'Codex CLI' }
const roleObject = { 실행: '실행을', 검토: '검토를' }
export const effortLabels = { low: 'Low', medium: 'Medium', high: 'High', xhigh: 'XHigh' }
export const effortName = (effort: Effort | null) => (effort ? effortLabels[effort] : '기본')
const osLabels: Record<string, string> = { macos: 'macOS', darwin: 'macOS', windows: 'Windows', linux: 'Linux' }

/** 로그인한 뒤 PC가 붙지 않았다. 자격이 끝난 것과 달리 PC를 켜면 그대로 연결된다. */
export function noSignal(view: EnvironmentView) {
  return view.connection === 'reconnect_required' && view.reconnectReason === 'no_first_hello'
}

/** 로그인한 PC가 붙기를 기다리는 동안 홈과 실행 환경에 적는 문장이다. */
export function waitingForPc(view: EnvironmentView) {
  return `${view.deviceName ?? 'PC'}의 연결을 기다리고 있습니다. PC에서 실행 환경을 켜면 자동으로 연결됩니다.`
}

const checkPcRunning = 'PC에서 실행 환경이 켜져 있는지 확인하세요.'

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
      return { label: noSignal(view) ? 'PC 신호 없음' : '다시 로그인 필요', tone: 'warning' }
    case 'disconnected':
      return { label: '연결 해제됨', tone: 'neutral' }
  }
}

function isolationProblem(view: EnvironmentView) {
  if (view.connection !== 'connected') return null
  return view.isolation && view.isolation.state !== 'ready' ? view.isolation : null
}

// 「TC 실행 기본」만의 사유다. 다른 프로필로는 실행할 수 있다.
const defaultProfileReasons = new Set<TcReason>([
  'tc_unset',
  'provider_disabled',
  'provider_not_installed',
  'login_required',
  'role_unsupported',
  'model_unavailable',
  'effort_unsupported',
])

/** 연결 상태 대신 배지에 올릴 실행 차단 상태다. */
export function runBlockState(view: EnvironmentView): EnvironmentState | null {
  if (view.connection !== 'connected') return null
  if (isolationProblem(view)) return { label: newRunBlocked, tone: 'warning' }
  const { state, reason } = view.tcExecution
  if (state !== 'blocked') return null
  const label = reason && defaultProfileReasons.has(reason) ? defaultNeedsCheck : newRunBlocked
  return { label, tone: 'warning' }
}

/** 배지와 칩에 올리는 상태다. 연결돼 있어도 새 실행이 막혔으면 막힘을 앞세운다. */
export function runState(view: EnvironmentView): EnvironmentState {
  return runBlockState(view) ?? connectionState(view)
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
    message: (pc: string) => `${pc}의 실행 환경에 문제가 있습니다. 실행 환경을 다시 시작하세요.`,
    action: '해결 방법',
  },
  unknown: {
    label: '미확인',
    message: (pc: string) => `${pc}의 실행 환경 상태를 확인하지 못했습니다. PC의 시계가 맞는지 확인하세요.`,
    action: '해결 방법',
  },
}

/** 연결된 PC의 실행 환경에 문제가 있거나 상태를 확인하지 못했을 때의 안내다. */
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

function defaultProfile(view: EnvironmentView, kind: 'tc_default' | 'review_default'): Profile | undefined {
  return view.profiles.find((profile) => profile.kind === kind)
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
      return `${provider}는 ${roleObject[role]} 지원하지 않습니다`
    case 'model_unavailable':
      return `${defaultNames[role]} 모델 사용 불가`
    case 'effort_unsupported':
      return '추론 강도 미지원'
    case 'tc_unknown':
    case 'unknown':
      return '지원 상태 확인 중'
    default:
      return null
  }
}

/**
 * 프로필 목록의 행에 덧붙이는 상태다. 서버의 판정만 옮기며, 연결과 점검이 확인되지 않으면 지원 여부를 말하지 않는다.
 */
export function profileStatus(view: EnvironmentView, profile: Profile): string | null {
  // 제공 전의 AI 검토 기본은 모델을 고르지 않았어도 할 일로 읽히지 않게 적는다.
  if (profile.kind === 'review_default' && view.reviewHeld) return 'AI 검토는 아직 제공하지 않음'
  if (!profile.value) return '모델 미선택'
  if (view.connection !== 'connected' || isolationProblem(view)) return null
  const execution = profile.tcExecution
  const reason =
    profile.kind === 'review_default'
      ? profile.reviewReadiness
      : execution?.state === 'blocked'
        ? execution.reason
        : null
  const role = profile.kind === 'review_default' ? '검토' : '실행'
  switch (reason) {
    case 'effort_unsupported':
      return '추론 강도 미지원'
    case 'role_unsupported':
      return `${role} 미지원`
    case 'model_unavailable': {
      // 추가 프로필은 검토에만 쓸 수 있는 모델일 수 있다.
      const { provider, model, reasoningEffort } = profile.value
      const offered = modelOptions(view.providers[provider], profileRoles(profile.kind)).find(
        (item) => item.id === model,
      )
      return offered && effortSupported(offered, reasoningEffort) ? `${role} 미지원` : '현재 사용 불가'
    }
    case 'provider_disabled':
    case 'provider_not_installed':
    case 'login_required':
      return '현재 사용 불가'
    case 'tc_unknown':
    case 'unknown':
      return '지원 상태 확인 중'
    default:
      return null
  }
}

/** 현황의 기본 모델 칸이다. 고른 모델은 PC가 끊겨도 저장값으로 알 수 있어 앞에 두고 상태를 붙인다. */
function modelCell(profile: Profile | undefined, state: (saved: SavedProfile) => string) {
  if (!profile) return unknownValue
  if (!profile.value) return '모델 미선택'
  return `${profile.value.model} · ${state(profile)}`
}

// 칸에는 모델 이름이 앞에 있으므로 모델 사용 불가를 짧게 적는다.
function cellFault(reason: TcReason | ReviewReadiness, profile: Profile, role: '실행' | '검토') {
  return reason === 'model_unavailable' ? '사용 불가' : profileFault(reason, profile, role)
}

/** 현황의 「TC 실행 기본 모델」 칸이다. 서버·PC 연결과 점검이 확인되지 않으면 지원 여부를 말하지 않는다. */
export function tcRoleLabel(view: EnvironmentView, disconnected = false) {
  return modelCell(defaultProfile(view, 'tc_default'), (profile) => {
    if (disconnected || view.connection !== 'connected' || isolationProblem(view)) return unknownValue
    const execution = profile.tcExecution
    if (!execution) return unknownValue
    if (execution.state !== 'blocked') return '준비됨'
    return (execution.reason && cellFault(execution.reason, profile, '실행')) ?? unknownValue
  })
}

/** 현황의 「AI 검토 기본 모델」 칸이다. AI 검토 제공 전이라는 안내는 연결 상태와 무관하게 보인다. */
export function reviewRoleLabel(view: EnvironmentView, disconnected = false) {
  if (view.reviewHeld) return '아직 제공하지 않음'
  return modelCell(defaultProfile(view, 'review_default'), (profile) => {
    if (disconnected || view.connection !== 'connected' || isolationProblem(view)) return unknownValue
    const readiness = profile.reviewReadiness
    if (!readiness) return unknownValue
    if (readiness === 'ready') return '준비됨'
    return cellFault(readiness, profile, '검토') ?? unknownValue
  })
}

const providerReasons = new Set<TcReason | ReviewReadiness>([
  'provider_disabled',
  'provider_not_installed',
  'login_required',
])
// 문제가 있는 항목의 시트를 바로 연다.
const openProviders = (profile: Profile | undefined) => providersLink(profile?.value?.provider)
const openProfiles = (profile: Profile | undefined) => profilesLink(profile?.profileId)

function effortMessage(view: EnvironmentView) {
  const value = defaultProfile(view, 'tc_default')?.value
  if (!value) return 'TC 실행 기본의 추론 강도를 지원하지 않습니다.'
  const effort = effortName(value.reasoningEffort)
  return `TC 실행 기본의 ${effort} 단계를 ${value.model}에서 지원하지 않습니다.`
}

function blockedVerdict(
  reason: TcReason | null,
  view: EnvironmentView,
): { text: string; link: EnvironmentLink | null } {
  const cannot = (message: string) => `실행할 수 없습니다. ${message}`
  const tc = defaultProfile(view, 'tc_default')
  switch (reason) {
    case 'not_connected':
      return { text: '연결된 PC가 없습니다.', link: helpLink('s-install', '설치 안내') }
    case 'pairing_pending':
      return { text: waitingForPc(view), link: helpLink('reconnect-device') }
    case 'disconnected':
      return { text: '사용할 PC에서 새로 연결하세요.', link: helpLink('s-install', '설치 안내') }
    case 'reconnect_required': {
      const text = noSignal(view)
        ? `${checkPcRunning} 켜져 있는데도 연결되지 않으면 PC에서 다시 로그인하세요.`
        : '사용할 PC에서 다시 로그인하세요.'
      return { text, link: helpLink('reconnect-device') }
    }
    case 'update_required':
      return { text: newRunBlocked, link: helpLink('update-required') }
    case 'offline':
      return { text: cannot('오프라인'), link: helpLink('offline') }
    case 'unconfirmed':
      return { text: cannot('연결 상태 확인 중'), link: helpLink('unconfirmed') }
    case 'tc_unset':
      return { text: 'TC 실행 기본 모델을 고르세요.', link: openProfiles(tc) }
    case 'provider_disabled':
      return { text: cannot('TC 실행 기본 프로필의 프로바이더 사용이 꺼져 있습니다.'), link: openProviders(tc) }
    case 'provider_not_installed':
      return { text: cannot('TC 실행 기본 프로필의 프로바이더가 설치되지 않았습니다.'), link: openProviders(tc) }
    case 'role_unsupported':
      return { text: cannot('TC 실행 기본 프로필의 프로바이더가 실행을 지원하지 않습니다.'), link: openProviders(tc) }
    case 'login_required':
      return { text: cannot('실행 Agent 로그인 필요'), link: openProviders(tc) }
    case 'tc_unknown':
      return { text: cannot('실행 Agent 지원 상태 확인 중'), link: helpLink('tc-unknown') }
    case 'model_unavailable':
      return { text: 'TC 실행 기본 모델을 사용할 수 없습니다.', link: openProfiles(tc) }
    case 'effort_unsupported':
      return { text: effortMessage(view), link: openProfiles(tc) }
    default:
      return { text: newRunBlocked, link: null }
  }
}

const waitCopy: Partial<Record<TcReason, string>> = {
  slot: '새 실행은 슬롯이 비면 시작합니다.',
  cleanup: '이전 실행 종료 대기',
  exclusive: '단독 실행 대기',
  person_limit: '개인 실행 한도 도달 · 대기',
}

/** AI 검토를 제공하는 서버에서 AI 검토 기본만 준비되지 않았을 때의 원인이다. */
function reviewWait(view: EnvironmentView) {
  if (view.reviewHeld) return null
  const profile = defaultProfile(view, 'review_default')
  if (!profile) return null
  if (!profile.value) return { cause: 'AI 검토 기본 모델 미선택', link: openProfiles(profile) }
  const readiness = profile.reviewReadiness
  if (!readiness || readiness === 'ready') return null
  const cause = profileFault(readiness, profile, '검토')
  if (!cause) return null
  if (readiness === 'unknown') return { cause, link: helpLink('tc-unknown') }
  return { cause, link: providerReasons.has(readiness) ? openProviders(profile) : openProfiles(profile) }
}

/** 현황 첫 줄의 새 실행 판정이다. 해결 링크는 하나만 돌려준다. 실행 환경 상태 안내는 `isolationIssue`가 맡는다. */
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
      return view.pendingPairing ? waitingForPc(view) : `${label} · 실행 환경 연결을 확인하세요.`
    case 'reconnect_required':
      if (!noSignal(view)) return '사용할 PC에서 다시 로그인하세요.'
      return complete ? `${label} · ${checkPcRunning}` : checkPcRunning
    case 'disconnected':
      return '사용할 PC에서 새로 연결하세요.'
    case 'update_required':
      return label
    case 'connected':
      break
  }
  const issue = isolationIssue(view)
  if (issue) return issue.message
  if (view.tcExecution.state === 'blocked') return runVerdict(view).text
  if (complete) return null
  const review = defaultProfile(view, 'review_default')
  if (review && !review.value && !view.reviewHeld) return 'AI 검토 기본 모델을 고르세요.'
  const wait = reviewWait(view)
  return wait ? `AI 검토 기본 · ${wait.cause}` : null
}

/** PC가 켜지기를 기다리는 상태에서 홈의 「실행 환경」 줄이 덧붙이는 조작이다. */
export function setupWait(view: EnvironmentView): { openLabel: string; help: boolean } | null {
  const complete = view.setupCompletedAt !== null
  const openLabel = complete ? '실행 환경 보기' : '실행 환경 열기'
  if (view.pendingPairing) return { openLabel, help: true }
  if (noSignal(view)) return { openLabel, help: !complete }
  return null
}

/** 연결된 PC에 「TC 실행 기본」 모델이 없어 설정을 마치지 못했으면 그 프로필이다. */
export function unsetTcProfile(view: EnvironmentView) {
  if (view.connection !== 'connected' || isolationProblem(view) || view.tcExecution.reason !== 'tc_unset') return null
  return defaultProfile(view, 'tc_default') ?? null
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

export function lastSeenLabel(view: EnvironmentView) {
  return view.lastSeenAt ? formatDateTime(view.lastSeenAt) : unknownValue
}

/** 서버가 준 운영체제 값은 표시 이름으로 바꾼다. */
export const osLabel = (os: string) => osLabels[os] ?? os

/** PC의 운영체제와 구조다. */
export function hostLabel(os: string, arch: string) {
  return `${osLabel(os)} · ${arch}`
}

export function platformLabel(view: EnvironmentView) {
  return view.os && view.arch ? hostLabel(view.os, view.arch) : unknownValue
}

export interface ChipContent {
  tone: EnvironmentTone
  /** 넓은 화면의 글자이자 낭독 이름이다. */
  long: string
  short: string
}

/** 내 작업의 합계다. `waiting`은 예약을 포함한다. */
interface WorkCounts {
  slots: { used: number; total: number } | null
  running: number
  reserved: number
  waiting: number
}

const slotsText = (slots: WorkCounts['slots']) => (slots ? `슬롯 ${slots.used}/${slots.total}` : '슬롯 미확인')

/** 막힌 것이 없는 칩의 글자다. 0건인 조각은 뺀다. */
export function workText({ slots, running, reserved, waiting }: WorkCounts) {
  return [
    slotsText(slots),
    running && `실행 중 ${running}`,
    reserved && `예약 ${reserved}`,
    waiting && `대기 ${waiting}`,
  ]
    .filter(Boolean)
    .join(' · ')
}

interface ServerState {
  disconnected: boolean
  reconnecting: boolean
}

/** `work`는 마지막으로 받은 합계다. 받은 적이 없으면 없다. */
export function chipContent(
  view: EnvironmentView | undefined,
  { disconnected, reconnecting }: ServerState,
  work: WorkCounts | undefined,
): ChipContent {
  const same = (tone: EnvironmentTone, text: string) => ({ tone, long: text, short: text })
  if (disconnected) {
    const left = work ? `슬롯 미확인 · 남은 작업 ${work.running + work.waiting}건` : '슬롯 미확인'
    return same(reconnecting ? 'neutral' : 'warning', left)
  }
  if (!view) return same('neutral', unknownValue)
  const { label, tone } = runState(view)
  if (label === '연결됨') {
    if (!work) return same(tone, slotsText(view.slots))
    return { tone, long: workText(work), short: slotsText(work.slots) }
  }
  const timed = (view.connection === 'offline' || label === '상태 미확인') && view.lastSeenAt
  // 연결한 PC가 끊기면 대기 중인 작업은 시작하지 못한다.
  const cut = view.connection !== 'connected' && view.connection !== 'none'
  const stopped = cut && work?.waiting ? ` · 대기 ${work.waiting}건 멈춤` : ''
  const long = timed ? `${label} · ${formatTime(view.lastSeenAt!)}` : label
  return { tone, long: long + stopped, short: label + stopped }
}
