import { cn } from 'cn'
import { ArrowDown, ArrowUp, GripVertical } from 'lucide-react'
import { type DragEvent, forwardRef, useEffect, useImperativeHandle, useRef, useState } from 'react'

import type { StepInput, StepView } from '@/api/schema.gen'
import { MarkdownField } from '@/features/catalog/markdown-field'
import { Badge } from '@/ui/badge'
import { Button } from '@/ui/button'
import { Input } from '@/ui/input'
import { revealErrorInMain } from '@/ui/main-scroll'
import { SectionCard } from '@/ui/section-card'

interface DraftStep {
  key: string
  title: string
  bodyMarkdown: string
  stepNo?: number
}

interface DropTarget {
  key: string
  position: 'before' | 'after'
}

type FocusTarget =
  | { type: 'title'; errorId?: string }
  | { type: 'add'; errorId?: string }
  | { type: 'step'; key: string; errorId?: string }

export interface StepEditorHandle {
  validate: (options: { focus: boolean }) => boolean
  getSteps: () => StepInput[]
}

let nextStepKey = 0
function newStepKey() {
  nextStepKey += 1
  return `tc-step-${nextStepKey}`
}

function toDraftSteps(initialSteps: StepView[] | undefined): DraftStep[] {
  return (initialSteps ?? []).map((step) => ({
    key: newStepKey(),
    title: step.title,
    bodyMarkdown: step.bodyMarkdown,
    stepNo: step.stepNo,
  }))
}

