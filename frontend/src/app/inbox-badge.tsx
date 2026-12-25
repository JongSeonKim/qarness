// 사이드바의 받은 일 건수다.
import { useLocation } from '@tanstack/react-router'

import { useProject } from '@/app/project-context'
import { inboxSearch } from '@/features/inbox/search'
import { useInbox } from '@/features/inbox/use-inbox'
import { SidebarMenuBadge } from '@/ui/sidebar'

function Count({ user, project }: { user: string; project: string }) {
  // 받은 일 화면에서는 보고 있는 탭의 조회를 함께 읽는다.
  const view = useLocation({
    select: ({ pathname, search }) =>
      /^\/inbox\/?$/i.test(pathname) ? (inboxSearch(search as Record<string, unknown>).tab ?? 'inbox') : 'summary',
  })
  const count = useInbox(user, project, view).counts?.actionRequiredCount
  return count ? <SidebarMenuBadge>{count}</SidebarMenuBadge> : null
}

export function InboxBadge({ user }: { user: string }) {
  const { project, missingProject } = useProject()
  if (!project || missingProject) return null
  return <Count key={project.id} user={user} project={project.id} />
}
