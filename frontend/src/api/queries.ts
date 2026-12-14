import { queryOptions } from '@tanstack/react-query'

import { getCurrentUser, getReadiness } from './console'

export const readinessQuery = queryOptions({ queryKey: ['readiness'], queryFn: getReadiness })
export const currentUserQuery = queryOptions({ queryKey: ['current-user'], queryFn: getCurrentUser })
