import { type QueryKey, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { cn } from 'cn'
import type { ComponentProps, FormEvent, ReactNode } from 'react'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'

import { AccountError } from '@/api/accounts'
import { catalogError } from '@/api/catalog'
import type { ProjectView } from '@/api/schema.gen'
import { Alert, AlertDescription, AlertTitle } from '@/ui/alert'
import { Button } from '@/ui/button'
import { formatShortDateTime } from '@/ui/date-time'

import type { CatalogKind } from './catalog-notice'

export interface CatalogSavedDetail {
  savedByEmail: string
  savedAt: string
}

export interface CatalogConflict<TDetail extends CatalogSavedDetail = CatalogSavedDetail> {
  baseRevision: number
  current?: TDetail
}

const CONFLICT_ID = 'catalog-conflict'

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

function CatalogConflictNotice({ kind, current }: { kind: CatalogKind; current?: CatalogSavedDetail }) {
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    box.current?.focus()
  }, [])
  const body = current
    ? `${current.savedByEmail} 님이 ${formatShortDateTime(current.savedAt)}에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
    : '다른 저장이 먼저 반영되었습니다. 입력한 내용은 그대로 남아 있습니다.'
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

export function CatalogForm({
  title,
  kind,
  project,
  creating,
  save,
  refresh,
  validate,
  noValidate,
  saveDisabled = false,
  loadError,
  conflict = null,
  onError,
  onStaleRevision,
  children,
}: {
  title: string
  kind: CatalogKind
  project: ProjectView
  creating: boolean
  save: (form: FormData) => Promise<unknown>
  refresh: QueryKey[]
  validate?: () => boolean
  noValidate?: boolean
  saveDisabled?: boolean
  loadError?: unknown
  conflict?: CatalogConflict | null
  onError?: (error: unknown) => boolean
  onStaleRevision?: () => boolean
  children: ReactNode | ((saving: boolean) => ReactNode)
}) {
  const client = useQueryClient()
  const navigate = useNavigate()
  const [pending, setPending] = useState(false)
  const [actionError, setActionError] = useState<unknown>(null)
  const [failureCount, setFailureCount] = useState(0)
  const failureNotice = useRef<HTMLParagraphElement>(null)
  const submitting = useRef(false)
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  useLayoutEffect(() => {
    if (failureCount === 0) return
    revealInMain(failureNotice.current)
  }, [failureCount])

  const invalidate = () => Promise.all(refresh.map((queryKey) => client.invalidateQueries({ queryKey })))

  function goToList() {
    const to = kind === 'tc' ? '/tcs' : '/tools'
    void navigate({ to, search: { project: project.key } })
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
      const stale = error instanceof AccountError && error.code === 'STALE_REVISION'
      if (stale) void invalidate()
      if (!mounted.current) return
      const handled = stale ? (onStaleRevision?.() ?? false) : (onError?.(error) ?? false)
      if (!handled) {
        setActionError(error)
        setFailureCount((count) => count + 1)
      }
    } finally {
      submitting.current = false
      if (mounted.current) setPending(false)
    }
  }

  const error = actionError ?? loadError
  const blocked = pending || saveDisabled || !!conflict

  return (
    <form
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
      {conflict && <CatalogConflictNotice kind={kind} current={conflict.current} />}
      {!!error && (
        <p ref={failureNotice} role="alert">
          {catalogError(error)}
        </p>
      )}
      {typeof children === 'function' ? children(pending) : children}
    </form>
  )
}
