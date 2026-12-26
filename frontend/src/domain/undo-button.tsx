import { cn } from 'cn'
import { Undo2 } from 'lucide-react'
import { useEffect, useRef } from 'react'

import { Button } from '@/ui/button'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/ui/tooltip'

import { useServerConnection } from './environment-context'

/** 토스트의 「되돌리기」다. 서버에 보내는 동작은 연결이 끊기면 막는다. */
export function UndoButton({
  undo,
  icon,
  focused = false,
  local = false,
}: {
  undo: (button: HTMLElement, keyboard: boolean) => void
  /** 실패 안내에서는 글자로 둔다. */
  icon: boolean
  /** 다시 보인 안내라 누르던 초점을 이어 받는다. */
  focused?: boolean
  local?: boolean
}) {
  const { offlineButton } = useServerConnection()
  const lock = local ? undefined : offlineButton('ghost')
  const button = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (focused) button.current?.focus()
  }, [focused])
  const content = (
    <Button
      ref={button}
      type="button"
      variant="ghost"
      size={icon ? 'icon' : 'default'}
      aria-label={icon ? '되돌리기' : undefined}
      data-icon-action={icon || undefined}
      {...lock}
      className={cn('hover:bg-accent ml-auto shrink-0 rounded-md', !icon && 'px-2', lock?.className)}
      // 키보드로 누른 click은 detail이 0이다.
      onClick={lock?.onClick ?? ((event) => undo(event.currentTarget, event.detail === 0))}
    >
      {icon ? <Undo2 aria-hidden="true" /> : '되돌리기'}
    </Button>
  )
  if (!icon) return content
  return (
    <Tooltip>
      <TooltipTrigger asChild>{content}</TooltipTrigger>
      {/* 토스트 위에 보여야 한다. 화살표 높이 10px이 더해져 상자는 버튼 아래 6px에 온다. */}
      <TooltipContent side="bottom" sideOffset={-4} className="z-[1000000000]">
        되돌리기
      </TooltipContent>
    </Tooltip>
  )
}
