import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { InboxIcon } from 'lucide-react'
import { type MouseEvent, type ReactNode, useRef } from 'react'

import { testCases, tools } from '@/api/catalog'
import type { CurrentUser, ProjectView } from '@/api/schema.gen'
import { Button } from '@/ui/button'

import {
  CatalogFailureNotice,
  type CatalogKind,
  CatalogLoadingNotice,
  CatalogNotice,
  CatalogProjectNotices,
  CatalogRefusalNotice,
} from './catalog-notice'
import { refusalNotice } from './catalog-refusal'

function CatalogItems({ userId, project, kind }: { userId: string; project: ProjectView; kind: CatalogKind }) {
  const container = useRef<HTMLDivElement>(null)
  const cases = useQuery({ ...testCases(userId, project.id), enabled: kind === 'tc', retry: false })
  const definitions = useQuery({ ...tools(userId, project.id), enabled: kind === 'tool', retry: false })
  const active = kind === 'tc' ? cases : definitions
  const createLabel = kind === 'tc' ? 'TC 만들기' : 'Tool 만들기'
  const refusal = refusalNotice(active.error)
  const loading = (active.isFetching && (active.isError || !active.data)) || (!active.isError && !active.data)

  function retry(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    void active.refetch({ cancelRefetch: false })
    container.current?.focus()
  }

  function createLink() {
    return (
      <Button asChild>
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
        <div>{createLink()}</div>
        <ul className="stack">
          {active.data.map((item) => (
            <li key={item.id} className="flex items-center gap-3 rounded-md border bg-white p-3">
              {/* 공통 Button은 한 줄 고정이라 이 목록에서만 긴 이름을 줄바꿈한다. */}
              <Button asChild variant="outline" className="h-auto min-h-8 min-w-0 shrink break-words whitespace-normal">
                {kind === 'tc' ? (
                  <Link to="/tcs/$caseId/edit" params={{ caseId: item.id }} search={{ project: project.key }}>
                    {item.name}
                  </Link>
                ) : (
                  <Link to="/tools/$toolId/edit" params={{ toolId: item.id }} search={{ project: project.key }}>
                    {item.name}
                  </Link>
                )}
              </Button>
              <span className="muted shrink-0 whitespace-nowrap">
                {kind === 'tc' && `${item.key} · `}리비전 {item.revision}
              </span>
            </li>
          ))}
        </ul>
      </>
    )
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
  return (
    <section className="stack min-w-0 flex-1">
      <h1>{kind === 'tc' ? 'TC 목록' : 'Tool 목록'}</h1>
      <CatalogProjectNotices
        user={user}
        projects={projects}
        projectsError={projectsError}
        missingProject={missingProject}
      />
      {project && <CatalogItems key={project.id} userId={user.id} project={project} kind={kind} />}
    </section>
  )
}
