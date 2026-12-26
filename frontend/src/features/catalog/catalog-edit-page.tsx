import { type QueryKey, useQueryClient } from '@tanstack/react-query'
import { Clock, TriangleAlert } from 'lucide-react'
import { type MouseEvent, type ReactNode, useEffect, useEffectEvent, useRef } from 'react'

import type { CurrentUser, ProjectView } from '@/api/schema.gen'
import { useAccessBlocked } from '@/domain/access-blocked'
import { Button } from '@/ui/button'
import { EmptyNotice } from '@/ui/empty-notice'

import { CatalogEditHeading } from './catalog-form'
import { CatalogMissingItemNotice, CatalogProjectNotices, CatalogRefusalNotice } from './catalog-notice'
import { isCatalogAccessDenied } from './catalog-refusal'

interface CatalogEditQuery {
  data: unknown
  error: unknown
  isFetching: boolean
  isError: boolean
  isSuccess: boolean
  refetch: (options?: { cancelRefetch?: boolean }) => Promise<unknown>
}

export function EditLoadingNotice() {
  return <EmptyNotice icon={Clock} title="불러오는 중" role="status" bordered={false} />
}

export function EditFailureNotice({ onRetry }: { onRetry: (event: MouseEvent<HTMLButtonElement>) => void }) {
  return (
    <EmptyNotice
      icon={TriangleAlert}
      title="불러오지 못했습니다."
      role="alert"
      titleClassName="text-red-700"
      action={
        <Button variant="outline" type="button" onClick={onRetry}>
          다시 시도
        </Button>
      }
    />
  )
}

export function CatalogEditLookup<T>({
  query,
  queryKey,
  item,
  keepInput = false,
  onRetry,
  renderMissing,
  renderForm,
}: {
  query: CatalogEditQuery
  queryKey: QueryKey
  item: T | undefined
  /** 접근이 거절되면 폼을 없애지 않고 감춰, 다시 확인된 뒤 입력하던 값을 되살린다. */
  keepInput?: boolean
  onRetry?: () => void
  renderMissing?: (error: unknown) => ReactNode
  renderForm: (item: T, withheld: boolean) => ReactNode
}) {
  const client = useQueryClient()
  const container = useRef<HTMLDivElement>(null)
  const refusal = isCatalogAccessDenied(query.error)
  const { blocked, refusal: recorded, refused } = useAccessBlocked(queryKey, query)
  // TanStack Query의 초점 관리는 나란히 둔 창을 오가는 것을 듣지 않는다.
  const reread = useEffectEvent(() => void query.refetch())
  useEffect(() => {
    if (!refused) return
    const returned = () => reread()
    window.addEventListener('focus', returned)
    return () => window.removeEventListener('focus', returned)
  }, [refused])

  function retry(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    void query.refetch({ cancelRefetch: false })
    onRetry?.()
    if (keepInput)
      void client.refetchQueries(
        { type: 'active', predicate: (other) => other.state.status === 'error' },
        { cancelRefetch: false },
      )
    container.current?.focus()
  }

  let notice = renderMissing?.(query.error) ?? null
  if (!notice && refusal) notice = <CatalogRefusalNotice error={query.error} />
  if (!notice && refused) notice = <CatalogRefusalNotice error={recorded} />
  if (!notice && blocked)
    notice = query.isError && !query.isFetching ? <EditFailureNotice onRetry={retry} /> : <EditLoadingNotice />

  let content: ReactNode
  if (keepInput && item !== undefined) {
    content = (
      <>
        {notice}
        <div hidden={!!notice} className="contents">
          {renderForm(item, !!notice)}
        </div>
      </>
    )
  } else if (notice) {
    content = notice
  } else if (item !== undefined) {
    content = renderForm(item, false)
  } else if (query.isFetching || (query.data === undefined && !query.isError)) {
    content = <EditLoadingNotice />
  } else if (query.isError) {
    content = <EditFailureNotice onRetry={retry} />
  } else {
    content = <CatalogMissingItemNotice />
  }

  return (
    <div
      ref={container}
      tabIndex={-1}
      className="flex min-w-0 flex-1 flex-col gap-4 outline-none focus-visible:outline-none"
    >
      {content}
    </div>
  )
}

export interface CatalogProjectProps {
  user: CurrentUser
  project: ProjectView | null
  projects: ProjectView[] | undefined
  projectsError: unknown
  missingProject: boolean
}

export function CatalogProjectPage({
  title,
  user,
  project,
  projects,
  projectsError,
  missingProject,
  children,
}: CatalogProjectProps & {
  title?: string
  children: (project: ProjectView) => ReactNode
}) {
  return (
    <section className="flex min-w-0 flex-1 flex-col gap-4">
      {project ? (
        children(project)
      ) : (
        <>
          {title && <CatalogEditHeading title={title} />}
          <CatalogProjectNotices
            user={user}
            projects={projects}
            projectsError={projectsError}
            missingProject={missingProject}
          />
        </>
      )}
    </section>
  )
}
