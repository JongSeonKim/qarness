import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { ProposalPage } from '@/features/proposals/proposal-page'
import { proposalSearch } from '@/features/proposals/proposal-search'

export const Route = createFileRoute('/proposals/$proposalId')({
  validateSearch: proposalSearch,
  component: function Screen() {
    const { query } = useSession()
    const { proposalId } = Route.useParams()
    const search = Route.useSearch()
    const session = query.data
    return session?.state === 'full' ? (
      <ProposalPage
        key={`${session.user.id}:${proposalId}`}
        userId={session.user.id}
        proposalId={proposalId}
        back={search}
      />
    ) : null
  },
})
