import { useEffect, useRef, useState } from 'react'

import { categoryLabel } from '@/domain/category'

import { categoryError, cleanCategory } from './category-input'
import { SaveShortcutInput } from './markdown-field'
import { composing, revealOption } from './picker'

function key(value: string) {
  // 문맥에 따른 시그마 변환을 피하고 대문자 변환 시 여러 글자로 풀리는 문자도 비교한다.
  return Array.from(value, (letter) => (letter === 'ı' ? letter : letter.toLowerCase().toUpperCase().toLowerCase()))
    .join('')
    .normalize('NFC')
}

function suggestions(names: string[], query: string, composing: boolean) {
  const name = cleanCategory(query)
  const search = (value: string) => key(value).normalize('NFKD')
  const needle = search(name)
  const rank = (value: string) => (key(value) === key(name) ? 0 : search(value).startsWith(needle) ? 1 : 2)
  const options = names
    .filter((value) => search(value).includes(needle))
    .sort((a, b) => rank(a) - rank(b))
    .map((value) => ({ value, label: categoryLabel(value) }))
  if (name && !composing && !categoryError(name) && !names.some((value) => key(value) === key(name)))
    options.push({ value: name, label: `새 분류 · ${categoryLabel(name)}` })
  return options
}

export function CategoryPicker({
  names,
  value,
  onChange,
  readOnly,
}: {
  names: string[]
  value: string
  onChange: (value: string) => void
  readOnly: boolean
}) {
  const [query, setQuery] = useState<string | null>(null)
  const [ime, setIme] = useState(false)
  // 마우스를 누르고 떼는 사이에 조합이 끝나거나 목록이 갱신돼도 누른 행을 유지한다.
  const [pressed, setPressed] = useState<ReturnType<typeof suggestions> | null>(null)
  const [active, setActive] = useState(-1)
  const input = useRef<HTMLInputElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const chosen = useRef<string | null>(null)
  const error = categoryError(value)
  const options = readOnly || query === null ? [] : (pressed ?? suggestions(names, query, ime))
  const open = options.length > 0
  useEffect(() => {
    if (!pressed) return
    function releaseOutside(event: PointerEvent) {
      if (!list.current?.contains(event.target as Node)) setPressed(null)
    }
    document.addEventListener('pointerup', releaseOutside, { once: true })
    return () => document.removeEventListener('pointerup', releaseOutside)
  }, [pressed])
  const activeId = options[active] ? `category-${active}` : undefined
  useEffect(() => revealOption(list.current, activeId), [activeId])
  function show(next: string | null) {
    if (next === null) setPressed(null)
    setQuery(next)
    setActive(-1)
  }
  function resume() {
    setPressed(null)
    chosen.current = null
  }
  function choose(next: string) {
    // 조합 종료 뒤 늦게 도착하는 입력보다 사용자가 선택한 후보를 우선한다.
    chosen.current = next
    if (ime) {
      setIme(false)
      input.current?.blur()
      input.current?.focus({ preventScroll: true })
    }
    onChange(next)
    show(null)
  }
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <label htmlFor="tc-category" className="text-sm leading-5 font-medium">
        분류 (선택)
      </label>
      <div className="relative">
        <SaveShortcutInput
          id="tc-category"
          name="category"
          ref={input}
          role="combobox"
          autoComplete="off"
          aria-autocomplete="list"
          aria-controls={open ? 'category-options' : undefined}
          aria-expanded={open}
          aria-activedescendant={activeId}
          aria-invalid={!!error}
          aria-describedby={error ? 'category-error' : readOnly ? undefined : 'category-help'}
          readOnly={readOnly}
          value={value}
          onClick={() => {
            if (!open) show('')
          }}
          onPointerDown={resume}
          onCut={resume}
          onPaste={resume}
          onDrop={resume}
          onBlur={() => {
            setIme(false)
            show(null)
          }}
          onCompositionStart={() => {
            resume()
            setIme(true)
            show(value)
          }}
          onCompositionEnd={(e) => {
            setIme(false)
            if (chosen.current !== null) e.currentTarget.value = chosen.current
            else if (document.activeElement === e.currentTarget) show(e.currentTarget.value)
          }}
          onChange={(e) => {
            if (chosen.current !== null) {
              e.currentTarget.value = chosen.current
              return
            }
            onChange(e.currentTarget.value)
            if (document.activeElement === e.currentTarget) show(e.currentTarget.value)
          }}
          onKeyDown={(e) => {
            if (readOnly) return
            if (ime || composing(e)) {
              if (e.key === 'Enter') {
                e.stopPropagation()
                if (!composing(e)) e.preventDefault()
              }
              return
            }
            if (e.key.length === 1 || e.key === 'Delete' || e.key === 'Backspace') resume()
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
              e.preventDefault()
              const count = open ? options.length : names.length
              if (!open) show('')
              setActive(
                e.key === 'ArrowDown'
                  ? Math.min(count - 1, active + 1)
                  : active < 0
                    ? count - 1
                    : Math.max(0, active - 1),
              )
            } else if (e.key === 'Enter') {
              show(null)
              if (e.ctrlKey || e.metaKey) return
              e.preventDefault()
              const option = options[active]
              if (option && !e.shiftKey && !e.altKey) choose(option.value)
            } else if (e.key === 'Escape' && open) {
              e.preventDefault()
              e.stopPropagation()
              show(null)
            }
          }}
        />
        {open && (
          <div
            id="category-options"
            ref={list}
            role="listbox"
            aria-label="분류 후보"
            className="bg-popover text-popover-foreground absolute top-full z-20 mt-1 max-h-60 w-full [scrollbar-gutter:stable] overflow-y-auto rounded-lg border p-1 shadow-md"
            onPointerDown={(e) => {
              e.preventDefault()
              if (e.button === 0) setPressed(options)
            }}
            onPointerCancel={() => setPressed(null)}
            onClick={() => setPressed(null)}
          >
            {options.map(({ value: option, label }, i) => (
              <div
                role="option"
                id={`category-${i}`}
                key={option}
                aria-selected={active === i}
                className="hover:bg-accent aria-selected:bg-accent cursor-pointer rounded-md px-2 py-1.5 text-sm [overflow-wrap:anywhere]"
                onClick={() => choose(option)}
              >
                {label}
              </div>
            ))}
          </div>
        )}
      </div>
      {error ? (
        <p role="alert" id="category-error" className="text-destructive text-sm">
          {error}
        </p>
      ) : (
        !readOnly && (
          <p id="category-help" className="text-muted-foreground text-xs">
            비워 두면 분류 없이 저장됩니다.
          </p>
        )
      )}
    </div>
  )
}
