export interface CatalogDetailSearch {
  project?: string
  projectId?: string
  rev?: number
  from?: number
  to?: number
}

function revision(value: unknown) {
  const number =
    typeof value === 'number' ? value : typeof value === 'string' && /^\d+$/.test(value) ? Number(value) : NaN
  return Number.isSafeInteger(number) && number > 0 ? number : undefined
}

export function catalogDetailSearch(search: Record<string, unknown>): CatalogDetailSearch {
  return {
    project: typeof search.project === 'string' && search.project ? search.project : undefined,
    projectId: typeof search.projectId === 'string' && search.projectId ? search.projectId : undefined,
    rev: revision(search.rev),
    from: revision(search.from),
    to: revision(search.to),
  }
}
