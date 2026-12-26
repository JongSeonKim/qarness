import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { ExternalLink } from 'lucide-react'
import {
  type MouseEvent,
  type ReactNode,
  type RefObject,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from 'react'
import { toast } from 'sonner'

import { AccountError, isCovered, keepsAccount, mayFollowUp, tabUser } from '@/api/accounts'
import {
  caseDetail,
  caseEditQuery,
  catalogError,
  createCase,
  editCase,
  projectList,
  tcCategories,
  testCases,
  tools,
} from '@/api/catalog'
import type { CaseDetail, CaseInput, ProjectView } from '@/api/schema.gen'
import { categoryKey, categoryLabel, DELETED_CATEGORY_MESSAGE, sortCategories } from '@/domain/category'
import { DefinitionDiff } from '@/domain/definition-diff'
import { confirmSession, useEnvironment, useServerConnection } from '@/domain/environment-context'
import { useTcCategories } from '@/domain/tc-categories'
import { WriteLink } from '@/domain/write-link'
import {
  CatalogEditLookup,
  CatalogProjectPage,
  type CatalogProjectProps,
  EditFailureNotice,
  EditLoadingNotice,
} from '@/features/catalog/catalog-edit-page'
import { BaseRevision, CatalogForm } from '@/features/catalog/catalog-form'
import { isCatalogAccessDenied, isMissingCatalogItem } from '@/features/catalog/catalog-refusal'
import { MarkdownField } from '@/features/catalog/markdown-field'
import { StepEditor, type StepEditorHandle } from '@/features/catalog/step-editor'
import { Alert } from '@/ui/alert'
import { Button } from '@/ui/button'
import { Checkbox } from '@/ui/checkbox'
import { Input } from '@/ui/input'
import { revealErrorInMain, revealInMain } from '@/ui/main-scroll'
import { Popover, PopoverContent, PopoverTrigger } from '@/ui/popover'
import { SectionCard } from '@/ui/section-card'
import { TagPicker } from '@/ui/tag-picker'

import { type CaseDraft, CaseDraftContext } from './case-draft'
import { CatalogMissingDetailNotice, CatalogRefusalNotice } from './catalog-notice'
const MAX_CATEGORIES = 10
const CREATE_REPLAY_NOTICE = 'tc-create-replay'

function mayHaveCreated(error: unknown) {
  return !(error instanceof AccountError) || !error.answered || error.status >= 500
}

function CreateReplayNotice({ detail, onContinue }: { detail: CaseDetail | null; onContinue: () => void }) {
  const { offlineButton } = useServerConnection()
  const ref = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    ref.current?.focus({ preventScroll: true })
    revealInMain(ref.current)
  }, [])

  return (
    <Alert ref={ref} variant="warning" id={CREATE_REPLAY_NOTICE} tabIndex={-1} className="gap-2 break-words">
      <p>
        {detail
          ? `앞서 보낸 내용으로 이미 만들었습니다(${detail.key}). 고친 내용은 저장하지 않았습니다.`
          : '앞서 보낸 내용으로 이미 만들었습니다. 고친 내용은 저장하지 않았고, TC 목록으로 가면 사라집니다. 필요한 내용을 먼저 복사하세요.'}
      </p>
      <div>
        <Button
          type="button"
          variant="outline"
          onClick={onContinue}
          {...(detail ? offlineButton('outline') : undefined)}
        >
          {detail ? `${detail.key} 편집에서 이어 쓰기` : 'TC 목록 보기'}
        </Button>
      </div>
    </Alert>
  )
}

/** 서버가 분류와 Tool의 순서를 구분하지 않아 고른 항목만 비교한다. */
function sameIds(left: string[], right: string[]) {
  return left.length === right.length && left.every((id) => right.includes(id))
}

