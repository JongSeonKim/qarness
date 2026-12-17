import { expect, test } from 'vitest'

import { formatAuditTime, fullAuditTime } from '../audit-labels'

test('감사 시각은 해가 다를 때만 목록에 연도를 붙이고 전체 시각을 로컬로 표시한다', () => {
  const reference = new Date(2026, 11, 17)
  const thisYear = new Date(2026, 11, 17, 8, 5, 4).toISOString()
  const lastYear = new Date(2025, 11, 17, 8, 5, 4).toISOString()

  expect(formatAuditTime(thisYear, reference)).toBe('12-17 08:05')
  expect(formatAuditTime(lastYear, reference)).toBe('2025-12-17 08:05')
  expect(fullAuditTime(thisYear)).toBe('2026-12-17 08:05:04')
})
