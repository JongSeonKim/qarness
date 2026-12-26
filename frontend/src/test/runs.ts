import type { Attempt, RoundView, RunDetail, SavedProfile } from '@/api/schema.gen'

import { item, project, user } from './catalog-page'

/** 진행 중 회차는 격자로 열린다. 표를 다루는 시험은 표를 고른 계정으로 연다. */
export function chooseTableView() {
  localStorage.setItem(`qarness.round-view.${user.id}`, 'table')
}

export const runTc = { tcId: item.id, tcKey: 'QA-001', name: '로그인 검사' }

export const builtinProfile: SavedProfile = {
  profileId: 'aaaaaaaa-0000-4000-8000-000000000001',
  kind: 'tc_default',
  revision: 1,
  value: { name: 'TC 실행 기본', provider: 'claude', model: 'opus', reasoningEffort: 'high', memo: '' },
  tcExecution: { state: 'ready', reason: null },
}

export function runAttempt(over: Partial<Attempt> = {}): Attempt {
  return {
    runId: 'dddddddd-0000-4000-8000-000000000001',
    attemptNo: 1,
    status: 'waiting',
    verdict: null,
    abortCause: null,
    requesterId: user.id,
    requesterName: user.email,
    stepDone: 0,
    stepTotal: 1,
    requestedAt: '2026-12-23T01:00:00Z',
    startedAt: null,
    version: 1,
    ...over,
  }
}

export function runDetail(over: Partial<RunDetail> = {}): RunDetail {
  return {
    attempt: runAttempt(),
    tcRevision: 1,
    profiles: {
      tc: {
        profileId: builtinProfile.profileId,
        kind: 'tc_default',
        revision: 1,
        name: builtinProfile.value.name,
        provider: 'claude',
        requestedModel: 'opus',
        reasoningEffort: 'high',
      },
      review: null,
    },
    reviewProfiles: [],
    steps: [],
    observations: [],
    exitUnconfirmed: false,
    deviceName: null,
    launchId: null,
    daemonConnection: 'connected',
    lastSeenAt: null,
    activeStepId: null,
    cleanupAllowed: false,
    cleanupDeniedReason: null,
    pendingEvidence: 0,
    evidenceRecovery: 'idle',
    ...over,
  }
}

export function runRound(over: Partial<RoundView> = {}): RoundView {
  return {
    roundNo: 12,
    roundId: project.id,
    assignees: [{ userId: user.id, email: user.email }],
    assigneeVersion: 1,
    myProfiles: { tc: null, review: null },
    createdByEmail: user.email,
    name: '배포',
    phase: 'in_progress',
    tcCount: 1,
    version: 1,
    sutUrls: { web: 'https://example.org' },
    sutVersion: 'v1',
    createdAt: item.updatedAt,
    lastActivityAt: item.updatedAt,
    accountTargets: [],
    summary: {
      waiting: 0,
      running: 0,
      stopping: 0,
      unconfirmed: 0,
      ended: 0,
      unexecuted: 1,
      verdictCounts: { PASS: 0, FAIL: 0, BLOCKED: 0, INCONCLUSIVE: 0 },
      reviewing: null,
      attention: null,
      attentionPct: null,
      unjudgedAttention: null,
      canFinalize: null,
      causeCounts: null,
    },
    ...over,
  }
}
