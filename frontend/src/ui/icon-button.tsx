import { cn } from 'cn'
import type { ComponentProps } from 'react'

import { Button } from '@/ui/button'
import { lockedButtonClass } from '@/ui/form'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/ui/tooltip'

type IconButtonProps = Omit<ComponentProps<'button'>, 'aria-label' | 'type'> & {
  label: string
  tooltip?: string | false
  variant?: 'ghost' | 'outline'
  size?: 'icon' | 'icon-sm'
  blocked?: boolean
}

export function IconButton({
  label,
  tooltip = label,
  variant = 'ghost',
  size = 'icon-sm',
  blocked = false,
  className,
  onClick,
  ...props
}: IconButtonProps) {
  const button = (
    <Button
      {...props}
      type="button"
      variant={variant}
      size={size}
      aria-label={label}
      aria-disabled={blocked || props['aria-disabled']}
      className={cn('active:not-aria-[haspopup]:translate-y-0', lockedButtonClass, className)}
      onClick={(event) => {
        if (blocked) event.preventDefault()
        else onClick?.(event)
      }}
    />
  )

  if (tooltip === false) return button

  return (
    <Tooltip>
      <TooltipTrigger asChild>{button}</TooltipTrigger>
      <TooltipContent side="bottom">{tooltip}</TooltipContent>
    </Tooltip>
  )
}
