import { Link } from '@tanstack/react-router'
import { Clock, InboxIcon, type LucideIcon, TriangleAlert } from 'lucide-react'
import type { MouseEvent, ReactNode } from 'react'

import { catalogError } from '@/api/catalog'
import type { CurrentUser, ProjectView } from '@/api/schema.gen'
import { Button } from '@/ui/button'
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from '@/ui/empty'

import { refusalNotice } from './catalog-refusal'
import { noProject } from './project-messages'

export type CatalogKind = 'tc' | 'tool'

export function CatalogNotice({
  icon: Icon,
  title,
  description,
  role,
  failure,
  bordered = true,
  action,
}: {
  icon: LucideIcon
  title: string
  description?: string
  role?: 'alert' | 'status'
  failure?: boolean
  bordered?: boolean
  action?: ReactNode
}) {
  const heading = (
    <>
      <EmptyTitle className={failure ? 'text-red-700' : undefined}>{title}</EmptyTitle>
      {description && <EmptyDescription>{description}</EmptyDescription>}
    </>
  )
  return (
    <Empty className={bordered ? 'border border-solid' : 'border-0'}>
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <Icon aria-hidden="true" />
        </EmptyMedia>
        {role ? (
          <div role={role} className="flex flex-col items-center gap-4">
            {heading}
          </div>
        ) : (
          heading
        )}
      </EmptyHeader>
      {action && <EmptyContent>{action}</EmptyContent>}
    </Empty>
  )
}

export function CatalogLoadingNotice({ bordered = false }: { bordered?: boolean }) {
  return (
    <CatalogNotice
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
    <CatalogNotice
      icon={TriangleAlert}
      title="목록을 불러오지 못했습니다."
      description={
        kind === 'tc'
          ? '연결 상태를 확인한 뒤 TC 목록을 다시 불러오세요.'
          : '연결 상태를 확인한 뒤 목록을 다시 불러오세요.'
      }
      role="alert"
      failure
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
  return <CatalogNotice icon={refusal.icon} title={refusal.title} description={refusal.description} role="alert" />
}

export function CatalogMissingItemNotice() {
  return (
    <CatalogNotice
      icon={InboxIcon}
      title="프로젝트 또는 항목을 찾을 수 없습니다."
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
  return (
    <>
      {!!projectsError && <p role="alert">{catalogError(projectsError)}</p>}
      {missingProject ? (
        <CatalogNotice
          icon={InboxIcon}
          title="프로젝트를 찾을 수 없습니다."
          description="사이드바에서 다른 프로젝트를 선택하세요."
        />
      ) : (
        projects?.length === 0 && (
          <p>
            {noProject(user.isAdmin)} {user.isAdmin && <Link to="/admin/projects/new">프로젝트 만들기</Link>}
          </p>
        )
      )}
    </>
  )
}
