import { type ReactNode } from 'react'

import { isAccessDenied } from '@/api/accounts'
import { useProject } from '@/app/project-context'
import { useSession } from '@/app/session'
import type { InboxOrigin } from '@/domain/inbox-return'
import { noProject } from '@/domain/project-messages'
import { WriteLink } from '@/domain/write-link'
import { Failure, Loading, Refusal, type Scope } from '@/features/rounds/screen'
declare module '@tanstack/react-router' {
  interface HistoryState {
    roundId?: string
    fromInbox?: InboxOrigin
  }
}
export function RoundScreen({
  split,
  title = '회차',
  children,
}: {
  title?: string
  split?: boolean
  children: (scope: Scope) => ReactNode
}) {
  const { project, projects, projectsError, projectsLoading, refetchProjects, missingProject } = useProject()
  const {
    query: { data },
  } = useSession()
  if (isAccessDenied(projectsError)) return <Refusal error={projectsError} />
  if (!project && projectsError) return <Failure area="projects" retry={refetchProjects} />
  if (missingProject && projects?.length !== 0) return <Refusal />
  if (projectsLoading || data?.state !== 'full') return <Loading area="projects" />
  if (!project)
    return (
      <section className="stack">
        <h1>{title}</h1>
        <p>
          {noProject(data.user.isAdmin)}{' '}
          {data.user.isAdmin && <WriteLink to="/admin/projects/new">프로젝트 만들기</WriteLink>}
        </p>
      </section>
    )
  return (
    <section
      key={data.user.id + project.id}
      data-round-screen=""
      data-flush={split ? '' : undefined}
      tabIndex={-1}
      className={`min-w-0 [overflow-wrap:anywhere] outline-none focus-visible:outline-none ${split ? 'flex flex-[1_0_auto] flex-col' : 'stack'}`}
    >
      {!!projectsError && (
        <div className={split ? 'px-6 pt-4' : 'contents'}>
          <Failure area="projects" retry={refetchProjects} />
        </div>
      )}
      {children({ user: data.user.id, project })}
    </section>
  )
}
