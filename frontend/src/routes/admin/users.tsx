import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { Users } from '@/features/accounts/users'

export const Route = createFileRoute('/admin/users')({
  component: function AdminUsers() {
    const {
      query: { data },
      refresh,
    } = useSession()
    if (data?.state !== 'full') return null
    if (!data.user.isAdmin) return <p role="alert">사용자 관리 권한이 없습니다.</p>
    return <Users key={data.user.id} userId={data.user.id} refreshSession={refresh} />
  },
})
