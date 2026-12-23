import { queryOptions } from '@tanstack/react-query'

import { consoleRequest } from './accounts'
import type { Approval, ApprovalResult, ApprovalView } from './schema.gen'

const pairingPath = (id: string) => `/daemon/pairings/${encodeURIComponent(id)}`

export const pairingQuery = (userId: string, pairingId: string) =>
  queryOptions({
    queryKey: ['daemon-pairing', userId, pairingId],
    queryFn: ({ signal }) => consoleRequest<ApprovalView>(pairingPath(pairingId), 'GET', undefined, signal),
    retry: false,
    refetchOnWindowFocus: 'always',
    refetchOnReconnect: 'always',
  })

export function approvePairing(pairingId: string, body: Approval) {
  return consoleRequest<ApprovalResult>(`${pairingPath(pairingId)}/approve`, 'POST', body)
}

export function cancelPairing(pairingId: string) {
  return consoleRequest<ApprovalResult>(`${pairingPath(pairingId)}/cancel`, 'POST')
}
