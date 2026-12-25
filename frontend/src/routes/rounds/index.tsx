import { createFileRoute } from '@tanstack/react-router'

import { RoundScreen } from '@/app/round-screen'
import { RoundList } from '@/features/rounds/list'
import { roundSearch } from '@/features/rounds/search'
export const Route = createFileRoute('/rounds/')({
  validateSearch: roundSearch,
  component: function Screen() {
    const { q = '', filter } = Route.useSearch()
    const navigate = Route.useNavigate()
    return (
      <RoundScreen>
        {(scope) => (
          <RoundList
            {...scope}
            q={q}
            filter={filter}
            change={(next) =>
              void navigate({
                search: { project: scope.project.key, q: next.q || undefined, filter: next.filter },
                replace: true,
                resetScroll: false,
              })
            }
          />
        )}
      </RoundScreen>
    )
  },
})
