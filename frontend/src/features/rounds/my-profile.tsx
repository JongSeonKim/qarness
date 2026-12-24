// S6의 「내 회차 프로필」 칸이다. 고르면 바로 저장한다.
import { useEffect, useId, useRef } from 'react'

import type { EnvironmentView } from '@/api/schema.gen'
import { unknownValue } from '@/domain/environment'
import { EnvironmentLinkView } from '@/domain/environment-link'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'

import { builtinValue, chosenProfile, profileSummary, type RunBlock, runProfiles, usable } from './run-rules'
import type { SaveState } from './use-profile-save'

export function MyProfileField({
  view,
  choice,
  disconnected,
  saving,
  status,
  block,
  spoken,
  others,
  change,
}: {
  view: EnvironmentView | undefined
  choice: string | null
  disconnected: boolean
  saving: boolean
  status: SaveState['status']
  /** 고른 프로필을 쓸 수 없는 사유다. */
  block: RunBlock | null
  /** 선택 도구줄이 같은 사유를 말하면 칸 옆에서는 되풀이하지 않는다. */
  spoken: boolean
  others: boolean
  change: (value: string | null) => void
}) {
  const id = useId()
  const noteId = useId()
  const trigger = useRef<HTMLButtonElement>(null)
  // 칸이 꺼지면서 잃은 초점만 돌려준다. 저장 중에 다른 곳으로 옮겼으면 그대로 둔다.
  const reclaim = useRef(false)
  useEffect(() => {
    if (!saving) return
    const moved = (event: Event) => {
      if (event.target !== trigger.current) reclaim.current = false
    }
    document.addEventListener('focusin', moved)
    document.addEventListener('pointerdown', moved)
    return () => {
      document.removeEventListener('focusin', moved)
      document.removeEventListener('pointerdown', moved)
    }
  }, [saving])
  useEffect(() => {
    if (saving || !reclaim.current) return
    reclaim.current = false
    if (document.activeElement === document.body) trigger.current?.focus()
  }, [saving])

  const profiles = view ? runProfiles(view) : []
  const current = view ? chosenProfile(view, choice) : undefined
  const value = choice ?? builtinValue
  const listed = !!current

  let note = '내가 이 회차의 TC를 실행할 때 쓸 모델과 설정입니다.'
  let bad = false
  let link = null
  if (disconnected) note = '서버 연결이 끊겨 바꿀 수 없습니다.'
  else if (saving) note = '저장 중…'
  else if (status === 'failed') {
    note = '저장하지 못해 이전 프로필로 되돌렸습니다. 바꾸려면 다시 고르세요.'
    bad = true
  } else if (block) {
    note = spoken ? '' : block.text + (others ? ' 다른 프로필을 고르세요.' : '')
    link = spoken ? null : block.link
    bad = true
  } else if (status === 'saved') note = '저장했습니다. 다음 실행부터 적용됩니다.'
  else if (!view) note = ''
  const result = !disconnected && !saving && (status === 'failed' || (status === 'saved' && !block))

  return (
    <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-sm">
      <label htmlFor={id} className="font-medium">
        내 회차 프로필
      </label>
      <Select
        value={view ? value : ''}
        disabled={!view || disconnected || saving}
        onValueChange={(next) => {
          reclaim.current = true
          change(next === builtinValue ? null : next)
        }}
      >
        <SelectTrigger
          ref={trigger}
          id={id}
          size="sm"
          aria-describedby={result ? undefined : noteId}
          className="max-[900px]:w-full"
        >
          <SelectValue placeholder={unknownValue} />
        </SelectTrigger>
        <SelectContent position="popper" align="start">
          {view && !listed && (
            <SelectItem value={value} disabled>
              삭제된 프로필
            </SelectItem>
          )}
          {profiles.map((profile) => {
            const option = profile.kind === 'tc_default' ? builtinValue : profile.profileId
            const open = usable(profile)
            return (
              <SelectItem key={option} value={option} disabled={!open && option !== value}>
                {profileSummary(profile)}
                {!open && ' · 사용할 수 없음'}
              </SelectItem>
            )
          })}
        </SelectContent>
      </Select>
      <span
        id={noteId}
        role="status"
        className={`min-w-0 text-xs leading-4 ${bad ? 'text-destructive' : 'text-muted-foreground'}`}
      >
        {note}
        {link && (
          <>
            {' '}
            <EnvironmentLinkView link={link} />
          </>
        )}
      </span>
    </div>
  )
}
