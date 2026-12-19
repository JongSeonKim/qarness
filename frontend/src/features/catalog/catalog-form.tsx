import { type QueryKey, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { cn } from 'cn'
import type { ComponentProps, FormEvent, ReactNode } from 'react'
import { useEffect, useRef, useState } from 'react'

import { AccountError } from '@/api/accounts'
import { catalogError } from '@/api/catalog'
import type { ProjectView } from '@/api/schema.gen'
import { Button } from '@/ui/button'

import type { CatalogKind } from './catalog-notice'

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
  onError,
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
  onError?: (error: unknown) => boolean
  children: ReactNode | ((saving: boolean) => ReactNode)
}) {
  const client = useQueryClient()
  const navigate = useNavigate()
  const [pending, setPending] = useState(false)
  const [actionError, setActionError] = useState<unknown>(null)
  const submitting = useRef(false)
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  const invalidate = () => Promise.all(refresh.map((queryKey) => client.invalidateQueries({ queryKey })))

  function goToList() {
    const to = kind === 'tc' ? '/tcs' : '/tools'
    void navigate({ to, search: { project: project.key } })
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting.current || pending || saveDisabled) return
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
      if (error instanceof AccountError && error.code === 'STALE_REVISION') await invalidate()
      if (mounted.current) {
        const handled = onError?.(error) ?? false
        if (!handled) setActionError(error)
      }
    } finally {
      submitting.current = false
      if (mounted.current) setPending(false)
    }
  }

  const error = actionError ?? loadError
  const blocked = pending || saveDisabled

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
            <Button variant="outline" type="button" onClick={goToList}>
              취소
            </Button>
            <Button
              type="submit"
              aria-disabled={blocked || undefined}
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
      {!!error && <p role="alert">{catalogError(error)}</p>}
      {typeof children === 'function' ? children(pending) : children}
    </form>
  )
}
