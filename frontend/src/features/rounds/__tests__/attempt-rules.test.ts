import { expect, test } from 'vitest'

import type { Attempt, RunAbortCause, RunDetail, TcWaitReason } from '@/api/schema.gen'
import { helpHtml } from '@/test/help-html'

import { endNotice, waitNotice } from '../attempt-rules'

const attempt = (over: Partial<Attempt> = {}): Attempt => ({
  runId: 'dddddddd-0000-4000-8000-000000000001',
  attemptNo: 1,
  status: 'waiting',
  verdict: null,
  abortCause: null,
  requesterId: 'eeeeeeee-0000-4000-8000-000000000001',
  requesterName: 'writer@example.org',
  stepDone: 0,
  stepTotal: 1,
  startedAt: null,
  version: 1,
  ...over,
})

const detail = (over: Partial<RunDetail> = {}): RunDetail => ({
  attempt: attempt(),
  tcRevision: 1,
  profiles: {
    tc: {
      profileId: 'aaaaaaaa-0000-4000-8000-000000000001',
      kind: 'tc_default',
      revision: 1,
      name: 'TC 실행 기본',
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
})

test('대기 사유와 끝난 이유가 만드는 모든 도움말 링크의 앵커가 도움말에 있다', () => {
  const waitReasons: TcWaitReason[] = [
    'person_limit',
    'exclusive',
    'slot',
    'connection',
    'login',
    'cleanup',
    'not_ready',
    'isolation_not_ready',
    'isolation_unknown',
    'provider_not_installed',
    'role_unsupported',
    'model_unavailable',
    'effort_unsupported',
  ]
  const abortCauses: RunAbortCause[] = [
    'start_rejected',
    'not_permitted',
    'grant_lost',
    'config_mismatch',
    'spawn_failed',
    'login_required',
    'model_mismatch',
    'timeout',
    'output_invalid',
    'outcome_unknown',
    'worker_error',
    'human_stop',
    'waiting_cancelled',
    'device_replaced',
    'cleanup',
  ]
  const anchors: string[] = []
  for (const reason of waitReasons) {
    const notice = waitNotice(
      detail({
        attempt: attempt({
          waitReason: reason,
          waitProvider: reason === 'not_ready' ? 'codex' : undefined,
        }),
      }),
      true,
    )
    if (notice?.link?.to === 'help') anchors.push(notice.link.hash)
  }
  for (const cause of abortCauses) {
    const ended = attempt({ status: 'aborted', abortCause: cause })
    const notice = endNotice(detail({ attempt: ended, abortCause: cause }), true)
    if (notice.link?.to === 'help') anchors.push(notice.link.hash)
  }

  const help = new DOMParser().parseFromString(helpHtml, 'text/html')
  expect(anchors).toContain('s-update')
  for (const anchor of anchors) expect(help.getElementById(anchor), `#${anchor}`).not.toBeNull()
})
