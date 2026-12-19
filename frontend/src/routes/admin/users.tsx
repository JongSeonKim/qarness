import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { Users, UsersAccessDenied } from '@/features/accounts/users'

export const Route = createFileRoute('/admin/users')({
  component: function AdminUsers() {
    const {
      query: { data },
      refresh,
    } = useSession()
    if (data?.state !== 'full') return null
    if (!data.user.isAdmin)
      return (
        <section className="stack">
          <h1>사용자</h1>
          <UsersAccessDenied />
        </section>
      )
    return <Users key={data.user.id} userId={data.user.id} refreshSession={refresh} />
  },
})
