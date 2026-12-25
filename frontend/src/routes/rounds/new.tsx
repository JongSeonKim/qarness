import { createFileRoute } from '@tanstack/react-router'

import { RoundScreen } from '@/app/round-screen'
import { NewRound } from '@/features/rounds/create'
import { roundSearch } from '@/features/rounds/search'
export const Route = createFileRoute('/rounds/new')({
  validateSearch: roundSearch,
  component: function Screen() {
    const { q, filter } = Route.useSearch()
    return <RoundScreen>{(scope) => <NewRound {...scope} q={q} filter={filter} />}</RoundScreen>
  },
})
