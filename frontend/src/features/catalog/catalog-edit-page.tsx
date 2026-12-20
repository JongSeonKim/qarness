import { Clock, TriangleAlert } from 'lucide-react'
import { type MouseEvent, type ReactNode, useRef, useState } from 'react'

import type { CurrentUser, ProjectView } from '@/api/schema.gen'
import { Button } from '@/ui/button'
import { EmptyNotice } from '@/ui/empty-notice'

import { CatalogEditHeading } from './catalog-form'
import { CatalogMissingItemNotice, CatalogProjectNotices, CatalogRefusalNotice } from './catalog-notice'
import { refusalNotice } from './catalog-refusal'

interface CatalogEditQuery {
  data: unknown
  error: unknown
  isFetching: boolean
  isError: boolean
  isSuccess: boolean
  refetch: (options?: { cancelRefetch?: boolean }) => Promise<unknown>
}

function EditLoadingNotice() {
  return <EmptyNotice icon={Clock} title="불러오는 중" role="status" bordered={false} />
}

function EditFailureNotice({ onRetry }: { onRetry: (event: MouseEvent<HTMLButtonElement>) => void }) {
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
  item,
  renderForm,
}: {
  query: CatalogEditQuery
  item: T | undefined
  renderForm: (item: T) => ReactNode
}) {
  const container = useRef<HTMLDivElement>(null)
  const refusal = refusalNotice(query.error)
  const [accessBlocked, setAccessBlocked] = useState(false)
  if (refusal && !accessBlocked) setAccessBlocked(true)
  if (query.isSuccess && accessBlocked) setAccessBlocked(false)
  const blocked = accessBlocked && !query.isSuccess

  function retry(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    void query.refetch({ cancelRefetch: false })
    container.current?.focus()
  }

  let content: ReactNode
  if (refusal) {
    content = <CatalogRefusalNotice error={query.error} />
  } else if (blocked) {
    content = query.isError && !query.isFetching ? <EditFailureNotice onRetry={retry} /> : <EditLoadingNotice />
  } else if (item !== undefined) {
    content = renderForm(item)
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
