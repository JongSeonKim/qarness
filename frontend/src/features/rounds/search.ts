import { useNavigate, useSearch } from '@tanstack/react-router'

import type { RoundPhase } from '@/api/schema.gen'
import { normalizeCategoryFilter } from '@/domain/category'

/** 회차 목록의 상태 필터다. 고르지 않으면 전체다. */
export type RoundFilter = Exclude<RoundPhase, 'finalized'>

export function roundSearch(input: Record<string, unknown>): {
  q?: string
  filter?: RoundFilter
  project?: string
  category?: string
} {
  return {
    filter: input.filter === 'in_progress' || input.filter === 'awaiting_review' ? input.filter : undefined,
    q: typeof input.q === 'string' || typeof input.q === 'number' ? String(input.q) : undefined,
    project: typeof input.project === 'string' ? input.project : undefined,
    category: normalizeCategoryFilter(input.category),
  }
}
/** 회차 화면의 분류 조건은 주소에 둔다. 조건을 바꿔도 입력 중인 내용과 선택은 그대로다. */
export function useCategorySearch() {
  const category = useSearch({ strict: false, select: (search) => search.category })
  const navigate = useNavigate()
  const change = (next: string | undefined) =>
    void navigate({
      to: '.',
      search: (previous) => ({ ...previous, category: next }),
      state: (previous) => previous,
      replace: true,
      resetScroll: false,
      ignoreBlocker: true,
    })
  return [category, change] as const
}
export function toggle(selected: string[], id: string) {
  return selected.includes(id) ? selected.filter((value) => value !== id) : [...selected, id]
}
