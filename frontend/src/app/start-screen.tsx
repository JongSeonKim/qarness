import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useState } from 'react'

import type { CurrentUser, ProjectView } from '@/api/schema.gen'
import { StartChecklist } from '@/features/catalog/start'
import { HomeDashboard } from '@/features/rounds/home'
import { Refusal } from '@/features/rounds/screen'
import { useHomeView } from '@/features/rounds/use-home-view'

export function StartScreen({ user, project }: { user: CurrentUser; project: ProjectView | null | undefined }) {
  const [incomplete, setIncomplete] = useState(false)
  const showChecklist = useCallback(() => setIncomplete(true), [])
  const home = useHomeView(user.id, project?.id, !incomplete)
  const client = useQueryClient()
  // 체크리스트를 보는 동안 회차가 생길 수 있어 미리 읽은 홈은 버린다. 켜진 조회를 지우면 다시 읽으므로 꺼진 뒤에 지운다.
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
