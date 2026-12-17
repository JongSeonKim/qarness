import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useState } from 'react'

import {
  caseDetail,
  catalogError,
  createCase,
  createTool,
  editCase,
  editTool,
  projectList,
  testCases,
  tools,
} from '@/api/catalog'
import type { CaseOutput, CurrentUser, ProjectView, StepInput, ToolOutput } from '@/api/schema.gen'
import { formText } from '@/ui/form'

import { noProject } from './project-messages'

type Kind = 'tc' | 'tool'

function AssetFormActions({ saveDisabled, onCancel }: { saveDisabled: boolean; onCancel: () => void }) {
  return (
    <div className="flex gap-3">
      <button className="primary" disabled={saveDisabled}>
        저장
      </button>
      <button type="button" onClick={onCancel}>
        취소
      </button>
    </div>
  )
}

function ToolForm({
  userId,
  projectId,
  current,
  done,
}: {
  userId: string
  projectId: string
  current?: ToolOutput
  done: () => void
}) {
  const client = useQueryClient()
  const action = useMutation({
    mutationFn: (form: FormData) => {
      const input = {
        name: formText(form, 'name'),
        purpose: formText(form, 'purpose'),
        requiresBrowserSession: formText(form, 'browser') === 'yes',
        bodyMarkdown: formText(form, 'body'),
      }
      return current
        ? editTool(projectId, current.id, { ...input, expectedRevision: current.revision })
        : createTool(projectId, input)
    },
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: tools(userId, projectId).queryKey })
      done()
    },
  })
  return (
    <form
      className="stack rounded-lg border bg-white p-4"
      onSubmit={(event) => {
        event.preventDefault()
        action.mutate(new FormData(event.currentTarget))
      }}
    >
      <h2>{current ? 'Tool 정의 편집' : 'Tool 정의 만들기'}</h2>
      <label>
        이름
        <input name="name" required maxLength={100} defaultValue={current?.name} />
      </label>
      <label>
        용도
        <input name="purpose" required maxLength={100} defaultValue={current?.purpose} />
      </label>
      <label>
        브라우저 세션
        <select name="browser" required defaultValue={current ? (current.requiresBrowserSession ? 'yes' : 'no') : ''}>
          <option value="">선택</option>
          <option value="yes">필요</option>
          <option value="no">필요 없음</option>
        </select>
      </label>
      <label>
        사용 방법
        <textarea name="body" rows={5} maxLength={60000} defaultValue={current?.bodyMarkdown} />
      </label>
      <AssetFormActions saveDisabled={action.isPending} onCancel={done} />
      {action.isError && <p role="alert">{catalogError(action.error)}</p>}
    </form>
  )
}

