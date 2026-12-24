import type { SavedProfile, UnsetProfile } from '@/api/schema.gen'

const builtinNames = { tc_default: '실행 기본', review_default: '검토 기본' }

/** 기본 프로필은 모델을 고르기 전에도 종류로 부른다. */
export function profileLabel(profile: SavedProfile | UnsetProfile) {
  return profile.kind === 'custom' ? profile.value.name : builtinNames[profile.kind]
}
