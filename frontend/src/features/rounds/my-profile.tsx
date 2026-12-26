import { useEffect, useId, useRef } from 'react'

import type { EnvironmentView } from '@/api/schema.gen'
import { unknownValue } from '@/domain/environment'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'

import { ProfileOptions, Reason } from './run-parts'
import { builtinValue, chosenProfile, type RunBlock } from './run-rules'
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
  block: RunBlock | null
  spoken: boolean
  others: boolean
  change: (value: string | null) => void
}) {
  const id = useId()
  const noteId = useId()
  const trigger = useRef<HTMLButtonElement>(null)
  // 저장 중 사용자가 옮긴 초점을 빼앗지 않도록 칸이 비활성화되며 잃은 초점만 돌린다.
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

  const current = view ? chosenProfile(view, choice) : undefined
  const value = choice ?? builtinValue
  const listed = !!current

  let note = ''
  let bad = false
  let link = null
  // 도구줄이 말하는 사유는 보이지도 읽히지도 않게 두고 자리만 남겨 아래 목록이 움직이지 않는다.
  let hushed = false
  if (disconnected) note = '서버 연결이 끊겨 바꿀 수 없습니다.'
  else if (saving) note = '저장 중…'
  else if (status === 'failed') {
    note = '저장하지 못해 이전 프로필로 되돌렸습니다. 바꾸려면 다시 고르세요.'
    bad = true
  } else if (block) {
    note = block.text + (others ? ' 다른 프로필을 고르세요.' : '')
    link = block.link
    bad = true
    hushed = spoken
  } else if (status === 'saved') note = '저장했습니다. 다음 실행부터 적용됩니다.'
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
          aria-describedby={result || hushed || !note ? undefined : noteId}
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
          {view && <ProfileOptions view={view} selected={value} />}
        </SelectContent>
      </Select>
      <span
        id={noteId}
        role="status"
        className={`min-w-0 text-xs leading-4 empty:absolute ${bad ? 'text-destructive' : 'text-muted-foreground'} ${hushed ? 'invisible' : ''}`}
      >
        <Reason text={note} link={link} />
      </span>
    </div>
  )
}
