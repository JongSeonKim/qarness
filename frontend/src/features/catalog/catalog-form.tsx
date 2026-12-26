import { type QueryKey, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { cn } from 'cn'
import type { FormEvent, ReactNode, Ref } from 'react'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'

import { AccountError } from '@/api/accounts'
import { catalogDetailQueryKey, catalogError } from '@/api/catalog'
import type { ProjectView } from '@/api/schema.gen'
import { confirmSession, useEnvironment, useServerConnection } from '@/domain/environment-context'
import { LeaveGuard } from '@/domain/leave-guard'
import { offlineButton } from '@/domain/offline-button'
import { useUnsent } from '@/domain/unsent'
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
import { lockedButtonClass } from '@/ui/form'
import { revealInMain } from '@/ui/main-scroll'
import { useSaveShortcut } from '@/ui/save-shortcut'
import { StickyFormHeader } from '@/ui/sticky-form-header'

import type { CatalogKind } from './catalog-notice'
import { isCatalogAccessDenied } from './catalog-refusal'
import { revisionSearch, toolListSearch } from './revision-search'

interface CatalogSavedDetail {
  savedByEmail: string
  savedAt: string
  revision: number
}

interface CatalogConflict<TDetail extends CatalogSavedDetail = CatalogSavedDetail> {
  baseRevision: number
  current?: TDetail
  status: 'reading' | 'ready' | 'error'
  error?: unknown
  focusToken: number
}

const CONFLICT_ID = 'catalog-conflict'

function useOverwritePress({
  active,
  allowed,
  revision,
}: {
  active: boolean
  allowed: boolean
  revision: number | undefined
}) {
  const pointers = useRef(new Map<number, number | null>())
  const lastPointer = useRef<number | null | undefined>(undefined)
  const space = useRef<number | null | undefined>(undefined)
  const enter = useRef<number | null | undefined>(undefined)
  const spaceSequence = useRef(0)
  useEffect(() => {
    if (!active) return
    const pressedValue = () => (allowed && revision !== undefined ? revision : null)
    function handlePointerDown(event: PointerEvent) {
      lastPointer.current = pressedValue()
      pointers.current.set(event.pointerId, lastPointer.current)
    }
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key !== ' ' && event.key !== 'Enter') return
      const isSpace = event.key === ' '
      if (event.repeat) {
        if (isSpace) {
          if (space.current === undefined) {
            spaceSequence.current += 1
            space.current = null
          }
        } else {
          enter.current = null
        }
        return
      }
      if (isSpace) {
        spaceSequence.current += 1
        space.current = pressedValue()
      } else {
        enter.current = pressedValue()
      }
    }
    function handleKeyUp(event: KeyboardEvent) {
      if (event.key === 'Enter') {
        enter.current = undefined
        return
      }
      if (event.key !== ' ') return
      const sequence = spaceSequence.current
      window.setTimeout(() => {
        if (spaceSequence.current === sequence) space.current = undefined
      }, 0)
    }
    function handleWindowFocus() {
      spaceSequence.current += 1
      space.current = undefined
      enter.current = undefined
    }
    window.addEventListener('pointerdown', handlePointerDown, true)
    window.addEventListener('keydown', handleKeyDown, true)
    window.addEventListener('keyup', handleKeyUp, true)
    window.addEventListener('focus', handleWindowFocus)
    return () => {
      window.removeEventListener('pointerdown', handlePointerDown, true)
      window.removeEventListener('keydown', handleKeyDown, true)
      window.removeEventListener('keyup', handleKeyUp, true)
      window.removeEventListener('focus', handleWindowFocus)
    }
  }, [active, allowed, revision])
  return function allowOverwriteClick({ detail, pointerId }: { detail: number; pointerId?: number }) {
    if (!active || !allowed || revision === undefined) return false
    if (detail > 1) return false
    if (detail === 1) {
      const pressed = pointerId === undefined ? lastPointer.current : pointers.current.get(pointerId)
      return pressed === undefined || pressed === revision
    }
    if (space.current !== undefined && space.current !== revision) return false
    if (enter.current !== undefined && enter.current !== revision) return false
    return true
  }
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
  const { writeBlocked } = useServerConnection()
  const box = useRef<HTMLDivElement>(null)
  const retryFocused = useRef(false)
  useEffect(() => {
    box.current?.focus()
  }, [conflict.focusToken])
  const current = conflict.current
  const body = current
    ? `${current.savedByEmail} 님이 ${formatShortDateTime(current.savedAt)}에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
    : '다른 저장이 먼저 반영되었습니다. 입력한 내용은 그대로 남아 있습니다.'
  const failed = conflict.error !== undefined && conflict.error !== null
  const refusal = failed && isCatalogAccessDenied(conflict.error)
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
  const allowOverwriteClick = useOverwritePress({
    active: true,
    allowed: !overwriteDisabled,
    revision: current?.revision,
  })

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
                className={lockedButtonClass}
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
              className={lockedButtonClass}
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
            variant="ghost"
            type="button"
            aria-disabled={overwriteDisabled || undefined}
            className={cn(
              lockedButtonClass,
              'bg-[#e7000b]/10 text-[#e7000b] hover:bg-[#e7000b]/15 hover:text-[#e7000b]',
            )}
            onClick={(event) => {
              if (allowOverwriteClick(event.nativeEvent)) onOverwrite()
            }}
            {...(writeBlocked && !overwriteDisabled
              ? offlineButton('ghost', undefined, 'bg-[#e7000b]/10 text-[#e7000b] aria-disabled:hover:bg-[#e7000b]/10')
              : undefined)}
          >
            내 수정으로 덮어쓰기
          </Button>
          <Button
            variant="ghost"
            type="button"
            aria-disabled={discardDisabled || undefined}
            className={lockedButtonClass}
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

export function CatalogEditHeading({
  title,
  actions,
  sticky = false,
}: {
  title: string
  actions?: ReactNode
  sticky?: boolean
}) {
  if (sticky)
    return (
      <StickyFormHeader className="flex flex-nowrap items-center gap-2 py-2">
        <h1 className="min-w-0 flex-1 truncate" title={title}>
          {title}
        </h1>
        {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
      </StickyFormHeader>
    )
  return (
    <header className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="min-w-0 flex-1 basis-[12rem] [overflow-wrap:anywhere]">{title}</h1>
      {actions && <div className="ml-auto flex shrink-0 items-center gap-2">{actions}</div>}
    </header>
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
  onSaved,
  notice,
  saveDescription,
  refresh,
  validate,
  noValidate,
  saveDisabled = false,
  loadError,
  onError,
  withheld = false,
  dirty,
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
  save: (form: FormData, latest?: TDetail) => Promise<TDetail>
  onSaved?: (detail: TDetail) => boolean
  notice?: ReactNode
  saveDescription?: string
  refresh: QueryKey[]
  validate?: () => boolean
  noValidate?: boolean
  saveDisabled?: boolean
  loadError?: unknown
  onError?: (error: unknown) => boolean
  /** 폼을 감춘 동안에는 화면 위에 따로 뜬 비교 창도 닫는다. */
  withheld?: boolean
  /** 입력이 폼을 연 시점과 다르다. */
  dirty: boolean
  children: ReactNode | ((saving: boolean) => ReactNode)
}) {
  const client = useQueryClient()
  const navigate = useNavigate()
  const { reloadSession } = useEnvironment()
  const { writeBlocked, blockWrite } = useServerConnection()
  const unsent = useUnsent(userId)
  const formRef = useRef<HTMLFormElement>(null)
  const compareButton = useRef<HTMLButtonElement>(null)
  const [pending, setPending] = useState(false)
  const [saved, setSaved] = useState(false)
  const [actionError, setActionError] = useState<unknown>(null)
  const [failureCount, setFailureCount] = useState(0)
  const [conflict, setConflict] = useState<CatalogConflict<TDetail> | null>(null)
  const [compareOpen, setCompareOpen] = useState(false)
  const compareClosedForLeave = useRef(false)
  if (withheld && compareOpen) setCompareOpen(false)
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

  /** 저장한 뒤의 이동은 `ignoreBlocker`로 확인 창 없이 보낸다. */
  function goToList(ignoreBlocker = false) {
    const state = { catalogFocus: itemId }
    if (kind === 'tc')
      void navigate({
        to: '/tcs',
        search: (prev) => ({ ...revisionSearch(prev), project: project.key }),
        state,
        ignoreBlocker,
      })
    else
      void navigate({
        to: '/tools',
        search: (prev) => ({ ...toolListSearch(prev), project: project.key }),
        state,
        ignoreBlocker,
      })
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

  async function handleSaveFailure(error: unknown) {
    const stale = error instanceof AccountError && error.code === 'STALE_REVISION'
    if (stale) void invalidate()
    if (!mounted.current || unsent.note(error, creating ? 'create' : 'save')) return
    const session = await confirmSession(error, userId, reloadSession)
    if (session.state === 'left' || !mounted.current) return
    const handled = stale ? beginConflict() : (onError?.(error) ?? false)
    if (!handled) {
      setActionError(session.state === 'failed' ? session.error : error)
      setFailureCount((count) => count + 1)
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (blockWrite() || submitting.current || pending || saveDisabled || withheld || conflict) return
    setActionError(null)
    if (validate && !validate()) return
    const form = new FormData(event.currentTarget)
    submitting.current = true
    setPending(true)
    try {
      const detail = await save(form)
      unsent.dismiss()
      if (mounted.current) setSaved(true)
      await invalidate()
      if (mounted.current && !onSaved?.(detail)) goToList(true)
    } catch (error) {
      await handleSaveFailure(error)
    } finally {
      submitting.current = false
      if (mounted.current) setPending(false)
    }
  }

  async function overwrite() {
    if (!conflict?.current || conflict.status !== 'ready') return
    if (blockWrite() || submitting.current || pending || saveDisabled || withheld) return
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
      unsent.dismiss()
      if (mounted.current) setSaved(true)
      await invalidate()
      if (mounted.current) goToList(true)
    } catch (error) {
      await handleSaveFailure(error)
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
      void navigate({
        to: '/tcs/$caseId',
        params: { caseId: itemId },
        search: (prev) => ({ ...revisionSearch(prev), project: project.key }),
        ignoreBlocker: true,
      })
    } else {
      void navigate({
        to: '/tools/$toolId',
        params: { toolId: itemId },
        search: (prev) => ({ ...toolListSearch(prev), project: project.key }),
        ignoreBlocker: true,
      })
    }
  }

  const error = actionError ?? loadError
  const blocked = pending || saveDisabled || !!conflict
  const handleSaveShortcut = useSaveShortcut(blocked || withheld || writeBlocked, blockWrite)

  return (
    <>
      <form
        ref={formRef}
        noValidate={noValidate}
        className="flex min-w-0 flex-1 flex-col gap-4"
        onSubmit={(event) => void submit(event)}
        onKeyDown={handleSaveShortcut}
      >
        <CatalogEditHeading
          sticky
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
              <Button variant="outline" type="button" onClick={() => goToList()}>
                취소
              </Button>
              <Button
                type="submit"
                aria-keyshortcuts="Control+Enter Meta+Enter"
                aria-disabled={blocked || undefined}
                aria-describedby={conflict ? CONFLICT_ID : saveDescription}
                className={blocked ? 'opacity-50' : undefined}
                onClick={(event) => {
                  if (blocked) event.preventDefault()
                }}
                {...(writeBlocked && !blocked && !withheld ? offlineButton() : undefined)}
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
            onCompare={() => {
              compareClosedForLeave.current = false
              setCompareOpen(true)
            }}
            onOverwrite={() => void overwrite()}
            onRetry={retryConflict}
            onDiscard={discard}
          />
        )}
        {notice}
        {!!error && !notice && (
          <p ref={failureNotice} role="alert">
            {catalogError(error)}
          </p>
        )}
        {typeof children === 'function' ? children(pending) : children}
      </form>
      <LeaveGuard
        dirty={dirty && !saved}
        onBlock={() => {
          if (!compareOpen) return null
          compareClosedForLeave.current = true
          setCompareOpen(false)
          return compareButton.current
        }}
      />
      <Dialog
        open={compareOpen && !!conflict?.current}
        onOpenChange={(open) => {
          if (!pending) setCompareOpen(open)
        }}
      >
        {compareOpen && conflict?.current && compare && (
          <DialogContent
            className="max-w-[min(56rem,calc(100vw_-_2rem))]"
            onCloseAutoFocus={(event) => {
              event.preventDefault()
              if (!compareClosedForLeave.current) compareButton.current?.focus()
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
