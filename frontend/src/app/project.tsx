import { useQuery } from '@tanstack/react-query'
import { useRouter, useRouterState } from '@tanstack/react-router'
import { type ReactNode, useEffect, useSyncExternalStore } from 'react'

import { projectList } from '@/api/catalog'
import { proposalDetail } from '@/api/proposals'
import type { CurrentUser, ProjectView } from '@/api/schema.gen'
import { ProjectContext } from '@/app/project-context'

const storagePrefix = 'qarness-web:project:'
const memory = new Map<string, string>()
const listeners = new Set<() => void>()

function readStored(userId: string): string | null {
  try {
    return localStorage.getItem(storagePrefix + userId)
  } catch {
    return memory.get(userId) ?? null
  }
}

function writeStored(userId: string, projectId: string) {
  memory.set(userId, projectId)
  try {
    localStorage.setItem(storagePrefix + userId, projectId)
  } catch {
    // 저장소를 쓸 수 없으면 현재 화면의 상태만 유지한다.
  }
  for (const listener of listeners) listener()
}

function subscribeStored(listener: () => void) {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

function normalizePath(pathname: string) {
  return pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname
}

function proposalPathId(pathname: string) {
  const match = /^\/proposals\/([^/]+)$/.exec(pathname)
  return match?.[1] ? decodeURIComponent(match[1]) : null
}

interface AddressRef {
  kind: 'key' | 'id'
  value: string
}

function searchString(search: Record<string, unknown>, key: string) {
  const value = search[key]
  return typeof value === 'string' && value ? value : null
}

function addressReference(
  pathname: string,
  search: Record<string, unknown>,
  proposalProjectId: string | undefined,
): AddressRef | null {
  if (pathname === '/tcs' || pathname === '/tools') {
    const key = searchString(search, 'project')
    if (key) return { kind: 'key', value: key }
    const id = searchString(search, 'projectId')
    if (id) return { kind: 'id', value: id }
    return null
  }
  if (pathname === '/proposals') {
    const id = searchString(search, 'project')
    return id ? { kind: 'id', value: id } : null
  }
  if (proposalPathId(pathname)) {
    const id = proposalProjectId ?? searchString(search, 'project')
    return id ? { kind: 'id', value: id } : null
  }
  return null
}

function proposalListSearch(search: Record<string, unknown>, projectId: string) {
  const tab: 'pending' | 'decided' = searchString(search, 'tab') === 'decided' ? 'decided' : 'pending'
  const entityValue = searchString(search, 'entity')
  let entity: 'tc' | 'tool' | undefined
  if (entityValue === 'tc' || entityValue === 'tool') entity = entityValue
  const submitterValue = searchString(search, 'submitterKind')
  let submitterKind: 'author_agent' | 'review_agent' | undefined
  if (submitterValue === 'author_agent' || submitterValue === 'review_agent') submitterKind = submitterValue
  return { project: projectId, tab, entity, submitterKind }
}

export function ProjectProvider({ user, children }: { user: CurrentUser; children: ReactNode }) {
  const router = useRouter()
  const location = useRouterState({ select: (state) => state.location })
  const pathname = normalizePath(location.pathname)
  const search = location.search as Record<string, unknown>
  const detailId = proposalPathId(pathname)
  const detail = useQuery({ ...proposalDetail(user.id, detailId ?? ''), enabled: !!detailId })
  const { data: projects, error: projectsError, isPending, isFetching, refetch } = useQuery(projectList(user.id))
  const storedId = useSyncExternalStore(subscribeStored, () => readStored(user.id))

  const reference = addressReference(pathname, search, detail.data?.projectId)
  const addressProject =
    projects && reference
      ? projects.find((item) => (reference.kind === 'key' ? item.key === reference.value : item.id === reference.value))
      : undefined
  const missingProject = Boolean(projects && reference && !addressProject)

  let project: ProjectView | null = null
  if (projects) {
    if (missingProject) {
      project = null
    } else if (addressProject) {
      project = addressProject
    } else {
      project = projects.find((item) => item.id === storedId) ?? projects[0] ?? null
    }
  }

  useEffect(() => {
    if (!addressProject || storedId === addressProject.id) return
    writeStored(user.id, addressProject.id)
  }, [addressProject, storedId, user.id])

  function refetchProjects() {
    void refetch({ cancelRefetch: false })
  }

  function selectProject(next: ProjectView) {
    writeStored(user.id, next.id)

    const revisionScreen =
      (pathname === '/tcs' || pathname === '/tools') &&
      Boolean(search.projectId && search.item && typeof search.rev === 'number' && search.rev > 0)
    const sameProject = !missingProject && project?.id === next.id

    if (pathname === '/tcs' || pathname === '/tools') {
      if (sameProject && !revisionScreen) return
      void router.navigate({ to: pathname, search: { project: next.key } })
      return
    }
    if (pathname === '/proposals') {
      if (sameProject) return
      void router.navigate({ to: '/proposals', search: proposalListSearch(search, next.id) })
      return
    }
    if (detailId) {
      void router.navigate({ to: '/proposals', search: proposalListSearch(search, next.id) })
    }
  }

  return (
    <ProjectContext.Provider
      value={{
        project,
        projects,
        projectsLoading: isPending,
        projectsError,
        projectsFetching: isFetching,
        missingProject,
        refetchProjects,
        selectProject,
      }}
    >
      {children}
    </ProjectContext.Provider>
  )
}
