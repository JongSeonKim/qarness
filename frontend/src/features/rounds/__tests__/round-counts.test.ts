import { expect, test } from 'vitest'

import { runRound } from '@/test/runs'

import { countLine, progressItems, verdictItems } from '../round-counts'

const summary = {
  ...runRound().summary,
  waiting: 2,
  running: 4,
  stopping: 3,
  unconfirmed: 1,
  ended: 5,
  unexecuted: 1,
  verdictCounts: { PASS: 2, FAIL: 0, BLOCKED: 0, INCONCLUSIVE: 1 },
}

test('겹쳐 온 진행 건수를 나누고 0건은 적지 않는다', () => {
  expect(countLine(progressItems(summary))).toBe('대기 2 · 실행 중 1 · 중단하는 중 2 · PC 확인 필요 1 · 미실행 1')
  expect(countLine(progressItems(summary, { ended: true }))).toBe(
    '대기 2 · 실행 중 1 · 중단하는 중 2 · PC 확인 필요 1 · 끝남 5 · 미실행 1',
  )
})

test('끝난 수에서 판정 수를 뺀 것이 판정 없이 끝남이다', () => {
  expect(countLine(verdictItems(summary))).toBe('PASS 2 · UNCLEAR 1 · 판정 없이 끝남 2')
})
