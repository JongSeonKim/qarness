import { describe, expect, test } from 'vitest'

import type { EnvironmentView, SavedProfile } from '@/api/schema.gen'
import { noEnvironment } from '@/test/environment'

import { chipContent, reviewHeld, reviewRoleLabel, runState, runVerdict, setupNote, tcRoleLabel } from '../environment'

const saved = (kind: 'tc_default' | 'review_default', extra: Partial<SavedProfile>): SavedProfile => ({
  profileId: kind,
  kind,
  revision: 1,
  value: { name: kind, provider: 'claude', model: 'mock', reasoningEffort: null, memo: '' },
  ...extra,
})

const connected: EnvironmentView = {
  ...noEnvironment,
  connection: 'connected',
  deviceId: 'device',
  deviceName: '모의 · dev',
  generation: 1,
  lastSeenAt: '2026-12-24T05:02:31Z',
  isolation: { state: 'ready', reason: null },
  slots: {
    used: 1,
    total: 2,
    byProvider: { codex: null, claude: null },
    observedAt: '2026-12-24T05:02:31Z',
  },
  tcExecution: { state: 'ready', reason: null },
  profiles: [
    saved('tc_default', { tcExecution: { state: 'ready', reason: null } }),
    saved('review_default', { reviewReadiness: 'review_held' }),
  ],
}

const withReview = (reviewReadiness: SavedProfile['reviewReadiness']): EnvironmentView => ({
  ...connected,
  profiles: [connected.profiles[0]!, saved('review_default', { reviewReadiness })],
})

const unsetReview = {
  profileId: 'review_default',
  kind: 'review_default',
  revision: 0,
  value: null,
} as const

describe('연결과 새 실행 상태', () => {
  test.each([
    [{}, '연결됨', 'success', '슬롯 1/2'],
    [{ slots: null }, '연결됨', 'success', '슬롯 미확인'],
    [{ isolation: { state: 'unknown', reason: null } }, '새 실행 불가', 'warning', '새 실행 불가'],
    [{ tcExecution: { state: 'blocked', reason: 'login_required' } }, '새 실행 불가', 'warning', '새 실행 불가'],
    [{ tcExecution: { state: 'wait', reason: 'slot' } }, '연결됨', 'success', '슬롯 1/2'],
    [{ connection: 'offline' }, '오프라인', 'danger', /^오프라인 · \d\d:\d\d$/],
    [{ connection: 'unconfirmed' }, '상태 미확인', 'warning', /^상태 미확인 · \d\d:\d\d$/],
    [
      { connection: 'unconfirmed', pendingPairing: { kind: 'initial', phase: 'connecting' } },
      '연결 중',
      'neutral',
      '연결 중',
    ],
    [{ connection: 'reconnect_required' }, '다시 로그인 필요', 'warning', '다시 로그인 필요'],
    [{ connection: 'update_required' }, '업데이트 필요', 'warning', '업데이트 필요'],
  ] as const)('%o는 %s로 보인다', (change, label, tone, chip) => {
    const view = { ...connected, ...change } as EnvironmentView
    expect(runState(view)).toEqual({ label, tone })
    expect(chipContent(view, false).long).toMatch(chip)
  })

  test('서버에 닿지 않으면 마지막 상태 대신 슬롯 미확인을 보인다', () => {
    expect(chipContent(connected, true)).toMatchObject({ long: '슬롯 미확인', tone: 'warning' })
  })
})

describe('역할 준비와 검토 보류', () => {
  test('로그인이 필요한 프로바이더의 역할은 미지원이 아니라 로그인 필요로 적는다', () => {
    const view: EnvironmentView = {
      ...connected,
      tcExecution: { state: 'blocked', reason: 'login_required' },
      profiles: [
        saved('tc_default', { tcExecution: { state: 'blocked', reason: 'login_required' } }),
        saved('review_default', { reviewReadiness: 'login_required' }),
      ],
    }
    expect(tcRoleLabel(view)).toBe('Claude Code 로그인 필요')
    expect(reviewRoleLabel(view)).toBe('Claude Code 로그인 필요')
    expect(runVerdict(view).link).toMatchObject({ to: 'providers' })
  })

  test('연결이 확인되지 않으면 실행 기본의 준비 여부를 말하지 않는다', () => {
    expect(tcRoleLabel({ ...connected, connection: 'offline' })).toBe('확인할 수 없음')
  })

  test('검토를 보류한 서버에서는 연결이 끊겨도 보류를 보이고 검토 대기를 말하지 않는다', () => {
    expect(reviewRoleLabel({ ...connected, connection: 'offline' })).toBe('AI 검토 보류')
    expect(runVerdict(connected)).toEqual({ text: '실행 가능', link: null })
  })

  test('검토를 보류하지 않는 서버에서 검토 기본만 준비되지 않으면 원인을 덧붙인다', () => {
    expect(runVerdict(withReview('role_unsupported'))).toMatchObject({
      text: '실행 가능 · 검토 대기: Claude Code는 검토를 지원하지 않습니다',
      link: { to: 'profiles' },
    })
    expect(runVerdict(withReview('ready'))).toEqual({ text: '실행 가능', link: null })
  })

  test('저장한 검토 프로필이 없으면 보류인지 알 수 없어 검토 대기를 말하지 않는다', () => {
    const view = { ...connected, profiles: [connected.profiles[0]!, unsetReview] }
    expect(reviewHeld(view)).toBeNull()
    expect(runVerdict(view).text).toBe('실행 가능')
    expect(reviewRoleLabel(view)).toBe('모델 미선택')
  })
})

describe('홈의 실행 환경 줄', () => {
  test('설정을 마쳤고 문제가 없으면 덧붙이지 않는다', () => {
    expect(setupNote({ ...connected, setupCompletedAt: '2026-12-24T05:00:00Z' })).toBeNull()
  })

  test('설정을 마쳤어도 지금의 연결 문제는 알린다', () => {
    const view = { ...connected, connection: 'offline', setupCompletedAt: '2026-12-24T05:00:00Z' } as const
    expect(setupNote(view)).toBe('오프라인 · 실행 환경 연결을 확인하세요.')
  })
})
