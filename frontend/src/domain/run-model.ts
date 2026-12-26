import type { Attempt, RunDetail } from '@/api/schema.gen'

import { providerLabels } from './environment'

export function actualModel(
  { startedAt, status }: Pick<Attempt, 'startedAt' | 'status'>,
  observations: RunDetail['observations'],
  requestedModel: string,
) {
  if (!startedAt || status === 'running') return null
  const observed = observations.find((item) => item.observedModel)
  if (observed) return `${providerLabels[observed.provider]} · ${observed.observedModel}`
  return `실제 모델 미확인 · 요청한 모델: ${requestedModel}`
}
