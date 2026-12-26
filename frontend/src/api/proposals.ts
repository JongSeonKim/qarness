import { queryOptions } from '@tanstack/react-query'

import { withAccessBlocked } from './access-blocked'
import { AccountError, consoleRequest, consoleWrite, isAccessDenied, writeTimeout } from './accounts'
import type { ApproveProposal, DecisionResult, Proposal, ProposalList, RejectProposal } from './schema.gen'

export type Decision = ApproveProposal | RejectProposal
export interface ProposalFilters {
  tab?: 'pending' | 'decided'
  entity?: Proposal['entity']
  submitterKind?: Proposal['submitterKind']
  targetId?: string
}

export function readProposals(project: string, filters: ProposalFilters, signal: AbortSignal) {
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
}

export const proposalList = (user: string, project: string, filters: ProposalFilters) =>
  queryOptions({
    queryKey: ['proposals', user, project, filters],
    queryFn: ({ signal }) => readProposals(project, filters, signal),
  })

export const proposalDetail = (user: string, id: string) =>
  queryOptions({
    queryKey: ['proposal', user, id],
    queryFn: withAccessBlocked(({ signal }) =>
      consoleRequest<Proposal>(`/proposals/${encodeURIComponent(id)}`, 'GET', undefined, signal),
    ),
    retry: (failureCount, error) =>
      !isAccessDenied(error) && !(error instanceof AccountError && error.status === 422) && failureCount < 3,
  })

export const decideProposal = (id: string, body: Decision, key: string) =>
  consoleWrite<DecisionResult>(
    `/proposals/${encodeURIComponent(id)}/decision`,
    'POST',
    body,
    AbortSignal.timeout(writeTimeout),
    key,
  )
