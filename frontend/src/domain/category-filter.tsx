import { cn } from 'cn'
import { ChevronDownIcon, XIcon } from 'lucide-react'
import { type KeyboardEvent, useId, useRef, useState } from 'react'
import { flushSync } from 'react-dom'

import { categoryFilterText, categoryLabel, filterIds, sortCategories, UNCATEGORIZED } from '@/domain/category'
import { Button } from '@/ui/button'
import { Checkbox } from '@/ui/checkbox'
import { Popover, PopoverContent, PopoverTrigger } from '@/ui/popover'
import { toggleOnEnter } from '@/ui/toggle-on-enter'

/** 고른 분류를 모두 가진 TC만 남기는 필터. 값은 주소에 적는 분류 조건 그대로다. */
export function CategoryFilter({
  value,
  options,
  onChange,
  className,
}: {
  value: string | undefined
  options: readonly { id: string; name: string }[]
  onChange: (value: string | undefined) => void
  className?: string
}) {
  const [open, setOpen] = useState(false)
  // Radix는 화면만 경계로 보므로, 넘치는 부분을 자르는 대화상자는 따로 알려 준다.
  const [dialog, setDialog] = useState<Element | null>(null)
  const id = useId()
  const trigger = useRef<HTMLButtonElement>(null)
  const sorted = sortCategories(options)
  const chosen = new Set(filterIds(value))
  const { short, full } = categoryFilterText(value, options)

  function toggle(option: string, checked: boolean) {
    const next = new Set(filterIds(value))
    if (option === UNCATEGORIZED) {
      onChange(checked ? UNCATEGORIZED : undefined)
      return
    }
    if (checked) next.add(option)
    else next.delete(option)
    onChange(next.size ? [...next].sort().join(',') : undefined)
  }

  // 팝오버는 초점을 안에서 순환시키므로, 양 끝의 Tab은 닫고 다음 요소로 보낸다.
  function leave(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key !== 'Tab') return
    const stops = [...event.currentTarget.querySelectorAll<HTMLElement>('button')]
    if (event.target !== (event.shiftKey ? stops[0] : stops.at(-1))) return
    event.stopPropagation()
    if (event.shiftKey) event.preventDefault()
    flushSync(() => setOpen(false))
    trigger.current?.focus()
  }

  const boxes: { id: string; label: string; checked: boolean }[] = [
    ...sorted.map((item) => ({ id: item.id, label: categoryLabel(item.name), checked: chosen.has(item.id) })),
    { id: UNCATEGORIZED, label: '분류 없음', checked: value === UNCATEGORIZED },
  ]

  return (
    <div className={cn('flex min-w-0 flex-col gap-2', className)}>
      <span className="text-sm leading-5 font-medium">분류</span>
      <Popover
        open={open}
        onOpenChange={(next) => {
          if (next) setDialog(trigger.current?.closest('[data-slot="dialog-content"]') ?? null)
          setOpen(next)
        }}
      >
        <PopoverTrigger asChild>
          <button
            ref={trigger}
            type="button"
            aria-label={`분류 · ${full}`}
            title={chosen.size > 1 ? full : undefined}
            className="border-input focus-visible:border-ring focus-visible:ring-ring/50 flex h-8 w-full min-w-0 cursor-pointer items-center justify-between gap-1.5 rounded-lg border bg-transparent pr-2 pl-2.5 text-sm font-normal outline-none focus-visible:ring-3 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <span className="min-w-0 truncate">{short}</span>
            <ChevronDownIcon aria-hidden="true" className="text-muted-foreground size-4 shrink-0" />
          </button>
        </PopoverTrigger>
        <PopoverContent
          inline
          align="start"
          collisionPadding={8}
          collisionBoundary={dialog}
          aria-label="분류 필터"
          className="flex max-h-[min(300px,var(--radix-popover-content-available-height))] w-max max-w-[min(300px,var(--radix-popover-content-available-width))] min-w-[236px] flex-col gap-4 overflow-y-auto rounded-[14px] p-3"
          onKeyDown={leave}
        >
          {chosen.size > 0 && (
            <div className="flex min-w-0 flex-wrap gap-1">
              {sorted
                .filter((item) => chosen.has(item.id))
                .map((item) => (
                  <Button
                    key={item.id}
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-auto min-h-7 max-w-full min-w-0 shrink whitespace-normal"
                    aria-label={`${categoryLabel(item.name)} 조건 해제`}
                    onClick={(event) => {
                      const content = event.currentTarget.closest<HTMLElement>('[data-slot="popover-content"]')
                      flushSync(() => toggle(item.id, false))
                      content?.querySelector('button')?.focus()
                    }}
                  >
                    <span className="min-w-0 [overflow-wrap:anywhere]">{categoryLabel(item.name)}</span>
                    <XIcon aria-hidden="true" data-icon="inline-end" className="size-3 shrink-0" />
                  </Button>
                ))}
            </div>
          )}
          <div role="group" aria-label="분류" className="flex min-w-0 flex-col gap-2">
            {boxes.map((box) => (
              <label
                key={box.id}
                htmlFor={`${id}-${box.id}`}
                className="hover:bg-accent flex min-w-0 cursor-pointer items-start gap-2 rounded-md text-sm leading-5 font-normal"
              >
                <Checkbox
                  id={`${id}-${box.id}`}
                  className="mt-0.5"
                  checked={box.checked}
                  onKeyDown={toggleOnEnter}
                  onCheckedChange={(checked) => toggle(box.id, checked === true)}
                />
                <span className="min-w-0 [overflow-wrap:anywhere]">{box.label}</span>
              </label>
            ))}
          </div>
        </PopoverContent>
      </Popover>
    </div>
  )
}
