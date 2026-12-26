import { Link } from '@tanstack/react-router'
import { Clock, InboxIcon, TriangleAlert } from 'lucide-react'
import type { MouseEvent } from 'react'

import { AccountError } from '@/api/accounts'
import { catalogError } from '@/api/catalog'
import type { CurrentUser, ProjectView } from '@/api/schema.gen'
import { useServerConnection } from '@/domain/environment-context'
import { offlineLink } from '@/domain/offline-button'
import { noProject } from '@/domain/project-messages'
import { Button } from '@/ui/button'
import { EmptyNotice } from '@/ui/empty-notice'

import { refusalNotice } from './catalog-refusal'
import { revisionSearch, toolListSearch } from './revision-search'

export type CatalogKind = 'tc' | 'tool'

export function CatalogLoadingNotice({ bordered = false }: { bordered?: boolean }) {
  return (
    <EmptyNotice
      icon={Clock}
      title="불러오는 중"
      description="목록이 표시될 때까지 잠시 기다려 주세요."
      role="status"
      bordered={bordered}
    />
  )
}

export function CatalogFailureNotice({
  kind,
  onRetry,
}: {
  kind: CatalogKind
  onRetry: (event: MouseEvent<HTMLButtonElement>) => void
}) {
  return (
    <EmptyNotice
      icon={TriangleAlert}
      title="목록을 불러오지 못했습니다."
      description={
        kind === 'tc'
          ? '연결 상태를 확인한 뒤 TC 목록을 다시 불러오세요.'
          : '연결 상태를 확인한 뒤 목록을 다시 불러오세요.'
      }
      role="alert"
      titleClassName="text-red-700"
      action={
        <Button variant="outline" type="button" onClick={onRetry}>
          다시 시도
        </Button>
      }
    />
  )
}

export function CatalogRefusalNotice({ error }: { error: unknown }) {
  const refusal = refusalNotice(error)
  if (!refusal) return null
  return (
    <EmptyNotice
      icon={refusal.icon}
      title={refusal.title}
      description={refusal.description}
      role="alert"
      bordered={!(error instanceof AccountError && error.code === 'NOT_FOUND')}
    />
  )
}

export function CatalogListLink({
  kind,
  project,
  itemId,
  missing = false,
}: {
  kind: CatalogKind
  project: string
  itemId: string
  missing?: boolean
}) {
  const label = missing ? '목록으로' : kind === 'tc' ? 'TC 목록' : 'Tool 목록'
  return (
    <Button
      asChild
      variant={missing ? 'default' : 'link'}
      className={missing ? 'no-underline hover:no-underline' : undefined}
    >
      {kind === 'tc' ? (
        <Link to="/tcs" search={(prev) => ({ ...revisionSearch(prev), project })} state={{ catalogFocus: itemId }}>
          {label}
        </Link>
      ) : (
        <Link to="/tools" search={(prev) => ({ ...toolListSearch(prev), project })} state={{ catalogFocus: itemId }}>
          {label}
        </Link>
      )}
    </Button>
  )
}

export function CatalogMissingDetailNotice({
  kind,
  project,
  itemId,
}: {
  kind: CatalogKind
  project: string
  itemId: string
}) {
  return (
    <EmptyNotice
      icon={InboxIcon}
      title={kind === 'tc' ? 'TC를 찾을 수 없습니다' : 'Tool을 찾을 수 없습니다'}
      role="alert"
      bordered={false}
      action={<CatalogListLink kind={kind} project={project} itemId={itemId} missing />}
    />
  )
}

export function CatalogMissingItemNotice() {
  return (
    <EmptyNotice
      icon={InboxIcon}
      title="프로젝트 또는 항목을 찾을 수 없습니다."
      bordered={false}
      description="접근이 필요하면 관리자에게 문의하세요."
      role="alert"
    />
  )
}

export function CatalogProjectNotices({
  user,
  projects,
  projectsError,
  missingProject,
}: {
  user: CurrentUser
  projects: ProjectView[] | undefined
  projectsError: unknown
  missingProject: boolean
}) {
  const { describedBy } = useServerConnection()
  return (
    <>
      {!!projectsError && (
        <p role="alert" data-screen-message="">
          {catalogError(projectsError)}
        </p>
      )}
      {projects?.length === 0 ? (
        <p>
          <span data-screen-message="">{noProject(user.isAdmin)}</span>{' '}
          {user.isAdmin && (
            <Link to="/admin/projects/new" {...offlineLink(describedBy)}>
              프로젝트 만들기
            </Link>
          )}
        </p>
      ) : missingProject ? (
        <EmptyNotice
          icon={InboxIcon}
          title="프로젝트를 찾을 수 없습니다."
          bordered={false}
          description="사이드바에서 다른 프로젝트를 선택하세요."
        />
      ) : null}
    </>
  )
}
