import { type ReactNode } from 'react'

import { isAccessDenied } from '@/api/accounts'
import { useProject } from '@/app/project-context'
import { useSession } from '@/app/session'
import { Failure, Loading, Refusal, type Scope } from '@/features/rounds/screen'
declare module '@tanstack/react-router' {
  interface HistoryState {
    roundId?: string
  }
}
export function RoundScreen({ children }: { children: (scope: Scope) => ReactNode }) {
  const { project, projectsError, projectsLoading, refetchProjects, missingProject } = useProject()
  const {
    query: { data },
  } = useSession()
  if (isAccessDenied(projectsError)) return <Refusal error={projectsError} />
  if (!project && projectsError) return <Failure area="projects" retry={refetchProjects} />
  if (missingProject) return <Refusal />
  if (projectsLoading || data?.state !== 'full') return <Loading area="projects" />
  if (!project)
    return (
      <section className="stack">
        <h1>회차</h1>
        <p>프로젝트를 선택하세요.</p>
      </section>
    )
  return (
    <section
      key={data.user.id + project.id}
      data-round-screen=""
      tabIndex={-1}
      className="stack min-w-0 [overflow-wrap:anywhere] outline-none focus-visible:outline-none"
    >
      {!!projectsError && <Failure area="projects" retry={refetchProjects} />}
      {children({ user: data.user.id, project })}
    </section>
  )
}
