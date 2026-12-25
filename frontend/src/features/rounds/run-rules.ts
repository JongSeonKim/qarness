// 회차에서 TC를 실행할 때 쓰는 프로필, 버튼이 막힌 사유, 접수하지 못한 사유를 정한다.
// 서버가 판정한 값을 문장으로 옮기며 다시 판정하지 않는다.
import type { EnvironmentView, ProfileRef, RoundViewCase, SavedProfile, UnsetProfile } from '@/api/schema.gen'
import {
  effortName,
  type EnvironmentLink,
  helpLink,
  isolationIssue,
  noSignal,
  profilesLink,
  providerLabels,
  type ProviderName,
  providersLink,
  unknownValue,
  waitingForPc,
} from '@/domain/environment'

export type Profile = SavedProfile | UnsetProfile

/** 「TC 실행 기본」을 고른 선택지의 값이다. 서버에는 null로 보낸다. */
export const builtinValue = 'default'

export const frozenNotice = '그사이 회차가 확정되어 실행하지 않았습니다.'
/** 다시 읽으면 새 프로필 값을 보게 되는 거절이다. */
export const profileRefusals = new Set(['PROFILE_CHANGED', 'PROFILE_UNAVAILABLE', 'PROFILE_REQUIRED'])

export function latestAttempt(tc: RoundViewCase) {
  return tc.attempts.at(-1)
}

/** 대기·실행 중인 시도가 있으면 새로 실행할 수 없다. */
export function inFlight(tc: RoundViewCase) {
  const status = latestAttempt(tc)?.status
  return status === 'waiting' || status === 'running'
}

/** 최신 시도의 1차 판정이 FAIL이다. */
export function failed(tc: RoundViewCase) {
  return latestAttempt(tc)?.verdict === 'FAIL'
}

/** 0건인 항목은 적지 않는다. */
export function counts(items: [string, number][]) {
  return items
    .filter(([, count]) => count)
    .map(([label, count]) => `${label} ${count}건`)
    .join(' · ')
}

const isSaved = (profile: Profile): profile is SavedProfile => profile.value !== null

const builtinName = 'TC 실행 기본'

export interface RunBlock {
  text: string
  link: EnvironmentLink | null
  /** 접수 결과가 같은 사유를 말하는지 견주는 값이다. */
  code: string
  /** 고른 프로필의 사유다. 다른 프로필을 고르면 풀린다. */
  profile: boolean
}

function profileName(profile: Profile) {
  return profile.kind === 'custom' ? profile.value.name : builtinName
}

/** 선택지와 확인 창의 「{이름} · {모델} · {추론 강도}」다. */
export function profileSummary(profile: Profile) {
  if (!profile.value) return `${profileName(profile)} · 모델 미선택`
  return `${profileName(profile)} · ${profile.value.model} · ${effortName(profile.value.reasoningEffort)}`
}

/** 회차에서 고른 TC 실행 프로필이다. 고르지 않았으면 기본이고, 고른 것이 삭제됐으면 없다. */
export function chosenProfile(view: EnvironmentView, choice: string | null): Profile | undefined {
  return view.profiles.find((profile) => (choice ? profile.profileId === choice : profile.kind === 'tc_default'))
}

/** 고를 수 있는 순서다. 첫 줄은 「TC 실행 기본」이고 이어서 추가 프로필이다. */
export function runProfiles(view: EnvironmentView): Profile[] {
  return [
    ...view.profiles.filter((profile) => profile.kind === 'tc_default'),
    ...view.profiles.filter((profile) => profile.kind === 'custom'),
  ]
}

// PC의 연결과 점검 사유는 어느 프로필을 골라도 같으므로 프로필의 판정에서 뺀다.
const profileReasons = new Set([
  'tc_unset',
  'provider_disabled',
  'provider_not_installed',
  'tc_unknown',
  'login_required',
  'role_unsupported',
  'model_unavailable',
  'effort_unsupported',
])

export function usable(profile: Profile) {
  if (!profile.value) return false
  const reason = profile.tcExecution?.state === 'blocked' ? profile.tcExecution.reason : null
  return !reason || !profileReasons.has(reason)
}

const environmentBlock = (code: string, text: string, link: EnvironmentLink): RunBlock => ({
  code,
  text,
  link,
  profile: false,
})