function CaseForm({
  userId,
  project,
  current,
  done,
}: {
  userId: string
  project: ProjectView
  current?: CaseOutput
  done: () => void
}) {
  const client = useQueryClient()
  const available = useQuery(tools(userId, project.id))
  const [steps, setSteps] = useState<StepInput[]>(current?.steps ?? [{ title: '', bodyMarkdown: '' }])
  const editStep = (index: number, change: Partial<StepInput>) =>
    setSteps((old) => old.map((step, i) => (index === i ? { ...step, ...change } : step)))
  const action = useMutation({
    mutationFn: (form: FormData) => {
      const input = {
        name: formText(form, 'name'),
        outlineMarkdown: formText(form, 'outline'),
        exclusiveRun: form.has('exclusive'),
        steps,
        toolIds: form.getAll('tool').map(String),
      }
      return current
        ? editCase(project.id, current.id, { ...input, expectedRevision: current.revision })
        : createCase(project.id, input)
    },
    onSuccess: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: testCases(userId, project.id).queryKey }),
        client.invalidateQueries({ queryKey: projectList(userId).queryKey }),
      ])
      done()
    },
  })
  return (
    <form
      className="stack rounded-lg border bg-white p-4"
      onSubmit={(event) => {
        event.preventDefault()
        action.mutate(new FormData(event.currentTarget))
      }}
    >
      <h2>{current ? 'TC 편집' : 'TC 만들기'}</h2>
      <label>
        이름
        <input name="name" required maxLength={100} defaultValue={current?.name} />
      </label>
      <label>
        개요
        <textarea name="outline" rows={4} maxLength={60000} defaultValue={current?.outlineMarkdown} />
      </label>
      <label className="flex items-center gap-2">
        <input type="checkbox" name="exclusive" defaultChecked={current?.exclusiveRun} />
        단독 실행
      </label>
      {steps.map((step, index) => (
        <fieldset className="stack rounded-md border p-3" key={index}>
          <legend>단계 {index + 1}</legend>
          <label>
            제목
            <input
              required
              maxLength={100}
              value={step.title}
              onChange={(event) => editStep(index, { title: event.target.value })}
            />
          </label>
          <label>
            본문
            <textarea
              rows={3}
              maxLength={60000}
              value={step.bodyMarkdown}
              onChange={(event) => editStep(index, { bodyMarkdown: event.target.value })}
            />
          </label>
          {steps.length > 1 && (
            <div>
              <button type="button" onClick={() => setSteps((old) => old.filter((_, i) => i !== index))}>
                단계 제거
              </button>
            </div>
          )}
        </fieldset>
      ))}
      <div>
        <button type="button" onClick={() => setSteps((old) => [...old, { title: '', bodyMarkdown: '' }])}>
          단계 추가
        </button>
      </div>
      {!!available.data?.length && (
        <fieldset>
          <legend>참조 Tool</legend>
          {available.data.map((tool) => (
            <label className="flex items-center gap-2" key={tool.id}>
              <input type="checkbox" name="tool" value={tool.id} defaultChecked={current?.toolIds.includes(tool.id)} />
              {tool.name}
            </label>
          ))}
        </fieldset>
      )}
      <AssetFormActions saveDisabled={action.isPending || !available.isSuccess} onCancel={done} />
      {(action.isError || available.isError) && <p role="alert">{catalogError(action.error ?? available.error)}</p>}
    </form>
  )
}

function CaseEditor({
  userId,
  project,
  item,
  done,
}: {
  userId: string
  project: ProjectView
  item: string
  done: () => void
}) {
  const selected = useQuery({
    queryKey: ['test-case', userId, project.id, item],
    queryFn: ({ signal }) => caseDetail(project.id, item, signal),
    staleTime: 0,
    gcTime: 0,
  })
  if (selected.isError) return <p role="alert">{catalogError(selected.error)}</p>
  if (!selected.data) return <p role="status">TC를 불러오는 중</p>
  return <CaseForm userId={userId} project={project} current={selected.data} done={done} />
}

function Assets({ userId, project, kind }: { userId: string; project: ProjectView; kind: Kind }) {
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
          <button className="primary" onClick={() => setEditing('new')}>
            {title} 만들기
          </button>
        </div>
      )}
      {active.data.length === 0 && editing === null && (
        <p>{kind === 'tc' ? '이 프로젝트에 TC가 없습니다.' : '이 프로젝트에 Tool 정의가 없습니다.'}</p>
      )}
      <ul className="stack">
        {active.data.map((item) => (
          <li key={item.id} className="flex items-center gap-3 rounded-md border bg-white p-3">
            <button type="button" onClick={() => setEditing(item.id)}>
              {item.name}
            </button>
            <span className="muted">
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
      <h1>{kind === 'tc' ? 'TC' : 'Tool 정의'}</h1>
      {projects.isError && <p role="alert">{catalogError(projects.error)}</p>}
      {projects.data?.length === 0 && (
        <p>
          {noProject(user.isAdmin)} {user.isAdmin && <Link to="/admin/projects/new">프로젝트 만들기</Link>}
        </p>
      )}
      {!!projects.data?.length && (
        <label>
          프로젝트
          <select value={project?.key ?? ''} onChange={(event) => select(event.target.value)}>
            {!project && <option value="">프로젝트 선택</option>}
            {projects.data.map((item) => (
              <option key={item.id} value={item.key}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
      )}
      {project && <Assets key={project.id} userId={user.id} project={project} kind={kind} />}
    </section>
  )
}
