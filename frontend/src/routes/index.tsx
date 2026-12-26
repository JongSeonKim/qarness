import { createFileRoute } from '@tanstack/react-router'

import { useProject } from '@/app/project-context'
import { useSession } from '@/app/session'
import { StartScreen } from '@/app/start-screen'

export const Route = createFileRoute('/')({
  component: function Home() {
    const {
      query: { data },
    } = useSession()
    const { project } = useProject()
    if (data?.state !== 'full') return null
    return <StartScreen key={data.user.id} user={data.user} project={project} />
  },
})
