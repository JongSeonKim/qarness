import { createFileRoute } from '@tanstack/react-router'

import { ProvidersPage } from '@/features/daemon/providers-page'

export const Route = createFileRoute('/environment/providers')({
  validateSearch: (search: Record<string, unknown>): { provider?: string } => ({
    provider: typeof search.provider === 'string' ? search.provider : undefined,
  }),
  component: function Screen() {
    return <ProvidersPage selected={Route.useSearch().provider} />
  },
})
