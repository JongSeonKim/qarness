import { useQuery } from '@tanstack/react-query'
import { type MouseEvent, useEffect, useMemo, useRef, useState } from 'react'

import { caseDetail, caseEditQuery, createCase, editCase, projectList, testCases, tools } from '@/api/catalog'
import type { CaseDetail, ProjectView } from '@/api/schema.gen'
import { categories } from '@/domain/catalog-filter'
import { DefinitionDiff } from '@/domain/definition-diff'
import { CatalogEditLookup, CatalogProjectPage, type CatalogProjectProps } from '@/features/catalog/catalog-edit-page'
import { BaseRevision, CatalogForm } from '@/features/catalog/catalog-form'
import { refusalNotice } from '@/features/catalog/catalog-refusal'
import { MarkdownField, SaveShortcutInput } from '@/features/catalog/markdown-field'
import { StepEditor, type StepEditorHandle } from '@/features/catalog/step-editor'
import { ToolPicker } from '@/features/catalog/tool-picker'
import { Button } from '@/ui/button'
import { Checkbox } from '@/ui/checkbox'
import { Popover, PopoverContent, PopoverTrigger } from '@/ui/popover'
import { SectionCard } from '@/ui/section-card'

import { CatalogRefusalNotice } from './catalog-notice'
import { categoryError, cleanCategory } from './category-input'
import { CategoryPicker } from './category-picker'

