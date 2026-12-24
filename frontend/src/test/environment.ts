import { http, HttpResponse } from 'msw'

import type { EnvironmentView, ProviderView } from '@/api/schema.gen'

const provider: ProviderView = {
  installation: 'unknown',
  cliVersion: null,
  enabled: true,
  revision: 0,
  login: 'unknown',
  quota: 'unknown',
  roles: { tc: 'unknown', review: 'unknown' },
  models: [],
  checkedAt: null,
}

/** 연결한 PC가 없는 계정의 실행 환경이다. */
export const noEnvironment: EnvironmentView = {
  connection: 'none',
  deviceId: null,
  generation: 0,
  lastSeenAt: null,
  history: [],
  version: 1,
  updateReason: null,
  reconnectReason: null,
  pendingPairing: null,
  setupCompletedAt: null,
  reviewHeld: true,
  activeJobs: 0,
  slots: null,
  tcExecution: { state: 'blocked', reason: 'not_connected' },
  providers: { codex: provider, claude: provider },
  profiles: [],
}

/** 점검까지 마치고 연결된 PC다. 슬롯, 기기 기록, 프로바이더, 프로필은 시험이 정한다. */
export const connectedEnvironment: EnvironmentView = {
  ...noEnvironment,
  connection: 'connected',
  deviceId: 'device',
  deviceName: '모의 · dev',
  os: 'macos',
  arch: 'arm64',
  environmentVersion: '0.1.0+mock',
  generation: 2,
  lastSeenAt: '2026-12-24T05:02:31Z',
  isolation: { state: 'ready', reason: null },
  tcExecution: { state: 'ready', reason: null },
}

// 상단 칩이 모든 화면에서 읽으므로 화면을 그리는 시험은 이 응답을 둔다.
export const environmentHandler = http.get('*/api/v1/console/me/daemon', () => HttpResponse.json(noEnvironment))
