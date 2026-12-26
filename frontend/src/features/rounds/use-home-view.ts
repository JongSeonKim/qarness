import { useQuery } from '@tanstack/react-query'

import { homeView } from '@/api/rounds'

// 시작 상태 확인과 홈 조회가 직렬로 실행되지 않도록 홈을 보여 주기 전에 구독한다.
export function useHomeView(user: string, project: string | undefined, enabled: boolean) {
  const config = homeView(user, project ?? '')
  return { config, query: useQuery({ ...config, enabled: enabled && !!project }) }
}