function CaseForm({ userId, project, current }: { userId: string; project: ProjectView; current?: CaseDetail }) {
  // 편집 중 재조회로 최신 리비전이 바뀌어도 저장 기준과 기본값은 폼을 연 시점 값으로 유지한다.
  const [initial] = useState(current)
  const cases = useQuery({ ...testCases(userId, project.id), retry: false })
  const names = useMemo(() => categories(cases.data ?? []), [cases.data])
  const [category, setCategory] = useState(initial?.category ?? '')
  const available = useQuery({ ...tools(userId, project.id), retry: false })
  const toolsRefusal = refusalNotice(available.error)
  const toolsFailed = available.isError && available.data === undefined && !toolsRefusal
  const [retriedTools, setRetriedTools] = useState(false)
  const retryingTools = retriedTools && available.data === undefined && !available.isSuccess
  const toolsArea = useRef<HTMLFieldSetElement>(null)
  const nameInput = useRef<HTMLInputElement>(null)
  const stepEditor = useRef<StepEditorHandle>(null)
  const [name, setName] = useState(initial?.name ?? '')
  const [outline, setOutline] = useState(initial?.outlineMarkdown ?? '')
  const [outlineOpen, setOutlineOpen] = useState(() => (initial?.outlineMarkdown ?? '').trim() !== '')
  const [outlinePreview, setOutlinePreview] = useState(false)
  const [exclusive, setExclusive] = useState(initial?.exclusiveRun ?? false)
  const [toolIds, setToolIds] = useState(() => [...new Set(initial?.toolIds ?? [])])
  const showTools =
    toolsFailed || retryingTools || !!available.data?.length || (available.data !== undefined && toolIds.length > 0)
  const toolsWereShown = useRef(showTools)
  const focusInTools = useRef(false)
  const [nameError, setNameError] = useState(false)
  useEffect(() => {
    const wasShown = toolsWereShown.current
    toolsWereShown.current = showTools
    if (!wasShown || showTools) return
    const shouldRestore = focusInTools.current
    focusInTools.current = false
    if (!shouldRestore || !nameInput.current) return
    const active = document.activeElement
    if (active === document.body || active === document.documentElement) nameInput.current.focus()
  }, [showTools])
  useEffect(() => {
    if (!showTools) return
    const inside = (target: EventTarget | null) =>
      target instanceof Element &&
      (Boolean(toolsArea.current?.contains(target)) || target.closest('[data-tool-picker]') !== null)
    focusInTools.current = inside(document.activeElement)
    const handleFocus = (event: FocusEvent) => {
      focusInTools.current = inside(event.target)
    }
    const handleBlur = (event: FocusEvent) => {
      if (event.relatedTarget) {
        focusInTools.current = inside(event.relatedTarget)
        return
      }
      const target = event.target
      queueMicrotask(() => {
        if (target instanceof Element && target.isConnected) focusInTools.current = false
      })
    }
    document.addEventListener('focusin', handleFocus)
    document.addEventListener('focusout', handleBlur)
    return () => {
      document.removeEventListener('focusin', handleFocus)
      document.removeEventListener('focusout', handleBlur)
    }
  }, [showTools])

  function retryTools(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    setRetriedTools(true)
    toolsArea.current?.focus()
    void available.refetch({ cancelRefetch: false })
  }

  function validate() {
    const nameMissing = !name.trim()
    setNameError(nameMissing)
    const stepsValid = stepEditor.current?.validate({ focus: !nameMissing }) ?? true
    if (nameMissing) {
      nameInput.current?.focus()
      return false
    }
    return stepsValid
  }

  function save(_form: FormData, latest?: CaseDetail) {
    const steps = stepEditor.current?.getSteps() ?? []
    const keptStepNos = latest ? new Set(latest.steps.map((step) => step.stepNo)) : null
    const input = {
      name,
      category: cleanCategory(category) || null,
      outlineMarkdown: outline,
      exclusiveRun: exclusive,
      steps: keptStepNos
        ? steps.map((step) =>
            typeof step.stepNo === 'number' && !keptStepNos.has(step.stepNo)
              ? { title: step.title, bodyMarkdown: step.bodyMarkdown }
              : step,
          )
        : steps,
      toolIds,
    }
    return initial
      ? editCase(project.id, initial.id, { ...input, expectedRevision: latest?.revision ?? initial.revision })
      : createCase(project.id, input)
  }

  if (refusalNotice(cases.error)) return <CatalogRefusalNotice error={cases.error} />
  return (
    <CatalogForm<CaseDetail>
      title={initial ? `${initial.key} ${initial.name} 편집` : '새 TC'}
      kind="tc"
      userId={userId}
      project={project}
      itemId={initial?.id}
      creating={!initial}
      baseRevision={initial?.revision}
      loadLatest={initial ? (signal) => caseDetail(project.id, initial.id, signal) : undefined}
      compare={
        initial
          ? (latest) => <DefinitionDiff kind="tc" before={initial} after={latest} tools={available.data} />
          : undefined
      }
      save={save}
      refresh={[testCases(userId, project.id).queryKey, projectList(userId).queryKey]}
      validate={validate}
      noValidate
      saveDisabled={available.data === undefined || !!categoryError(category)}
      loadError={toolsRefusal ? available.error : cases.error}
    >
      {(saving) => (
        <div className="grid min-w-0 gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
          <div className="flex min-w-0 flex-col gap-4">
            <SectionCard>
              {initial && <BaseRevision revision={initial.revision} />}
              <div className="flex min-w-0 flex-col gap-2">
                <label htmlFor="tc-name" className="text-sm leading-5 font-medium">
                  이름
                </label>
                <SaveShortcutInput
                  id="tc-name"
                  ref={nameInput}
                  name="name"
                  maxLength={100}
                  readOnly={saving}
                  value={name}
                  onChange={(event) => {
                    setName(event.target.value)
                    if (event.target.value.trim()) setNameError(false)
                  }}
                  aria-invalid={nameError ? true : undefined}
                  aria-describedby={nameError ? 'tc-name-error' : undefined}
                />
                {nameError && (
                  <p id="tc-name-error" className="text-destructive text-sm leading-5 font-normal">
                    이름을 입력하세요
                  </p>
                )}
              </div>
              <CategoryPicker names={names} value={category} onChange={setCategory} readOnly={saving} />
            </SectionCard>
            <StepEditor ref={stepEditor} initialSteps={initial?.steps} locked={saving} />
          </div>
          <div className="flex min-w-0 flex-col gap-4">
            {showTools && (
              <SectionCard>
                <fieldset
                  ref={toolsArea}
                  tabIndex={-1}
                  aria-label="참조 Tool"
                  className="m-0 flex min-w-0 flex-col gap-4 border-0 p-0 outline-none focus-visible:outline-none"
                >
                  <p className="text-sm leading-5 font-semibold">참조 Tool</p>
                  <p className="text-muted-foreground text-xs leading-4">Tool 변경은 새 실행부터 적용됩니다.</p>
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
                  ) : retryingTools ? (
                    <p role="status">불러오는 중</p>
                  ) : (
                    <ToolPicker
                      tools={available.data ?? []}
                      selectedIds={toolIds}
                      onChange={setToolIds}
                      saving={saving}
                    />
                  )}
                </fieldset>
              </SectionCard>
            )}
            <SectionCard>
              <Button
                variant="ghost"
                type="button"
                className="aria-expanded:hover:bg-muted self-start aria-expanded:bg-transparent"
                aria-expanded={outlineOpen}
                aria-controls="tc-outline-panel"
                onClick={() => setOutlineOpen((open) => !open)}
              >
                개요 (선택)
              </Button>
              {outlineOpen && (
                <div id="tc-outline-panel" className="flex min-w-0 flex-col">
                  <MarkdownField
                    id="tc-outline"
                    name="outline"
                    label="개요"
                    groupLabel="개요 보기"
                    maxLength={60000}
                    readOnly={saving}
                    value={outline}
                    onChange={setOutline}
                    preview={outlinePreview}
                    onPreviewChange={setOutlinePreview}
                    minHeightClassName="min-h-[130px]"
                    labelGapClassName="mb-2"
                  />
                </div>
              )}
            </SectionCard>
            <SectionCard aria-label="실행 설정">
              <div className="flex min-w-0 items-center gap-2">
                <Checkbox
                  id="tc-exclusive"
                  checked={exclusive}
                  aria-disabled={saving || undefined}
                  onCheckedChange={(checked) => {
                    if (!saving) setExclusive(checked === true)
                  }}
                />
                <label htmlFor="tc-exclusive" className="cursor-pointer text-sm leading-5 font-normal">
                  단독 실행
                </label>
              </div>
              <div className="self-start">
                <Popover>
                  <PopoverTrigger asChild>
                    <Button variant="ghost" type="button">
                      단독 실행 도움말
                    </Button>
                  </PopoverTrigger>
                  <PopoverContent align="start" sideOffset={10} className="w-[320px] max-w-[calc(100vw-32px)]">
                    <div className="flex flex-col gap-3 text-sm leading-5">
                      <p>
                        이 TC를 실행하는 사람의 다른 실행이 모두 끝나면 이 TC만 시작합니다. 이 TC가 끝날 때까지 그
                        사람의 다음 실행은 기다립니다.
                      </p>
                      <p>실행 한도를 시험하거나 공용 데이터를 바꿔 다른 실행과 겹치면 결과가 달라지는 TC에 켜세요.</p>
                    </div>
                  </PopoverContent>
                </Popover>
              </div>
            </SectionCard>
          </div>
        </div>
      )}
    </CatalogForm>
  )
}

export function CaseCreatePage({ user, project, projects, projectsError, missingProject }: CatalogProjectProps) {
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
  const options = caseEditQuery(userId, project.id, itemId)
  const selected = useQuery({ ...options, staleTime: 0, gcTime: 0, retry: false })
  return (
    <CatalogEditLookup
      queryKey={options.queryKey}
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
}: CatalogProjectProps & {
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
