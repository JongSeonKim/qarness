import { queryOptions } from '@tanstack/react-query'

import { withAccessBlocked } from './access-blocked'
import { consoleRequest, consoleWrite } from './accounts'
import type {
  Approval,
  ApprovalResult,
  ApprovalView,
  ArchiveProfile,
  CreateProfile,
  DeviceCode,
  EnvironmentView,
  PairingRef,
  ProfileSaved,
  ProviderChange,
  Revoke,
  UpdateProfile,
} from './schema.gen'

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
    // 돌아온 탭과 다시 이어진 망은 신호 연결이 새로 열리며 읽는다.
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })

// 네 저장 연산은 같은 Idempotency-Key와 본문이면 처음 응답을 돌려준다. 답이 없으면 같은 키로 다시 보낸다.
function settingsWrite<T>(path: string, method: 'POST' | 'PUT', body: object, key: string) {
  return consoleWrite<T>(path, method, body, AbortSignal.timeout(environmentTimeout), key)
}

const profilePath = (id: string) => `/me/daemon/profiles/${encodeURIComponent(id)}`

export function createProfile(body: CreateProfile, key: string) {
  return settingsWrite<ProfileSaved>('/me/daemon/profiles', 'POST', body, key)
}

export function updateProfile(profileId: string, body: UpdateProfile, key: string) {
  return settingsWrite<ProfileSaved>(profilePath(profileId), 'PUT', body, key)
}

export function archiveProfile(profileId: string, body: ArchiveProfile, key: string) {
  return settingsWrite<void>(`${profilePath(profileId)}/archive`, 'POST', body, key)
}

export function changeProvider(provider: string, body: ProviderChange, key: string) {
  return settingsWrite<void>(`/me/daemon/providers/${encodeURIComponent(provider)}`, 'PUT', body, key)
}

export function revokeDevice(body: Revoke) {
  return consoleRequest<void>('/me/daemon/revoke', 'POST', body, AbortSignal.timeout(environmentTimeout))
}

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
  // 자동 승인 화면에는 버튼이 없으므로 답이 없으면 잃은 것으로 보고 요청을 다시 읽는다.
  const signal = body.automatic ? AbortSignal.timeout(environmentTimeout) : undefined
  return consoleRequest<ApprovalResult>(`${pairingPath(pairingId)}/approve`, 'POST', body, signal)
}

export function cancelPairing(pairingId: string) {
  return consoleRequest<ApprovalResult>(`${pairingPath(pairingId)}/cancel`, 'POST')
}
