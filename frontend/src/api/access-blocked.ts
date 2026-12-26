import type { Query, QueryClient, QueryFilters, QueryFunction, QueryKey } from '@tanstack/react-query'

import { isAccessDenied } from './accounts'

/** 거절된 조회와 그 거절이다. 그 조회가 다시 읽기에 성공하면 풀린다. */
const deniedQueries = new WeakMap<object, unknown>()
/** 답으로 화면의 접근을 정하는 조회 함수들이다. */
const accessReads = new WeakSet<object>()

function findQuery(client: QueryClient, queryKey: QueryKey) {
  return client.getQueryCache().find({ queryKey, exact: true })
}

export function withAccessBlocked<TData, TQueryKey extends QueryKey>(
  queryFn: QueryFunction<TData, TQueryKey>,
  /** 거절이 새로 생겼을 때만 부른다. 거절이 풀리지 않은 채 다시 거절되면 부르지 않는다. */
  newlyDenied?: (client: QueryClient, error: unknown) => void,
): QueryFunction<TData, TQueryKey> {
  const read: QueryFunction<TData, TQueryKey> = async (context) => {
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

/** 답으로 화면의 접근을 정하는 조회인지다. */
export function decidesAccess(query: Query) {
  const { queryFn } = query.options
  return typeof queryFn === 'function' && accessReads.has(queryFn)
}

/** 다른 조회가 거절돼 함께 가려야 하는 조회들이다. 호출한 쪽이 이어서 다시 읽어 화면에 알린다. */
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
