import { createFileRoute } from '@tanstack/react-router'

import { redirectLegacyAdmin } from '@/app/legacy-admin-route'

export const Route = createFileRoute('/settings/audit')({
  beforeLoad: ({ location }) => redirectLegacyAdmin(location.publicHref, '/admin/audit'),
})
