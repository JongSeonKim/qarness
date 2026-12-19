import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Clock, InboxIcon, type LucideIcon, TriangleAlert } from 'lucide-react'
import { type MouseEvent, type ReactNode, useRef, useState } from 'react'

import { AccountError } from '@/api/accounts'
import { catalogError, projectList, testCases, tools } from '@/api/catalog'
import type { CurrentUser, ProjectView } from '@/api/schema.gen'
import { Button } from '@/ui/button'
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from '@/ui/empty'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'

import { noProject } from './project-messages'
import { CaseEditor, CaseForm } from './test-cases'
import { ToolForm } from './tools'

type Kind = 'tc' | 'tool'

interface Refusal {
  icon: LucideIcon
  title: string
  description?: string
}

function refusalNotice(error: unknown): Refusal | null {
  if (!(error instanceof AccountError)) return null
  switch (error.code) {
    case 'FORBIDDEN':
      return {
        icon: InboxIcon,
        title: '접근 권한이 없습니다.',
        description: '접근이 필요하면 관리자에게 문의하세요.',
      }
    case 'NOT_FOUND':
      return {
        icon: InboxIcon,
        title: '프로젝트 또는 항목을 찾을 수 없습니다.',
        description: '접근이 필요하면 관리자에게 문의하세요.',
      }
    case 'SESSION_EXPIRED':
      return { icon: TriangleAlert, title: '로그인 세션이 만료되었습니다.' }
  }
  return null
}

function CatalogNotice({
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

function CatalogItems({ userId, project, kind }: { userId: string; project: ProjectView; kind: Kind }) {
  const [editing, setEditing] = useState<string | null>(null)
  const container = useRef<HTMLDivElement>(null)
  const cases = useQuery({ ...testCases(userId, project.id), enabled: kind === 'tc', retry: false })
  const definitions = useQuery({ ...tools(userId, project.id), enabled: kind === 'tool', retry: false })
  const active = kind === 'tc' ? cases : definitions
  const createLabel = kind === 'tc' ? 'TC 만들기' : 'Tool 만들기'
  const closeEditor = () => setEditing(null)
  const refusal = refusalNotice(active.error)
  if (refusal && editing !== null) setEditing(null)

  function retry(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    void active.refetch({ cancelRefetch: false })
    container.current?.focus()
  }

  const editor =
    editing === null ? null : kind === 'tc' ? (
      editing === 'new' ? (
        <CaseForm key={editing} userId={userId} project={project} done={closeEditor} />
      ) : (
        <CaseEditor key={editing} userId={userId} project={project} item={editing} done={closeEditor} />
      )
    ) : (
      <ToolForm
        key={editing}
        userId={userId}
        projectId={project.id}
        current={definitions.data?.find((tool) => tool.id === editing)}
        done={closeEditor}
      />
    )

  const loading =
    editing === null && ((active.isFetching && (active.isError || !active.data)) || (!active.isError && !active.data))
  const loadingNotice = (
    <CatalogNotice
      icon={Clock}
      title="불러오는 중"
      description="목록이 표시될 때까지 잠시 기다려 주세요."
      role="status"
      bordered={false}
    />
  )

  let content: ReactNode
  if (refusal) {
    content = <CatalogNotice icon={refusal.icon} title={refusal.title} description={refusal.description} role="alert" />
  } else if (loading) {
    content = loadingNotice
  } else if (active.isError && editing === null) {
    content = (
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
          <Button variant="outline" type="button" onClick={retry}>
            다시 시도
          </Button>
        }
      />
    )
  } else if (!active.data) {
    content = loadingNotice
  } else if (active.data.length === 0 && editing === null) {
    content = (
      <CatalogNotice
        icon={InboxIcon}
        title={kind === 'tc' ? '이 프로젝트에 TC가 없습니다.' : '등록된 Tool이 없습니다'}
        description={
          kind === 'tc'
            ? '계정 설정에서 작성 키를 발급하면 작성 Agent의 제안을 받을 수 있습니다.'
            : 'TC에서 참조할 Tool을 등록하세요.'
        }
        action={<Button onClick={() => setEditing('new')}>{createLabel}</Button>}
      />
    )
  } else {
    content = (
      <>
        {editing === null && (
          <div>
            <Button onClick={() => setEditing('new')}>{createLabel}</Button>
          </div>
        )}
        <ul className="stack">
          {active.data.map((item) => (
            <li key={item.id} className="flex items-center gap-3 rounded-md border bg-white p-3">
              {/* 공통 Button은 한 줄 고정이라 이 목록에서만 긴 이름을 줄바꿈한다. */}
              <Button
                variant="outline"
                type="button"
                className="h-auto min-h-8 min-w-0 shrink break-words whitespace-normal"
                onClick={() => setEditing(item.id)}
              >
                {item.name}
              </Button>
              <span className="muted shrink-0 whitespace-nowrap">
                {kind === 'tc' && `${item.key} · `}리비전 {item.revision}
              </span>
            </li>
          ))}
        </ul>
        {editor}
      </>
    )
  }

  return (
    <div ref={container} tabIndex={-1} className="flex flex-1 flex-col gap-4 outline-none focus-visible:outline-none">
      {content}
    </div>
  )
}

export function CatalogPage({ kind, user, selected }: { kind: Kind; user: CurrentUser; selected?: string }) {
  const projects = useQuery(projectList(user.id))
  const [preference, select] = useState(selected)
  const project =
    projects.data?.find((item) => item.key === preference) ?? (!preference ? projects.data?.[0] : undefined)
  return (
    <section className="stack flex-1">
      <h1>{kind === 'tc' ? 'TC 목록' : 'Tool 목록'}</h1>
      {projects.isError && <p role="alert">{catalogError(projects.error)}</p>}
      {projects.data?.length === 0 && (
        <p>
          {noProject(user.isAdmin)} {user.isAdmin && <Link to="/admin/projects/new">프로젝트 만들기</Link>}
        </p>
      )}
      {!!projects.data?.length && (
        <SelectField>
          프로젝트
          <Select value={project?.key ?? ''} onValueChange={select}>
            <SelectTrigger aria-label="프로젝트" className="w-full">
              <SelectValue placeholder="프로젝트 선택" />
            </SelectTrigger>
            <SelectContent aria-label="프로젝트">
              {projects.data.map((item) => (
                <SelectItem key={item.id} value={item.key}>
                  {item.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </SelectField>
      )}
      {project && <CatalogItems key={project.id} userId={user.id} project={project} kind={kind} />}
    </section>
  )
}
