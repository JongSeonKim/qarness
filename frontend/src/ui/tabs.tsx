import { cn } from 'cn'
import { Tabs as TabsPrimitive } from 'radix-ui'
import * as React from 'react'

function Tabs({ className, ...props }: React.ComponentProps<typeof TabsPrimitive.Root>) {
  return (
    <TabsPrimitive.Root
      data-slot="tabs"
      data-variant="line"
      className={cn('flex min-w-0 flex-col gap-2', className)}
      {...props}
    />
  )
}

function TabsList({ className, ...props }: React.ComponentProps<typeof TabsPrimitive.List>) {
  return (
    <TabsPrimitive.List
      data-slot="tabs-list"
      className={cn('border-border flex w-full min-w-0 items-end gap-3 border-b p-0', className)}
      {...props}
    />
  )
}

function TabsTrigger({
  className,
  onClick,
  onMouseDown,
  ...props
}: React.ComponentProps<typeof TabsPrimitive.Trigger>) {
  return (
    <TabsPrimitive.Trigger
      data-slot="tabs-trigger"
      className={cn(
        'text-muted-foreground hover:text-foreground focus-visible:border-ring focus-visible:ring-ring/50 data-[state=active]:border-foreground data-[state=active]:text-foreground inline-flex min-h-[34px] shrink-0 items-center border-b-2 border-transparent px-0.5 py-1 text-sm leading-5 font-normal whitespace-nowrap transition-colors outline-none select-none focus-visible:ring-3 disabled:pointer-events-none disabled:opacity-50 data-[state=active]:font-medium',
        className,
      )}
      onMouseDown={(event) => {
        onMouseDown?.(event)
        if (event.defaultPrevented || event.button !== 0 || event.ctrlKey) return
        event.currentTarget.focus({ preventScroll: true })
      }}
      onClick={(event) => {
        onClick?.(event)
        event.currentTarget.focus({ preventScroll: true })
      }}
      {...props}
    />
  )
}

function TabsContent({ className, ...props }: React.ComponentProps<typeof TabsPrimitive.Content>) {
  return <TabsPrimitive.Content data-slot="tabs-content" className={cn('min-w-0 outline-none', className)} {...props} />
}

export { Tabs, TabsContent, TabsList, TabsTrigger }
