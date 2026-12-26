import { useQuery } from '@tanstack/react-query'

import { homeView } from '@/api/rounds'

/**
 * 홈의 조회다. 시작 상태 확인을 기다리지 않고 함께 읽도록 화면 밖에서 부른다.
 * 프로젝트가 없거나 시작 체크리스트를 보이기로 정했으면 읽지 않는다.
 */
export function useHomeView(user: string, project: string | undefined, enabled: boolean) {
  const config = homeView(user, project ?? '')
  return { config, query: useQuery({ ...config, enabled: enabled && !!project }) }
}
