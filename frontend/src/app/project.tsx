import { hashKey, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouter, useRouterState } from '@tanstack/react-router'
import { type ReactNode, useEffect, useRef, useState } from 'react'

import { AccountError, isCovered } from '@/api/accounts'
import { projectList } from '@/api/catalog'
import { proposalDetail } from '@/api/proposals'
import { needsReread } from '@/api/recent-read'
import type { CurrentUser, ProjectView } from '@/api/schema.gen'
import { ProjectContext } from '@/app/project-context'
import { recheckSession } from '@/app/session'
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
  const client = useQueryClient()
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
      const state = client.getQueryState(projectList(user.id).queryKey)
      // 주소의 프로젝트가 목록에 없으면 방금 접근을 받았을 수 있다.
      if (missingProject || !state || needsReread(state)) void refetch({ cancelRefetch: false })
    }
    previousListRoute.current = listRoute
  }, [client, listRoute, missingProject, refetch, user.id])

  // 권한이나 프로젝트 접근이 바뀐 것을 거절된 조회로 알게 되면 세션과 프로젝트 목록도 바로 다시 읽는다.
  useEffect(
    () =>
      client.getQueryCache().subscribe((event) => {
        if (event.type !== 'updated' || event.action.type !== 'error') return
        const error: unknown = event.action.error
        // 덮은 화면은 다시 로그인한 뒤 권한을 모두 확인한다.
        if (!(error instanceof AccountError) || isCovered()) return
        if (error.code !== 'FORBIDDEN' && error.code !== 'NOT_FOUND') return
        if (error.code === 'FORBIDDEN') recheckSession(client)
        const { queryKey } = projectList(user.id)
        if (event.query.queryHash !== hashKey(queryKey))
          void client.refetchQueries({ queryKey, exact: true }, { cancelRefetch: false })
      }),
    [client, user.id],
  )

  // 접근 범위가 줄어도 개인 순번은 늘지 않는다. 빠진 프로젝트가 있으면 그 작업을 센 합계를 지우고 세션도 다시 읽는다.
  const listed = useRef(projects)
  useEffect(() => {
    if (!projects) return
    const lost = listed.current?.some((before) => !projects.some((item) => item.id === before.id))
    listed.current = projects
    if (!lost) return
    // 접근이 빠지기 전에 보낸 세션 조회의 답은 쓰지 않는다.
    recheckSession(client, { cancelRefetch: true })
    void client.resetQueries({ queryKey: ['workload', user.id] })
  }, [client, projects, user.id])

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
