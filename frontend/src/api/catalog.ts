import { queryOptions } from '@tanstack/react-query'

import { withAccessBlocked } from './access-blocked'
import { AccountError, consoleRequest, consoleWrite, writeTimeout } from './accounts'
import { needsReread } from './recent-read'
import type {
  CaseChange,
  CaseDetail,
  CaseInput,
  CatalogItem,
  CategoryCreate,
  CategoryDelete,
  CategoryDeleted,
  CategoryItem,
  CategoryRename,
  ChangeRole,
  CreateProject,
  ManagedProject,
  ProjectAssignments,
  ProjectDetail,
  ProjectView,
  TargetList,
  TargetListChange,
  ToolChange,
  ToolDetail,
  ToolInput,
  ToolListItem,
  UserAccess,
} from './schema.gen'

const path = (id: string) => `/projects/${encodeURIComponent(id)}`
export const projectList = (userId: string) =>
  queryOptions<ProjectView[]>({
    queryKey: ['projects', userId],
    queryFn: withAccessBlocked(({ signal }) => consoleRequest<ProjectView[]>('/projects', 'GET', undefined, signal)),
    refetchOnMount: ({ state }) => needsReread(state),
  })
export const managedProjects = (userId: string) =>
  queryOptions({
    queryKey: ['projects', userId, 'managed'],
    queryFn: withAccessBlocked(({ signal }) =>
      consoleRequest<ManagedProject[]>('/admin/projects', 'GET', undefined, signal),
    ),
  })

export const projectDetail = (userId: string, id: string) =>
  queryOptions({
    queryKey: ['project-detail', userId, id],
    queryFn: withAccessBlocked(({ signal }) => consoleRequest<ProjectDetail>(path(id), 'GET', undefined, signal)),
  })
export const createProject = (body: CreateProject) =>
  consoleWrite<ProjectView>('/projects', 'POST', body, AbortSignal.timeout(writeTimeout))
export const renameProject = (id: string, name: string) =>
  consoleWrite<ProjectDetail>(path(id), 'POST', { name }, AbortSignal.timeout(writeTimeout))
export const saveTargets = (id: string, body: TargetListChange) =>
  consoleWrite<TargetList>(`${path(id)}/sut-targets`, 'POST', body, AbortSignal.timeout(writeTimeout))
export const accessList = (userId: string) =>
  queryOptions({
    queryKey: ['user-access', userId],
    queryFn: withAccessBlocked(({ signal }) => consoleRequest<UserAccess[]>('/permissions', 'GET', undefined, signal)),
  })
export const saveRole = (id: string, role: ChangeRole['role']) =>
  consoleRequest<void>(`/users/${encodeURIComponent(id)}/role`, 'PUT', { role }, AbortSignal.timeout(writeTimeout))
export const saveAccess = (id: string, body: ProjectAssignments) =>
  consoleRequest<void>(`/users/${encodeURIComponent(id)}/projects`, 'PUT', body, AbortSignal.timeout(writeTimeout))

export const testCases = (userId: string, id: string) =>
  queryOptions({
    queryKey: ['test-cases', userId, id],
    queryFn: ({ signal }) => consoleRequest<CatalogItem[]>(`${path(id)}/test-cases`, 'GET', undefined, signal),
  })
const revisionSearch = (revision?: number) => (revision === undefined ? '' : `?rev=${revision}`)
export function catalogDetailQueryKey(
  userId: string,
  projectId: string,
  kind: 'tc' | 'tool',
  itemId: string,
  revision?: number,
) {
  return ['catalog-detail', userId, projectId, kind, itemId, revision ?? null] as const
}
export const caseDetail = (id: string, item: string, signal: AbortSignal, revision?: number) =>
  consoleRequest<CaseDetail>(
    `${path(id)}/test-cases/${encodeURIComponent(item)}${revisionSearch(revision)}`,
    'GET',
    undefined,
    signal,
  )
export const toolDetail = (id: string, item: string, signal: AbortSignal, revision?: number) =>
  consoleRequest<ToolDetail>(
    `${path(id)}/tools/${encodeURIComponent(item)}${revisionSearch(revision)}`,
    'GET',
    undefined,
    signal,
  )
type CatalogDetailData<T extends 'tc' | 'tool'> = T extends 'tc' ? CaseDetail : ToolDetail
export const catalogDetailQuery = <T extends 'tc' | 'tool'>(
  userId: string,
  projectId: string,
  kind: T,
  itemId: string,
  revision?: number,
) =>
  queryOptions({
    queryKey: catalogDetailQueryKey(userId, projectId, kind, itemId, revision),
    queryFn: withAccessBlocked<CatalogDetailData<T>, ReturnType<typeof catalogDetailQueryKey>>(
      ({ signal }) =>
        (kind === 'tc'
          ? caseDetail(projectId, itemId, signal, revision)
          : toolDetail(projectId, itemId, signal, revision)) as Promise<CatalogDetailData<T>>,
    ),
  })
