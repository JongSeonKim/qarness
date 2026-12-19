import { useQuery } from '@tanstack/react-query'
import { type MouseEvent, useRef, useState } from 'react'

import { AccountError } from '@/api/accounts'
import { catalogError, createTool, editTool, tools } from '@/api/catalog'
import type { CurrentUser, ProjectView, ToolOutput } from '@/api/schema.gen'
import { BaseRevision, CatalogCard, CatalogEditHeading, CatalogForm } from '@/features/catalog/catalog-form'
import {
  CatalogFailureNotice,
  CatalogLoadingNotice,
  CatalogMissingItemNotice,
  CatalogProjectNotices,
  CatalogRefusalNotice,
} from '@/features/catalog/catalog-notice'
import { refusalNotice } from '@/features/catalog/catalog-refusal'
import { Input } from '@/ui/input'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'
import { Textarea } from '@/ui/textarea'

interface FieldErrors {
  name?: string
  purpose?: string
  browser?: string
  body?: string
}

export function ToolForm({ userId, project, current }: { userId: string; project: ProjectView; current?: ToolOutput }) {
  const [initial] = useState(current)
  // 편집 중 재조회로 최신 리비전이 바뀌어도 저장 기준과 기본값은 폼을 연 시점 값으로 유지한다.
  const [name, setName] = useState(initial?.name ?? '')
  const [purpose, setPurpose] = useState(initial?.purpose ?? '')
  const [browser, setBrowser] = useState(initial ? (initial.requiresBrowserSession ? 'yes' : 'no') : '')
  const [body, setBody] = useState(initial?.bodyMarkdown ?? '')
  const [errors, setErrors] = useState<FieldErrors>({})
  const nameInput = useRef<HTMLInputElement>(null)
  const purposeInput = useRef<HTMLTextAreaElement>(null)
  const browserTrigger = useRef<HTMLButtonElement>(null)
  const bodyInput = useRef<HTMLTextAreaElement>(null)

  function clearError(field: keyof FieldErrors) {
    setErrors((old) => (old[field] ? { ...old, [field]: undefined } : old))
  }

  function save() {
    const input = {
      name,
      purpose,
      requiresBrowserSession: browser === 'yes',
      bodyMarkdown: body,
    }
    return initial
      ? editTool(project.id, initial.id, { ...input, expectedRevision: initial.revision })
      : createTool(project.id, input)
  }

  function validate() {
    const next: FieldErrors = {}
    if (!name.trim()) next.name = '이름을 입력하세요'
    if (!purpose.trim()) next.purpose = '용도를 입력하세요'
    if (!browser) next.browser = '브라우저가 필요한지 선택하세요'
    if (!body.trim()) next.body = '사용법을 입력하세요'
    setErrors(next)
    if (next.name) {
      nameInput.current?.focus()
      return false
    }
    if (next.purpose) {
      purposeInput.current?.focus()
      return false
    }
    if (next.browser) {
      browserTrigger.current?.focus()
      return false
    }
    if (next.body) {
      bodyInput.current?.focus()
      return false
    }
    return true
  }

  function handleError(error: unknown) {
    if (error instanceof AccountError && error.code === 'TOOL_NAME_TAKEN') {
      setErrors((old) => ({ ...old, name: catalogError(error) }))
      nameInput.current?.focus()
      return true
    }
    return false
  }

  return (
    <CatalogForm
      title={initial ? `${initial.name} 편집` : '새 Tool'}
      kind="tool"
      project={project}
      creating={!initial}
      save={save}
      refresh={[tools(userId, project.id).queryKey]}
      validate={validate}
      noValidate
      onError={handleError}
    >
      <CatalogCard>
        {initial && <BaseRevision revision={initial.revision} />}
        <div className="flex min-w-0 flex-col gap-2">
          <label htmlFor="tool-name" className="text-sm leading-5 font-medium">
            이름
          </label>
          <Input
            id="tool-name"
            ref={nameInput}
            name="name"
            maxLength={100}
            value={name}
            onChange={(event) => {
              setName(event.target.value)
              clearError('name')
            }}
            aria-invalid={errors.name ? true : undefined}
            aria-describedby={errors.name ? 'tool-name-error' : undefined}
          />
          {errors.name && (
            <p id="tool-name-error" className="text-destructive text-sm leading-5 font-normal">
              {errors.name}
            </p>
          )}
        </div>
      </CatalogCard>
      <CatalogCard>
        <div className="flex min-w-0 flex-col gap-1.5">
          <label htmlFor="tool-purpose" className="text-sm leading-5 font-normal">
            용도
          </label>
          <Textarea
            id="tool-purpose"
            ref={purposeInput}
            name="purpose"
            maxLength={100}
            value={purpose}
            onChange={(event) => {
              setPurpose(event.target.value)
              clearError('purpose')
            }}
            aria-invalid={errors.purpose ? true : undefined}
            aria-describedby={errors.purpose ? 'tool-purpose-error' : undefined}
            className="min-h-[68px] font-mono text-sm leading-5"
          />
          {errors.purpose && (
            <p id="tool-purpose-error" className="text-danger-foreground text-xs leading-4 font-normal">
              {errors.purpose}
            </p>
          )}
        </div>
        <SelectField className="flex min-w-0 flex-col gap-2">
          <span className="text-sm leading-5 font-medium">실행에 필요한 브라우저</span>
          <Select
            name="browser"
            value={browser}
            onValueChange={(value) => {
              setBrowser(value)
              clearError('browser')
            }}
          >
            <SelectTrigger
              ref={browserTrigger}
              aria-label="실행에 필요한 브라우저"
              aria-invalid={errors.browser ? true : undefined}
              aria-describedby={errors.browser ? 'tool-browser-error' : undefined}
              className="h-8 w-full"
            >
              <SelectValue placeholder="필요 여부 선택" />
            </SelectTrigger>
            <SelectContent aria-label="실행에 필요한 브라우저">
              <SelectItem value="yes">필요</SelectItem>
              <SelectItem value="no">불필요</SelectItem>
            </SelectContent>
          </Select>
          {errors.browser && (
            <p id="tool-browser-error" className="text-danger-foreground text-sm leading-5 font-normal">
              브라우저가 필요한지 선택하세요
            </p>
          )}
        </SelectField>
        <div className="flex min-w-0 flex-col gap-1.5">
          <label htmlFor="tool-body" className="text-sm leading-5 font-normal">
            사용법
          </label>
          <Textarea
            id="tool-body"
            ref={bodyInput}
            name="body"
            maxLength={60000}
            value={body}
            onChange={(event) => {
              setBody(event.target.value)
              clearError('body')
            }}
            aria-invalid={errors.body ? true : undefined}
            aria-describedby={errors.body ? 'tool-body-error' : undefined}
            className="min-h-[400px] font-mono text-sm leading-5"
          />
          {errors.body && (
            <p id="tool-body-error" className="text-danger-foreground text-xs leading-4 font-normal">
              {errors.body}
            </p>
          )}
        </div>
      </CatalogCard>
    </CatalogForm>
  )
}

