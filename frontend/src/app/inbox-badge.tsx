import { useLocation } from '@tanstack/react-router'

import { useProject } from '@/app/project-context'
import { inboxSearch } from '@/features/inbox/search'
import { useInbox } from '@/features/inbox/use-inbox'
import { SidebarMenuBadge } from '@/ui/sidebar'

function Count({ user, project }: { user: string; project: string }) {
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
