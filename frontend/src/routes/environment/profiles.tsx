import { createFileRoute } from '@tanstack/react-router'

import { ProfilesPage } from '@/features/daemon/profiles-page'

export const Route = createFileRoute('/environment/profiles')({
  validateSearch: (search: Record<string, unknown>): { profile?: string } => ({
    profile: typeof search.profile === 'string' ? search.profile : undefined,
  }),
  component: function Screen() {
    return <ProfilesPage selected={Route.useSearch().profile} />
  },
})
