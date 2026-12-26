import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { System } from '@/features/operations/system'

export const Route = createFileRoute('/admin/system')({
  component: function AdminSystem() {
    const {
      query: { data },
    } = useSession()
    if (data?.state !== 'full') return null
    if (!data.user.isAdmin)
      return (
        <p role="alert" data-screen-message="">
          시스템 정보를 볼 권한이 없습니다.
        </p>
      )
    return <System key={data.user.id} userId={data.user.id} />
  },
})