export function ToolCreatePage({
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
    <section className="flex min-w-0 flex-1 flex-col gap-4">
      {project ? (
        <ToolForm userId={user.id} project={project} />
      ) : (
        <>
          <CatalogEditHeading title="새 Tool" />
          <CatalogProjectNotices
            user={user}
            projects={projects}
            projectsError={projectsError}
            missingProject={missingProject}
          />
        </>
      )}
    </section>
  )
}

function ToolEditScreen({ userId, project, itemId }: { userId: string; project: ProjectView; itemId: string }) {
  const definitions = useQuery({ ...tools(userId, project.id), retry: false })
  const container = useRef<HTMLDivElement>(null)
  const refusal = refusalNotice(definitions.error)
  const [accessBlocked, setAccessBlocked] = useState(false)
  const loading =
    (definitions.isFetching && (definitions.isError || !definitions.data)) ||
    (!definitions.isError && !definitions.data)
  if (refusal && !accessBlocked) setAccessBlocked(true)
  if (definitions.isSuccess && accessBlocked) setAccessBlocked(false)

  function retry(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    void definitions.refetch({ cancelRefetch: false })
    container.current?.focus()
  }

  let content
  if (refusal) {
    content = <CatalogRefusalNotice error={definitions.error} />
  } else if (loading) {
    content = <CatalogLoadingNotice />
  } else if (!definitions.data || (accessBlocked && definitions.isError)) {
    content = <CatalogFailureNotice kind="tool" onRetry={retry} />
  } else {
    const current = definitions.data.find((tool) => tool.id === itemId)
    content = current ? (
      <ToolForm key={current.id} userId={userId} project={project} current={current} />
    ) : (
      <CatalogMissingItemNotice />
    )
  }

  return (
    <section className="flex min-w-0 flex-1 flex-col gap-4">
      <div
        ref={container}
        tabIndex={-1}
        className="flex min-w-0 flex-1 flex-col gap-4 outline-none focus-visible:outline-none"
      >
        {content}
      </div>
    </section>
  )
}

export function ToolEditPage({
  user,
  project,
  projects,
  projectsError,
  missingProject,
  toolId,
}: {
  user: CurrentUser
  project: ProjectView | null
  projects: ProjectView[] | undefined
  projectsError: unknown
  missingProject: boolean
  toolId: string
}) {
  if (!project) {
    return (
      <section className="flex min-w-0 flex-1 flex-col gap-4">
        <CatalogProjectNotices
          user={user}
          projects={projects}
          projectsError={projectsError}
          missingProject={missingProject}
        />
      </section>
    )
  }
  return <ToolEditScreen key={`${project.id}:${toolId}`} userId={user.id} project={project} itemId={toolId} />
}
