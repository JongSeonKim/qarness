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
export function RoundScreen({
  split,
  children,
}: {
  /** 본문 여백 없이 남은 높이를 채우는 화면이다(회차 상세). */
  split?: boolean
  children: (scope: Scope) => ReactNode
}) {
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
      data-flush={split ? '' : undefined}
      tabIndex={-1}
      // 분할 화면은 본문보다 작아지지 않아, 창이 낮으면 본문이 함께 스크롤된다.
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
