import { describe, expect, test } from 'vitest'

import type { EnvironmentView, SavedProfile } from '@/api/schema.gen'
import contract from '@/test/contracts/workload.json'
import { connectedEnvironment } from '@/test/environment'
import { formatDateTime, formatTime } from '@/ui/date-time'

import {
  chipContent,
  lastSeenLabel,
  reviewRoleLabel,
  runState,
  runVerdict,
  setupNote,
  tcRoleLabel,
  workText,
} from '../environment'

const saved = (kind: 'tc_default' | 'review_default', extra: Partial<SavedProfile>): SavedProfile => ({
  profileId: kind,
  kind,
  revision: 1,
  value: { name: kind, provider: 'claude', model: 'mock', reasoningEffort: null, memo: '' },
  ...extra,
})

const connected: EnvironmentView = {
  ...connectedEnvironment,
  slots: {
    used: 1,
    total: 2,
    byProvider: { codex: null, claude: null },
    observedAt: '2026-12-24T05:02:31Z',
  },
  profiles: [
    saved('tc_default', { tcExecution: { state: 'ready', reason: null } }),
    saved('review_default', { reviewReadiness: 'review_held' }),
  ],
}

/** AI 검토를 하는 서버다. */
const withReview = (reviewReadiness: SavedProfile['reviewReadiness']): EnvironmentView => ({
  ...connected,
  reviewHeld: false,
  profiles: [connected.profiles[0]!, saved('review_default', { reviewReadiness })],
})

const unsetReview = {
  profileId: 'review_default',
  kind: 'review_default',
  revision: 0,
  value: null,
} as const

const live = { disconnected: false, reconnecting: false }

describe('연결과 새 실행 상태', () => {
  test.each([
    [{}, '연결됨', 'success', '슬롯 1/2'],
    [{ slots: null }, '연결됨', 'success', '슬롯 미확인'],
    [{ isolation: { state: 'unknown', reason: null } }, '새 실행 불가', 'warning', '새 실행 불가'],
    [
      { tcExecution: { state: 'blocked', reason: 'login_required' } },
      '기본 프로필 확인 필요',
      'warning',
      '기본 프로필 확인 필요',
    ],
    [{ tcExecution: { state: 'blocked', reason: 'tc_unknown' } }, '새 실행 불가', 'warning', '새 실행 불가'],
    [
      { isolation: { state: 'not_ready', reason: null }, tcExecution: { state: 'blocked', reason: 'tc_unset' } },
      '새 실행 불가',
      'warning',
      '새 실행 불가',
    ],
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
    expect(chipContent(view, live, undefined).long).toMatch(chip)
  })

  test('서버에 닿지 않으면 마지막 상태 대신 슬롯 미확인을 보인다', () => {
    expect(chipContent(connected, { ...live, disconnected: true }, undefined)).toMatchObject({
      long: '슬롯 미확인',
      tone: 'warning',
    })
  })
})

describe('칩의 내 작업', () => {
  // 검토는 아직 제공하지 않아 검토가 든 행은 뺀다.
  const rows = contract.workload_chip.filter((row) => row[2] === 0)

  test.each(rows)(
    '실행 %s, 대기 %s, 검토 %s, 예약 %s, 슬롯 %s/%s의 문구',
    (running, waiting, _, reserved, used, total, text) => {
      const slots = used === null ? null : { used: used as number, total: total as number }
      expect(
        workText({ running: running as number, waiting: waiting as number, reserved: reserved as number, slots }),
      ).toBe(text)
    },
  )

  const work = { slots: { used: 1, total: 3 }, running: 1, reserved: 0, waiting: 2 }

  test.each(['unconfirmed', 'offline', 'update_required', 'reconnect_required', 'disconnected'] as const)(
    'PC 연결이 %s이면 상태 이름 뒤에 멈춘 대기를 적는다',
    (connection) => {
      const view: EnvironmentView = { ...connected, connection }
      const { label } = runState(view)
      const content = chipContent(view, live, work)
      expect(content.long).toMatch(/ · 대기 2건 멈춤$/)
      expect(content.short).toBe(`${label} · 대기 2건 멈춤`)
      expect(chipContent(view, live, { ...work, waiting: 0 }).long).not.toContain('멈춤')
    },
  )

  test('마지막 확인 시각은 그대로 두고 멈춘 대기를 잇는다', () => {
    const view: EnvironmentView = { ...connected, connection: 'offline' }
    expect(chipContent(view, live, work).long).toBe(`오프라인 · ${formatTime(view.lastSeenAt!)} · 대기 2건 멈춤`)
  })

  test('새 실행이 막히면 건수 대신 상태 이름을 보인다', () => {
    const view: EnvironmentView = { ...connected, tcExecution: { state: 'blocked', reason: 'tc_unset' } }
    expect(chipContent(view, live, work).long).toBe('기본 프로필 확인 필요')
  })

  test('서버에 닿지 않으면 마지막으로 받은 진행과 대기의 합을 적고, 다시 읽는 동안에는 중립 점이다', () => {
    const lost = { disconnected: true, reconnecting: false }
    expect(chipContent(connected, lost, work)).toMatchObject({ long: '슬롯 미확인 · 남은 작업 3건', tone: 'warning' })
    expect(chipContent(connected, { ...lost, reconnecting: true }, work).tone).toBe('neutral')
  })
})

