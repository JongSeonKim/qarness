import { cn } from 'cn'
import { CheckIcon, ChevronDownIcon, XIcon } from 'lucide-react'
import {
  type KeyboardEvent,
  type ReactNode,
  type Ref,
  useCallback,
  useEffect,
  useId,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  useState,
} from 'react'

import { Button } from '@/ui/button'
import { mainScrollSelector, revealErrorInMain, scrollPaddingTopOf } from '@/ui/main-scroll'

/** 태그의 ×와 화살표. 잠긴 동안에는 누를 수 있다는 바탕, 커서, 눌림을 보이지 않는다. */
const lockable =
  'cursor-pointer aria-disabled:cursor-default aria-disabled:hover:bg-transparent aria-disabled:active:not-aria-[haspopup]:translate-y-0'

export interface TagOption {
  id: string
  label: string
  description?: string
}

export interface Tag {
  id: string
  label: string
  /** 선택을 유지할 수 없는 이유. 태그에 함께 적고 오류 색으로 표시한다. */
  note?: string
}

const LIST_HEIGHT = 240
const ROW_HEIGHT = 32
const VIEWPORT_GAP = 12

function composing(event: KeyboardEvent<HTMLInputElement>) {
  return event.nativeEvent.isComposing || event.keyCode === 229
}

/** 다음 줄이 일부 보이도록 줄 높이의 배수에 반 줄을 더한 높이로 맞춘다. */
function listHeight(available: number) {
  const rows = Math.floor((Math.min(available, LIST_HEIGHT) - ROW_HEIGHT / 2) / ROW_HEIGHT)
  return Math.max(1, rows) * ROW_HEIGHT + ROW_HEIGHT / 2
}

