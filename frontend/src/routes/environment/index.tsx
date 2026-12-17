import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { Environment } from '@/features/catalog/environment'

export const Route = createFileRoute('/environment/')({
  component: function Screen() {
    const {
      query: { data },
    } = useSession()
    return data?.state === 'full' ? <Environment heading="실행 환경" userId={data.user.id} /> : null
  },
})