export const StepEditor = forwardRef<StepEditorHandle, { initialSteps?: StepView[]; locked?: boolean }>(
  function StepEditor({ initialSteps, locked = false }, ref) {
    const [steps, setSteps] = useState<DraftStep[]>(() => toDraftSteps(initialSteps))
    const [selectedKey, setSelectedKey] = useState<string | null>(() => steps[0]?.key ?? null)
    const [errorKeys, setErrorKeys] = useState<Set<string>>(() => new Set())
    const [stepsError, setStepsError] = useState(false)
    const [bodyPreview, setBodyPreview] = useState(false)
    const [dropTarget, setDropTarget] = useState<DropTarget | null>(null)
    const [focusRequest, setFocusRequest] = useState<{ id: number; target: FocusTarget } | null>(null)
    const addButton = useRef<HTMLButtonElement>(null)
    const titleInput = useRef<HTMLInputElement>(null)
    const nameButtons = useRef(new Map<string, HTMLButtonElement>())
    const draggingRef = useRef<string | null>(null)
    const dragCancelled = useRef(false)
    const dropTargetRef = useRef<DropTarget | null>(null)
    const focusSequence = useRef(0)

    function requestFocus(target: FocusTarget) {
      focusSequence.current += 1
      setFocusRequest({ id: focusSequence.current, target })
    }

    useEffect(() => {
      if (!focusRequest) return
      const { target } = focusRequest
      const focusOptions = target.errorId ? { preventScroll: true } : undefined
      const field =
        target.type === 'title'
          ? titleInput.current
          : target.type === 'add'
            ? addButton.current
            : (nameButtons.current.get(target.key) ?? null)
      field?.focus(focusOptions)
      if (target.errorId) revealErrorInMain(field, document.getElementById(target.errorId))
      setFocusRequest(null)
    }, [focusRequest])

    useEffect(() => {
      function handleKeyDown(event: KeyboardEvent) {
        if (event.key !== 'Escape' || !draggingRef.current) return
        dragCancelled.current = true
        dropTargetRef.current = null
        setDropTarget(null)
      }
      window.addEventListener('keydown', handleKeyDown)
      return () => window.removeEventListener('keydown', handleKeyDown)
    }, [])

    useEffect(() => {
      if (!locked || !draggingRef.current) return
      draggingRef.current = null
      dragCancelled.current = false
      dropTargetRef.current = null
      setDropTarget(null)
    }, [locked])

    function updateStep(key: string, change: Partial<Pick<DraftStep, 'title' | 'bodyMarkdown'>>) {
      if (locked) return
      setSteps((old) => old.map((step) => (step.key === key ? { ...step, ...change } : step)))
      if (change.title?.trim()) {
        setErrorKeys((old) => {
          if (!old.has(key)) return old
          const next = new Set(old)
          next.delete(key)
          return next
        })
      }
    }

    function addStep() {
      if (locked) return
      const key = newStepKey()
      setSteps((old) => [...old, { key, title: '', bodyMarkdown: '' }])
      selectStep(key)
      setStepsError(false)
      requestFocus({ type: 'title' })
    }

    function selectStep(key: string | null) {
      if (key !== selectedKey) setBodyPreview(false)
      setSelectedKey(key)
    }

    function openStep(key: string) {
      selectStep(key)
      requestFocus({ type: 'title' })
    }

    function toggleStep(key: string) {
      if (selectedKey === key) {
        selectStep(null)
        return
      }
      openStep(key)
    }

    function moveStep(key: string, delta: number) {
      if (locked) return
      const index = steps.findIndex((step) => step.key === key)
      const target = index + delta
      if (index < 0 || target < 0 || target >= steps.length) return
      setSteps((old) => {
        const next = [...old]
        const moved = next[index]
        const replaced = next[target]
        if (!moved || !replaced) return old
        next[index] = replaced
        next[target] = moved
        return next
      })
      requestFocus({ type: 'step', key })
    }

    function removeStep(key: string) {
      if (locked) return
      if (draggingRef.current) resetDrag()
      const index = steps.findIndex((step) => step.key === key)
      if (index < 0) return
      const remaining = steps.filter((step) => step.key !== key)
      const nextFocus = remaining[index] ?? remaining[index - 1]
      setSteps(remaining)
      if (selectedKey === key) selectStep(nextFocus ? nextFocus.key : null)
      setErrorKeys((old) => {
        if (!old.has(key)) return old
        const next = new Set(old)
        next.delete(key)
        return next
      })
      requestFocus(nextFocus ? { type: 'step', key: nextFocus.key } : { type: 'add' })
    }

    function resetDrag() {
      draggingRef.current = null
      dragCancelled.current = false
      dropTargetRef.current = null
      setDropTarget(null)
    }

    function setTarget(target: DropTarget | null) {
      dropTargetRef.current = target
      setDropTarget(target)
    }

    function dropPosition(event: DragEvent<HTMLElement>): DropTarget['position'] {
      const rect = event.currentTarget.getBoundingClientRect()
      return event.clientY < rect.top + rect.height / 2 ? 'before' : 'after'
    }

    function startDrag(event: DragEvent<HTMLSpanElement>, key: string) {
      if (locked) {
        event.preventDefault()
        return
      }
      event.dataTransfer.effectAllowed = 'move'
      event.dataTransfer.setData('application/x-qarness-step', key)
      draggingRef.current = key
      dragCancelled.current = false
    }

    function dragOverRow(event: DragEvent<HTMLLIElement>, key: string) {
      if (locked) {
        event.preventDefault()
        return
      }
      const from = draggingRef.current
      if (!from) {
        event.preventDefault()
        return
      }
      if (from === key) {
        event.preventDefault()
        event.dataTransfer.dropEffect = 'move'
        if (dropTargetRef.current) setTarget(null)
        return
      }
      event.preventDefault()
      event.dataTransfer.dropEffect = 'move'
      setTarget({ key, position: dropPosition(event) })
    }

    function dropOnRow(event: DragEvent<HTMLLIElement>, key: string) {
      if (locked) {
        event.preventDefault()
        if (draggingRef.current) resetDrag()
        return
      }
      const from = draggingRef.current
      if (!from) {
        event.preventDefault()
        return
      }
      event.preventDefault()
      if (dragCancelled.current) {
        resetDrag()
        return
      }
      const target = dropTargetRef.current?.key === key ? dropTargetRef.current.position : dropPosition(event)
      resetDrag()
      if (from === key) return
      reorder(from, key, target)
    }

    function dropTargetFromList(list: HTMLOListElement, clientY: number): DropTarget | null {
      const rows = Array.from(list.children).filter(
        (element): element is HTMLLIElement => element instanceof HTMLLIElement,
      )
      for (const [index, row] of rows.entries()) {
        const key = steps[index]?.key
        if (!key) continue
        const rect = row.getBoundingClientRect()
        if (clientY < rect.top + rect.height / 2) return { key, position: 'before' }
      }
      const lastKey = steps[rows.length - 1]?.key
      return lastKey ? { key: lastKey, position: 'after' } : null
    }

    function dragOverList(event: DragEvent<HTMLOListElement>) {
      if (locked) {
        event.preventDefault()
        return
      }
      const from = draggingRef.current
      if (!from) {
        event.preventDefault()
        return
      }
      event.preventDefault()
      event.dataTransfer.dropEffect = 'move'
      if (event.target instanceof Element && event.target.closest('li')) return
      setTarget(dropTargetFromList(event.currentTarget, event.clientY))
    }

    function dropOnList(event: DragEvent<HTMLOListElement>) {
      if (locked) {
        event.preventDefault()
        if (draggingRef.current) resetDrag()
        return
      }
      const from = draggingRef.current
      if (!from) {
        event.preventDefault()
        return
      }
      event.preventDefault()
      if (dragCancelled.current) {
        resetDrag()
        return
      }
      const target = dropTargetRef.current ?? dropTargetFromList(event.currentTarget, event.clientY)
      resetDrag()
      if (!target || target.key === from) return
      reorder(from, target.key, target.position)
    }

    function reorder(fromKey: string, targetKey: string, position: DropTarget['position']) {
      if (locked) return
      setSteps((old) => {
        const fromIndex = old.findIndex((step) => step.key === fromKey)
        const targetIndex = old.findIndex((step) => step.key === targetKey)
        if (fromIndex < 0 || targetIndex < 0 || fromIndex === targetIndex) return old
        let insertIndex = position === 'before' ? targetIndex : targetIndex + 1
        if (fromIndex < insertIndex) insertIndex -= 1
        if (insertIndex === fromIndex) return old
        const next = [...old]
        const [moved] = next.splice(fromIndex, 1)
        if (!moved) return old
        next.splice(insertIndex, 0, moved)
        return next
      })
      requestFocus({ type: 'step', key: fromKey })
    }

    function clearDropIfOutside(event: DragEvent<HTMLDivElement>) {
      if (event.currentTarget.contains(event.relatedTarget as Node | null)) return
      if (dropTargetRef.current) setTarget(null)
    }

    function validate({ focus }: { focus: boolean }) {
      if (steps.length === 0) {
        setStepsError(true)
        setErrorKeys(new Set())
        if (focus) requestFocus({ type: 'add', errorId: 'tc-steps-error' })
        return false
      }
      const badKeys = steps.filter((step) => !step.title.trim()).map((step) => step.key)
      setStepsError(false)
      setErrorKeys(new Set(badKeys))
      const firstKey = badKeys[0]
      if (!firstKey) return true
      selectStep(firstKey)
      if (focus) requestFocus({ type: 'title', errorId: 'tc-step-title-error' })
      return false
    }

    function getSteps() {
      const editing = initialSteps !== undefined
      return steps.map((step) => {
        const input: StepInput = { title: step.title, bodyMarkdown: step.bodyMarkdown }
        if (editing && step.stepNo !== undefined) input.stepNo = step.stepNo
        return input
      })
    }

    useImperativeHandle(ref, () => ({ validate, getSteps }))

    const selectedIndex = steps.findIndex((step) => step.key === selectedKey)
    const selectedStep = selectedIndex >= 0 ? steps[selectedIndex] : undefined
    const selectedHasError = selectedStep !== undefined && errorKeys.has(selectedStep.key)

    return (
      <>
        <SectionCard>
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-sm leading-5 font-semibold">단계 {steps.length}</h2>
            <Button
              ref={addButton}
              variant="outline"
              type="button"
              aria-disabled={locked || undefined}
              onClick={addStep}
            >
              + 단계 추가
            </Button>
          </div>
          {steps.length === 0 ? (
            stepsError && (
              <p id="tc-steps-error" role="alert">
                단계를 하나 이상 추가하세요
              </p>
            )
          ) : (
            <>
              <div className="@container min-w-0" onDragLeave={clearDropIfOutside}>
                <ol
                  className="flex min-w-0 flex-col gap-2"
                  onDragEnter={dragOverList}
                  onDragOver={dragOverList}
                  onDrop={dropOnList}
                >
                  {steps.map((step, index) => {
                    const selected = selectedKey === step.key
                    const saved = initialSteps?.[index]
                    const changed =
                      initialSteps !== undefined &&
                      (saved?.title !== step.title ||
                        saved?.bodyMarkdown !== step.bodyMarkdown ||
                        saved?.stepNo !== step.stepNo)
                    const hasError = errorKeys.has(step.key)
                    const describedBy =
                      [
                        changed ? `${step.key}-saved` : null,
                        hasError ? `${step.key}-error` : null,
                        selected ? `${step.key}-editing` : null,
                      ]
                        .filter(Boolean)
                        .join(' ') || undefined
                    const dropping = dropTarget?.key === step.key ? dropTarget.position : undefined
                    return (
                      <li
                        key={step.key}
                        className={cn(
                          'relative flex min-h-12 min-w-0 flex-wrap items-center gap-1 rounded-[10px] border p-[5px_6px]',
                          selected ? 'border-ring bg-muted' : 'border-border bg-card',
                        )}
                        onDragEnter={(event) => dragOverRow(event, step.key)}
                        onDragOver={(event) => dragOverRow(event, step.key)}
                        onDrop={(event) => dropOnRow(event, step.key)}
                      >
                        {dropping === 'before' && (
                          <div
                            aria-hidden="true"
                            className="bg-ring pointer-events-none absolute -top-[5px] right-0 left-0 h-0.5 rounded-full"
                          />
                        )}
                        <span
                          aria-hidden="true"
                          draggable={!locked}
                          className="text-foreground flex shrink-0 cursor-grab items-center select-none active:cursor-grabbing"
                          onDragStart={(event) => startDrag(event, step.key)}
                          onDragEnd={resetDrag}
                        >
                          <GripVertical className="size-4" />
                        </span>
                        <Badge variant="outline">S{index + 1}</Badge>
                        <Button
                          ref={(element) => {
                            if (element) nameButtons.current.set(step.key, element)
                            else nameButtons.current.delete(step.key)
                          }}
                          variant="ghost"
                          type="button"
                          aria-expanded={selected}
                          aria-describedby={describedBy}
                          className="aria-expanded:hover:bg-muted h-auto min-h-8 min-w-0 flex-1 basis-0 justify-start px-2.5 py-1 text-left [overflow-wrap:anywhere] whitespace-normal aria-expanded:bg-transparent"
                          onClick={() => toggleStep(step.key)}
                        >
                          {step.title.trim() ? step.title : '제목 없음'}
                        </Button>
                        {(changed || hasError) && (
                          <span className="flex shrink-0 items-center gap-1">
                            {changed && (
                              <Badge id={`${step.key}-saved`} variant="warning">
                                미저장
                              </Badge>
                            )}
                            {hasError && (
                              <Badge id={`${step.key}-error`} variant="danger">
                                오류
                              </Badge>
                            )}
                          </span>
                        )}
                        <div className="flex shrink-0 flex-wrap items-center gap-1 @max-[448px]:basis-full @max-[448px]:justify-end">
                          <Button
                            variant="ghost"
                            size="icon"
                            type="button"
                            aria-label={`S${index + 1} 위로`}
                            aria-disabled={locked || index === 0 || undefined}
                            className={index === 0 ? 'aria-disabled:opacity-50' : undefined}
                            onClick={() => moveStep(step.key, -1)}
                          >
                            <ArrowUp aria-hidden="true" />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            type="button"
                            aria-label={`S${index + 1} 아래로`}
                            aria-disabled={locked || index === steps.length - 1 || undefined}
                            className={index === steps.length - 1 ? 'aria-disabled:opacity-50' : undefined}
                            onClick={() => moveStep(step.key, 1)}
                          >
                            <ArrowDown aria-hidden="true" />
                          </Button>
                          <Button
                            variant="ghost"
                            type="button"
                            aria-label={`S${index + 1} 삭제`}
                            aria-disabled={locked || undefined}
                            onClick={() => removeStep(step.key)}
                          >
                            삭제
                          </Button>
                          {selected ? (
                            <span id={`${step.key}-editing`} className="text-muted-foreground text-xs leading-4">
                              편집 중
                            </span>
                          ) : (
                            <Button
                              variant="outline"
                              size="sm"
                              type="button"
                              aria-label={`S${index + 1} 펼치기`}
                              onClick={() => openStep(step.key)}
                            >
                              펼치기
                            </Button>
                          )}
                        </div>
                        {dropping === 'after' && (
                          <div
                            aria-hidden="true"
                            className="bg-ring pointer-events-none absolute right-0 -bottom-[5px] left-0 h-0.5 rounded-full"
                          />
                        )}
                      </li>
                    )
                  })}
                </ol>
              </div>
              <div>
                <Button variant="outline" type="button" aria-disabled={locked || undefined} onClick={addStep}>
                  + 맨 아래에 단계 추가
                </Button>
              </div>
            </>
          )}
        </SectionCard>
        {selectedStep && (
          <SectionCard>
            <h2 className="text-sm leading-5 font-semibold">S{selectedIndex + 1} 편집</h2>
            <div className="flex min-w-0 flex-col gap-2">
              <label htmlFor="tc-step-title" className="text-sm leading-5 font-medium">
                제목
              </label>
              <Input
                id="tc-step-title"
                ref={titleInput}
                maxLength={100}
                readOnly={locked}
                value={selectedStep.title}
                onChange={(event) => updateStep(selectedStep.key, { title: event.target.value })}
                aria-invalid={selectedHasError ? true : undefined}
                aria-describedby={selectedHasError ? 'tc-step-title-error' : undefined}
              />
              {selectedHasError && (
                <p id="tc-step-title-error" className="text-danger-foreground text-xs leading-4 font-normal">
                  S{selectedIndex + 1} 제목을 입력하세요.
                </p>
              )}
            </div>
            <MarkdownField
              key={selectedStep.key}
              id="tc-step-body"
              label={`S${selectedIndex + 1} 본문`}
              maxLength={60000}
              readOnly={locked}
              value={selectedStep.bodyMarkdown}
              onChange={(bodyMarkdown) => updateStep(selectedStep.key, { bodyMarkdown })}
              preview={bodyPreview}
              onPreviewChange={setBodyPreview}
              minHeightClassName="min-h-[130px]"
            />
          </SectionCard>
        )}
      </>
    )
  },
)
