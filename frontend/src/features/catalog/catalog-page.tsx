import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { InboxIcon } from 'lucide-react'
import { type MouseEvent, type ReactNode, useRef } from 'react'

import { testCases, tools } from '@/api/catalog'
import type { CurrentUser, ProjectView } from '@/api/schema.gen'
import { Button } from '@/ui/button'

import { CaseListTable, catalogListTitleId, ToolListTable } from './catalog-lists'
import {
  CatalogFailureNotice,
  type CatalogKind,
  CatalogLoadingNotice,
  CatalogNotice,
  CatalogProjectNotices,
  CatalogRefusalNotice,
} from './catalog-notice'
import { refusalNotice } from './catalog-refusal'

function CatalogItems({
  user,
  project,
  projects,
  projectsError,
  missingProject,
  kind,
  title,
}: {
  user: CurrentUser
  project: ProjectView
  projects: ProjectView[] | undefined
  projectsError: unknown
  missingProject: boolean
  kind: CatalogKind
  title: string
}) {
  const container = useRef<HTMLDivElement>(null)
  const cases = useQuery({ ...testCases(user.id, project.id), enabled: kind === 'tc', retry: false })
  const definitions = useQuery({ ...tools(user.id, project.id), enabled: kind === 'tool', retry: false })
  const active = kind === 'tc' ? cases : definitions
  const createLabel = kind === 'tc' ? 'TC 만들기' : 'Tool 만들기'
  const refusal = refusalNotice(active.error)
  const loading = (active.isFetching && (active.isError || !active.data)) || (!active.isError && !active.data)
  const hasItems = !refusal && !loading && !active.isError && !!active.data && active.data.length > 0

  function retry(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    void active.refetch({ cancelRefetch: false })
    container.current?.focus()
  }

  function createLink(className?: string) {
    return (
      <Button asChild className={className}>
        <Link to={kind === 'tc' ? '/tcs/new' : '/tools/new'} search={{ project: project.key }}>
          {createLabel}
        </Link>
      </Button>
    )
  }

  let content: ReactNode
  if (refusal) {
    content = <CatalogRefusalNotice error={active.error} />
  } else if (loading) {
    content = <CatalogLoadingNotice />
  } else if (active.isError) {
    content = <CatalogFailureNotice kind={kind} onRetry={retry} />
  } else if (!active.data) {
    content = <CatalogLoadingNotice />
  } else if (active.data.length === 0) {
    content = (
      <CatalogNotice
        icon={InboxIcon}
        title={kind === 'tc' ? '이 프로젝트에 TC가 없습니다.' : '등록된 Tool이 없습니다'}
        description={
          kind === 'tc'
            ? '계정 설정에서 작성 키를 발급하면 작성 Agent의 제안을 받을 수 있습니다.'
            : 'TC에서 참조할 Tool을 등록하세요.'
        }
        action={createLink()}
      />
    )
  } else {
    content = (
      <>
        <p className="muted text-right text-xs leading-4 tabular-nums">{active.data.length}개</p>
        {kind === 'tc'
          ? cases.data && <CaseListTable items={cases.data} project={project} />
          : definitions.data && <ToolListTable items={definitions.data} project={project} />}
      </>
    )
  }

  return (
    <div
      ref={container}
      tabIndex={-1}
      className="flex min-w-0 flex-1 flex-col gap-4 outline-none focus-visible:outline-none"
    >
      <div className="flex flex-wrap items-center justify-between gap-4">
        <h1 id={catalogListTitleId}>{title}</h1>
        {hasItems && createLink('ml-auto')}
      </div>
      <CatalogProjectNotices
        user={user}
        projects={projects}
        projectsError={projectsError}
        missingProject={missingProject}
      />
      {content}
    </div>
  )
}

export function CatalogPage({
  kind,
  user,
  project,
  projects,
  projectsError,
  missingProject,
}: {
  kind: CatalogKind
  user: CurrentUser
  project: ProjectView | null
  projects: ProjectView[] | undefined
  projectsError: unknown
  missingProject: boolean
}) {
  const title = kind === 'tc' ? 'TC 목록' : 'Tool 목록'
  return (
    <section className="flex min-w-0 flex-1 flex-col gap-4">
      {project ? (
        <CatalogItems
          key={project.id}
          user={user}
          project={project}
          projects={projects}
          projectsError={projectsError}
          missingProject={missingProject}
          kind={kind}
          title={title}
        />
      ) : (
        <>
          <h1 id={catalogListTitleId}>{title}</h1>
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
