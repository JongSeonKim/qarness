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

export const caseRunHandlers = [
  http.get(caseRunsPath, () => HttpResponse.json(caseRunsBody())),
  http.get(runHistoryPath, () => HttpResponse.json(runHistoryBody())),
]
