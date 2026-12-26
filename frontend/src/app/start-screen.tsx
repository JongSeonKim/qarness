import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useState } from 'react'

import type { CurrentUser, ProjectView } from '@/api/schema.gen'
import { StartChecklist } from '@/features/catalog/start'
import { HomeDashboard } from '@/features/rounds/home'
import { Refusal } from '@/features/rounds/screen'
import { useHomeView } from '@/features/rounds/use-home-view'

/** 시작 체크리스트와 홈을 잇는다. 홈 조회를 시작 상태 확인과 함께 읽는다. */
export function StartScreen({ user, project }: { user: CurrentUser; project: ProjectView | null | undefined }) {
  const [incomplete, setIncomplete] = useState(false)
  const showChecklist = useCallback(() => setIncomplete(true), [])
  const home = useHomeView(user.id, project?.id, !incomplete)
  const client = useQueryClient()
  // 체크리스트를 보이는 동안 회차가 생길 수 있어, 미리 읽은 홈은 다음 방문에 쓰지 않는다.
  // 켜진 조회를 지우면 다시 읽으므로, 위의 조회가 꺼진 뒤의 effect에서 지운다. 읽는 중이던 요청도 함께 취소된다.
  useEffect(() => {
    if (!incomplete) return
    client.removeQueries({ queryKey: ['rounds', user.id], predicate: (query) => query.queryKey[3] === 'home' })
  }, [client, user.id, incomplete])
  return (
    <StartChecklist
      user={user}
      selectedProjectId={project?.id}
      onIncomplete={showChecklist}
      home={project ? <HomeDashboard key={project.id} user={user.id} project={project} home={home} /> : <Refusal />}
    />
  )
}
