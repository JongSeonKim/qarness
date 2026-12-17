import { createFileRoute } from '@tanstack/react-router'

import { redirectLegacy } from '@/app/legacy-admin-route'

export const Route = createFileRoute('/settings/daemon')({
  beforeLoad: ({ location }) => redirectLegacy(location.publicHref),
})
