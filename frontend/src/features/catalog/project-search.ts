export interface CatalogProjectSearch {
  project?: string
}

export function catalogProjectSearch(search: Record<string, unknown>): CatalogProjectSearch {
  return { project: typeof search.project === 'string' ? search.project : undefined }
}
