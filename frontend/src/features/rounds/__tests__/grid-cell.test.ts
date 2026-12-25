import { expect, test } from 'vitest'

import type { Attempt, RunAbortCause, StopView } from '@/api/schema.gen'
import { runAttempt } from '@/test/runs'

import { cellState } from '../grid-cell'

const running = { status: 'running', startedAt: '2026-12-25T00:00:00Z' } as const
const aborted = (abortCause: RunAbortCause) => ({ status: 'aborted', abortCause }) as const
const stop = (phase: StopView['phase']) => ({ stop: { phase } as StopView })

test.each<[Partial<Attempt>, string, string]>([
  [{}, 'waiting', '실행 대기'],
  [{ waitReason: 'slot' }, 'waiting', '실행 대기'],
  [{ waitReason: 'login' }, 'held', '실행 대기 · 로그인 필요'],
  [{ waitReason: 'not_ready', waitProvider: 'codex' }, 'waiting', '실행 대기'],
  [{ status: 'running' }, 'running', '시작하는 중'],
  [running, 'running', '실행 중'],
  [{ ...running, ...stop('requested') }, 'stopping', '중단 요청됨'],
  [{ ...running, ...stop('terminating') }, 'stopping', '중단하는 중'],
  [{ ...running, ...stop('terminating'), exitUnconfirmed: true }, 'unconfirmed', 'PC 확인 필요'],
  [{ status: 'recorded', verdict: 'INCONCLUSIVE' }, 'INCONCLUSIVE', 'UNCLEAR'],
  [aborted('timeout'), 'aborted', '중단'],
  [aborted('spawn_failed'), 'not_started', '시작 못 함'],
  [aborted('waiting_cancelled'), 'cancelled', '취소'],
])('%o 칸은 표의 상태 이름을 쓴다', (over, kind, label) => {
  expect(cellState(runAttempt(over), true)).toEqual({ kind, label })
})
