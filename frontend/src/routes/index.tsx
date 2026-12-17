import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { StartChecklist } from '@/features/catalog/start'

export const Route = createFileRoute('/')({
  component: function Home() {
    const {
      query: { data },
    } = useSession()
    return data?.state === 'full' ? <StartChecklist user={data.user} /> : null
  },
})
