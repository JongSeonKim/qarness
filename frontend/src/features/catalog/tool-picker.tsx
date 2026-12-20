import { cn } from 'cn'
import { CheckIcon, X } from 'lucide-react'
import { type KeyboardEvent, useCallback, useEffect, useId, useRef, useState } from 'react'

import type { ToolListItem } from '@/api/schema.gen'
import { Button } from '@/ui/button'
import { Input } from '@/ui/input'
import { Popover, PopoverContent, PopoverTrigger } from '@/ui/popover'

const SIDE_OFFSET = 4
const VIEWPORT_MARGIN = 8
const MIN_BELOW_HEIGHT = 160

function firstLine(purpose: string) {
  return purpose.split(/\r?\n/, 1)[0] ?? ''
}

function composing(event: KeyboardEvent<HTMLInputElement>) {
  return event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229 || event.keyCode === 229
}

export function ToolPicker({
  tools,
  selectedIds,
  onChange,
  saving,
}: {
  tools: ToolListItem[]
  selectedIds: string[]
  onChange: (ids: string[]) => void
  saving: boolean
}) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const [layout, setLayout] = useState<{ width?: number; maxHeight?: number; fitBelow: boolean }>({
    fitBelow: true,
  })
  const trigger = useRef<HTMLButtonElement>(null)
  const search = useRef<HTMLInputElement>(null)
  const anchor = useRef<HTMLDivElement>(null)
  const returnFocus = useRef(false)
  const baseId = useId()
  const listboxId = `${baseId}-listbox`

  const normalized = query.trim().toLowerCase()
  const filtered = tools.filter((tool) => tool.name.toLowerCase().includes(normalized))
  const active = activeIndex >= 0 && activeIndex < filtered.length ? filtered[activeIndex] : undefined
  const activeId = active ? `${baseId}-option-${active.id}` : undefined
  const names = new Map(tools.map((tool) => [tool.id, tool.name]))

  const measure = useCallback(() => {
    const width = anchor.current?.getBoundingClientRect().width ?? 0
    const triggerBox = trigger.current?.getBoundingClientRect()
    const below = triggerBox ? window.innerHeight - triggerBox.bottom - SIDE_OFFSET - VIEWPORT_MARGIN : 0
    // 버튼 아래에 검색 칸과 목록 몇 줄이 들어갈 자리가 없으면 Radix가 위로 뒤집게 둔다.
    const fitBelow = below >= MIN_BELOW_HEIGHT
    setLayout({
      width: width > 0 ? Math.min(width, window.innerWidth - VIEWPORT_MARGIN * 2) : undefined,
      maxHeight: fitBelow ? Math.min(below, window.innerHeight - VIEWPORT_MARGIN * 2) : undefined,
      fitBelow,
    })
  }, [])

  useEffect(() => {
    if (!open) return
    search.current?.focus()
    const update = () => measure()
    update()
    const observer = new ResizeObserver(update)
    if (anchor.current) observer.observe(anchor.current)
    window.addEventListener('resize', update)
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', update)
    }
  }, [open, measure])

  useEffect(() => {
    if (!open || !activeId) return
    document.getElementById(activeId)?.scrollIntoView({ block: 'nearest' })
  }, [open, activeId])

  function toggle(id: string) {
    if (saving) return
    onChange(selectedIds.includes(id) ? selectedIds.filter((value) => value !== id) : [...selectedIds, id])
  }

  function remove(id: string) {
    if (saving) return
    onChange(selectedIds.filter((value) => value !== id))
    trigger.current?.focus()
  }

  function changeOpen(next: boolean) {
    if (next) {
      if (saving) return
      measure()
      setQuery('')
      setActiveIndex(0)
      returnFocus.current = false
    }
    setOpen(next)
  }

  function handleSearchKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      returnFocus.current = true
      setOpen(false)
      trigger.current?.focus()
      return
    }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      if (filtered.length === 0) return
      event.preventDefault()
      setActiveIndex((index) => {
        const current = Math.min(Math.max(index, 0), filtered.length - 1)
        return event.key === 'ArrowDown' ? Math.min(current + 1, filtered.length - 1) : Math.max(current - 1, 0)
      })
      return
    }
    if (event.key === 'Enter') {
      if (composing(event)) return
      event.preventDefault()
      if (event.ctrlKey || event.metaKey || event.altKey) return
      if (active) toggle(active.id)
    }
  }

  return (
    <div ref={anchor} className="flex min-w-0 flex-col gap-4">
      {selectedIds.length > 0 && (
        <div className="flex min-w-0 flex-wrap gap-2">
          {selectedIds.map((id) => {
            const name = names.get(id) ?? id
            return (
              <Button
                key={id}
                variant="outline"
                size="sm"
                type="button"
                aria-label={`${name} 빼기`}
                aria-disabled={saving || undefined}
                className="h-auto min-h-7 max-w-full min-w-0 shrink justify-start px-2.5 py-[3px] pr-1.5 text-left whitespace-normal"
                onClick={() => remove(id)}
                onKeyDown={(event) => {
                  if (saving && (event.key === ' ' || event.key === 'Enter')) event.preventDefault()
                }}
              >
                <span className="min-w-0 [overflow-wrap:anywhere]">{name}</span>
                <X aria-hidden="true" className="size-3.5" />
              </Button>
            )
          })}
        </div>
      )}
      <Popover open={open} onOpenChange={changeOpen}>
        <PopoverTrigger asChild>
          <Button
            ref={trigger}
            variant="ghost"
            type="button"
            aria-disabled={saving || undefined}
            className="self-start"
          >
            Tool 이름으로 찾아 더하기
          </Button>
        </PopoverTrigger>
        <PopoverContent
          side="bottom"
          align="start"
          sideOffset={SIDE_OFFSET}
          collisionPadding={VIEWPORT_MARGIN}
          avoidCollisions={!layout.fitBelow}
          className="flex max-h-[var(--radix-popover-content-available-height)] max-w-[calc(100vw-16px)] flex-col gap-2 overflow-hidden"
          style={{ width: layout.width, maxHeight: layout.maxHeight }}
          onOpenAutoFocus={(event) => {
            event.preventDefault()
            search.current?.focus()
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault()
            if (!returnFocus.current) return
            returnFocus.current = false
            trigger.current?.focus()
          }}
          onEscapeKeyDown={() => {
            returnFocus.current = true
          }}
          onPointerDownOutside={() => {
            returnFocus.current = false
          }}
          onFocusOutside={() => {
            returnFocus.current = false
          }}
        >
          <Input
            ref={search}
            role="combobox"
            aria-label="Tool 이름으로 찾아 더하기"
            aria-expanded="true"
            aria-controls={listboxId}
            aria-activedescendant={activeId}
            aria-autocomplete="list"
            aria-haspopup="listbox"
            autoComplete="off"
            className="shrink-0"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value)
              setActiveIndex(0)
            }}
            onKeyDown={handleSearchKeyDown}
          />
          <div
            id={listboxId}
            role="listbox"
            aria-label="참조 Tool"
            aria-multiselectable="true"
            className="flex max-h-80 min-h-0 flex-col overflow-y-auto"
          >
            {filtered.length === 0 ? (
              <p className="text-muted-foreground px-2 py-1.5 text-sm leading-5">이름이 맞는 Tool이 없습니다.</p>
            ) : (
              filtered.map((tool, index) => {
                const selected = selectedIds.includes(tool.id)
                const purpose = firstLine(tool.purpose)
                return (
                  <div
                    key={tool.id}
                    id={`${baseId}-option-${tool.id}`}
                    role="option"
                    aria-selected={selected}
                    aria-disabled={saving || undefined}
                    className={cn(
                      'flex min-w-0 cursor-pointer items-start gap-2 rounded-md px-2 py-1.5 outline-none select-none',
                      index === activeIndex && 'bg-accent text-accent-foreground',
                      !saving && 'hover:bg-accent',
                    )}
                    onMouseDown={(event) => {
                      event.preventDefault()
                    }}
                    onClick={() => toggle(tool.id)}
                  >
                    <span className="mt-0.5 flex size-4 shrink-0 items-center justify-center" aria-hidden="true">
                      {selected && <CheckIcon className="size-4" />}
                    </span>
                    <span className="flex min-w-0 flex-1 flex-col">
                      <span className="text-sm leading-5 [overflow-wrap:anywhere]">{tool.name}</span>
                      {purpose && <span className="text-muted-foreground truncate text-xs leading-4">{purpose}</span>}
                    </span>
                  </div>
                )
              })
            )}
          </div>
        </PopoverContent>
      </Popover>
    </div>
  )
}
