import { useQuery } from '@tanstack/react-query'
import { useRouter, useRouterState } from '@tanstack/react-router'
import { type ReactNode, useEffect, useRef, useState } from 'react'

import { projectList } from '@/api/catalog'
import { proposalDetail } from '@/api/proposals'
import type { CurrentUser, ProjectView } from '@/api/schema.gen'
import { ProjectContext } from '@/app/project-context'
import { proposalSearch } from '@/features/proposals/proposal-search'

const storagePrefix = 'qarness-web:project:'

function readStored(userId: string): string | null {
  try {
    return localStorage.getItem(storagePrefix + userId)
  } catch {
    return null
  }
}

function writeStored(userId: string, projectId: string) {
  try {
    localStorage.setItem(storagePrefix + userId, projectId)
  } catch {
    // 저장소를 쓸 수 없으면 현재 화면의 상태만 유지한다.
  }
}

interface AddressRef {
  kind: 'key' | 'id'
  value: string
}

function searchString(search: Record<string, unknown>, key: string) {
  const value = search[key]
  return typeof value === 'string' && value ? value : null
}

const catalogListRoutes = ['/tcs/', '/tools/'] as const
const catalogDetailRoutes = ['/tcs/$caseId/', '/tools/$toolId/'] as const
const catalogEditRoutes = ['/tcs/new', '/tcs/$caseId/edit', '/tools/new', '/tools/$toolId/edit'] as const

function includesRoute(routes: readonly string[], routeId: string | null) {
  return routeId !== null && routes.includes(routeId)
}

function addressReference(
  routeId: string | null,
  search: Record<string, unknown>,
  proposalProjectId: string | undefined,
): AddressRef | null {
  if (routeId?.startsWith('/rounds/')) {
    const key = searchString(search, 'project')
    return key ? { kind: 'key', value: key } : null
  }
  if (includesRoute(catalogListRoutes, routeId) || includesRoute(catalogEditRoutes, routeId)) {
    const key = searchString(search, 'project')
    return key ? { kind: 'key', value: key } : null
  }
  if (includesRoute(catalogDetailRoutes, routeId)) {
    const key = searchString(search, 'project')
    if (key) return { kind: 'key', value: key }
    const id = searchString(search, 'projectId')
    if (id) return { kind: 'id', value: id }
    return null
  }
  if (routeId === '/proposals/') {
    const id = searchString(search, 'project')
    return id ? { kind: 'id', value: id } : null
  }
  if (routeId === '/proposals/$proposalId') {
    const id = proposalProjectId ?? searchString(search, 'project')
    return id ? { kind: 'id', value: id } : null
  }
  return null
}

function isListScreen(routeId: string | null) {
  return includesRoute(catalogListRoutes, routeId) || routeId === '/proposals/'
}

function proposalListSearch(search: Record<string, unknown>, projectId: string) {
  const { tab, entity, submitterKind } = proposalSearch(search)
  return { project: projectId, tab, entity, submitterKind }
}

interface SavedProject {
  storedId: string | null
  appliedAddressId: string | null
}

export function ProjectProvider({ user, children }: { user: CurrentUser; children: ReactNode }) {
  const router = useRouter()
  const match = useRouterState({ select: (state) => state.matches.at(-1) })
  const routeId = match?.routeId ?? null
  const search = (match?.search ?? {}) as Record<string, unknown>
  const params = (match?.params ?? {}) as Record<string, unknown>
  const detailId = routeId === '/proposals/$proposalId' ? searchString(params, 'proposalId') : null
  const detail = useQuery({ ...proposalDetail(user.id, detailId ?? ''), enabled: !!detailId })
  const {
    data: projects,
    error: projectsError,
    isPending,
    isFetching,
    refetch,
  } = useQuery({ ...projectList(user.id), retry: false })
  const [saved, setSaved] = useState<SavedProject>(() => ({
    storedId: readStored(user.id),
    appliedAddressId: null,
  }))

  const reference = addressReference(routeId, search, detail.data?.projectId)
  const addressProject =
    projects && reference
      ? projects.find((item) => (reference.kind === 'key' ? item.key === reference.value : item.id === reference.value))
      : undefined
  const addressProjectId = addressProject?.id
  const missingProject = Boolean(projects && reference && !addressProject)

  let effectiveSaved = saved
  if (reference === null && saved.appliedAddressId !== null) {
    effectiveSaved = { ...effectiveSaved, appliedAddressId: null }
  }
  if (addressProjectId && effectiveSaved.appliedAddressId !== addressProjectId) {
    effectiveSaved = { storedId: addressProjectId, appliedAddressId: addressProjectId }
  }
  if (effectiveSaved !== saved) setSaved(effectiveSaved)
  const storedId = effectiveSaved.storedId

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
    if (addressProjectId && saved.appliedAddressId === addressProjectId) {
      writeStored(user.id, addressProjectId)
    }
  }, [addressProjectId, saved.appliedAddressId, user.id])

  const listRoute = isListScreen(routeId) ? routeId : null
  const previousListRoute = useRef(listRoute)
  useEffect(() => {
    if (listRoute && previousListRoute.current !== listRoute) {
      void refetch({ cancelRefetch: false })
    }
    previousListRoute.current = listRoute
  }, [listRoute, refetch])

  function refetchProjects() {
    void refetch({ cancelRefetch: false })
  }

  function selectProject(next: ProjectView) {
    if (routeId?.startsWith('/rounds/')) {
      if (project?.id !== next.id) void router.navigate({ to: '/rounds', search: { project: next.key } })
      return
    }
    const sameProject = !missingProject && project?.id === next.id

    // 편집 화면에서 머무르면 프로젝트가 그대로여야 하므로, 고른 값은 옮겨 간 주소에서 반영한다.
    if (includesRoute(catalogEditRoutes, routeId) && !sameProject) {
      const to = routeId?.startsWith('/tcs') ? '/tcs' : '/tools'
      void router.navigate({ to, search: { project: next.key } })
      return
    }

    setSaved((previous) => ({ ...previous, storedId: next.id }))
    writeStored(user.id, next.id)

    if (
      includesRoute(catalogListRoutes, routeId) ||
      includesRoute(catalogDetailRoutes, routeId) ||
      includesRoute(catalogEditRoutes, routeId)
    ) {
      if (sameProject) return
      const to = routeId?.startsWith('/tcs') ? '/tcs' : '/tools'
      void router.navigate({ to, search: { project: next.key } })
      return
    }
    if (routeId === '/proposals/') {
      if (sameProject) return
      void router.navigate({ to: '/proposals', search: proposalListSearch(search, next.id) })
      return
    }
    if (routeId === '/proposals/$proposalId') {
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