/** PC의 연결과 점검 때문에 새로 실행할 수 없는 사유다. */
export function connectionBlock(view: EnvironmentView): RunBlock | null {
  switch (view.connection) {
    case 'none':
      return environmentBlock('NOT_CONNECTED', '연결된 PC가 없습니다.', helpLink('s-install', '설치 안내'))
    case 'unconfirmed':
      return view.pendingPairing
        ? environmentBlock('NOT_READY', waitingForPc(view), helpLink('reconnect-device'))
        : environmentBlock('NOT_READY', 'PC 연결 상태를 확인하는 중이라 실행할 수 없습니다.', helpLink('unconfirmed'))
    case 'offline':
      return environmentBlock('NOT_CONNECTED', 'PC가 오프라인이라 실행할 수 없습니다.', helpLink('offline'))
    case 'reconnect_required':
      return environmentBlock(
        'NOT_CONNECTED',
        noSignal(view) ? 'PC의 신호가 없어 실행할 수 없습니다.' : '사용할 PC에서 다시 로그인하세요.',
        helpLink('reconnect-device'),
      )
    case 'disconnected':
      return environmentBlock('NOT_CONNECTED', '사용할 PC에서 새로 연결하세요.', helpLink('s-install', '설치 안내'))
    case 'update_required':
      return environmentBlock(
        'UPDATE_REQUIRED',
        '업데이트가 필요해 새로 실행할 수 없습니다.',
        helpLink('update-required'),
      )
    case 'connected': {
      const issue = isolationIssue(view)
      if (!issue) return null
      const lead = view.reviewHeld ? '새로 실행할 수 없습니다.' : '새 TC 실행과 검토 재요청을 할 수 없습니다.'
      return environmentBlock('NOT_READY', `${lead} ${issue.message}`, issue.link)
    }
  }
}

export function accountBlock(targets: string[]): RunBlock | null {
  if (!targets.length) return null
  return {
    code: 'SUT_ACCOUNT_UNSUPPORTED',
    text: `테스트 계정이 필요한 대상(${targets.join(', ')})에서는 아직 TC 실행을 지원하지 않습니다.`,
    link: null,
    profile: false,
  }
}

/** 영문과 숫자는 읽는 소리로 받침을 가린다. */
export function objectParticle(word: string) {
  const last = word.slice(-1)
  const code = last.charCodeAt(0)
  const closed = code >= 0xac00 && code <= 0xd7a3 ? (code - 0xac00) % 28 > 0 : /[lmnr013678]/i.test(last)
  return closed ? '을' : '를'
}

/** PC 이름 뒤의 조사다. MacBook(맥북)·Laptop(랩톱)처럼 k·p·t로 끝나는 영문 이름은 받침으로 읽는다. */
export function deviceParticle(name: string) {
  return /[kpt]$/i.test(name) ? '을' : objectParticle(name)
}

/** 기록만 바꿔서는 끝나지 않는 프로그램을 끝내는 방법이다. */
export function restartToEnd(pc: string) {
  return `PC를 쓸 수 있으면 ${pc}${deviceParticle(pc)} 다시 시작해 끝내세요. 그 PC의 다른 실행도 멈춥니다.`
}

/** 거절 사유를 쓸 때의 프로필이다. 접수 요청에 보낸 값을 그대로 쓴다. */
export interface RejectedProfile {
  profileId: string
  name: string
  provider: ProviderName
  model: string
  reasoningEffort: 'low' | 'medium' | 'high' | 'xhigh' | null
}

function rejectedProfile(profile: Profile & { value: NonNullable<Profile['value']> }): RejectedProfile {
  const { provider, model, reasoningEffort } = profile.value
  return { profileId: profile.profileId, name: profileName(profile), provider, model, reasoningEffort }
}

/** 프로필 이름을 한 번 부르는 한 문장과, 풀 수 있는 화면이 있으면 그 링크다. */
function profileReason(code: string, profile: RejectedProfile): { text: string; link: EnvironmentLink | null } | null {
  const { name, model, provider, profileId } = profile
  const who = `${name}의 프로바이더(${providerLabels[provider]})`
  const providers = providersLink(provider)
  const profiles = profilesLink(profileId)
  switch (code) {
    case 'PROVIDER_DISABLED':
      return { text: `${who} 사용이 꺼져 있습니다.`, link: providers }
    case 'PROVIDER_NOT_INSTALLED':
      return { text: `${who}가 설치되지 않았습니다.`, link: providers }
    case 'LOGIN_REQUIRED':
      return { text: `${who}에 로그인해야 합니다.`, link: providers }
    case 'ROLE_UNSUPPORTED':
      return { text: `${who}는 실행을 지원하지 않습니다.`, link: providers }
    case 'MODEL_UNAVAILABLE':
      return { text: `${name}의 「${model}」${objectParticle(model)} 사용할 수 없습니다.`, link: profiles }
    case 'EFFORT_UNSUPPORTED':
      return {
        text: `${name}의 ${effortName(profile.reasoningEffort)} 단계를 ${model}에서 지원하지 않습니다.`,
        link: profiles,
      }
    default:
      return null
  }
}

