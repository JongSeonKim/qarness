import { queryOptions } from '@tanstack/react-query'

import { withAccessBlocked } from './access-blocked'
import { consoleRequest } from './accounts'
import type { Approval, ApprovalResult, ApprovalView, DeviceCode, EnvironmentView, PairingRef } from './schema.gen'

/** 이 시간 안에 답이 없으면 서버에 닿지 않는 것으로 본다. */
const environmentTimeout = 10_000

// 현황, 상단 칩, 홈이 이 조회 하나를 함께 쓴다.
export const environmentQuery = (userId: string) =>
  queryOptions({
    queryKey: ['daemon-environment', userId],
    queryFn: withAccessBlocked(({ signal }) =>
      consoleRequest<EnvironmentView>(
        '/me/daemon',
        'GET',
        undefined,
        AbortSignal.any([signal, AbortSignal.timeout(environmentTimeout)]),
      ),
    ),
    retry: false,
    // 브라우저가 오프라인이어도 요청해야 서버에 닿는지 알 수 있다.
    networkMode: 'always',
    refetchOnWindowFocus: 'always',
    refetchOnReconnect: 'always',
  })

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
