import { createFileRoute } from '@tanstack/react-router'

import { redirectLegacy } from '@/app/legacy-admin-route'

export const Route = createFileRoute('/settings/account')({
  beforeLoad: ({ location }) => redirectLegacy(location.publicHref),
})
