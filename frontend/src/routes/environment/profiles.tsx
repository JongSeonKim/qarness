import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { Environment } from '@/features/catalog/environment'

export const Route = createFileRoute('/environment/profiles')({
  component: function Screen() {
    const {
      query: { data },
    } = useSession()
    return data?.state === 'full' ? <Environment heading="Agent 프로필" userId={data.user.id} /> : null
  },
})
