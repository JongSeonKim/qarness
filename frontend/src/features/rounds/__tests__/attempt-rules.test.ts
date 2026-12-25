import { expect, test } from 'vitest'

import type { RunAbortCause, RunDetail, TcWaitReason } from '@/api/schema.gen'
import { helpHtml } from '@/test/help-html'
import { runAttempt as attempt, runDetail as detail } from '@/test/runs'

import { endNotice, exitNotice, waitNotice } from '../attempt-rules'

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

const cut = (over: Partial<RunDetail> = {}) =>
  detail({ attempt: attempt({ status: 'running' }), daemonConnection: 'offline', ...over })
const stopping = attempt({
  status: 'running',
  stop: { runId: attempt().runId, phase: 'delivery_pending', exitUnconfirmed: true, pendingEvidence: null },
})

test.each([
  ['실행 중에 끊김', cut(), true, /PC를 켜고 연결하세요.*실행이 끝나면 결과를/],
  ['남의 실행', cut(), false, /실행자에게 PC를 켜고 연결해 달라고/],
  ['중단을 요청한 뒤 끊김', cut({ attempt: stopping }), true, /연결되면 중단 요청을 전달합니다/],
  ['증거를 올리다가 끊김', cut({ pendingEvidence: 2 }), true, /증거 파일 2개를 아직 받지 못했습니다/],
  [
    '연결된 PC가 종료를 확인하지 못함',
    cut({ daemonConnection: 'connected', exitUnconfirmed: true }),
    true,
    /PC를 다시 시작하고 연결하세요/,
  ],
])('「PC 확인 필요」의 할 일은 원인과 실행자에 따른다: %s', (_, shown, mine, expected) => {
  expect(exitNotice(shown, mine)?.text).toMatch(expected)
})

test('연결돼 있고 종료를 모르는 것이 아니거나, 끝난 실행에는 「PC 확인 필요」를 두지 않는다', () => {
  expect(exitNotice(cut({ daemonConnection: 'connected' }), true)).toBeNull()
  expect(exitNotice(cut({ attempt: attempt({ status: 'aborted', abortCause: 'timeout' }) }), true)).toBeNull()
})
