import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'

import { AccountError } from '@/api/accounts'
import { catalogError, createTool, editTool, toolDetail, toolEditQuery, tools } from '@/api/catalog'
import type { ProjectView, ToolDetail } from '@/api/schema.gen'
import { DefinitionDiff } from '@/domain/definition-diff'
import { CatalogEditLookup, CatalogProjectPage, type CatalogProjectProps } from '@/features/catalog/catalog-edit-page'
import { BaseRevision, CatalogForm } from '@/features/catalog/catalog-form'
import { CatalogMissingDetailNotice } from '@/features/catalog/catalog-notice'
import { isMissingCatalogItem } from '@/features/catalog/catalog-refusal'
import { MarkdownField } from '@/features/catalog/markdown-field'
import { Input } from '@/ui/input'
import { revealErrorInMain } from '@/ui/main-scroll'
import { SectionCard } from '@/ui/section-card'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'
import { Textarea } from '@/ui/textarea'

interface FieldErrors {
  name?: string
  purpose?: string
  browser?: string
  body?: string
}

type ToolFocusTarget = 'name' | 'purpose' | 'browser' | 'body'

const focusErrorIds: Record<ToolFocusTarget, string> = {
  name: 'tool-name-error',
  purpose: 'tool-purpose-error',
  browser: 'tool-browser-error',
  body: 'tool-body-error',
}

function ToolForm({
  userId,
  project,
  current,
  withheld = false,
}: {
  userId: string
  project: ProjectView
  current?: ToolDetail
  withheld?: boolean
}) {
  // 편집 중 재조회로 최신 리비전이 바뀌어도 저장 기준과 기본값은 폼을 연 시점 값으로 유지한다.
  const [initial] = useState(current)
  const [name, setName] = useState(initial?.name ?? '')
  const [purpose, setPurpose] = useState(initial?.purpose ?? '')
  const [browser, setBrowser] = useState(initial ? (initial.requiresBrowserSession ? 'yes' : 'no') : '')
  const [body, setBody] = useState(initial?.bodyMarkdown ?? '')
  const [bodyPreview, setBodyPreview] = useState(false)
  const [focusRequest, setFocusRequest] = useState<{ seq: number; target: ToolFocusTarget } | null>(null)
  const focusSequence = useRef(0)
  const [errors, setErrors] = useState<FieldErrors>({})
  const [browserOpen, setBrowserOpen] = useState(false)
  if (withheld && browserOpen) setBrowserOpen(false)
  const nameInput = useRef<HTMLInputElement>(null)
  const purposeInput = useRef<HTMLTextAreaElement>(null)
  const browserTrigger = useRef<HTMLButtonElement>(null)
  const bodyInput = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    if (!focusRequest) return
    const target =
      focusRequest.target === 'name'
        ? nameInput.current
        : focusRequest.target === 'purpose'
          ? purposeInput.current
          : focusRequest.target === 'browser'
            ? browserTrigger.current
            : bodyInput.current
    target?.focus({ preventScroll: true })
    revealErrorInMain(target, document.getElementById(focusErrorIds[focusRequest.target]))
  }, [focusRequest])

  function requestFocus(target: ToolFocusTarget) {
    focusSequence.current += 1
    setFocusRequest({ seq: focusSequence.current, target })
  }

  function clearError(field: keyof FieldErrors) {
    setErrors((old) => (old[field] ? { ...old, [field]: undefined } : old))
  }

  function save(_form: FormData, latest?: ToolDetail) {
    const input = {
      name,
      purpose,
      requiresBrowserSession: browser === 'yes',
      bodyMarkdown: body,
    }
    return initial
      ? editTool(project.id, initial.id, { ...input, expectedRevision: latest?.revision ?? initial.revision })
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
      requestFocus('name')
      return false
    }
    if (next.purpose) {
      requestFocus('purpose')
      return false
    }
    if (next.browser) {
      requestFocus('browser')
      return false
    }
    if (next.body) {
      if (bodyPreview) setBodyPreview(false)
      requestFocus('body')
      return false
    }
    return true
  }

  function handleError(error: unknown) {
    if (error instanceof AccountError && error.code === 'TOOL_NAME_TAKEN') {
      setErrors((old) => ({ ...old, name: catalogError(error) }))
      requestFocus('name')
      return true
    }
    return false
  }

  const dirty =
    name !== (initial?.name ?? '') ||
    purpose !== (initial?.purpose ?? '') ||
    browser !== (initial ? (initial.requiresBrowserSession ? 'yes' : 'no') : '') ||
    body !== (initial?.bodyMarkdown ?? '')

  return (
    <CatalogForm<ToolDetail>
      dirty={dirty}
      withheld={withheld}
      title={initial ? `${initial.name} 편집` : '새 Tool'}
      kind="tool"
      userId={userId}
      project={project}
      itemId={initial?.id}
      creating={!initial}
      baseRevision={initial?.revision}
      loadLatest={initial ? (signal) => toolDetail(project.id, initial.id, signal) : undefined}
      compare={initial ? (latest) => <DefinitionDiff kind="tool" before={initial} after={latest} /> : undefined}
      save={save}
      refresh={[tools(userId, project.id).queryKey]}
      validate={validate}
      noValidate
      onError={handleError}
    >
      {(saving) => (
        <>
          <SectionCard>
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
                readOnly={saving}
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
          </SectionCard>
          <SectionCard>
            <div className="flex min-w-0 flex-col gap-1.5">
              <label htmlFor="tool-purpose" className="text-sm leading-5 font-normal">
                용도
              </label>
              <Textarea
                id="tool-purpose"
                ref={purposeInput}
                name="purpose"
                maxLength={100}
                readOnly={saving}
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
                open={browserOpen && !saving}
                onOpenChange={(open) => setBrowserOpen(!saving && open)}
                onValueChange={(value) => {
                  if (saving) return
                  setBrowser(value)
                  clearError('browser')
                }}
              >
                <SelectTrigger
                  ref={browserTrigger}
                  aria-label="실행에 필요한 브라우저"
                  aria-invalid={errors.browser ? true : undefined}
                  aria-describedby={errors.browser ? 'tool-browser-error' : undefined}
                  aria-disabled={saving || undefined}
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
                  {errors.browser}
                </p>
              )}
            </SelectField>
            <MarkdownField
              id="tool-body"
              name="body"
              label="사용법"
              maxLength={60000}
              readOnly={saving}
              value={body}
              onChange={(value) => {
                setBody(value)
                clearError('body')
              }}
              preview={bodyPreview}
              onPreviewChange={setBodyPreview}
              minHeightClassName="min-h-[400px]"
              inputRef={bodyInput}
              error={errors.body}
              errorId="tool-body-error"
            />
          </SectionCard>
        </>
      )}
    </CatalogForm>
  )
}

