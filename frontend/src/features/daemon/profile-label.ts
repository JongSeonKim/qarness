import type { SavedProfile, UnsetProfile } from '@/api/schema.gen'

const builtinNames = { tc_default: 'TC 실행 기본', review_default: 'AI 검토 기본' }

/** 기본 프로필은 모델을 고르기 전에도 종류로 부른다. */
export function profileLabel(profile: SavedProfile | UnsetProfile) {
  return profile.kind === 'custom' ? profile.value.name : builtinNames[profile.kind]
}

/** 편집 시트와 편집 링크의 이름이다. 기본 프로필은 「… 프로필」이라고 부른다. */
export function profileEditLabel(profile: SavedProfile | UnsetProfile) {
  return `${profileLabel(profile)}${profile.kind === 'custom' ? '' : ' 프로필'} 편집`
}
