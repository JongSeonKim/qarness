import type { RoundView } from '@/api/schema.gen'

export function roundTitle(row: RoundView) {
  return [row.roundNo + '회차', row.name].filter(Boolean).join(' · ')
}
