import { useNavigate, useSearch } from '@tanstack/react-router'

import type { RoundPhase } from '@/api/schema.gen'
import { normalizeCategoryFilter } from '@/domain/category'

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
