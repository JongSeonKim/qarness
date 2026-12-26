import { Link } from '@tanstack/react-router'
import { type ReactNode } from 'react'

import { isAccessDenied } from '@/api/accounts'
import { useProject } from '@/app/project-context'
import { useSession } from '@/app/session'
import { useServerConnection } from '@/domain/environment-context'
import type { InboxOrigin } from '@/domain/inbox-return'
import { offlineLink } from '@/domain/offline-button'
import { noProject } from '@/domain/project-messages'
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
  /** 프로젝트를 고르지 않았을 때의 화면 제목이다. 같은 방식으로 프로젝트를 고르는 화면이 함께 쓴다. */
  title?: string
  /** 본문 여백 없이 남은 높이를 채우는 화면이다(회차 상세). */
  split?: boolean
  children: (scope: Scope) => ReactNode
}) {
  const { describedBy } = useServerConnection()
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
          {data.user.isAdmin && (
            <Link to="/admin/projects/new" {...offlineLink(describedBy)}>
              프로젝트 만들기
            </Link>
          )}
        </p>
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