function CategoryField({
  project,
  isAdmin,
  categories,
  selectedIds,
  knownNames,
  onToggle,
  locked,
  error,
  picker,
}: {
  project: ProjectView
  isAdmin: boolean
  categories: { id: string; name: string }[] | undefined
  selectedIds: string[]
  knownNames: ReadonlyMap<string, string>
  onToggle: (id: string) => void
  locked: boolean
  error: string | null
  picker: RefObject<{ showError: () => void } | null>
}) {
  const current = new Map((categories ?? []).map((item) => [item.id, item.name]))
  const chosen = sortCategories(selectedIds.map((id) => ({ id, name: current.get(id) ?? knownNames.get(id) ?? id })))
  const lead = categories?.length ? '원하는 분류가 없으면 ' : '아직 분류가 없습니다. '
  return (
    <TagPicker
      label="분류 (선택)"
      placeholder="분류 선택"
      options={sortCategories(categories ?? []).map((item) => ({ id: item.id, label: categoryLabel(item.name) }))}
      tags={chosen.map((item) => ({
        id: item.id,
        label: categoryLabel(item.name),
        // 목록을 읽지 못한 것은 삭제로 보지 않는다.
        note: categories && !current.has(item.id) ? '삭제됨' : undefined,
      }))}
      onToggle={onToggle}
      searchKey={categoryKey}
      noMatch="찾는 분류가 없습니다."
      noneLeft="더 고를 수 있는 분류가 없습니다."
      locked={locked}
      limit={MAX_CATEGORIES}
      limitNotice="최대 10개까지 고를 수 있습니다."
      guidance={
        categories &&
        (isAdmin ? (
          <>
            {lead}
            <WriteLink
              to="/admin/projects/$projectId"
              params={{ projectId: project.id }}
              hash="s-tc-categories"
              target="_blank"
              // 새 탭이 로그인한 탭의 정보를 이어받아야 거기서 분류를 추가할 수 있다.
              rel="opener"
              aria-label="프로젝트 설정(새 탭)"
              className="text-link inline-flex items-center gap-1 align-baseline underline underline-offset-4"
            >
              프로젝트 설정
              <ExternalLink aria-hidden="true" className="size-3.5" />
            </WriteLink>
            에서 추가하세요.
          </>
        ) : (
          `${lead}관리자에게 요청하세요.`
        ))
      }
      error={error}
      inputRef={picker}
    />
  )
}

