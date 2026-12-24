import { describe, expect, test } from 'vitest'

import type { ModelOption, ProviderView } from '@/api/schema.gen'

import { effortFor, modelOptions } from '../model-options'

const both: ModelOption = { id: 'both', roles: ['tc', 'review'], efforts: ['high', 'low'], defaultEffort: 'low' }
const reviewOnly: ModelOption = { id: 'review-only', roles: ['review'], efforts: ['medium'], defaultEffort: null }

const provider: ProviderView = {
  installation: 'installed',
  cliVersion: '1.0.0',
  enabled: true,
  revision: 0,
  login: 'authenticated',
  quota: 'unknown',
  roles: { tc: 'ready', review: 'ready' },
  models: [both, reviewOnly],
  checkedAt: '2026-12-24T00:00:00Z',
}

const ids = (view: ProviderView, roles: Parameters<typeof modelOptions>[1]) =>
  modelOptions(view, roles).map((model) => model.id)

describe('모델 후보', () => {
  test('고르려는 역할을 보고한 모델만 보고 순서대로 남기고 강도는 단계 순으로 늘어놓는다', () => {
    expect(ids(provider, ['tc'])).toEqual(['both'])
    expect(ids(provider, ['review'])).toEqual(['both', 'review-only'])
    expect(modelOptions(provider, ['tc'])[0]!.efforts).toEqual(['low', 'high'])
  })

  test('프로바이더가 지원하지 않는 역할은 모델이 보고해도 뺀다', () => {
    const view: ProviderView = { ...provider, roles: { tc: 'ready', review: 'unsupported' } }
    expect(ids(view, ['review'])).toEqual([])
    // 추가 프로필은 남은 역할 하나라도 지원하면 고른다.
    expect(ids(view, ['tc', 'review'])).toEqual(['both'])
  })

  test('지원 상태를 모르는 역할은 모델의 보고를 따른다', () => {
    const view: ProviderView = { ...provider, roles: { tc: 'unknown', review: 'unknown' } }
    expect(ids(view, ['review'])).toEqual(['both', 'review-only'])
  })

  test.each([
    { enabled: false },
    { login: 'login_required' as const },
    { login: 'unknown' as const },
    { installation: 'unknown' as const },
  ])('사용 여부, 로그인, 설치가 확인되지 않으면 후보가 없다: %o', (change) => {
    expect(modelOptions({ ...provider, ...change }, ['tc'])).toEqual([])
  })

  test('모델을 바꿔 강도를 쓸 수 없으면 「기본」으로 돌리고, 「기본」이 없으면 비워 둔다', () => {
    expect(effortFor(both, 'high')).toBe('high')
    expect(effortFor(both, 'xhigh')).toBeNull()
    expect(effortFor(reviewOnly, 'high')).toBeUndefined()
    expect(effortFor(reviewOnly, null)).toBeUndefined()
  })
})
