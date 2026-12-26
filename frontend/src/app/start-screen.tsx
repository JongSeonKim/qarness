import { useCallback, useState } from 'react'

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
  return (
    <StartChecklist
      user={user}
      selectedProjectId={project?.id}
      onIncomplete={showChecklist}
      home={project ? <HomeDashboard key={project.id} user={user.id} project={project} home={home} /> : <Refusal />}
    />
  )
}
