import { queryOptions } from '@tanstack/react-query'

import { AccountError, consoleRequest } from './accounts'
import type { ApproveProposal, DecisionResult, Proposal, ProposalList, RejectProposal } from './schema.gen'

const proposalDeniedCodes = ['FORBIDDEN', 'NOT_FOUND', 'SESSION_EXPIRED', 'PASSWORD_CHANGE_REQUIRED'] as const

export function isProposalDenied(error: unknown) {
  return error instanceof AccountError && proposalDeniedCodes.some((code) => code === error.code)
}

export type Decision = ApproveProposal | RejectProposal
export interface ProposalFilters {
  tab?: 'pending' | 'decided'
  entity?: Proposal['entity']
  submitterKind?: Proposal['submitterKind']
  targetId?: string
}

export const proposalList = (user: string, project: string, filters: ProposalFilters) =>
  queryOptions({
    queryKey: ['proposals', user, project, filters],
    queryFn: ({ signal }) => {
      const query = new URLSearchParams()
      if (filters.tab) query.set('tab', filters.tab)
      if (filters.entity) query.set('entity', filters.entity)
      if (filters.submitterKind) query.set('submitterKind', filters.submitterKind)
      if (filters.targetId) query.set('targetId', filters.targetId)
      return consoleRequest<ProposalList>(
        `/projects/${encodeURIComponent(project)}/proposals?${query}`,
        'GET',
        undefined,
        signal,
      )
    },
  })

export const proposalDetail = (user: string, id: string) =>
  queryOptions({
    queryKey: ['proposal', user, id],
    queryFn: ({ signal }) => consoleRequest<Proposal>(`/proposals/${encodeURIComponent(id)}`, 'GET', undefined, signal),
    retry: (failureCount, error) => !isProposalDenied(error) && failureCount < 3,
  })

export const decideProposal = (id: string, body: Decision, key: string) =>
  consoleRequest<DecisionResult>(`/proposals/${encodeURIComponent(id)}/decision`, 'POST', body, undefined, key)