/** 고른 프로필을 쓸 수 없는 사유다. 기본 프로필의 차단은 물려받지 않는다. */
export function profileBlock(view: EnvironmentView, choice: string | null): RunBlock | null {
  const profile = chosenProfile(view, choice)
  if (!profile) {
    return choice
      ? { code: 'PROFILE_UNAVAILABLE', text: '이 회차에서 고른 프로필이 삭제됐습니다.', link: null, profile: true }
      : { code: 'UNKNOWN', text: unknownValue, link: null, profile: false }
  }
  if (!isSaved(profile)) {
    return {
      code: 'PROFILE_REQUIRED',
      text: 'TC 실행 기본 모델을 아직 고르지 않았습니다.',
      link: profilesLink(profile.profileId),
      profile: true,
    }
  }
  if (usable(profile)) return null
  const reason = profile.tcExecution!.reason!
  if (reason === 'tc_unknown') {
    return {
      code: 'NOT_READY',
      text: `${profileName(profile)}의 지원 상태를 확인하는 중입니다.`,
      link: helpLink('tc-unknown'),
      profile: true,
    }
  }
  const code = reason.toUpperCase()
  return { code, ...profileReason(code, rejectedProfile(profile))!, profile: true }
}

/** 실행 버튼이 막힌 사유다. 계정 대상, PC, 고른 프로필의 순서로 처음 걸린 하나를 낸다. */
export function runBlock(view: EnvironmentView, choice: string | null, accountTargets: string[]) {
  return accountBlock(accountTargets) ?? connectionBlock(view) ?? profileBlock(view, choice)
}

export const otherProfileHint = ' 「내 회차 프로필」에서 다른 프로필을 고르세요.'

/** `otherProfileHint`를 붙일 수 있는지다. 고를 수 있는 다른 프로필이 있어야 한다. */
export function hasOtherProfile(view: EnvironmentView, choice: string | null) {
  const current = chosenProfile(view, choice)?.profileId
  return runProfiles(view).some((profile) => profile.profileId !== current && usable(profile))
}

const waitSentences: Record<string, string> = {
  slot: '슬롯이 비면 시작합니다.',
  exclusive: '단독 실행이 끝나면 시작합니다.',
  person_limit: '실행 중인 수가 개인 한도보다 적어지면 시작합니다.',
}

/** 접수는 되지만 바로 시작하지 않는 사유다. */
export function waitSentence(view: EnvironmentView, choice: string | null) {
  const profile = chosenProfile(view, choice)
  const execution = profile && isSaved(profile) ? profile.tcExecution : undefined
  return execution?.state === 'wait' && execution.reason ? (waitSentences[execution.reason] ?? null) : null
}

/** 확인 창에서 본 프로필이다. */
export interface SeenProfile {
  ref: ProfileRef
  line: string
  rejected: RejectedProfile
}

export function seenProfile(view: EnvironmentView, choice: string | null): SeenProfile | null {
  const profile = chosenProfile(view, choice)
  if (!profile?.value) return null
  return {
    ref: { profileId: profile.profileId, revision: profile.revision },
    line: profileSummary(profile),
    rejected: rejectedProfile(profile),
  }
}

/** PC나 서버 상태 때문인 거절이다. 요청 전체가 이 사유면 확인 창에 남긴다. */
export const environmentRefusals = new Set(['NOT_CONNECTED', 'UPDATE_REQUIRED', 'NOT_READY', 'STALE_GENERATION'])

/** 접수하지 못한 TC 한 건의 사유다. `current`는 거절을 받은 뒤 다시 읽은 PC의 사유다. */
export function itemReason(
  code: string,
  profile: RejectedProfile,
  accountTargets: string[],
  current: RunBlock | null,
): { text: string; link: EnvironmentLink | null } {
  const sentence = (text: string) => ({ text, link: null })
  switch (code) {
    case 'ROUND_FROZEN':
      return sentence(frozenNotice)
    case 'SUT_ACCOUNT_UNSUPPORTED':
      return sentence(
        accountBlock(accountTargets)?.text ?? '테스트 계정이 필요한 대상에서는 아직 TC 실행을 지원하지 않습니다.',
      )
    case 'ATTEMPT_CHANGED':
      return sentence('그사이 이 TC의 새 시도가 생겼습니다. 확인한 뒤 필요하면 다시 실행하세요.')
    case 'STALE_GENERATION':
      return sentence('그사이 연결된 PC가 바뀌어 실행하지 않았습니다. 실행 환경을 확인한 뒤 다시 시도하세요.')
  }
  if (environmentRefusals.has(code)) {
    if (current?.code === code) return current
    if (code === 'UPDATE_REQUIRED') return sentence('업데이트가 필요해 새로 실행할 수 없습니다.')
    return sentence('PC 연결 상태를 확인하는 중이라 실행할 수 없습니다.')
  }
  const reason = profileReason(code, profile)
  if (!reason) return sentence('실행하지 못했습니다. 다시 시도하세요.')
  return code === 'MODEL_UNAVAILABLE' ? { ...reason, text: `${reason.text} 다른 모델을 고르세요.` } : reason
}
