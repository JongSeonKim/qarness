export function roundSearch(input: Record<string, unknown>): { q?: string; project?: string } {
  return {
    q: typeof input.q === 'string' || typeof input.q === 'number' ? String(input.q) : undefined,
    project: typeof input.project === 'string' ? input.project : undefined,
  }
}
export function toggle(selected: string[], id: string) {
  return selected.includes(id) ? selected.filter((value) => value !== id) : [...selected, id]
}
