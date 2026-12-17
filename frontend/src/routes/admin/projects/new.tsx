import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { NewProject } from '@/features/catalog/projects'

export const Route = createFileRoute('/admin/projects/new')({
  component: function Screen() {
    const {
      query: { data },
    } = useSession()

    if (data?.state !== 'full') return null
    if (!data.user.isAdmin) return <p role="alert">관리자 권한이 필요합니다.</p>
    return <NewProject userId={data.user.id} />
  },
})
