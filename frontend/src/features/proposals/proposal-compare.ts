import type { CaseDetail, Proposal, StepView, ToolDetail } from '@/api/schema.gen'

function record(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
}

function text(data: Record<string, unknown>, key: string) {
  const value = data[key]
  return typeof value === 'string' ? value : ''
}

function flag(data: Record<string, unknown>, key: string) {
  return data[key] === true
}

function stepNumber(value: unknown) {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 1 ? value : null
}

function comparisonSteps(value: unknown, reserved: Iterable<number>): StepView[] {
  if (!Array.isArray(value)) return []
  const entries = value.map((item) => record(item))
  const used = new Set<number>()
  for (const number of reserved) {
    if (Number.isSafeInteger(number) && number >= 1) used.add(number)
  }
  for (const entry of entries) {
    const number = stepNumber(entry.stepNo)
    if (number !== null) used.add(number)
  }
  let next = 1
  for (const number of used) {
    if (number >= next) next = number + 1
  }
  const emitted = new Set<number>()
  return entries.map((entry) => {
    let number = stepNumber(entry.stepNo)
    if (number === null || emitted.has(number)) {
      number = next
      next += 1
    }
    emitted.add(number)
    return {
      stepNo: number,
      title: text(entry, 'title'),
      bodyMarkdown: text(entry, 'bodyMarkdown'),
    }
  })
}

export function comparisonCategories(value: unknown): CaseDetail['categories'] {
  if (!Array.isArray(value)) return []
  return value
    .map((item) => record(item))
    .flatMap((item) => (text(item, 'id') ? [{ id: text(item, 'id'), name: text(item, 'name') }] : []))
}

function comparisonToolIds(value: unknown) {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
}

export function hasToolReferences(data: unknown) {
  return comparisonToolIds(record(data).toolIds).length > 0
}

function metadata(data: Record<string, unknown>) {
  return {
    savedByEmail: text(data, 'savedByEmail'),
    savedAt: text(data, 'savedAt'),
    id: text(data, 'id'),
    key: text(data, 'key'),
    revision: typeof data.revision === 'number' && Number.isSafeInteger(data.revision) ? data.revision : 0,
  }
}

function comparisonDefinition(data: unknown, kind: 'tc', reservedStepNos?: Iterable<number>): CaseDetail
function comparisonDefinition(data: unknown, kind: 'tool'): ToolDetail
function comparisonDefinition(
  data: unknown,
  kind: 'tc' | 'tool',
  reservedStepNos: Iterable<number> = [],
): CaseDetail | ToolDetail {
  const source = record(data)
  if (kind === 'tc') {
    const categories = comparisonCategories(source.categories)
    return {
      ...metadata(source),
      name: text(source, 'name'),
      outlineMarkdown:
        typeof source.outlineMarkdown === 'string' ? source.outlineMarkdown : text(source, 'bodyMarkdown'),
      categoryIds: categories.map((item) => item.id),
      categories,
      exclusiveRun: flag(source, 'exclusiveRun'),
      steps: comparisonSteps(source.steps, reservedStepNos),
      toolIds: comparisonToolIds(source.toolIds),
    }
  }
  return {
    ...metadata(source),
    name: text(source, 'name'),
    purpose: text(source, 'purpose'),
    requiresBrowserSession: flag(source, 'requiresBrowserSession'),
    bodyMarkdown: text(source, 'bodyMarkdown'),
  }
}

type ProposalComparison =
  { kind: 'tc'; before: CaseDetail; after: CaseDetail } | { kind: 'tool'; before: ToolDetail; after: ToolDetail }

export function proposalComparison(
  row: Pick<Proposal, 'entity' | 'base' | 'current' | 'replacement'>,
  before: 'base' | 'current',
): ProposalComparison {
  if (row.entity === 'tc') {
    const base = comparisonDefinition(row.base, 'tc')
    const current = comparisonDefinition(row.current, 'tc')
    const reserved = [...base.steps, ...current.steps].map((step) => step.stepNo)
    return {
      kind: 'tc',
      before: before === 'base' ? base : current,
      after: comparisonDefinition(row.replacement, 'tc', reserved),
    }
  }
  return {
    kind: 'tool',
    before: comparisonDefinition(before === 'base' ? row.base : row.current, 'tool'),
    after: comparisonDefinition(row.replacement, 'tool'),
  }
}
