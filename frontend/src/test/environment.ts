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
  pendingPairing: null,
  setupCompletedAt: null,
  reviewHeld: true,
  slots: null,
  tcExecution: { state: 'blocked', reason: 'not_connected' },
  providers: { codex: provider, claude: provider },
  profiles: [],
}

// 상단 칩이 모든 화면에서 읽으므로 화면을 그리는 시험은 이 응답을 둔다.
export const environmentHandler = http.get('*/api/v1/console/me/daemon', () => HttpResponse.json(noEnvironment))
