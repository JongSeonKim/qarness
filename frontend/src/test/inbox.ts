import { http, HttpResponse } from 'msw'

import type { InboxView } from '@/api/schema.gen'

/** 처리할 일이 없는 받은 일이다. */
export const emptyInbox: InboxView = {
  asOf: '2026-12-25T00:00:00Z',
  cursor: 'cursor',
  projectSeq: 0,
  selfSeq: 0,
  inbox: { actionRequiredCount: 0, snoozedCount: 0, preview: [] },
  tab: 'summary',
  items: [],
  nextPage: null,
}

// 사이드바의 건수를 모든 화면에서 읽는다.
export const inboxHandler = http.get('*/api/v1/console/projects/:projectId/inbox', () => HttpResponse.json(emptyInbox))
