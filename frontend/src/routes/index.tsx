import { createFileRoute } from '@tanstack/react-router'

import { useProject } from '@/app/project-context'
import { useSession } from '@/app/session'
import { StartChecklist } from '@/features/catalog/start'
import { HomeDashboard } from '@/features/rounds/home'
import { Refusal } from '@/features/rounds/screen'

export const Route = createFileRoute('/')({
  component: function Home() {
    const {
      query: { data },
    } = useSession()
    const { project } = useProject()
    if (data?.state !== 'full') return null
    return (
      <StartChecklist
        key={data.user.id}
        user={data.user}
        selectedProjectId={project?.id}
        home={project ? <HomeDashboard key={project.id} user={data.user.id} project={project} /> : <Refusal />}
      />
    )
  },
})