describe('역할 준비와 검토 보류', () => {
  test('로그인이 필요한 프로바이더의 역할은 미지원이 아니라 로그인 필요로 적는다', () => {
    const view: EnvironmentView = {
      ...connected,
      reviewHeld: false,
      tcExecution: { state: 'blocked', reason: 'login_required' },
      profiles: [
        saved('tc_default', { tcExecution: { state: 'blocked', reason: 'login_required' } }),
        saved('review_default', { reviewReadiness: 'login_required' }),
      ],
    }
    expect(tcRoleLabel(view)).toBe('mock · Claude Code 로그인 필요')
    expect(reviewRoleLabel(view)).toBe('mock · Claude Code 로그인 필요')
    expect(runVerdict(view).link).toMatchObject({ to: 'providers' })
  })

  test('서버나 PC 연결이 확인되지 않으면 고른 모델만 알리고 준비 여부를 말하지 않는다', () => {
    expect(tcRoleLabel({ ...connected, connection: 'offline' })).toBe('mock · 확인할 수 없음')
    expect(tcRoleLabel(connected, true)).toBe('mock · 확인할 수 없음')
  })

  test('AI 검토 제공 전에는 연결이 끊겨도 제공 전임을 보이고 검토 대기를 말하지 않는다', () => {
    expect(reviewRoleLabel({ ...connected, connection: 'offline' })).toBe('아직 제공하지 않음')
    expect(runVerdict(connected)).toEqual({ text: '실행 가능', link: null })
  })

  test('AI 검토를 제공하는 서버에서 AI 검토 기본만 준비되지 않으면 원인을 덧붙인다', () => {
    expect(runVerdict(withReview('role_unsupported'))).toMatchObject({
      text: '실행 가능 · 검토 대기: Claude Code는 검토를 지원하지 않습니다',
      link: { to: 'profiles' },
    })
    expect(runVerdict(withReview('ready'))).toEqual({ text: '실행 가능', link: null })
  })

  test('AI 검토 제공 전에는 모델을 고르지 않았어도 모델 미선택을 말하지 않는다', () => {
    const view = { ...connected, profiles: [connected.profiles[0]!, unsetReview] }
    expect(reviewRoleLabel(view)).toBe('아직 제공하지 않음')
    expect(reviewRoleLabel({ ...view, reviewHeld: false })).toBe('모델 미선택')
  })

  test.each([
    ['tc_default', '실행을'],
    ['review_default', '검토를'],
  ] as const)('지원하지 않는 역할은 %s에 맞는 조사로 적는다', (kind, object) => {
    const view = withReview('role_unsupported')
    view.profiles = [
      saved('tc_default', { tcExecution: { state: 'blocked', reason: 'role_unsupported' } }),
      saved('review_default', { reviewReadiness: 'role_unsupported' }),
    ]
    const label = kind === 'tc_default' ? tcRoleLabel(view) : reviewRoleLabel(view)
    expect(label).toBe(`mock · Claude Code는 ${object} 지원하지 않습니다`)
  })

  test('검토의 지원 상태를 확인하는 중이면 지원 상태 도움말로 연결한다', () => {
    expect(runVerdict(withReview('unknown')).link).toMatchObject({ to: 'help', hash: 'tc-unknown' })
  })

  test('다시 로그인의 첫 신호를 기다리는 동안에도 서버가 준 확인 시각을 보인다', () => {
    const view: EnvironmentView = {
      ...connected,
      connection: 'unconfirmed',
      pendingPairing: { kind: 'resume', phase: 'connecting' },
    }
    expect(lastSeenLabel(view)).toBe(formatDateTime(connected.lastSeenAt!))
    expect(lastSeenLabel({ ...view, lastSeenAt: null })).toBe('확인할 수 없음')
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

  test('실행을 막는 사유가 AI 검토 기본 미선택보다 먼저다', () => {
    const view: EnvironmentView = {
      ...withReview('ready'),
      tcExecution: { state: 'blocked', reason: 'login_required' },
      profiles: [connected.profiles[0]!, unsetReview],
    }
    expect(setupNote(view)).toBe('실행할 수 없습니다. 실행 Agent 로그인 필요')
  })

  test('검토만 준비되지 않았으면 검토 사유를 적는다', () => {
    expect(setupNote(withReview('login_required'))).toBe('AI 검토 기본 · Claude Code 로그인 필요')
    expect(setupNote({ ...withReview('ready'), profiles: [connected.profiles[0]!, unsetReview] })).toBe(
      'AI 검토 기본 모델을 고르세요.',
    )
  })
})
