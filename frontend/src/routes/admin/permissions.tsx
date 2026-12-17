import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { Permissions } from '@/features/catalog/permissions'

export const Route = createFileRoute('/admin/permissions')({
  component: function Screen() {
    const {
      query: { data },
    } = useSession()

    if (data?.state !== 'full') return null
    if (!data.user.isAdmin) return <p role="alert">관리자 권한이 필요합니다.</p>
    return <Permissions userId={data.user.id} />
  },
})
