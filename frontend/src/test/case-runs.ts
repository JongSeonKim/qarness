import { http, HttpResponse } from 'msw'

import type { CaseRuns, RunHistory } from '@/api/schema.gen'

import { streamPosition } from './event-source'

export const caseRunsPath = '*/api/v1/console/projects/:projectId/case-runs'
export const runHistoryPath = '*/api/v1/console/projects/:projectId/test-cases/:tcId/runs'

export const caseRunsBody = (over: Partial<CaseRuns> = {}): CaseRuns => ({ ...streamPosition, items: [], ...over })
export const runHistoryBody = (over: Partial<RunHistory> = {}): RunHistory => ({
  ...streamPosition,
  items: [],
  nextPage: null,
  ...over,
})

/** TC 화면이 함께 읽는 실행 값이다. 실행한 적이 없는 상태로 답한다. */
export const caseRunHandlers = [
  http.get(caseRunsPath, () => HttpResponse.json(caseRunsBody())),
  http.get(runHistoryPath, () => HttpResponse.json(runHistoryBody())),
]
