import { createFileRoute, useLocation } from '@tanstack/react-router'

import { RoundScreen } from '@/app/round-screen'
import { RoundDetail } from '@/features/rounds/list'
import { roundSearch } from '@/features/rounds/search'
export const Route = createFileRoute('/rounds/$no')({
  validateSearch: roundSearch,
  component: function Screen() {
    const { no } = Route.useParams()
    const { q } = Route.useSearch()
    const id = useLocation({ select: (location) => location.state.roundId })
    return <RoundScreen>{(scope) => <RoundDetail {...scope} no={no} id={id} q={q} />}</RoundScreen>
  },
})
