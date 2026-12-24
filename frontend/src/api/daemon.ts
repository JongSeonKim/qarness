import { queryOptions } from '@tanstack/react-query'

import { consoleRequest } from './accounts'
import type { Approval, ApprovalResult, ApprovalView, DeviceCode, PairingRef } from './schema.gen'

const pairingPath = (id: string) => `/daemon/pairings/${encodeURIComponent(id)}`

export const pairingQuery = (userId: string, pairingId: string) =>
  queryOptions({
    queryKey: ['daemon-pairing', userId, pairingId],
    queryFn: ({ signal }) => consoleRequest<ApprovalView>(pairingPath(pairingId), 'GET', undefined, signal),
    retry: false,
    refetchOnWindowFocus: 'always',
    refetchOnReconnect: 'always',
  })

// 입력한 코드가 쿼리·뮤테이션 캐시에 남지 않도록 요청만 보낸다.
export function enterDeviceCode(body: DeviceCode) {
  return consoleRequest<PairingRef>('/daemon/device-code', 'POST', body)
}

export function approvePairing(pairingId: string, body: Approval) {
  return consoleRequest<ApprovalResult>(`${pairingPath(pairingId)}/approve`, 'POST', body)
}

export function cancelPairing(pairingId: string) {
  return consoleRequest<ApprovalResult>(`${pairingPath(pairingId)}/cancel`, 'POST')
}
