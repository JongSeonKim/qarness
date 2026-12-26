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
  asChild?: boolean
  tooltipOpen?: boolean
  onTooltipOpenChange?: (open: boolean) => void
}

export function IconButton({
  label,
  tooltip = label,
  variant = 'ghost',
  size = 'icon-sm',
  blocked = false,
  asChild = false,
  tooltipOpen,
  onTooltipOpenChange,
  className,
  onClick,
  ...props
}: IconButtonProps) {
  const button = (
    <Button
      {...props}
      asChild={asChild}
      type={asChild ? undefined : 'button'}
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

  return (
    <Tooltip disableHoverableContent open={tooltipOpen} onOpenChange={onTooltipOpenChange}>
      <TooltipTrigger asChild>{button}</TooltipTrigger>
      {tooltip !== false && <TooltipContent side="bottom">{tooltip}</TooltipContent>}
    </Tooltip>
  )
}
