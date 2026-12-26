import { cn } from 'cn'
import { Switch as SwitchPrimitive } from 'radix-ui'
import * as React from 'react'

// 잠긴 동안에도 초점이 남도록 aria-disabled를 쓴다.
function Switch({ className, ...props }: React.ComponentProps<typeof SwitchPrimitive.Root>) {
  return (
    <SwitchPrimitive.Root
      data-slot="switch"
      className={cn(
        'data-[state=checked]:bg-primary bg-input focus-visible:ring-ring/50 relative inline-flex h-[18.4px] w-8 shrink-0 cursor-pointer items-center rounded-full outline-none after:absolute after:inset-x-0 after:-inset-y-2 focus-visible:ring-3 aria-disabled:cursor-default aria-disabled:opacity-50',
        className,
      )}
      {...props}
    >
      <SwitchPrimitive.Thumb className="bg-background block size-4 translate-x-px rounded-full transition-transform data-[state=checked]:translate-x-[15px]" />
    </SwitchPrimitive.Root>
  )
}

export { Switch }
