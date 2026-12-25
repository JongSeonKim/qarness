import { createFileRoute } from '@tanstack/react-router'

import { RoundScreen } from '@/app/round-screen'
import { InboxScreen } from '@/features/inbox/inbox-screen'
import { inboxSearch } from '@/features/inbox/search'
import { Refusal } from '@/features/rounds/screen'

export const Route = createFileRoute('/inbox')({
  validateSearch: inboxSearch,
  component: function Screen() {
    const { tab = 'inbox', item } = Route.useSearch()
    return (
      <RoundScreen split title="받은 일">
        {(scope) => <InboxScreen {...scope} tab={tab} itemId={item} refused={(error) => <Refusal error={error} />} />}
      </RoundScreen>
    )
  },
})
