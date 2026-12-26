import type { Query, QueryClient, QueryFilters, QueryFunction, QueryKey } from '@tanstack/react-query'

import { isAccessDenied } from './accounts'

const deniedQueries = new WeakMap<object, unknown>()
const accessReads = new WeakSet<object>()
const refusedOutside = new WeakSet<object>()

function findQuery(client: QueryClient, queryKey: QueryKey) {
  return client.getQueryCache().find({ queryKey, exact: true })
}

export function withAccessBlocked<TData, TQueryKey extends QueryKey>(
  queryFn: QueryFunction<TData, TQueryKey>,
  newlyDenied?: (client: QueryClient, error: unknown) => void,
): QueryFunction<TData, TQueryKey> {
  const read: QueryFunction<TData, TQueryKey> = async (context) => {
    try {
      const data = await queryFn(context)
      if (!context.signal.aborted) {
        const query = findQuery(context.client, context.queryKey)
        if (query) {
          deniedQueries.delete(query)
          refusedOutside.delete(query)
        }
      }
      return data
    } catch (error) {
      if (!context.signal.aborted && isAccessDenied(error)) {
        const query = findQuery(context.client, context.queryKey)
        if (query) {
          const first = !deniedQueries.has(query)
          deniedQueries.set(query, error)
          if (first) newlyDenied?.(context.client, error)
        }
      }
      throw error
    }
  }
  accessReads.add(read)
  return read
}

export function decidesAccess(query: Query) {
  const { queryFn } = query.options
  return typeof queryFn === 'function' && accessReads.has(queryFn)
}

// 거절을 기록해도 구독자에게 알림이 가지 않으므로 호출자가 다시 조회해야 한다.
export function blockQueries(client: QueryClient, filters: QueryFilters, error: unknown) {
  for (const query of client.getQueryCache().findAll(filters)) deniedQueries.set(query, error)
}

export function blockedQueryError(client: QueryClient, queryKey: QueryKey) {
  const query = findQuery(client, queryKey)
  return query && deniedQueries.get(query)
}

export function isAccessBlockedQuery(client: QueryClient, queryKey: QueryKey) {
  return blockedQueryError(client, queryKey) !== undefined
}

// 조회 밖의 요청이 받은 거절이다. 다시 읽기가 다른 까닭으로 실패해도 거절로 안내한다.
export function refuseQuery(client: QueryClient, queryKey: QueryKey, error: unknown) {
  const query = findQuery(client, queryKey)
  if (!query) return
  deniedQueries.set(query, error)
  refusedOutside.add(query)
}

export function isRefusedOutside(client: QueryClient, queryKey: QueryKey) {
  const query = findQuery(client, queryKey)
  return !!query && refusedOutside.has(query)
}
