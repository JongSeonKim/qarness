import { cn } from 'cn'
import { Tabs as TabsPrimitive } from 'radix-ui'
import * as React from 'react'

interface TabsContextValue {
  value: string | undefined
  onValueChange: (value: string) => void
}

const TabsContext = React.createContext<TabsContextValue | null>(null)

function Tabs({
  value,
  defaultValue,
  onValueChange,
  className,
  ...props
}: React.ComponentProps<typeof TabsPrimitive.Root>) {
  const [uncontrolled, setUncontrolled] = React.useState(defaultValue ?? '')
  const selected = value ?? uncontrolled
  const change = React.useCallback(
    (next: string) => {
      if (value === undefined) setUncontrolled(next)
      onValueChange?.(next)
    },
    [onValueChange, value],
  )
  return (
    <TabsContext.Provider value={{ value: selected, onValueChange: change }}>
      <TabsPrimitive.Root
        data-slot="tabs"
        data-variant="line"
        className={cn('flex min-w-0 flex-col gap-2', className)}
        value={selected}
        onValueChange={change}
        {...props}
      />
    </TabsContext.Provider>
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
  value,
  ...props
}: React.ComponentProps<typeof TabsPrimitive.Trigger>) {
  const tabs = React.useContext(TabsContext)
  const selected = tabs?.value === value
  return (
    <TabsPrimitive.Trigger
      data-slot="tabs-trigger"
      value={value}
      tabIndex={selected ? 0 : -1}
      className={cn(
        'text-muted-foreground hover:text-foreground focus-visible:border-ring focus-visible:ring-ring/50 data-[state=active]:border-foreground data-[state=active]:text-foreground inline-flex min-h-[34px] shrink-0 items-center border-b-2 border-transparent px-0.5 py-1 text-sm leading-5 font-normal whitespace-nowrap transition-colors outline-none select-none focus-visible:ring-3 disabled:pointer-events-none disabled:opacity-50 data-[state=active]:font-medium',
        className,
      )}
      onMouseDown={(event) => {
        onMouseDown?.(event)
        if (event.defaultPrevented) return
        event.preventDefault()
        if (event.currentTarget.disabled || event.button !== 0 || event.ctrlKey) return
        event.currentTarget.focus({ preventScroll: true, focusVisible: false })
        if (value !== undefined) tabs?.onValueChange(value)
      }}
      onClick={(event) => {
        onClick?.(event)
        if (event.defaultPrevented) return
        // 마우스로 누른 탭은 키보드용 테두리를 보이지 않게 두고, 키보드·합성 클릭은 기본 초점 표현을 따른다.
        if (event.detail > 0) event.currentTarget.focus({ preventScroll: true, focusVisible: false })
        else event.currentTarget.focus({ preventScroll: true })
      }}
      {...props}
    />
  )
}

function TabsContent({ className, ...props }: React.ComponentProps<typeof TabsPrimitive.Content>) {
  return <TabsPrimitive.Content data-slot="tabs-content" className={cn('min-w-0 outline-none', className)} {...props} />
}

export { Tabs, TabsContent, TabsList, TabsTrigger }
