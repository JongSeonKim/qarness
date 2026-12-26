import { normalizeCategoryFilter } from '@/domain/category'

import { catalogProjectSearch } from './project-search'

export interface ToolListSearch {
  project?: string
  q?: string
}

export interface RevisionSearch extends ToolListSearch {
  tool?: string
  category?: string
}

export function toolListSearch(search: Record<string, unknown>): ToolListSearch {
  const query = typeof search.q === 'string' ? search.q.trim() : ''
  return { ...catalogProjectSearch(search), q: query || undefined }
}

export function revisionSearch(search: Record<string, unknown>): RevisionSearch {
  const { project, q } = toolListSearch(search)
  const { tool } = search
  return {
    project,
    category: normalizeCategoryFilter(search.category),
    q,
    tool: typeof tool === 'string' && tool ? tool : undefined,
  }
}
