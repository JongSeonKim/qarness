import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useState } from 'react'

import { catalogError, projectList, testCases, tools } from '@/api/catalog'
import type { CurrentUser, ProjectView } from '@/api/schema.gen'
import { Button } from '@/ui/button'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'

import { noProject } from './project-messages'
import { CaseEditor, CaseForm } from './test-cases'
import { ToolForm } from './tools'

type Kind = 'tc' | 'tool'

function CatalogItems({ userId, project, kind }: { userId: string; project: ProjectView; kind: Kind }) {
  const [editing, setEditing] = useState<string | null>(null)
  const cases = useQuery({ ...testCases(userId, project.id), enabled: kind === 'tc' })
  const definitions = useQuery({ ...tools(userId, project.id), enabled: kind === 'tool' })
  const active = kind === 'tc' ? cases : definitions
  const title = kind === 'tc' ? 'TC' : 'Tool 정의'
  const closeEditor = () => setEditing(null)
  if (active.isError) return <p role="alert">{catalogError(active.error)}</p>
  if (!active.data) return <p role="status">목록을 불러오는 중</p>
  return (
    <>
      {editing === null && (
        <div>
          <Button onClick={() => setEditing('new')}>{title} 만들기</Button>
        </div>
      )}
      {active.data.length === 0 && editing === null && (
        <p>{kind === 'tc' ? '이 프로젝트에 TC가 없습니다.' : '이 프로젝트에 Tool 정의가 없습니다.'}</p>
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
      {editing &&
        kind === 'tc' &&
        (editing === 'new' ? (
          <CaseForm key={editing} userId={userId} project={project} done={closeEditor} />
        ) : (
          <CaseEditor key={editing} userId={userId} project={project} item={editing} done={closeEditor} />
        ))}
      {editing && kind === 'tool' && (
        <ToolForm
          key={editing}
          userId={userId}
          projectId={project.id}
          current={definitions.data?.find((tool) => tool.id === editing)}
          done={closeEditor}
        />
      )}
    </>
  )
}

export function CatalogPage({ kind, user, selected }: { kind: Kind; user: CurrentUser; selected?: string }) {
  const projects = useQuery(projectList(user.id))
  const [preference, select] = useState(selected)
  const project =
    projects.data?.find((item) => item.key === preference) ?? (!preference ? projects.data?.[0] : undefined)
  return (
    <section className="stack">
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
