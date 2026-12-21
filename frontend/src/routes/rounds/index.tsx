import { createFileRoute } from '@tanstack/react-router'

import { RoundScreen } from '@/app/round-screen'
import { RoundList } from '@/features/rounds/list'
import { roundSearch } from '@/features/rounds/search'
export const Route = createFileRoute('/rounds/')({
  validateSearch: roundSearch,
  component: function Screen() {
    const { q = '' } = Route.useSearch()
    const navigate = Route.useNavigate()
    return (
      <RoundScreen>
        {(scope) => (
          <RoundList
            {...scope}
            q={q}
            change={(value) =>
              void navigate({
                search: { project: scope.project.key, q: value || undefined },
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
