import type { QueryClient, QueryFunction, QueryKey } from '@tanstack/react-query'

import { isAccessDenied } from './accounts'

const deniedQueries = new WeakSet<object>()

function findQuery(client: QueryClient, queryKey: QueryKey) {
  return client.getQueryCache().find({ queryKey, exact: true })
}

export function withAccessBlocked<TData, TQueryKey extends QueryKey>(
  queryFn: QueryFunction<TData, TQueryKey>,
): QueryFunction<TData, TQueryKey> {
  return async (context) => {
    try {
      const data = await queryFn(context)
      if (!context.signal.aborted) {
        const query = findQuery(context.client, context.queryKey)
        if (query) deniedQueries.delete(query)
      }
      return data
    } catch (error) {
      if (!context.signal.aborted && isAccessDenied(error)) {
        const query = findQuery(context.client, context.queryKey)
        if (query) deniedQueries.add(query)
      }
      throw error
    }
  }
}

export function isAccessBlockedQuery(client: QueryClient, queryKey: QueryKey) {
  const query = findQuery(client, queryKey)
  return query !== undefined && deniedQueries.has(query)
}
