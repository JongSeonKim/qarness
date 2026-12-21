import { type ReactNode } from 'react'

import { useProject } from '@/app/project-context'
import { useSession } from '@/app/session'
import { Failure, type Scope } from '@/features/rounds/screen'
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
  if (projectsError) return <Failure retry={refetchProjects} />
  if (projectsLoading || data?.state !== 'full') return <p>불러오는 중</p>
  if (!project)
    return (
      <section className="stack">
        <h1>회차</h1>
        <p>{missingProject ? '회차를 찾을 수 없습니다.' : '프로젝트를 선택하세요.'}</p>
      </section>
    )
  return (
    <section key={data.user.id + project.id} className="stack min-w-0 [overflow-wrap:anywhere]">
      {children({ user: data.user.id, project })}
    </section>
  )
}
