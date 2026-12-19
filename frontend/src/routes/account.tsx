import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { AuthorKey } from '@/features/accounts/author-key'
import { MyAccount } from '@/features/accounts/my-account'
import { PasswordForm } from '@/features/accounts/password-form'

export const Route = createFileRoute('/account')({
  component: function Account() {
    const { query, refresh, reload, expire, signOut } = useSession()
    if (query.data?.state !== 'full') return null
    const { user } = query.data
    const { id } = user
    return (
      <div className="stack">
        <h1>계정 설정</h1>
        <MyAccount user={user} />
        <PasswordForm refresh={refresh} expire={expire} signOut={signOut} />
        <AuthorKey key={id} userId={id} refreshSession={refresh} reloadSession={reload} />
      </div>
    )
  },
})
