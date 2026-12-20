import { type QueryKey, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { cn } from 'cn'
import type { ComponentProps, FormEvent, ReactNode, Ref } from 'react'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'

import { AccountError } from '@/api/accounts'
import { catalogDetailQueryKey, catalogError } from '@/api/catalog'
import type { ProjectView } from '@/api/schema.gen'
import { Alert, AlertDescription, AlertTitle } from '@/ui/alert'
import { Button } from '@/ui/button'
import { formatShortDateTime } from '@/ui/date-time'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/ui/dialog'

import type { CatalogKind } from './catalog-notice'

export interface CatalogSavedDetail {
  savedByEmail: string
  savedAt: string
  revision: number
}

export interface CatalogConflict<TDetail extends CatalogSavedDetail = CatalogSavedDetail> {
  baseRevision: number
  current?: TDetail
  status: 'reading' | 'ready' | 'error'
  error?: unknown
  focusToken: number
}

const CONFLICT_ID = 'catalog-conflict'
const conflictButtonClass = 'aria-disabled:opacity-50'

function conflictRefusal(error: unknown) {
  return error instanceof AccountError && (error.code === 'FORBIDDEN' || error.code === 'NOT_FOUND')
}

function revealInMain(element: HTMLElement | null) {
  if (!element) return
  const scroller = element.closest<HTMLElement>('[data-scroll-restoration-id="main"]')
  if (!scroller) {
    element.scrollIntoView({ block: 'nearest' })
    return
  }
  const bounds = scroller.getBoundingClientRect()
  const rect = element.getBoundingClientRect()
  if (rect.top < bounds.top) scroller.scrollTop -= bounds.top - rect.top
  else if (rect.bottom > bounds.bottom) scroller.scrollTop += rect.bottom - bounds.bottom
}

function CatalogConflictNotice<TDetail extends CatalogSavedDetail>({
  kind,
  conflict,
  pending,
  saveDisabled,
  compareButton,
  onCompare,
  onOverwrite,
  onRetry,
  onDiscard,
}: {
  kind: CatalogKind
  conflict: CatalogConflict<TDetail>
  pending: boolean
  saveDisabled: boolean
  compareButton: Ref<HTMLButtonElement>
  onCompare: () => void
  onOverwrite: () => void
  onRetry: () => void
  onDiscard: () => void
}) {
  const box = useRef<HTMLDivElement>(null)
  const overwriteButton = useRef<HTMLButtonElement>(null)
  const overwritePress = useRef<{ allowed: boolean; revision: number | undefined } | null>(null)
  const retryFocused = useRef(false)
  useEffect(() => {
    box.current?.focus()
  }, [conflict.focusToken])
  useEffect(() => {
    function handlePointerEnd(event: PointerEvent) {
      const target = event.target
      const inside = target instanceof Node && Boolean(overwriteButton.current?.contains(target))
      if (event.type === 'pointercancel' || !inside) overwritePress.current = null
    }
    function handleWindowBlur() {
      overwritePress.current = null
    }
    window.addEventListener('pointerup', handlePointerEnd, true)
    window.addEventListener('pointercancel', handlePointerEnd, true)
    window.addEventListener('blur', handleWindowBlur)
    return () => {
      window.removeEventListener('pointerup', handlePointerEnd, true)
      window.removeEventListener('pointercancel', handlePointerEnd, true)
      window.removeEventListener('blur', handleWindowBlur)
    }
  }, [])
  const current = conflict.current
  const body = current
    ? `${current.savedByEmail} 님이 ${formatShortDateTime(current.savedAt)}에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
    : '다른 저장이 먼저 반영되었습니다. 입력한 내용은 그대로 남아 있습니다.'
  const failed = conflict.error !== undefined && conflict.error !== null
  const refusal = failed && conflictRefusal(conflict.error)
  const failureText = failed ? (refusal ? catalogError(conflict.error) : '최신 저장 버전을 불러오지 못했습니다.') : null
  const ready = conflict.status === 'ready' && current !== undefined
  const reading = conflict.status === 'reading'
  const compareDisabled = pending || !ready
  const overwriteDisabled = pending || saveDisabled || !ready
  const retryDisabled = pending || reading || !failed || refusal
  const discardDisabled = pending
  useEffect(() => {
    if (!retryFocused.current) return
    if (failed && !refusal) return
    retryFocused.current = false
    if (refusal) box.current?.focus()
  }, [failed, refusal])

  return (
    <>
      <Alert
        ref={box}
        id={CONFLICT_ID}
        tabIndex={-1}
        aria-labelledby={`${CONFLICT_ID}-title`}
        aria-describedby={`${CONFLICT_ID}-body`}
      >
        <AlertTitle id={`${CONFLICT_ID}-title`} className="text-base leading-6 font-semibold">
          {kind === 'tc' ? '편집하는 동안 이 TC가 바뀌었습니다' : '편집하는 동안 이 Tool이 바뀌었습니다'}
        </AlertTitle>
        <AlertDescription id={`${CONFLICT_ID}-body`} className="[overflow-wrap:anywhere]">
          {body}
        </AlertDescription>
        {failureText && <p className="[overflow-wrap:anywhere]">{failureText}</p>}
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          {failed ? (
            !refusal && (
              <Button
                variant="outline"
                type="button"
                aria-disabled={retryDisabled || undefined}
                className={conflictButtonClass}
                onFocus={() => {
                  retryFocused.current = true
                }}
                onBlur={() => {
                  retryFocused.current = false
                }}
                onClick={(event) => {
                  if (retryDisabled) {
                    event.preventDefault()
                    return
                  }
                  onRetry()
                }}
              >
                다시 시도
              </Button>
            )
          ) : (
            <Button
              ref={compareButton}
              variant="outline"
              type="button"
              aria-disabled={compareDisabled || undefined}
              className={conflictButtonClass}
              onClick={(event) => {
                if (compareDisabled) {
                  event.preventDefault()
                  return
                }
                onCompare()
              }}
            >
              바뀐 내용 보기
            </Button>
          )}
          <Button
            ref={overwriteButton}
            variant="ghost"
            type="button"
            aria-disabled={overwriteDisabled || undefined}
            className={cn(
              conflictButtonClass,
              'bg-[#e7000b]/10 text-[#e7000b] hover:bg-[#e7000b]/15 hover:text-[#e7000b]',
            )}
            onPointerDown={() => {
              overwritePress.current = { allowed: !overwriteDisabled, revision: current?.revision }
            }}
            onPointerCancel={() => {
              overwritePress.current = null
            }}
            onKeyDown={(event) => {
              if (event.key !== 'Enter' && event.key !== ' ') return
              if (event.repeat) {
                if (event.key === 'Enter' || !overwritePress.current) {
                  overwritePress.current = { allowed: false, revision: current?.revision }
                }
                return
              }
              overwritePress.current = { allowed: !overwriteDisabled, revision: current?.revision }
            }}
            onKeyUp={(event) => {
              if (event.key === 'Enter' && overwritePress.current) overwritePress.current = null
            }}
            onBlur={() => {
              overwritePress.current = null
            }}
            onClick={(event) => {
              const pressed = overwritePress.current
              overwritePress.current = null
              if (event.detail > 1) return
              if (overwriteDisabled) return
              if (pressed && (!pressed.allowed || pressed.revision !== current?.revision)) return
              onOverwrite()
            }}
          >
            내 수정으로 덮어쓰기
          </Button>
          <Button
            variant="ghost"
            type="button"
            aria-disabled={discardDisabled || undefined}
            className={conflictButtonClass}
            onClick={(event) => {
              if (discardDisabled) {
                event.preventDefault()
                return
              }
              onDiscard()
            }}
          >
            내 수정 버리기
          </Button>
        </div>
      </Alert>
      <p className="text-muted-foreground text-xs leading-4">저장 버전 충돌을 해결하세요.</p>
    </>
  )
}

export function CatalogEditHeading({ title, actions }: { title: string; actions?: ReactNode }) {
  return (
    <header className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="min-w-0 flex-1 basis-[12rem] [overflow-wrap:anywhere]">{title}</h1>
      {actions && <div className="ml-auto flex shrink-0 items-center gap-2">{actions}</div>}
    </header>
  )
}

export function CatalogCard({ children, className, ...props }: ComponentProps<'section'>) {
  return (
    <section className={cn('bg-card flex min-w-0 flex-col gap-4 rounded-[14px] border p-[15px]', className)} {...props}>
      {children}
    </section>
  )
}

export function BaseRevision({ revision }: { revision: number }) {
  return <p className="text-muted-foreground text-xs leading-4">기준 rev.{revision}</p>
}

export function CatalogForm<TDetail extends CatalogSavedDetail = CatalogSavedDetail>({
  title,
  kind,
  userId,
  project,
  itemId,
  creating,
  baseRevision,
  loadLatest,
  compare,
  save,
  refresh,
  validate,
  noValidate,
  saveDisabled = false,
  loadError,
  onError,
  children,
}: {
  title: string
  kind: CatalogKind
  userId: string
  project: ProjectView
  itemId?: string
  creating: boolean
  baseRevision?: number
  loadLatest?: (signal: AbortSignal) => Promise<TDetail>
  compare?: (latest: TDetail) => ReactNode
  save: (form: FormData, latest?: TDetail) => Promise<unknown>
  refresh: QueryKey[]
  validate?: () => boolean
  noValidate?: boolean
  saveDisabled?: boolean
  loadError?: unknown
  onError?: (error: unknown) => boolean
  children: ReactNode | ((saving: boolean) => ReactNode)
}) {
  const client = useQueryClient()
  const navigate = useNavigate()
  const formRef = useRef<HTMLFormElement>(null)
  const compareButton = useRef<HTMLButtonElement>(null)
  const [pending, setPending] = useState(false)
  const [actionError, setActionError] = useState<unknown>(null)
  const [failureCount, setFailureCount] = useState(0)
  const [conflict, setConflict] = useState<CatalogConflict<TDetail> | null>(null)
  const [compareOpen, setCompareOpen] = useState(false)
  const failureNotice = useRef<HTMLParagraphElement>(null)
  const submitting = useRef(false)
  const mounted = useRef(true)
  const conflictRequest = useRef<AbortController | null>(null)
  const readingConflict = useRef(false)
  const conflictFocus = useRef(0)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])
  useEffect(
    () => () => {
      conflictRequest.current?.abort()
    },
    [],
  )

  useLayoutEffect(() => {
    if (failureCount === 0) return
    revealInMain(failureNotice.current)
  }, [failureCount])

  const invalidate = () => Promise.all(refresh.map((queryKey) => client.invalidateQueries({ queryKey })))

  function goToList() {
    const to = kind === 'tc' ? '/tcs' : '/tools'
    void navigate({ to, search: { project: project.key } })
  }

  function readConflict(mode: 'start' | 'retry') {
    if (!loadLatest || baseRevision === undefined) return
    conflictRequest.current?.abort()
    const controller = new AbortController()
    conflictRequest.current = controller
    readingConflict.current = true
    if (mode === 'start') {
      conflictFocus.current += 1
      setCompareOpen(false)
      setConflict({
        baseRevision,
        status: 'reading',
        focusToken: conflictFocus.current,
      })
    } else {
      setConflict((old) => (old ? { ...old, status: 'reading' } : old))
    }
    void loadLatest(controller.signal)
      .then((current) => {
        if (controller.signal.aborted || conflictRequest.current !== controller) return
        readingConflict.current = false
        setConflict((old) => (old ? { ...old, current, status: 'ready', error: undefined } : old))
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || conflictRequest.current !== controller) return
        readingConflict.current = false
        setConflict((old) => (old ? { ...old, status: 'error', error } : old))
      })
  }

  function beginConflict() {
    if (!loadLatest || baseRevision === undefined) return false
    readConflict('start')
    return true
  }

  function retryConflict() {
    if (readingConflict.current || !conflict) return
    readConflict('retry')
  }

  function handleSaveFailure(error: unknown) {
    const stale = error instanceof AccountError && error.code === 'STALE_REVISION'
    if (stale) void invalidate()
    if (!mounted.current) return
    const handled = stale ? beginConflict() : (onError?.(error) ?? false)
    if (!handled) {
      setActionError(error)
      setFailureCount((count) => count + 1)
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting.current || pending || saveDisabled || conflict) return
    setActionError(null)
    if (validate && !validate()) return
    const form = new FormData(event.currentTarget)
    submitting.current = true
    setPending(true)
    try {
      await save(form)
      await invalidate()
      if (mounted.current) goToList()
    } catch (error) {
      handleSaveFailure(error)
    } finally {
      submitting.current = false
      if (mounted.current) setPending(false)
    }
  }

  async function overwrite() {
    if (!conflict?.current || conflict.status !== 'ready') return
    if (submitting.current || pending || saveDisabled) return
    const formElement = formRef.current
    if (!formElement) return
    setActionError(null)
    if (validate && !validate()) return
    const latest = conflict.current
    const form = new FormData(formElement)
    submitting.current = true
    setPending(true)
    try {
      await save(form, latest)
      await invalidate()
      if (mounted.current) goToList()
    } catch (error) {
      handleSaveFailure(error)
    } finally {
      submitting.current = false
      if (mounted.current) setPending(false)
    }
  }

  function discard() {
    if (!itemId) return
    const detailKey = catalogDetailQueryKey(userId, project.id, kind, itemId)
    if (conflict?.current) client.setQueryData(detailKey, conflict.current)
    else client.removeQueries({ queryKey: detailKey, exact: true })
    if (kind === 'tc') {
      void navigate({ to: '/tcs/$caseId', params: { caseId: itemId }, search: { project: project.key } })
    } else {
      void navigate({ to: '/tools/$toolId', params: { toolId: itemId }, search: { project: project.key } })
    }
  }

  const error = actionError ?? loadError
  const blocked = pending || saveDisabled || !!conflict

  return (
    <>
      <form
        ref={formRef}
        noValidate={noValidate}
        className="flex min-w-0 flex-1 flex-col gap-4"
        onSubmit={(event) => void submit(event)}
      >
        <CatalogEditHeading
          title={title}
          actions={
            <>
              <span
                aria-hidden="true"
                className={cn(
                  'text-muted-foreground hidden items-center gap-0.5 text-xs leading-4 whitespace-nowrap sm:flex',
                  blocked && 'invisible',
                )}
              >
                <span>Ctrl</span>
                <span>/</span>
                <span>⌘</span>
                <span>+</span>
                <span>Enter</span>
              </span>
              <Button variant="outline" type="button" onClick={goToList}>
                취소
              </Button>
              <Button
                type="submit"
                aria-keyshortcuts="Control+Enter Meta+Enter"
                aria-disabled={blocked || undefined}
                aria-describedby={conflict ? CONFLICT_ID : undefined}
                className={blocked ? 'opacity-50' : undefined}
                onClick={(event) => {
                  if (blocked) event.preventDefault()
                }}
              >
                {creating ? '만들기' : '저장'}
              </Button>
            </>
          }
        />
        {conflict && (
          <CatalogConflictNotice
            kind={kind}
            conflict={conflict}
            pending={pending}
            saveDisabled={saveDisabled}
            compareButton={compareButton}
            onCompare={() => setCompareOpen(true)}
            onOverwrite={() => void overwrite()}
            onRetry={retryConflict}
            onDiscard={discard}
          />
        )}
        {!!error && (
          <p ref={failureNotice} role="alert">
            {catalogError(error)}
          </p>
        )}
        {typeof children === 'function' ? children(pending) : children}
      </form>
      <Dialog
        open={compareOpen && !!conflict?.current}
        onOpenChange={(open) => {
          if (!pending) setCompareOpen(open)
        }}
      >
        {conflict?.current && compare && (
          <DialogContent
            className="max-w-[min(56rem,calc(100vw_-_2rem))]"
            onCloseAutoFocus={(event) => {
              event.preventDefault()
              compareButton.current?.focus()
            }}
          >
            <DialogHeader>
              <DialogTitle>바뀐 내용 보기</DialogTitle>
              <DialogDescription>
                기준 저장 버전 rev.{conflict.baseRevision} ↔ 현재 저장 버전 rev.{conflict.current.revision}
              </DialogDescription>
            </DialogHeader>
            <DialogBody>{compare(conflict.current)}</DialogBody>
            <DialogFooter>
              <DialogClose asChild>
                <Button variant="outline" type="button">
                  닫기
                </Button>
              </DialogClose>
            </DialogFooter>
          </DialogContent>
        )}
      </Dialog>
    </>
  )
}
