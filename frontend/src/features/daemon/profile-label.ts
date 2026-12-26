import type { SavedProfile, UnsetProfile } from '@/api/schema.gen'

const builtinNames = { tc_default: 'TC 실행 기본', review_default: 'AI 검토 기본' }

export function profileLabel(profile: SavedProfile | UnsetProfile) {
  return profile.kind === 'custom' ? profile.value.name : builtinNames[profile.kind]
}

export function profileEditLabel(profile: SavedProfile | UnsetProfile) {
  return `${profileLabel(profile)}${profile.kind === 'custom' ? '' : ' 프로필'} 편집`
}
