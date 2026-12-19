import { useQuery } from '@tanstack/react-query'
import { type MouseEvent, useLayoutEffect, useRef, useState } from 'react'

import { caseDetail, createCase, editCase, projectList, testCases, tools } from '@/api/catalog'
import type { CaseOutput, CurrentUser, ProjectView, StepInput } from '@/api/schema.gen'
import { CatalogEditLookup, CatalogProjectPage } from '@/features/catalog/catalog-edit-page'
import { BaseRevision, CatalogCard, CatalogForm } from '@/features/catalog/catalog-form'
import { refusalNotice } from '@/features/catalog/catalog-refusal'
import { Button } from '@/ui/button'
import { formText } from '@/ui/form'
import { Input } from '@/ui/input'
import { Textarea } from '@/ui/textarea'

function CaseForm({ userId, project, current }: { userId: string; project: ProjectView; current?: CaseOutput }) {
  const [initial] = useState(current)
  // 편집 중 재조회로 최신 리비전이 바뀌어도 저장 기준과 기본값은 폼을 연 시점 값으로 유지한다.
  const available = useQuery({ ...tools(userId, project.id), retry: false })
  const toolsRefusal = refusalNotice(available.error)
  const toolsFailed = available.isError && available.data === undefined && !toolsRefusal
  const [retriedTools, setRetriedTools] = useState(false)
  const retryingTools = retriedTools && available.data === undefined && !available.isSuccess
  const toolsArea = useRef<HTMLFieldSetElement>(null)
  const nameInput = useRef<HTMLInputElement>(null)
  const focusNameOnEmpty = useRef(false)
  useLayoutEffect(() => {
    if (!focusNameOnEmpty.current || available.isFetching) return
    if (!available.isError && !available.isSuccess) return
    focusNameOnEmpty.current = false
    if (available.isSuccess && !available.data?.length) nameInput.current?.focus()
  }, [available.isFetching, available.isSuccess, available.isError, available.data])
  const [steps, setSteps] = useState<StepInput[]>(initial?.steps ?? [{ title: '', bodyMarkdown: '' }])
  const editStep = (index: number, change: Partial<StepInput>) =>
    setSteps((old) => old.map((step, i) => (index === i ? { ...step, ...change } : step)))
  function retryTools(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    focusNameOnEmpty.current = true
    setRetriedTools(true)
    toolsArea.current?.focus()
    void available.refetch({ cancelRefetch: false })
  }
  function save(form: FormData) {
    const input = {
      name: formText(form, 'name'),
      outlineMarkdown: formText(form, 'outline'),
      exclusiveRun: form.has('exclusive'),
      steps,
      toolIds: form.getAll('tool').map(String),
    }
    return initial
      ? editCase(project.id, initial.id, { ...input, expectedRevision: initial.revision })
      : createCase(project.id, input)
  }

  return (
    <CatalogForm
      title={initial ? `${initial.key} ${initial.name} 편집` : '새 TC'}
      kind="tc"
      project={project}
      creating={!initial}
      save={save}
      refresh={[testCases(userId, project.id).queryKey, projectList(userId).queryKey]}
      saveDisabled={available.data === undefined}
      loadError={toolsRefusal ? available.error : undefined}
    >
      <CatalogCard>
        {initial && <BaseRevision revision={initial.revision} />}
        <label>
          이름
          <Input ref={nameInput} name="name" required maxLength={100} defaultValue={initial?.name} />
        </label>
      </CatalogCard>
      <CatalogCard>
        <label>
          개요
          <Textarea name="outline" rows={4} maxLength={60000} defaultValue={initial?.outlineMarkdown} />
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" name="exclusive" defaultChecked={initial?.exclusiveRun} />
          단독 실행
        </label>
        {steps.map((step, index) => (
          <fieldset className="stack min-w-0 rounded-md border p-3" key={index}>
            <legend>단계 {index + 1}</legend>
            <label>
              제목
              <Input
                required
                maxLength={100}
                value={step.title}
                onChange={(event) => editStep(index, { title: event.target.value })}
              />
            </label>
            <label>
              본문
              <Textarea
                rows={3}
                maxLength={60000}
                value={step.bodyMarkdown}
                onChange={(event) => editStep(index, { bodyMarkdown: event.target.value })}
              />
            </label>
            {steps.length > 1 && (
              <div>
                <Button
                  variant="outline"
                  type="button"
                  onClick={() => setSteps((old) => old.filter((_, i) => i !== index))}
                >
                  단계 제거
                </Button>
              </div>
            )}
          </fieldset>
        ))}
        <div>
          <Button
            variant="outline"
            type="button"
            onClick={() => setSteps((old) => [...old, { title: '', bodyMarkdown: '' }])}
          >
            단계 추가
          </Button>
        </div>
        {(toolsFailed || retryingTools || !!available.data?.length) && (
          <fieldset ref={toolsArea} tabIndex={-1} className="outline-none focus-visible:outline-none">
            <legend>참조 Tool</legend>
            {toolsFailed ? (
              available.isFetching ? (
                <p role="status">불러오는 중</p>
              ) : (
                <>
                  <p role="alert">불러오지 못했습니다.</p>
                  <div>
                    <Button variant="outline" type="button" onClick={retryTools}>
                      다시 시도
                    </Button>
                  </div>
                </>
              )
            ) : retryingTools && !available.isSuccess ? (
              <p role="status">불러오는 중</p>
            ) : (
              available.data?.map((tool) => (
                <label className="flex items-center gap-2" key={tool.id}>
                  <input
                    type="checkbox"
                    name="tool"
                    value={tool.id}
                    defaultChecked={initial?.toolIds.includes(tool.id)}
                  />
                  {tool.name}
                </label>
              ))
            )}
          </fieldset>
        )}
      </CatalogCard>
    </CatalogForm>
  )
}

export function CaseCreatePage({
  user,
  project,
  projects,
  projectsError,
  missingProject,
}: {
  user: CurrentUser
  project: ProjectView | null
  projects: ProjectView[] | undefined
  projectsError: unknown
  missingProject: boolean
}) {
  return (
    <CatalogProjectPage
      title="새 TC"
      user={user}
      project={project}
      projects={projects}
      projectsError={projectsError}
      missingProject={missingProject}
    >
      {(project) => <CaseForm userId={user.id} project={project} />}
    </CatalogProjectPage>
  )
}

function CaseEditQuery({ userId, project, itemId }: { userId: string; project: ProjectView; itemId: string }) {
  const selected = useQuery({
    queryKey: ['test-case', userId, project.id, itemId],
    queryFn: ({ signal }) => caseDetail(project.id, itemId, signal),
    staleTime: 0,
    gcTime: 0,
    retry: false,
  })
  return (
    <CatalogEditLookup
      query={selected}
      item={selected.data}
      renderForm={(current) => <CaseForm key={current.id} userId={userId} project={project} current={current} />}
    />
  )
}

export function CaseEditPage({
  user,
  project,
  projects,
  projectsError,
  missingProject,
  caseId,
}: {
  user: CurrentUser
  project: ProjectView | null
  projects: ProjectView[] | undefined
  projectsError: unknown
  missingProject: boolean
  caseId: string
}) {
  return (
    <CatalogProjectPage
      user={user}
      project={project}
      projects={projects}
      projectsError={projectsError}
      missingProject={missingProject}
    >
      {(project) => (
        <CaseEditQuery key={`${project.id}:${caseId}`} userId={user.id} project={project} itemId={caseId} />
      )}
    </CatalogProjectPage>
  )
}
