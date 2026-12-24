import type { ApprovalProgress, ApprovalPrompt } from '@/api/schema.gen'

/** 처음 연결하는 PC의 승인 대기 요청이다. */
export function approvalPrompt(overrides: Partial<ApprovalPrompt> = {}): ApprovalPrompt {
  return {
    phase: 'awaiting_approval',
    autoApprove: false,
    kind: 'initial',
    name: '모의 · default',
    os: 'macos',
    arch: 'arm64',
    checkedAt: '2026-12-24T13:55:00.000Z',
    createdAt: '2026-12-24T13:55:00.000Z',
    expiresAt: '2026-12-24T14:00:00.000Z',
    generation: 0,
    previousDevice: null,
    replaces: null,
    running: 0,
    waiting: 0,
    reviewing: 0,
    waitingReview: 0,
    ...overrides,
  }
}

/** 승인한 뒤의 진행 상태다. */
export function approvalProgress(overrides: Partial<ApprovalProgress> = {}): ApprovalProgress {
  return {
    phase: 'approved',
    kind: 'initial',
    name: '모의 · default',
    replaces: null,
    previousName: null,
    expiresAt: '2026-12-24T14:01:00.000Z',
    generation: null,
    reason: null,
    ...overrides,
  }
}
