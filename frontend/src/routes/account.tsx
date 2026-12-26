import { useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'

import { currentSessionUserId, useSession } from '@/app/session'
import { AuthorKey } from '@/features/accounts/author-key'
import { MyAccount } from '@/features/accounts/my-account'
import { PasswordForm } from '@/features/accounts/password-form'

export const Route = createFileRoute('/account')({
  component: function Account() {
    const client = useQueryClient()
    const { query, refresh, reload, confirmUserId, expire, signOut } = useSession()
    if (query.data?.state !== 'full') return null
    const { user } = query.data
    const { id } = user
    return (
      <div className="stack">
        <h1>계정 설정</h1>
        <MyAccount user={user} />
        <PasswordForm reloadSession={confirmUserId} refresh={refresh} expire={expire} signOut={signOut} />
        <AuthorKey
          key={id}
          userId={id}
          refreshSession={refresh}
          reloadSession={reload}
          currentSessionUserId={() => currentSessionUserId(client)}
        />
      </div>
    )
  },
})
