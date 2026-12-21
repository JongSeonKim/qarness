import type { CatalogItem, ToolListItem } from '@/api/schema.gen'

interface CatalogToolOption {
  id: string
  name: string
}

function normalize(value: string) {
  return value.normalize('NFC').toLowerCase()
}

function matches(needle: string, name: string, other: string) {
  return !needle || normalize(name).includes(needle) || normalize(other).includes(needle)
}

export function categories(items: readonly { category: string | null }[]) {
  return [...new Set(items.flatMap((item) => (item.category ? [item.category] : [])))].sort((a, b) =>
    a.localeCompare(b, 'ko'),
  )
}

export function matchesCategory(value: string | null, filter?: string) {
  return !filter || (filter === 'none' ? value === null : value !== null && filter === `name:${value}`)
}

export function filterCases<
  T extends Pick<CatalogItem, 'category' | 'key' | 'name'> & Partial<Pick<CatalogItem, 'tools'>>,
>(items: readonly T[], query: string, toolId: string | undefined, category?: string) {
  const needle = normalize(query.trim())
  return items.filter(
    (item) =>
      matches(needle, item.name, item.key) &&
      matchesCategory(item.category, category) &&
      (!toolId || item.tools?.some((tool) => tool.id === toolId)),
  )
}

export function filterTools(items: readonly ToolListItem[], query: string) {
  const needle = normalize(query.trim())
  return items.filter((item) => matches(needle, item.name, item.purpose))
}

export function catalogToolOptions(items: readonly CatalogItem[]): CatalogToolOption[] {
  const byId = new Map<string, { name: string; updatedAt: number }>()
  for (const item of items) {
    const updatedAt = Date.parse(item.updatedAt)
    for (const tool of item.tools) {
      const current = byId.get(tool.id)
      if (!current || updatedAt >= current.updatedAt) byId.set(tool.id, { name: tool.name, updatedAt })
    }
  }
  return [...byId.entries()]
    .map(([id, tool]) => ({ id, name: tool.name }))
    .sort((a, b) => a.name.localeCompare(b.name, 'ko') || a.id.localeCompare(b.id))
}
