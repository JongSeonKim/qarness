import { createContext, useContext } from 'react'

import type { ProjectView } from '@/api/schema.gen'

export interface ProjectContextValue {
  project: ProjectView | null
  projects: ProjectView[] | undefined
  projectsLoading: boolean
  projectsError: unknown
  projectsFetching: boolean
  missingProject: boolean
  refetchProjects: () => void
  selectProject: (project: ProjectView) => void
}

export const ProjectContext = createContext<ProjectContextValue | null>(null)

export function useProject() {
  const context = useContext(ProjectContext)
  if (!context) throw new Error('ProjectProvider 안에서 사용해야 합니다.')
  return context
}
