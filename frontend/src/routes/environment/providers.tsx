import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { Environment } from '@/features/catalog/environment'

export const Route = createFileRoute('/environment/providers')({
  component: function Screen() {
    const {
      query: { data },
    } = useSession()
    return data?.state === 'full' ? <Environment heading="프로바이더" userId={data.user.id} /> : null
  },
})
