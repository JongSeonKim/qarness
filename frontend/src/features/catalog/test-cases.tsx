import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { caseDetail, catalogError, createCase, editCase, projectList, testCases, tools } from '@/api/catalog'
import type { CaseOutput, ProjectView, StepInput } from '@/api/schema.gen'
import { Button } from '@/ui/button'
import { formText } from '@/ui/form'
import { Input } from '@/ui/input'
import { Textarea } from '@/ui/textarea'

import { CatalogForm } from './catalog-form'

export function CaseForm({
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
  const available = useQuery(tools(userId, project.id))
  const [steps, setSteps] = useState<StepInput[]>(current?.steps ?? [{ title: '', bodyMarkdown: '' }])
  const editStep = (index: number, change: Partial<StepInput>) =>
    setSteps((old) => old.map((step, i) => (index === i ? { ...step, ...change } : step)))
  function save(form: FormData) {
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
  }

  return (
    <CatalogForm
      title={current ? 'TC 편집' : 'TC 만들기'}
      save={save}
      refresh={[testCases(userId, project.id).queryKey, projectList(userId).queryKey]}
      done={done}
      saveDisabled={!available.isSuccess}
      loadError={available.error}
    >
      <label>
        이름
        <Input name="name" required maxLength={100} defaultValue={current?.name} />
      </label>
      <label>
        개요
        <Textarea name="outline" rows={4} maxLength={60000} defaultValue={current?.outlineMarkdown} />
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
    </CatalogForm>
  )
}

export function CaseEditor({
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
