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

function firstMatchId(tools: ToolListItem[], query: string) {
  const normalized = query.trim().toLowerCase()
  return tools.find((tool) => tool.name.toLowerCase().includes(normalized))?.id ?? null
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
  const [activeToolId, setActiveToolId] = useState<string | null>(() => firstMatchId(tools, ''))
  const [layout, setLayout] = useState<{
    width?: number
    maxHeight?: number
    side: 'bottom' | 'top'
    sideOffset: number
  }>({ side: 'bottom', sideOffset: SIDE_OFFSET })
  const trigger = useRef<HTMLButtonElement>(null)
  const search = useRef<HTMLInputElement>(null)
  const anchor = useRef<HTMLDivElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const returnFocus = useRef(false)
  const baseId = useId()
  const listboxId = `${baseId}-listbox`

  const normalized = query.trim().toLowerCase()
  const filtered = tools.filter((tool) => tool.name.toLowerCase().includes(normalized))
  const active = filtered.find((tool) => tool.id === activeToolId) ?? filtered[0]
  const activeId = active ? `${baseId}-option-${active.id}` : undefined
  const activeChoice = active?.id ?? null
  if (activeChoice !== activeToolId) setActiveToolId(activeChoice)
  const names = new Map(tools.map((tool) => [tool.id, tool.name]))

  const measure = useCallback(() => {
    const width = anchor.current?.getBoundingClientRect().width ?? 0
    const triggerBox = trigger.current?.getBoundingClientRect()
    let side: 'bottom' | 'top' = 'bottom'
    let sideOffset = SIDE_OFFSET
    let maxHeight: number | undefined
    if (triggerBox) {
      const below = window.innerHeight - triggerBox.bottom - SIDE_OFFSET - VIEWPORT_MARGIN
      const above = triggerBox.top - SIDE_OFFSET - VIEWPORT_MARGIN
      // 버튼 아래에 검색 칸과 목록 몇 줄이 들어갈 자리가 없으면 위로 뒤집는다.
      side =
        below >= MIN_BELOW_HEIGHT ? 'bottom' : above >= MIN_BELOW_HEIGHT ? 'top' : below >= above ? 'bottom' : 'top'
      if (side === 'bottom') {
        sideOffset = Math.max(SIDE_OFFSET, VIEWPORT_MARGIN - triggerBox.bottom)
        const top = triggerBox.bottom + sideOffset
        maxHeight = Math.max(0, window.innerHeight - VIEWPORT_MARGIN - top)
      } else {
        const bottom = Math.min(triggerBox.top - SIDE_OFFSET, window.innerHeight - VIEWPORT_MARGIN)
        sideOffset = triggerBox.top - bottom
        maxHeight = Math.max(0, bottom - VIEWPORT_MARGIN)
      }
    }
    const next = {
      width: width > 0 ? Math.min(width, window.innerWidth - VIEWPORT_MARGIN * 2) : undefined,
      maxHeight,
      side,
      sideOffset,
    }
    setLayout((previous) =>
      previous.width === next.width &&
      previous.maxHeight === next.maxHeight &&
      previous.side === next.side &&
      previous.sideOffset === next.sideOffset
        ? previous
        : next,
    )
  }, [])

  useEffect(() => {
    if (!open) return
    search.current?.focus()
    let previous = ''
    let frame = 0
    const update = () => {
      const triggerBox = trigger.current?.getBoundingClientRect()
      const width = anchor.current?.getBoundingClientRect().width ?? 0
      const key = triggerBox
        ? `${width}:${triggerBox.top}:${triggerBox.left}:${triggerBox.height}:${window.innerWidth}:${window.innerHeight}`
        : ''
      if (key === previous) return
      previous = key
      measure()
    }
    update()
    const loop = () => {
      update()
      frame = window.requestAnimationFrame(loop)
    }
    frame = window.requestAnimationFrame(loop)
    return () => {
      window.cancelAnimationFrame(frame)
    }
  }, [open, measure])

  const reveal = useCallback(() => {
    const listElement = list.current
    if (!listElement || !activeId) return
    const option = document.getElementById(activeId)
    if (!option) return
    const listRect = listElement.getBoundingClientRect()
    const optionRect = option.getBoundingClientRect()
    if (optionRect.height >= listRect.height) {
      if (optionRect.top !== listRect.top) listElement.scrollTop += optionRect.top - listRect.top
      return
    }
    if (optionRect.top < listRect.top) listElement.scrollTop += optionRect.top - listRect.top
    else if (optionRect.bottom > listRect.bottom) listElement.scrollTop += optionRect.bottom - listRect.bottom
  }, [activeId])

  useEffect(() => {
    if (!open) return
    reveal()
  }, [open, activeId, query, tools, reveal])

  useEffect(() => {
    if (!open) return
    const listElement = list.current
    if (!listElement) return
    let height = listElement.getBoundingClientRect().height
    const observer = new ResizeObserver(() => {
      const nextHeight = listElement.getBoundingClientRect().height
      if (nextHeight === height) return
      height = nextHeight
      reveal()
    })
    observer.observe(listElement)
    return () => observer.disconnect()
  }, [open, reveal])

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
      setActiveToolId(firstMatchId(tools, ''))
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
      const index = active ? filtered.findIndex((tool) => tool.id === active.id) : 0
      const current = Math.min(Math.max(index, 0), filtered.length - 1)
      const next = event.key === 'ArrowDown' ? Math.min(current + 1, filtered.length - 1) : Math.max(current - 1, 0)
      setActiveToolId(filtered[next]?.id ?? null)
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
          data-tool-picker=""
          side={layout.side}
          align="start"
          sideOffset={layout.sideOffset}
          collisionPadding={VIEWPORT_MARGIN}
          avoidCollisions={false}
          updatePositionStrategy="always"
          className="flex max-w-[calc(100vw-16px)] flex-col gap-2 overflow-hidden p-2"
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
              setActiveToolId(firstMatchId(tools, event.target.value))
            }}
            onKeyDown={handleSearchKeyDown}
          />
          <div
            ref={list}
            id={listboxId}
            role="listbox"
            aria-label="참조 Tool"
            aria-multiselectable="true"
            className="flex max-h-80 min-h-0 flex-col overflow-y-auto"
          >
            {filtered.length === 0 ? (
              <p className="text-muted-foreground px-2 py-1.5 text-sm leading-5">이름이 맞는 Tool이 없습니다.</p>
            ) : (
              filtered.map((tool) => {
                const selected = selectedIds.includes(tool.id)
                const purpose = firstLine(tool.purpose)
                const isActive = tool.id === active?.id
                return (
                  <div
                    key={tool.id}
                    id={`${baseId}-option-${tool.id}`}
                    role="option"
                    aria-selected={selected}
                    aria-disabled={saving || undefined}
                    className={cn(
                      'flex min-w-0 cursor-pointer items-start gap-2 rounded-md px-2 py-1.5 outline-none select-none',
                      isActive && 'bg-accent text-accent-foreground',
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
