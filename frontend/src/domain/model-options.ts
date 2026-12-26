import type { ModelOption, ProviderView } from '@/api/schema.gen'

export type Role = 'tc' | 'review'
export type Effort = ModelOption['efforts'][number]

export function profileRoles(kind: 'tc_default' | 'review_default' | 'custom'): Role[] {
  if (kind === 'tc_default') return ['tc']
  if (kind === 'review_default') return ['review']
  return ['tc', 'review']
}

export function offeredRoles(provider: ProviderView, roles: Role[]): Role[] {
  return roles.filter((role) => provider.roles[role] !== 'unsupported')
}

const effortOrder: Effort[] = ['low', 'medium', 'high', 'xhigh']

export function modelOptions(provider: ProviderView, roles: Role[]): ModelOption[] {
  if (provider.installation !== 'installed' || !provider.enabled || provider.login !== 'authenticated') return []
  const offered = offeredRoles(provider, roles)
  return provider.models
    .filter((model) => model.roles.some((role) => offered.includes(role)))
    .map((model) => ({ ...model, efforts: effortOrder.filter((effort) => model.efforts.includes(effort)) }))
    .filter((model) => model.efforts.length > 0)
}

/** null은 「기본」, undefined는 아직 고르지 않은 것이다. 「기본」은 기본 강도를 보고한 모델에만 있다. */
export function effortSupported(model: ModelOption, effort: Effort | null | undefined) {
  if (effort === undefined) return false
  return effort === null ? model.defaultEffort !== null : model.efforts.includes(effort)
}

export function effortFor(model: ModelOption, effort: Effort | null | undefined): Effort | null | undefined {
  if (effortSupported(model, effort)) return effort
  return model.defaultEffort === null ? undefined : null
}
