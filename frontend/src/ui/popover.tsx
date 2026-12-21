import { cn } from 'cn'
import { Popover as PopoverPrimitive } from 'radix-ui'
import * as React from 'react'

function Popover({ ...props }: React.ComponentProps<typeof PopoverPrimitive.Root>) {
  return <PopoverPrimitive.Root data-slot="popover" {...props} />
}

function PopoverTrigger({ ...props }: React.ComponentProps<typeof PopoverPrimitive.Trigger>) {
  return <PopoverPrimitive.Trigger data-slot="popover-trigger" {...props} />
}

function PopoverContent({
  className,
  align = 'center',
  sideOffset = 4,
  inline = false,
  ...props
}: React.ComponentProps<typeof PopoverPrimitive.Content> & {
  /** 대화상자 안에서도 휠로 넘길 수 있게 트리거 옆에 그린다. */
  inline?: boolean
}) {
  const content = (
    <PopoverPrimitive.Content
      data-slot="popover-content"
      align={align}
      sideOffset={sideOffset}
      className={cn(
        'bg-popover text-popover-foreground z-50 w-72 rounded-[10px] border p-4 shadow-md outline-none',
        className,
      )}
      {...props}
    />
  )
  return inline ? content : <PopoverPrimitive.Portal>{content}</PopoverPrimitive.Portal>
}

export { Popover, PopoverContent, PopoverTrigger }