function CaseForm({
  userId,
  isAdmin,
  project,
  current,
  draft,
  withheld: detailWithheld = false,
}: {
  userId: string
  isAdmin: boolean
  project: ProjectView
  current?: CaseDetail
  draft?: CaseDraft
  /** TC 상세의 접근이 거절돼 바깥에서 폼을 감춘 상태다. */
  withheld?: boolean
}) {
  // 편집 중 재조회로 최신 리비전이 바뀌어도 저장 기준과 기본값은 폼을 연 시점 값으로 유지한다.
  const [initial] = useState(draft?.base ?? current)
  const [createKey] = useState(() => (current ? null : crypto.randomUUID()))
  const firstAttempt = useRef<{ input: CaseInput; stepKeys: string[] } | null>(null)
  const [replayed, setReplayed] = useState<{ detail: CaseDetail | null; stepNos: Map<string, number> } | null>(null)
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const draftScope = useContext(CaseDraftContext)
  const { reloadSession } = useEnvironment()
  const createRequest = useRef<AbortController | null>(null)
  const createToastId = useId()
  useEffect(
    () => () => {
      createRequest.current?.abort()
      toast.dismiss(createToastId)
    },
    [createToastId],
  )
  const categoryList = useTcCategories(userId, project.id)
  const [categoryIds, setCategoryIds] = useState(() => draft?.input.categoryIds ?? initial?.categoryIds ?? [])
  // 목록에서 사라진 선택도 마지막으로 알던 이름을 보인다.
  const [knownNames, setKnownNames] = useState(
    () => new Map(initial?.categories.map((item) => [item.id, item.name]) ?? []),
  )
  const [seenCategories, setSeenCategories] = useState<typeof categoryList.data>(undefined)
  if (categoryList.data !== seenCategories) {
    setSeenCategories(categoryList.data)
    setKnownNames(new Map([...knownNames, ...(categoryList.data?.map((item) => [item.id, item.name] as const) ?? [])]))
  }
  const [saveRejected, setSaveRejected] = useState(false)
  const [helpOpen, setHelpOpen] = useState(false)
  const accessArea = useRef<HTMLDivElement>(null)
  const categoryPicker = useRef<{ showError: () => void }>(null)
  const activeIds = categoryList.data && new Set(categoryList.data.map((item) => item.id))
  const hasDeleted = !!activeIds && categoryIds.some((id) => !activeIds.has(id))
  // 거절 직후 다시 읽는 중이거나 읽지 못했어도 안내를 지우지 않는다.
  const categoryError =
    saveRejected && (hasDeleted || categoryList.isFetching || categoryList.isError) ? DELETED_CATEGORY_MESSAGE : null

  function rejectDeletedCategory() {
    setSaveRejected(true)
    categoryPicker.current?.showError()
  }

  function toggleCategory(id: string) {
    setCategoryIds((ids) => (ids.includes(id) ? ids.filter((value) => value !== id) : [...ids, id]))
  }
  const available = useQuery({ ...tools(userId, project.id), retry: false })
  const toolsRefusal = isCatalogAccessDenied(available.error)
  const toolsFailed = available.isError && available.data === undefined && !toolsRefusal
  const [retriedTools, setRetriedTools] = useState(false)
  const retryingTools = retriedTools && available.data === undefined && !available.isSuccess
  const toolsArea = useRef<HTMLFieldSetElement>(null)
  const nameInput = useRef<HTMLInputElement>(null)
  const [nameFocusRequest, setNameFocusRequest] = useState(0)
  const stepEditor = useRef<StepEditorHandle>(null)
  const [name, setName] = useState(draft?.input.name ?? initial?.name ?? '')
  const [outline, setOutline] = useState(draft?.input.outlineMarkdown ?? initial?.outlineMarkdown ?? '')
  const [outlineOpen, setOutlineOpen] = useState(() => outline.trim() !== '')
  const [outlinePreview, setOutlinePreview] = useState(false)
  const [exclusive, setExclusive] = useState(draft?.input.exclusiveRun ?? initial?.exclusiveRun ?? false)
  const [toolIds, setToolIds] = useState(() => [...new Set(draft?.input.toolIds ?? initial?.toolIds ?? [])])
  const hasToolControls =
    toolsFailed || retryingTools || !!available.data?.length || (available.data !== undefined && toolIds.length > 0)
  const showTools = hasToolControls || available.data !== undefined
  const hadToolControls = useRef(hasToolControls)
  const focusInTools = useRef(false)
  const [nameError, setNameError] = useState(false)
  useEffect(() => {
    if (nameFocusRequest === 0) return
    nameInput.current?.focus({ preventScroll: true })
    revealErrorInMain(nameInput.current, document.getElementById('tc-name-error'))
  }, [nameFocusRequest])
  useEffect(() => {
    const hadControls = hadToolControls.current
    hadToolControls.current = hasToolControls
    if (!hadControls || hasToolControls) return
    const shouldRestore = focusInTools.current
    focusInTools.current = false
    if (!shouldRestore || !nameInput.current) return
    const active = document.activeElement
    if (active === document.body || active === document.documentElement || active === toolsArea.current)
      nameInput.current.focus()
  }, [hasToolControls])
  useEffect(() => {
    if (!hasToolControls) return
    const inside = (target: EventTarget | null) =>
      target instanceof Element && Boolean(toolsArea.current?.contains(target))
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
  }, [hasToolControls])

  function retryTools(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    setRetriedTools(true)
    toolsArea.current?.focus()
    void available.refetch({ cancelRefetch: false })
  }

  const [stepsDirty, setStepsDirty] = useState(false)
  const dirty =
    stepsDirty ||
    name !== (initial?.name ?? '') ||
    outline !== (initial?.outlineMarkdown ?? '') ||
    exclusive !== (initial?.exclusiveRun ?? false) ||
    !sameIds(categoryIds, initial?.categoryIds ?? []) ||
    !sameIds(toolIds, [...new Set(initial?.toolIds ?? [])])

  function validate() {
    const nameMissing = !name.trim()
    setNameError(nameMissing)
    const stepsValid = stepEditor.current?.validate({ focus: !nameMissing && !hasDeleted }) ?? true
    if (nameMissing) {
      setNameFocusRequest((count) => count + 1)
      return false
    }
    if (hasDeleted) {
      rejectDeletedCategory()
      return false
    }
    return stepsValid
  }

  function readInput(steps = stepEditor.current?.getSteps() ?? []): CaseInput {
    return {
      name,
      categoryIds,
      outlineMarkdown: outline,
      exclusiveRun: exclusive,
      steps,
      toolIds,
    }
  }

  async function save(_form: FormData, latest?: CaseDetail) {
    stepEditor.current?.dismissUndo()
    const input = readInput()
    if (initial) {
      const keptStepNos = latest && new Set(latest.steps.map((step) => step.stepNo))
      const steps = keptStepNos
        ? input.steps.map((step) =>
            typeof step.stepNo === 'number' && !keptStepNos.has(step.stepNo)
              ? { title: step.title, bodyMarkdown: step.bodyMarkdown }
              : step,
          )
        : input.steps
      return editCase(project.id, initial.id, {
        ...input,
        steps,
        expectedRevision: latest?.revision ?? initial.revision,
      })
    }

    if (!createKey || tabUser() !== userId) throw new AccountError('SESSION_EXPIRED', 0, 401)
    const controller = new AbortController()
    createRequest.current = controller
    const attempt = { input, stepKeys: stepEditor.current?.getStepKeys() ?? [] }
    try {
      return await createCase(project.id, input, createKey, controller.signal)
    } catch (error) {
      // 덮은 동안 결과를 모르게 된 요청도 기억해, 다시 로그인한 뒤 같은 키로 이어 간다.
      if (controller.signal.aborted || !keepsAccount(userId)) throw error
      if (error instanceof AccountError && error.code === 'REQUEST_CHANGED') {
        if (!mayFollowUp(userId)) throw new AccountError('SESSION_EXPIRED', 0, 401)
        void queryClient.invalidateQueries({ queryKey: testCases(userId, project.id).queryKey })
        const first = firstAttempt.current
        let detail: CaseDetail | null = null
        if (first) {
          try {
            detail = await createCase(project.id, first.input, createKey, controller.signal)
          } catch (replayError) {
            const session = await confirmSession(replayError, userId, reloadSession)
            if (session.state === 'left') throw error
            // 만들었다는 응답은 받았으므로 번호 없이 안내한다.
          }
        }
        if (!controller.signal.aborted && tabUser() === userId) {
          const stepNos = new Map<string, number>()
          detail?.steps.forEach((step, index) => {
            const key = first?.stepKeys[index]
            if (key !== undefined) stepNos.set(key, step.stepNo)
          })
          toast.dismiss(createToastId)
          setReplayed({ detail, stepNos })
        }
      } else if (mayHaveCreated(error)) {
        firstAttempt.current ??= attempt
      }
      throw error
    }
  }

  function continueAfterCreate() {
    if (!replayed || !draftScope || tabUser() !== userId) return
    const { detail, stepNos } = replayed
    const search = { project: project.key }
    if (!detail) {
      void navigate({ to: '/tcs', search, ignoreBlocker: true })
      return
    }
    const keys = stepEditor.current?.getStepKeys() ?? []
    const input = readInput(
      stepEditor.current?.getSteps().map((step, index) => ({ ...step, stepNo: stepNos.get(keys[index] ?? '') })) ?? [],
    )
    draftScope.setDraft({ base: detail, input })
    void navigate({ to: '/tcs/$caseId/edit', params: { caseId: detail.id }, search, ignoreBlocker: true })
  }

  // 분류 조회가 거절되면 권한을 다시 확인할 때까지 폼을 감춘다. 상태는 남아 돌아오면 그대로 보인다.
  const withheld = detailWithheld || categoryList.blocked
  if (withheld && helpOpen) setHelpOpen(false)

  function retryAccess(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    void categoryList.refetch({ cancelRefetch: false })
    if (available.isError) void available.refetch({ cancelRefetch: false })
    accessArea.current?.focus()
  }

  let accessNotice: ReactNode = null
  if (!detailWithheld && categoryList.blocked) {
    if (isCatalogAccessDenied(categoryList.error)) accessNotice = <CatalogRefusalNotice error={categoryList.error} />
    else if (categoryList.isError && !categoryList.isFetching)
      accessNotice = <EditFailureNotice onRetry={retryAccess} />
    else accessNotice = <EditLoadingNotice />
  }

  const form = (
    <CatalogForm<CaseDetail>
      withheld={withheld}
      dirty={dirty}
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
      onSaved={
        initial
          ? undefined
          : (detail) => {
              if (tabUser() !== userId) return true
              if (!firstAttempt.current) return false
              void navigate({
                to: '/tcs/$caseId',
                params: { caseId: detail.id },
                search: { project: project.key },
                ignoreBlocker: true,
              })
              return true
            }
      }
      notice={replayed && <CreateReplayNotice detail={replayed.detail} onContinue={continueAfterCreate} />}
      saveDescription={replayed ? CREATE_REPLAY_NOTICE : undefined}
      refresh={[
        testCases(userId, project.id).queryKey,
        tcCategories(userId, project.id).queryKey,
        projectList(userId).queryKey,
      ]}
      validate={validate}
      noValidate
      saveDisabled={available.data === undefined || replayed !== null}
      loadError={toolsRefusal ? available.error : null}
      onError={(error) => {
        if (!initial) {
          if (error instanceof AccountError && error.code === 'REQUEST_CHANGED') return true
          // 덮은 동안 띄운 알림은 보이지 않으므로 화면에 남긴다.
          if (mayHaveCreated(error) && !isCovered()) {
            if (tabUser() === userId) toast.error(catalogError(error), { id: createToastId })
            return true
          }
        }
        if (!(error instanceof AccountError) || error.code !== 'CATEGORY_DELETED') return false
        rejectDeletedCategory()
        void categoryList.refetch()
        return true
      }}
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
                <Input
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
              <CategoryField
                project={project}
                isAdmin={isAdmin}
                categories={categoryList.data}
                selectedIds={categoryIds}
                knownNames={knownNames}
                onToggle={toggleCategory}
                locked={saving}
                error={categoryError}
                picker={categoryPicker}
              />
              {categoryList.isError && !categoryList.data && (
                <div className="flex flex-wrap items-center gap-2">
                  <p role="alert" className="text-sm leading-5">
                    분류를 불러오지 못했습니다.
                  </p>
                  <Button variant="outline" type="button" onClick={() => void categoryList.refetch()}>
                    다시 시도
                  </Button>
                </div>
              )}
            </SectionCard>
            <StepEditor
              ref={stepEditor}
              initialSteps={initial?.steps}
              draftSteps={draft?.input.steps}
              locked={saving}
              withheld={withheld}
              onDirtyChange={setStepsDirty}
            />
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
                  ) : !hasToolControls ? (
                    <p>이 프로젝트에 Tool이 없습니다.</p>
                  ) : (
                    <TagPicker
                      label="참조 Tool"
                      hideLabel
                      placeholder="Tool 선택"
                      options={(available.data ?? []).map((tool) => ({
                        id: tool.id,
                        label: tool.name,
                        description: tool.purpose.split(/\r?\n/, 1)[0],
                      }))}
                      tags={toolIds.map((id) => ({
                        id,
                        label: available.data?.find((tool) => tool.id === id)?.name ?? id,
                      }))}
                      onToggle={(id) =>
                        setToolIds((ids) => (ids.includes(id) ? ids.filter((value) => value !== id) : [...ids, id]))
                      }
                      searchKey={(text) => text.trim().toLowerCase()}
                      noMatch="이름이 맞는 Tool이 없습니다."
                      locked={saving}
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
                    maxLength={60000}
                    readOnly={saving}
                    value={outline}
                    onChange={setOutline}
                    preview={outlinePreview}
                    onPreviewChange={setOutlinePreview}
                    minHeightClassName="min-h-[130px]"
                    hideLabel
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
                <Popover open={helpOpen} onOpenChange={setHelpOpen}>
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

  return (
    <div
      ref={accessArea}
      tabIndex={-1}
      className="flex min-w-0 flex-1 flex-col gap-4 outline-none focus-visible:outline-none"
    >
      {accessNotice}
      <div hidden={categoryList.blocked} className="contents">
        {form}
      </div>
    </div>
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
      {(project) => (
        <CaseForm key={`${user.id}:${project.id}`} userId={user.id} isAdmin={user.isAdmin} project={project} />
      )}
    </CatalogProjectPage>
  )
}

function CaseEditQuery({
  userId,
  isAdmin,
  project,
  itemId,
}: {
  userId: string
  isAdmin: boolean
  project: ProjectView
  itemId: string
}) {
  const draftScope = useContext(CaseDraftContext)
  const [draft] = useState(() => (draftScope?.draft?.base.id === itemId ? draftScope.draft : undefined))
  useEffect(() => {
    if (draftScope?.draft) draftScope.setDraft(null)
  }, [draftScope])
  const options = caseEditQuery(userId, project.id, itemId)
  const selected = useQuery({ ...options, staleTime: 0, gcTime: 0, retry: false })
  return (
    <CatalogEditLookup
      queryKey={options.queryKey}
      query={selected}
      item={selected.data}
      keepInput
      renderMissing={(error) =>
        selected.data === undefined && isMissingCatalogItem(error) ? (
          <CatalogMissingDetailNotice kind="tc" project={project.key} itemId={itemId} />
        ) : null
      }
      renderForm={(current, withheld) => (
        <CaseForm
          key={current.id}
          userId={userId}
          isAdmin={isAdmin}
          project={project}
          current={current}
          draft={draft}
          withheld={withheld}
        />
      )}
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
        <CaseEditQuery
          key={`${project.id}:${caseId}`}
          userId={user.id}
          isAdmin={user.isAdmin}
          project={project}
          itemId={caseId}
        />
      )}
    </CatalogProjectPage>
  )
}
