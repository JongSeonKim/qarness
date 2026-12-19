export interface RevisionSearch {
  project?: string
  projectId?: string
  item?: string
  rev?: number
}

export interface RevisionDetailTarget {
  projectId: string
  item: string
  revision: number
}

export function revisionSearch(search: Record<string, unknown>): RevisionSearch {
  const { projectId, item, rev } = search
  return {
    project: typeof search.project === 'string' ? search.project : undefined,
    projectId: typeof projectId === 'string' ? projectId : undefined,
    item: typeof item === 'string' ? item : undefined,
    rev: typeof rev === 'number' && Number.isSafeInteger(rev) && rev > 0 ? rev : undefined,
  }
}

export function revisionDetailTarget(search: RevisionSearch): RevisionDetailTarget | null {
  const { projectId, item, rev } = search
  return projectId && item && rev ? { projectId, item, revision: rev } : null
}
