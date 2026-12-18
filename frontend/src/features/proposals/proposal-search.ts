import type { ProposalFilters } from '@/api/proposals'

export type ProposalSearch = ProposalFilters & { project?: string }

export function proposalSearch(search: Record<string, unknown>): ProposalSearch {
  return {
    project: typeof search.project === 'string' ? search.project : undefined,
    tab: search.tab === 'decided' ? 'decided' : 'pending',
    entity: search.entity === 'tc' || search.entity === 'tool' ? search.entity : undefined,
    submitterKind:
      search.submitterKind === 'author_agent' || search.submitterKind === 'review_agent'
        ? search.submitterKind
        : undefined,
    targetId: typeof search.targetId === 'string' ? search.targetId : undefined,
  }
}
