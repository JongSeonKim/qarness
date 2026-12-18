import type { QueryClient } from '@tanstack/react-query'

import { projectList } from '@/api/catalog'

export function waitForProjects(client: QueryClient, userId: string) {
  const key = projectList(userId).queryKey
  return new Promise<void>((resolve, reject) => {
    const check = () => {
      const state = client.getQueryState(key)
      if (state?.status === 'success') {
        unsubscribe()
        resolve()
      } else if (state?.status === 'error') {
        unsubscribe()
        reject(new Error('프로젝트 조회에 실패했습니다.', { cause: state.error }))
      }
    }
    const unsubscribe = client.getQueryCache().subscribe(check)
    check()
  })
}