export function ToolCreatePage({ user, project, projects, projectsError, missingProject }: CatalogProjectProps) {
  return (
    <CatalogProjectPage
      title="새 Tool"
      user={user}
      project={project}
      projects={projects}
      projectsError={projectsError}
      missingProject={missingProject}
    >
      {(project) => <ToolForm key={project.id} userId={user.id} project={project} />}
    </CatalogProjectPage>
  )
}

function ToolEditQuery({ userId, project, itemId }: { userId: string; project: ProjectView; itemId: string }) {
  const options = toolEditQuery(userId, project.id, itemId)
  const selected = useQuery({ ...options, staleTime: 0, gcTime: 0, retry: false })
  return (
    <CatalogEditLookup
      queryKey={options.queryKey}
      query={selected}
      item={selected.data}
      keepInput
      renderMissing={(error) =>
        selected.data === undefined && isMissingCatalogItem(error) ? (
          <CatalogMissingDetailNotice kind="tool" project={project.key} itemId={itemId} />
        ) : null
      }
      renderForm={(tool, withheld) => (
        <ToolForm key={tool.id} userId={userId} project={project} current={tool} withheld={withheld} />
      )}
    />
  )
}

export function ToolEditPage({
  user,
  project,
  projects,
  projectsError,
  missingProject,
  toolId,
}: CatalogProjectProps & {
  toolId: string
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
        <ToolEditQuery key={`${project.id}:${toolId}`} userId={user.id} project={project} itemId={toolId} />
      )}
    </CatalogProjectPage>
  )
}
