import { queryOptions } from '@tanstack/react-query'

import { withAccessBlocked } from './access-blocked'
import { users } from './accounts'

export function userRoster(userId: string) {
  return queryOptions({
    queryKey: ['users', userId],
    queryFn: withAccessBlocked(({ signal }) => users(signal)),
    retry: false,
  })
}
