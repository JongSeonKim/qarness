export interface RevisionSearch {
  project?: string
  q?: string
  tool?: string
}

export function revisionSearch(search: Record<string, unknown>): RevisionSearch {
  const { q, tool } = search
  const query = typeof q === 'string' ? q.trim() : ''
  return {
    project: typeof search.project === 'string' ? search.project : undefined,
    q: query || undefined,
    tool: typeof tool === 'string' && tool ? tool : undefined,
  }
}
