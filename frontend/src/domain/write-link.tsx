import { Link, type LinkComponentProps, type RegisteredRouter } from '@tanstack/react-router'
import { cn } from 'cn'

import { Button } from '@/ui/button'

import { useServerConnection } from './environment-context'

/** 쓰기 화면 바로가기다. 끊긴 동안에도 Tab과 Enter로 안내에 닿는다. */
export function WriteLink<const TFrom extends string = string, const TTo extends string | undefined = undefined>({
  button,
  className,
  'aria-describedby': description,
  ...props
}: LinkComponentProps<'a', RegisteredRouter, TFrom, TTo> & { button?: 'default' | 'outline' }) {
  const { describedBy, offlineButton, blockWrite } = useServerConnection()
  const lock = offlineButton(button)
  const offline = describedBy
    ? {
        disabled: true,
        tabIndex: 0,
        onClick: lock?.onClick,
        onKeyDown: (event: React.KeyboardEvent<HTMLAnchorElement>) => {
          if (event.key !== 'Enter') return
          event.preventDefault()
          blockWrite()
        },
      }
    : lock && { onClick: lock.onClick }
  const linkProps = {
    ...props,
    ...offline,
    className: cn(className, !button && describedBy && 'cursor-default opacity-50'),
    'aria-describedby': [describedBy, description].filter(Boolean).join(' ') || undefined,
  } as LinkComponentProps<'a', RegisteredRouter, TFrom, TTo>
  const link = <Link<RegisteredRouter, TFrom, TTo, TFrom, '.'> {...linkProps} />
  return button ? (
    <Button asChild variant={button} className={lock?.className}>
      {link}
    </Button>
  ) : (
    link
  )
}
