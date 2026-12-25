import type { RoundView } from '@/api/schema.gen'

/** 목록과 홈에 적는 회차 이름이다. */
export function roundTitle(row: RoundView) {
  return [row.roundNo + '회차', row.name].filter(Boolean).join(' · ')
}