export const caseEditQuery = (userId: string, projectId: string, itemId: string) =>
  queryOptions({
    queryKey: ['test-case', userId, projectId, itemId],
    queryFn: withAccessBlocked(({ signal }) => caseDetail(projectId, itemId, signal)),
  })
export const toolEditQuery = (userId: string, projectId: string, itemId: string) =>
  queryOptions({
    queryKey: ['tool', userId, projectId, itemId],
    queryFn: withAccessBlocked(({ signal }) => toolDetail(projectId, itemId, signal)),
  })
export const createCase = (id: string, input: CaseInput, key: string, signal: AbortSignal) =>
  consoleWrite<CaseDetail>(
    `${path(id)}/test-cases`,
    'POST',
    input,
    AbortSignal.any([signal, AbortSignal.timeout(writeTimeout)]),
    key,
  )
export const editCase = (id: string, item: string, input: CaseChange) =>
  consoleWrite<CaseDetail>(
    `${path(id)}/test-cases/${encodeURIComponent(item)}`,
    'PUT',
    input,
    AbortSignal.timeout(writeTimeout),
  )
export const tools = (userId: string, id: string) =>
  queryOptions({
    queryKey: ['tools', userId, id],
    queryFn: ({ signal }) => consoleRequest<ToolListItem[]>(`${path(id)}/tools`, 'GET', undefined, signal),
  })
export const createTool = (id: string, input: ToolInput) =>
  consoleWrite<ToolDetail>(`${path(id)}/tools`, 'POST', input, AbortSignal.timeout(writeTimeout))
export const editTool = (id: string, item: string, input: ToolChange) =>
  consoleWrite<ToolDetail>(
    `${path(id)}/tools/${encodeURIComponent(item)}`,
    'PUT',
    input,
    AbortSignal.timeout(writeTimeout),
  )

/** 다른 탭에서 관리자가 바꾼 분류를 화면에 돌아올 때 다시 읽는다. */
export const tcCategories = (userId: string, id: string) =>
  queryOptions({
    queryKey: ['tc-categories', userId, id],
    queryFn: withAccessBlocked(({ signal }) =>
      consoleRequest<CategoryItem[]>(`${path(id)}/tc-categories`, 'GET', undefined, signal),
    ),
    refetchOnWindowFocus: 'always',
  })
export const createCategory = (id: string, body: CategoryCreate) =>
  consoleWrite<CategoryItem>(`${path(id)}/tc-categories`, 'POST', body, AbortSignal.timeout(writeTimeout))
export const renameCategory = (id: string, item: string, body: CategoryRename) =>
  consoleWrite<CategoryItem>(
    `${path(id)}/tc-categories/${encodeURIComponent(item)}`,
    'PUT',
    body,
    AbortSignal.timeout(writeTimeout),
  )
export const deleteCategory = (id: string, item: string, body: CategoryDelete) =>
  consoleWrite<CategoryDeleted>(
    `${path(id)}/tc-categories/${encodeURIComponent(item)}/delete`,
    'POST',
    body,
    AbortSignal.timeout(writeTimeout),
  )

export function catalogError(error: unknown) {
  if (error instanceof AccountError) {
    switch (error.code) {
      case 'NOT_FOUND':
        return '프로젝트 또는 항목을 찾을 수 없습니다.'
      case 'FORBIDDEN':
        return '이 화면에 접근할 권한이 없습니다.'
      case 'STALE_REVISION':
        return '다른 곳에서 변경했습니다. 입력을 확인하고 최신 내용을 불러오세요.'
      case 'PROJECT_KEY_TAKEN':
        return '이미 사용했거나 사용 중인 TC 번호 앞글자입니다.'
      case 'ROUND_ASSIGNEE_REQUIRED':
        return '접근을 회수하기 전에 회차에 대체 담당자를 먼저 지정하세요.'
      case 'LAST_ADMIN_REQUIRED':
        return '활성 관리자가 한 명 이상 있어야 합니다.'
      case 'TOOL_NAME_TAKEN':
        return '이 프로젝트에 같은 이름의 Tool 정의가 있습니다.'
      case 'CATEGORY_NAME_TAKEN':
        return '같은 이름의 분류가 이미 있습니다.'
      case 'CATEGORY_DELETED':
        return '분류가 삭제됐습니다. 해당 태그를 빼고 다시 저장하세요.'
      case 'INVALID_PAYLOAD':
        return '입력한 값을 확인하세요.'
      case 'SESSION_EXPIRED':
        return '로그인 세션이 만료되었습니다.'
    }
  }
  return '요청을 완료하지 못했습니다. 다시 시도하세요.'
}