export function TagPicker({
  label,
  hideLabel = false,
  placeholder,
  options,
  tags,
  onToggle,
  searchKey,
  noMatch,
  noneLeft,
  locked,
  limit,
  limitNotice,
  guidance,
  error,
  inputRef,
}: {
  label: string
  hideLabel?: boolean
  placeholder: string
  options: TagOption[]
  tags: Tag[]
  onToggle: (id: string) => void
  searchKey: (text: string) => string
  noMatch: string
  noneLeft?: string
  locked: boolean
  limit?: number
  limitNotice?: string
  guidance?: ReactNode
  error?: string | null
  inputRef?: Ref<{ showError: () => void }>
}) {
  const id = useId()
  const listId = `${id}-list`
  const noteId = `${id}-note`
  const errorId = `${id}-error`
  const [opened, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [activeId, setActiveId] = useState<string | null>(null)
  const [place, setPlace] = useState<{ up: boolean; height: number }>({ up: false, height: LIST_HEIGHT })
  const [moreBelow, setMoreBelow] = useState(false)
  const [revealRequest, setRevealRequest] = useState(0)
  const root = useRef<HTMLDivElement>(null)
  const control = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLInputElement>(null)
  const panel = useRef<HTMLDivElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const errorRef = useRef<HTMLParagraphElement>(null)
  const removedAt = useRef<number | null>(null)
  const open = opened && !locked

  const needle = searchKey(query)
  const visible = options.filter((option) => searchKey(option.label).includes(needle))
  const selected = new Set(tags.map((tag) => tag.id))
  const full = limit !== undefined && tags.length >= limit
  const enabled = (option: TagOption) => !full || selected.has(option.id)
  const active = visible.find((option) => option.id === activeId)
  const activeOptionId = open && active ? `${id}-option-${active.id}` : undefined
  // 가리킨 항목의 자리를 정하는 위쪽 후보들이다. 목록을 새로 읽어 이것이 달라질 때만 다시 보이게 한다.
  const rowsToActive = active ? JSON.stringify(visible.slice(0, visible.indexOf(active) + 1).map((o) => o.label)) : ''
  const allPicked = !query && !full && options.length > 0 && options.every((option) => selected.has(option.id))
  const emptyText = query && !visible.length ? noMatch : allPicked ? noneLeft : undefined
  const note = full ? limitNotice : guidance

  const close = useCallback(() => {
    setOpen(false)
    setQuery('')
    setActiveId(null)
  }, [])

  // 저장이 거절되면 목록을 닫고 오류와 함께 입력으로 돌아온다.
  useImperativeHandle(
    inputRef,
    () => ({
      showError: () => {
        close()
        input.current?.focus({ preventScroll: true })
        setRevealRequest((count) => count + 1)
      },
    }),
    [close],
  )

  const updateMore = useCallback(() => {
    const element = list.current
    if (element) setMoreBelow(element.scrollHeight - element.scrollTop - element.clientHeight > 1)
  }, [])

  useEffect(() => {
    if (revealRequest === 0) return
    revealErrorInMain(input.current, errorRef.current)
  }, [revealRequest])

  const measure = useCallback(() => {
    const anchor = control.current?.getBoundingClientRect()
    if (!anchor || !panel.current || !list.current) return
    const scroller = control.current?.closest<HTMLElement>(mainScrollSelector)
    const area = scroller?.getBoundingClientRect()
    const visibleTop = Math.max(0, (area?.top ?? 0) + scrollPaddingTopOf(scroller ?? null))
    const above = anchor.top - visibleTop - VIEWPORT_GAP
    const below = Math.min(window.innerHeight, area?.bottom ?? window.innerHeight) - anchor.bottom - VIEWPORT_GAP
    const chrome = panel.current.offsetHeight - list.current.offsetHeight
    const up = chrome + Math.min(list.current.scrollHeight, LIST_HEIGHT) > below && above > below
    const height = listHeight((up ? above : below) - chrome)
    setPlace((previous) => (previous.up === up && previous.height === height ? previous : { up, height }))
    updateMore()
  }, [updateMore])

  useLayoutEffect(() => {
    if (open) measure()
  })

  useEffect(() => {
    if (!open || !control.current) return
    const observer = new ResizeObserver(measure)
    observer.observe(control.current)
    const scrolled = (event: Event) => {
      if (!panel.current?.contains(event.target as Node)) measure()
    }
    window.addEventListener('resize', measure)
    window.addEventListener('scroll', scrolled, true)
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', measure)
      window.removeEventListener('scroll', scrolled, true)
    }
  }, [open, measure])

  useEffect(() => {
    if (!opened) return
    let pressedOutside = false
    const outside = (target: EventTarget | null) => !root.current?.contains(target as Node)
    const down = (event: PointerEvent) => {
      if (!outside(event.target)) return
      // 줄바꿈된 검색어를 바로 지우면 누른 버튼이 움직여 첫 클릭이 빗나간다. 손을 뗀 뒤에 닫는다.
      pressedOutside = true
    }
    const release = () => {
      if (!pressedOutside) return
      pressedOutside = false
      window.setTimeout(close, 0)
    }
    const focused = (event: FocusEvent) => {
      if (!pressedOutside && outside(event.target)) close()
    }
    document.addEventListener('pointerdown', down, true)
    document.addEventListener('pointerup', release, true)
    document.addEventListener('pointercancel', release, true)
    document.addEventListener('focusin', focused, true)
    const form = input.current?.form
    form?.addEventListener('submit', close)
    return () => {
      form?.removeEventListener('submit', close)
      document.removeEventListener('pointerdown', down, true)
      document.removeEventListener('pointerup', release, true)
      document.removeEventListener('pointercancel', release, true)
      document.removeEventListener('focusin', focused, true)
    }
  }, [opened, close])

  useLayoutEffect(() => {
    if (!activeOptionId || !list.current) return
    const option = document.getElementById(activeOptionId)
    if (!option) return
    const bounds = list.current.getBoundingClientRect()
    const row = option.getBoundingClientRect()
    if (row.top < bounds.top) list.current.scrollTop -= bounds.top - row.top
    else if (row.bottom > bounds.bottom) list.current.scrollTop += row.bottom - bounds.bottom
  }, [activeOptionId, query, place.height, rowsToActive])

  useLayoutEffect(() => {
    const index = removedAt.current
    if (index === null) return
    removedAt.current = null
    const removers = control.current?.querySelectorAll<HTMLButtonElement>('[data-tag-remove]')
    const next = removers?.[Math.min(index, removers.length - 1)] ?? input.current
    next?.focus({ preventScroll: true })
  }, [tags.length])

  function choose(option: TagOption | undefined) {
    if (!option || locked || !enabled(option)) return
    onToggle(option.id)
    setQuery('')
    setActiveId(option.id)
    input.current?.focus({ preventScroll: true })
  }

  function move(step: 1 | -1) {
    const selectable = visible.filter(enabled)
    if (!selectable.length) return
    const at = selectable.findIndex((option) => option.id === activeId)
    const next = at < 0 ? (step > 0 ? 0 : selectable.length - 1) : (at + step + selectable.length) % selectable.length
    setActiveId(selectable[next]?.id ?? null)
  }

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'Enter') {
      event.preventDefault()
      // Ctrl/⌘+Enter는 고르지 않고 폼에 맡긴다. 조합 중 Enter는 글자만 확정한다.
      if (event.ctrlKey || event.metaKey || composing(event)) return
      if (locked) return
      if (!open) setOpen(true)
      else if (active) choose(active)
      else {
        const candidates = visible.filter((option) => enabled(option) && !selected.has(option.id))
        if (candidates.length === 1) choose(candidates[0])
        else setActiveId(candidates[0]?.id ?? null)
      }
      return
    }
    if (composing(event) || locked) return
    if (event.key === 'Backspace' && !query) {
      const removers = control.current?.querySelectorAll<HTMLButtonElement>('[data-tag-remove]')
      const last = removers?.[removers.length - 1]
      if (!last) return
      event.preventDefault()
      close()
      last.focus()
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      setOpen(true)
      move(event.key === 'ArrowDown' ? 1 : -1)
    }
  }

  const described = [error ? errorId : '', open && note ? noteId : ''].filter(Boolean).join(' ')

  return (
    <div className="flex min-w-0 flex-col gap-2">
      {!hideLabel && (
        <label htmlFor={id} className="text-sm leading-5 font-medium">
          {label}
        </label>
      )}
      <div
        ref={root}
        className="relative min-w-0"
        onKeyDown={(event) => {
          if (event.key !== 'Escape' || !open || event.nativeEvent.isComposing || event.keyCode === 229) return
          event.preventDefault()
          event.stopPropagation()
          close()
          input.current?.focus()
        }}
      >
        <div
          ref={control}
          data-invalid={error ? true : undefined}
          className="border-input focus-within:border-ring focus-within:ring-ring/50 data-invalid:border-destructive data-invalid:ring-destructive/20 flex min-h-8 min-w-0 cursor-text items-center gap-1.5 rounded-lg border py-[3px] pr-1.5 pl-2.5 focus-within:ring-3 data-invalid:ring-3"
          onPointerDown={(event) => {
            if (event.target !== input.current) event.preventDefault()
          }}
          onClick={(event) => {
            if (locked || (event.target as Element).closest('button')) return
            input.current?.focus({ preventScroll: true })
            setOpen(true)
          }}
        >
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1">
            {tags.map((tag, index) => {
              const text = tag.note ? `${tag.label} (${tag.note})` : tag.label
              return (
                <span
                  key={tag.id}
                  className={cn(
                    'border-border bg-background inline-flex min-h-7 max-w-full min-w-0 items-center gap-1 rounded-md border pr-0.5 pl-2.5 text-[0.8rem] leading-4 font-medium',
                    tag.note && 'border-danger-border text-danger-foreground',
                  )}
                >
                  <span className="min-w-0 py-0.5 [overflow-wrap:anywhere]">{text}</span>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-xs"
                    data-tag-remove=""
                    aria-label={`${text} 빼기`}
                    aria-disabled={locked || undefined}
                    className={lockable}
                    onClick={() => {
                      if (locked) return
                      removedAt.current = index
                      onToggle(tag.id)
                    }}
                  >
                    <XIcon aria-hidden="true" className="size-3" />
                  </Button>
                </span>
              )
            })}
            {/* 검색어 너비만큼만 자리를 차지해, 남은 폭을 넘을 때 다음 줄로 넘어간다. */}
            <span className="grid h-6 max-w-full min-w-1 flex-[1_0_auto]">
              <span aria-hidden="true" className="invisible overflow-hidden text-sm whitespace-pre [grid-area:1/1]">
                {query || (tags.length ? '' : placeholder)}
              </span>
              <input
                id={id}
                ref={input}
                type="text"
                size={1}
                role="combobox"
                aria-label={hideLabel ? label : undefined}
                aria-expanded={open}
                aria-controls={open ? listId : undefined}
                aria-autocomplete="list"
                aria-activedescendant={activeOptionId}
                aria-invalid={error ? true : undefined}
                aria-describedby={described || undefined}
                autoComplete="off"
                readOnly={locked}
                placeholder={tags.length ? undefined : placeholder}
                value={query}
                className="placeholder:text-muted-foreground w-full min-w-0 bg-transparent text-base outline-none [grid-area:1/1] md:text-sm"
                onChange={(event) => {
                  if (locked) return
                  setQuery(event.target.value)
                  setActiveId(null)
                  setOpen(true)
                  if (list.current) list.current.scrollTop = 0
                }}
                onKeyDown={handleKeyDown}
              />
            </span>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="icon-xs"
            tabIndex={-1}
            aria-label={`${label} 목록 ${open ? '접기' : '펼치기'}`}
            aria-disabled={locked || undefined}
            className={lockable}
            onClick={() => {
              if (locked) return
              input.current?.focus({ preventScroll: true })
              if (open) close()
              else setOpen(true)
            }}
          >
            <ChevronDownIcon aria-hidden="true" className="size-4" />
          </Button>
        </div>
        {open && (
          <div
            ref={panel}
            className={cn(
              'bg-popover text-popover-foreground absolute inset-x-0 z-30 rounded-[14px] border p-1.5 shadow-[0_8px_22px_0_rgba(24,24,27,0.09)]',
              place.up ? 'bottom-full mb-1' : 'top-full mt-1',
            )}
            onPointerDown={(event) => {
              // 후보와 빈 곳을 눌러도 초점은 입력에 남는다. 링크는 눌러서 옮겨 갈 수 있다.
              if (!(event.target as Element).closest('a')) event.preventDefault()
            }}
          >
            <div className="relative">
              <div
                ref={list}
                id={listId}
                role="listbox"
                tabIndex={-1}
                aria-label={`${label} 후보`}
                aria-multiselectable="true"
                className="overflow-y-auto"
                style={{ maxHeight: place.height }}
                onScroll={updateMore}
              >
                {visible.map((option) => {
                  const chosen = selected.has(option.id)
                  return (
                    <div
                      key={option.id}
                      id={`${id}-option-${option.id}`}
                      role="option"
                      aria-selected={chosen}
                      aria-disabled={!enabled(option) || undefined}
                      className={cn(
                        'flex min-h-8 min-w-0 cursor-pointer items-start gap-2 rounded-md px-2 py-1.5 select-none',
                        active?.id === option.id && 'bg-accent text-accent-foreground',
                        enabled(option) ? 'hover:bg-accent' : 'cursor-default opacity-50',
                      )}
                      onClick={() => choose(option)}
                    >
                      <span
                        aria-hidden="true"
                        className={cn(
                          'mt-0.5 flex size-4 shrink-0 items-center justify-center rounded-[4px] border',
                          chosen ? 'bg-primary text-primary-foreground border-primary' : 'border-control-border',
                        )}
                      >
                        {chosen && <CheckIcon className="size-3.5" />}
                      </span>
                      <span className="flex min-w-0 flex-1 flex-col">
                        <span className="text-sm leading-5 [overflow-wrap:anywhere]">{option.label}</span>
                        {option.description && (
                          <span className="text-muted-foreground truncate text-xs leading-4">{option.description}</span>
                        )}
                      </span>
                    </div>
                  )
                })}
              </div>
              {moreBelow && (
                <div
                  aria-hidden="true"
                  className="from-popover pointer-events-none absolute inset-x-0 bottom-0 h-3 border-b bg-linear-to-t to-transparent"
                />
              )}
            </div>
            {emptyText && <p className="text-muted-foreground m-1.5 text-xs leading-4">{emptyText}</p>}
            {note && (
              <p
                id={noteId}
                role={full ? 'status' : undefined}
                className="text-muted-foreground m-1.5 text-xs leading-4"
              >
                {note}
              </p>
            )}
          </div>
        )}
      </div>
      {error && (
        <p
          ref={errorRef}
          role="alert"
          id={errorId}
          className="text-destructive text-sm leading-5 [overflow-wrap:anywhere]"
        >
          {error}
        </p>
      )}
    </div>
  )
}
