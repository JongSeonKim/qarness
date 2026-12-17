import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { Audit } from '@/features/operations/audit'

export const Route = createFileRoute('/admin/audit')({
  component: function AdminAudit() {
    const {
      query: { data },
    } = useSession()
    if (data?.state !== 'full') return null
    if (!data.user.isAdmin) return <p role="alert">감사 기록을 볼 권한이 없습니다.</p>
    return <Audit key={data.user.id} userId={data.user.id} />
  },
})
