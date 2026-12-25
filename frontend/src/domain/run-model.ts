import type { Attempt, RunDetail } from '@/api/schema.gen'

import { providerLabels } from './environment'

/** S7의 환경 탭과 S8의 실행 이력이 적는 실제 모델이다. 실행 중이거나 시작하지 않은 실행에는 적지 않는다. */
export function actualModel(
  { startedAt, status }: Pick<Attempt, 'startedAt' | 'status'>,
  observations: RunDetail['observations'],
  requestedModel: string | undefined,
) {
  if (!startedAt || status === 'running') return null
  const observed = observations.find((item) => item.observedModel)
  if (observed) return `${providerLabels[observed.provider]} · ${observed.observedModel}`
  return requestedModel ? `실제 모델 미확인 · 요청한 모델: ${requestedModel}` : null
}
