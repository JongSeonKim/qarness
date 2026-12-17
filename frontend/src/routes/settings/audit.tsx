import { createFileRoute } from '@tanstack/react-router'

import { redirectLegacy } from '@/app/legacy-admin-route'

export const Route = createFileRoute('/settings/audit')({
  beforeLoad: ({ location }) => redirectLegacy(location.publicHref),
})
