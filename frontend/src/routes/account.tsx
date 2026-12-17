import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { PasswordForm } from '@/features/accounts/password-form'

export const Route = createFileRoute('/account')({
  component: function Account() {
    const { refresh } = useSession()
    return <PasswordForm refresh={refresh} />
  },
})
