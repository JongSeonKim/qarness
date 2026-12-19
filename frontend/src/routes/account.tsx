import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { AuthorKey } from '@/features/accounts/author-key'
import { PasswordForm } from '@/features/accounts/password-form'

export const Route = createFileRoute('/account')({
  component: function Account() {
    const { query, refresh, expire, signOut } = useSession()
    if (query.data?.state !== 'full') return null
    const { id } = query.data.user
    return (
      <div className="stack">
        <h1>계정 설정</h1>
        <PasswordForm refresh={refresh} expire={expire} signOut={signOut} />
        <AuthorKey key={id} userId={id} refreshSession={refresh} />
      </div>
    )
  },
})
