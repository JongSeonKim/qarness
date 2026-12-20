import { useQuery, type UseQueryResult } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import type { KeyboardEvent as ReactKeyboardEvent, MouseEvent, ReactNode, Ref } from 'react'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'

import { AccountError } from '@/api/accounts'
import { caseDetail, catalogError, testCases, toolDetail, tools } from '@/api/catalog'
import { proposalList } from '@/api/proposals'
import type {
  CaseDetail,
  CatalogItem,
  CurrentUser,
  ProjectView,
  StepView,
  ToolDetail,
  ToolListItem,
} from '@/api/schema.gen'
import { DefinitionDiff } from '@/domain/definition-diff'
import { AgentMarkdown } from '@/ui/agent-markdown'
import { Badge } from '@/ui/badge'
import { Button } from '@/ui/button'
import { formatDateTime, formatShortDateTime } from '@/ui/date-time'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'

import { CatalogEditLookup, CatalogProjectPage } from './catalog-edit-page'
import { CatalogCard } from './catalog-form'
import type { CatalogKind } from './catalog-notice'

interface RevisionTransition {
  focus: boolean
  scrollTop: number
  userScrolled: boolean
  cleanup: () => void
}

interface RevisionTransitionRef {
  current: RevisionTransition | null
}

function beginRevisionTransition(revisionTransitionRef: RevisionTransitionRef) {
  revisionTransitionRef.current?.cleanup()
  const main = document.querySelector<HTMLElement>('[data-scroll-restoration-id="main"]')
  const transition: RevisionTransition = {
    focus: true,
    scrollTop: main?.scrollTop ?? 0,
    userScrolled: false,
    cleanup: () => undefined,
  }
  if (main) {
    const markScrolled = () => {
      transition.userScrolled = true
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (!['ArrowDown', 'ArrowUp', 'PageDown', 'PageUp', 'Home', 'End', ' '].includes(event.key)) return
      const target = event.target
      if (
        target instanceof Element &&
        target.closest('button, a, input, textarea, select, [role="combobox"], [role="listbox"], [role="option"]')
      ) {
        return
      }
      markScrolled()
    }
    window.addEventListener('wheel', markScrolled, { passive: true })
    window.addEventListener('touchmove', markScrolled, { passive: true })
    window.addEventListener('keydown', onKeyDown)
    transition.cleanup = () => {
      window.removeEventListener('wheel', markScrolled)
      window.removeEventListener('touchmove', markScrolled)
      window.removeEventListener('keydown', onKeyDown)
    }
  }
  revisionTransitionRef.current = transition
}

function clearRevisionTransition(revisionTransitionRef: RevisionTransitionRef) {
  const transition = revisionTransitionRef.current
  if (!transition) return
  transition.cleanup()
  revisionTransitionRef.current = null
}

function finishRevisionTransition(
  revisionTransitionRef: RevisionTransitionRef,
  revisionSelectRef: { current: HTMLButtonElement | null },
) {
  const transition = revisionTransitionRef.current
  if (!transition) return
  revisionTransitionRef.current = null
  transition.cleanup()
  const active = document.activeElement
  if (transition.focus && (!active || active === document.body || active === document.documentElement)) {
    const target = revisionSelectRef.current
    window.setTimeout(() => {
      if (!target?.isConnected) return
      const current = document.activeElement
      if (!current || current === document.body || current === document.documentElement) {
        target.focus({ preventScroll: true })
      }
    }, 0)
  }
  if (!transition.userScrolled) {
    const main = document.querySelector<HTMLElement>('[data-scroll-restoration-id="main"]')
    if (main) main.scrollTop = transition.scrollTop
  }
}

export function CaseDetailPage({
  user,
  project,
  projects,
  projectsError,
  missingProject,
  caseId,
  revision,
  from,
  to,
}: {
  user: CurrentUser
  project: ProjectView | null
  projects: ProjectView[] | undefined
  projectsError: unknown
  missingProject: boolean
  caseId: string
  revision: number | undefined
  from: number | undefined
  to: number | undefined
}) {
  const revisionTransitionRef = useRef<RevisionTransition | null>(null)
  useEffect(
    () => () => {
      clearRevisionTransition(revisionTransitionRef)
    },
    [],
  )
  return (
    <CatalogProjectPage
      user={user}
      project={project}
      projects={projects}
      projectsError={projectsError}
      missingProject={missingProject}
    >
      {(project) => (
        <CaseDetailQuery
          key={`${project.id}:${caseId}:${revision ?? 'current'}`}
          userId={user.id}
          project={project}
          caseId={caseId}
          revision={revision}
          from={from}
          to={to}
          revisionTransitionRef={revisionTransitionRef}
        />
      )}
    </CatalogProjectPage>
  )
}

function CaseDetailQuery({
  userId,
  project,
  caseId,
  revision,
  from,
  to,
  revisionTransitionRef,
}: {
  userId: string
  project: ProjectView
  caseId: string
  revision: number | undefined
  from: number | undefined
  to: number | undefined
  revisionTransitionRef: RevisionTransitionRef
}) {
  const selected = useQuery({
    queryKey: ['catalog-detail', userId, project.id, 'tc', caseId, revision ?? null],
    queryFn: ({ signal }) => caseDetail(project.id, caseId, signal, revision),
    retry: false,
  })
  useEffect(() => {
    if (selected.isError) clearRevisionTransition(revisionTransitionRef)
  }, [revisionTransitionRef, selected.isError])
  return (
    <CatalogEditLookup
      query={selected}
      item={selected.data}
      renderForm={(current) => (
        <CaseDetail
          key={`${current.id}:${current.revision}`}
          userId={userId}
          project={project}
          definition={current}
          revisionExplicit={revision !== undefined}
          from={from}
          to={to}
          revisionTransitionRef={revisionTransitionRef}
        />
      )}
    />
  )
}

export function ToolDetailPage({
  user,
  project,
  projects,
  projectsError,
  missingProject,
  toolId,
  revision,
  from,
  to,
}: {
  user: CurrentUser
  project: ProjectView | null
  projects: ProjectView[] | undefined
  projectsError: unknown
  missingProject: boolean
  toolId: string
  revision: number | undefined
  from: number | undefined
  to: number | undefined
}) {
  const revisionTransitionRef = useRef<RevisionTransition | null>(null)
  useEffect(
    () => () => {
      clearRevisionTransition(revisionTransitionRef)
    },
    [],
  )
  return (
    <CatalogProjectPage
      user={user}
      project={project}
      projects={projects}
      projectsError={projectsError}
      missingProject={missingProject}
    >
      {(project) => (
        <ToolDetailQuery
          key={`${project.id}:${toolId}:${revision ?? 'current'}`}
          userId={user.id}
          project={project}
          toolId={toolId}
          revision={revision}
          from={from}
          to={to}
          revisionTransitionRef={revisionTransitionRef}
        />
      )}
    </CatalogProjectPage>
  )
}

function ToolDetailQuery({
  userId,
  project,
  toolId,
  revision,
  from,
  to,
  revisionTransitionRef,
}: {
  userId: string
  project: ProjectView
  toolId: string
  revision: number | undefined
  from: number | undefined
  to: number | undefined
  revisionTransitionRef: RevisionTransitionRef
}) {
  const selected = useQuery({
    queryKey: ['catalog-detail', userId, project.id, 'tool', toolId, revision ?? null],
    queryFn: ({ signal }) => toolDetail(project.id, toolId, signal, revision),
    retry: false,
  })
  useEffect(() => {
    if (selected.isError) clearRevisionTransition(revisionTransitionRef)
  }, [revisionTransitionRef, selected.isError])
  return (
    <CatalogEditLookup
      query={selected}
      item={selected.data}
      renderForm={(current) => (
        <ToolDetail
          key={`${current.id}:${current.revision}`}
          userId={userId}
          project={project}
          definition={current}
          revisionExplicit={revision !== undefined}
          from={from}
          to={to}
          revisionTransitionRef={revisionTransitionRef}
        />
      )}
    />
  )
}

function DetailFrame({
  kind,
  project,
  itemId,
  children,
}: {
  kind: CatalogKind
  project: ProjectView
  itemId: string
  children: ReactNode
}) {
  return (
    <section className="flex min-w-0 flex-1 flex-col gap-4">
      <DetailHeader kind={kind} project={project} itemId={itemId} />
      <div className="flex min-w-0 flex-col gap-4">{children}</div>
    </section>
  )
}

function DetailHeader({ kind, project, itemId }: { kind: CatalogKind; project: ProjectView; itemId: string }) {
  return (
    <div className="flex h-8 min-w-0 items-center justify-between gap-3">
      <div className="flex min-w-0 items-center gap-3">
        {kind === 'tc' ? (
          <Button variant="link" asChild>
            <Link to="/tcs" search={{ project: project.key }}>
              TC 목록
            </Link>
          </Button>
        ) : (
          <>
            <Button variant="link" asChild>
              <Link to="/tools" search={{ project: project.key }}>
                Tool 목록
              </Link>
            </Button>
            <Link
              to="/proposals"
              search={{ project: project.id, targetId: itemId }}
              className="text-link text-sm leading-5 underline underline-offset-4"
            >
              이 항목 제안
            </Link>
          </>
        )}
      </div>
      {kind === 'tc' ? (
        <Button asChild>
          <Link to="/tcs/$caseId/edit" params={{ caseId: itemId }} search={{ project: project.key }}>
            편집
          </Link>
        </Button>
      ) : (
        <Button asChild>
          <Link to="/tools/$toolId/edit" params={{ toolId: itemId }} search={{ project: project.key }}>
            편집
          </Link>
        </Button>
      )}
    </div>
  )
}

function DefinitionMeta({
  definition,
  currentRevision,
  pendingCount,
  project,
}: {
  definition: CaseDetail | ToolDetail
  currentRevision: number | undefined
  pendingCount: number
  project: ProjectView
}) {
  const outdated = currentRevision !== undefined && definition.revision < currentRevision
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <p className="text-muted-foreground min-w-0 font-mono text-xs leading-4 [overflow-wrap:anywhere]">
        {definition.key}
      </p>
      <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
        <p className="text-muted-foreground min-w-0 text-xs leading-4 [overflow-wrap:anywhere]">
          rev.{definition.revision} · 저장 · {definition.savedByEmail} ·{' '}
          <time dateTime={definition.savedAt} title={formatDateTime(definition.savedAt)} className="tabular-nums">
            {formatShortDateTime(definition.savedAt)}
          </time>
        </p>
        {outdated && <Badge variant="outline">현재 버전 아님</Badge>}
        {pendingCount > 0 && (
          <Button variant="link" size="sm" asChild>
            <Link to="/proposals" search={{ project: project.id, targetId: definition.id }}>
              대기 제안 {pendingCount}
            </Link>
          </Button>
        )}
      </div>
    </div>
  )
}

function MarkdownBody({ children }: { children: string }) {
  return (
    <div className="[&_code]:bg-muted [&_pre]:bg-muted flex min-w-0 flex-col gap-2 text-sm leading-5 [overflow-wrap:anywhere] [&_code]:rounded [&_code]:px-1 [&_code]:py-0.5 [&_code]:font-mono [&_code]:text-xs [&_h1]:text-base [&_h1]:leading-6 [&_h1]:font-semibold [&_h2]:text-sm [&_h2]:leading-5 [&_h2]:font-semibold [&_h3]:text-sm [&_h3]:leading-5 [&_h3]:font-semibold [&_ol]:list-decimal [&_ol]:pl-5 [&_pre]:max-w-full [&_pre]:min-w-0 [&_pre]:overflow-x-auto [&_pre]:rounded-md [&_pre]:p-3 [&_pre_code]:bg-transparent [&_pre_code]:p-0 [&_table]:w-full [&_table]:border-collapse [&_td]:border [&_td]:px-2 [&_td]:py-1 [&_th]:border [&_th]:px-2 [&_th]:py-1 [&_th]:text-left [&_ul]:list-disc [&_ul]:pl-5">
      <AgentMarkdown>{children}</AgentMarkdown>
    </div>
  )
}

function InlineFailure({ onRetry }: { onRetry: (event: MouseEvent<HTMLButtonElement>) => void }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <p role="alert">불러오지 못했습니다.</p>
      <Button variant="outline" type="button" onClick={onRetry}>
        다시 시도
      </Button>
    </div>
  )
}

function InlineLoading() {
  return (
    <p role="status" className="text-muted-foreground text-sm leading-5">
      불러오는 중
    </p>
  )
}

function revisionItems(currentRevision: number | undefined, openedRevision: number) {
  const top = currentRevision ?? openedRevision
  return Array.from({ length: top }, (_, index) => {
    const revision = top - index
    return {
      value: String(revision),
      label: revision === currentRevision ? `rev.${revision} (현재)` : `rev.${revision}`,
    }
  })
}

function resolveCurrentRevision(listRevision: number | undefined, openedRevision: number, revisionExplicit: boolean) {
  if (listRevision !== undefined) return Math.max(listRevision, openedRevision)
  return revisionExplicit ? undefined : openedRevision
}

function resolveCompareVersion(requested: number | undefined, currentRevision: number, fallback: number) {
  return requested !== undefined && requested >= 1 && requested <= currentRevision ? requested : fallback
}

function useDetailNavigation(kind: CatalogKind, itemId: string) {
  const navigate = useNavigate()
  function selectRevision(revision: number) {
    if (kind === 'tc') {
      void navigate({
        to: '/tcs/$caseId',
        params: { caseId: itemId },
        search: (previous) => ({ ...previous, rev: revision }),
        resetScroll: false,
      })
    } else {
      void navigate({
        to: '/tools/$toolId',
        params: { toolId: itemId },
        search: (previous) => ({ ...previous, rev: revision }),
        resetScroll: false,
      })
    }
  }
  function selectCompare(from: number, to: number) {
    if (kind === 'tc') {
      void navigate({
        to: '/tcs/$caseId',
        params: { caseId: itemId },
        search: (previous) => ({ ...previous, from, to }),
        replace: true,
        resetScroll: false,
      })
    } else {
      void navigate({
        to: '/tools/$toolId',
        params: { toolId: itemId },
        search: (previous) => ({ ...previous, from, to }),
        replace: true,
        resetScroll: false,
      })
    }
  }
  return { selectRevision, selectCompare }
}

function RevisionSelect({
  label,
  value,
  items,
  onChange,
  triggerRef,
}: {
  label: string
  value: number
  items: { value: string; label: string }[]
  onChange: (revision: number) => void
  triggerRef?: Ref<HTMLButtonElement>
}) {
  return (
    <SelectField className="flex w-[156px] max-w-full shrink-0 flex-col gap-2">
      <span className="text-sm leading-5 font-medium">{label}</span>
      <Select value={String(value)} onValueChange={(next) => onChange(Number(next))}>
        <SelectTrigger ref={triggerRef} aria-label={label} className="h-8 w-full">
          <SelectValue />
        </SelectTrigger>
        <SelectContent aria-label={label}>
          {items.map((item) => (
            <SelectItem key={item.value} value={item.value}>
              {item.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </SelectField>
  )
}

function compareRefusal(error: unknown) {
  return error instanceof AccountError && (error.code === 'FORBIDDEN' || error.code === 'NOT_FOUND')
}

type VersionCompareProps = {
  userId: string
  project: ProjectView
  itemId: string
  currentRevision: number
  from: number
  to: number
  onChange: (from: number, to: number) => void
} & ({ kind: 'tc'; tools: ToolListItem[] | undefined } | { kind: 'tool' })

function VersionCompareCard(props: VersionCompareProps) {
  const area = useRef<HTMLDivElement>(null)
  const [reservedHeight, setReservedHeight] = useState<number | undefined>(undefined)
  const before = useQuery<CaseDetail | ToolDetail>({
    queryKey: ['catalog-detail', props.userId, props.project.id, props.kind, props.itemId, props.from],
    queryFn: ({ signal }) =>
      props.kind === 'tc'
        ? caseDetail(props.project.id, props.itemId, signal, props.from)
        : toolDetail(props.project.id, props.itemId, signal, props.from),
    enabled: props.from !== props.to,
    retry: false,
    staleTime: Infinity,
  })
  const after = useQuery<CaseDetail | ToolDetail>({
    queryKey: ['catalog-detail', props.userId, props.project.id, props.kind, props.itemId, props.to],
    queryFn: ({ signal }) =>
      props.kind === 'tc'
        ? caseDetail(props.project.id, props.itemId, signal, props.to)
        : toolDetail(props.project.id, props.itemId, signal, props.to),
    enabled: props.from !== props.to,
    retry: false,
    staleTime: Infinity,
  })
  const items = revisionItems(props.currentRevision, props.currentRevision)

  function retry(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    if (before.isError) void before.refetch({ cancelRefetch: false })
    if (after.isError) void after.refetch({ cancelRefetch: false })
    area.current?.focus()
  }

  const error = before.isError ? before.error : after.isError ? after.error : null
  const loading = props.from !== props.to && error === null && (before.data === undefined || after.data === undefined)
  const settled = error === null && (props.from === props.to || (before.data !== undefined && after.data !== undefined))
  useLayoutEffect(() => {
    if (!settled || !area.current) return
    const height = area.current.getBoundingClientRect().height
    setReservedHeight((current) => (current === height ? current : height))
  }, [after.data, before.data, props.from, props.to, settled])
  let content: ReactNode
  if (props.from === props.to) {
    content = <p className="text-sm leading-5">서로 다른 저장 버전을 고르세요</p>
  } else if (error !== null) {
    content = compareRefusal(error) ? (
      <p role="alert" className="text-sm leading-5">
        {catalogError(error)}
      </p>
    ) : (
      <InlineFailure onRetry={retry} />
    )
  } else if (loading) {
    content = <InlineLoading />
  } else if (props.kind === 'tc') {
    content = (
      <DefinitionDiff
        kind="tc"
        before={before.data as CaseDetail}
        after={after.data as CaseDetail}
        tools={props.tools}
      />
    )
  } else {
    content = <DefinitionDiff kind="tool" before={before.data as ToolDetail} after={after.data as ToolDetail} />
  }

  return (
    <CatalogCard>
      <h2 className="text-sm leading-5 font-semibold">저장 버전 비교</h2>
      <div className="flex min-w-0 flex-wrap items-start gap-2">
        <RevisionSelect
          label="비교 기준 버전"
          value={props.from}
          items={items}
          onChange={(next) => {
            if (next !== props.from) props.onChange(next, props.to)
          }}
        />
        <RevisionSelect
          label="비교 대상 버전"
          value={props.to}
          items={items}
          onChange={(next) => {
            if (next !== props.to) props.onChange(props.from, next)
          }}
        />
      </div>
      <div
        ref={area}
        tabIndex={-1}
        className="min-w-0 outline-none focus-visible:outline-none"
        style={loading && reservedHeight !== undefined ? { minHeight: reservedHeight } : undefined}
      >
        {content}
      </div>
    </CatalogCard>
  )
}

function CaseDetail({
  userId,
  project,
  definition,
  revisionExplicit,
  from,
  to,
  revisionTransitionRef,
}: {
  userId: string
  project: ProjectView
  definition: CaseDetail
  revisionExplicit: boolean
  from: number | undefined
  to: number | undefined
  revisionTransitionRef: RevisionTransitionRef
}) {
  const cases = useQuery({ ...testCases(userId, project.id), retry: false })
  const toolList = useQuery({ ...tools(userId, project.id), retry: false })
  const proposals = useQuery({
    ...proposalList(userId, project.id, { tab: 'pending', targetId: definition.id }),
    retry: false,
  })
  const currentRevision = resolveCurrentRevision(
    cases.isError ? undefined : cases.data?.find((item) => item.id === definition.id)?.revision,
    definition.revision,
    revisionExplicit,
  )
  const pendingCount = proposals.isError ? 0 : (proposals.data?.items.length ?? 0)
  const { selectRevision, selectCompare } = useDetailNavigation('tc', definition.id)
  const revisionSelect = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    finishRevisionTransition(revisionTransitionRef, revisionSelect)
  }, [revisionSelect, revisionTransitionRef])

  function chooseRevision(next: number) {
    if (next === definition.revision && revisionExplicit) return
    beginRevisionTransition(revisionTransitionRef)
    selectRevision(next)
  }

  let compareCard: ReactNode = null
  if (currentRevision !== undefined && currentRevision >= 2) {
    const compareFrom = resolveCompareVersion(from, currentRevision, currentRevision - 1)
    const compareTo = resolveCompareVersion(to, currentRevision, currentRevision)
    compareCard = (
      <VersionCompareCard
        kind="tc"
        userId={userId}
        project={project}
        itemId={definition.id}
        currentRevision={currentRevision}
        from={compareFrom}
        to={compareTo}
        tools={toolList.isError ? undefined : toolList.data}
        onChange={selectCompare}
      />
    )
  }

  return (
    <DetailFrame kind="tc" project={project} itemId={definition.id}>
      <CatalogCard>
        <div className="flex min-w-0 flex-col gap-3">
          <h1 className="min-w-0 text-lg leading-7 font-semibold [overflow-wrap:anywhere]">{definition.name}</h1>
          <div className="flex min-w-0 flex-wrap items-start justify-between gap-x-4 gap-y-4">
            <div className="min-w-0 flex-1 basis-[220px]">
              <DefinitionMeta
                definition={definition}
                currentRevision={currentRevision}
                pendingCount={pendingCount}
                project={project}
              />
            </div>
            <RevisionSelect
              label="저장 버전"
              value={definition.revision}
              items={revisionItems(currentRevision, definition.revision)}
              onChange={chooseRevision}
              triggerRef={revisionSelect}
            />
          </div>
        </div>
        <p className="text-sm leading-5">
          <span className="font-bold">단독 실행</span> · {definition.exclusiveRun ? '예' : '아니요'}
        </p>
        <ToolReferences definition={definition} project={project} query={toolList} />
      </CatalogCard>
      <CaseBodyCard definition={definition} />
      {compareCard}
    </DetailFrame>
  )
}

function CaseBodyCard({ definition }: { definition: CaseDetail }) {
  const [tocOpen, setTocOpen] = useState(false)
  const toggle = useRef<HTMLButtonElement>(null)
  const stepTitles = useRef<(HTMLHeadingElement | null)[]>([])
  const hasOutline = definition.outlineMarkdown.trim() !== ''

  function chooseStep(index: number) {
    setTocOpen(false)
    const target = stepTitles.current[index]
    if (!target) return
    target.scrollIntoView({ block: 'start' })
    target.focus({ preventScroll: true })
  }

  function closeToc(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.key !== 'Escape' || !tocOpen) return
    event.preventDefault()
    setTocOpen(false)
    toggle.current?.focus()
  }

  return (
    <CatalogCard>
      <h2 className="text-sm leading-5 font-semibold">TC 본문</h2>
      {hasOutline && (
        <div className="flex min-w-0 flex-col">
          <h3 className="text-sm leading-5 font-semibold">개요</h3>
          <MarkdownBody>{definition.outlineMarkdown}</MarkdownBody>
        </div>
      )}
      {definition.steps.length >= 2 && (
        <div className="flex min-w-0 flex-col gap-2" onKeyDown={closeToc}>
          <Button
            ref={toggle}
            variant="link"
            type="button"
            className="self-start"
            aria-expanded={tocOpen}
            aria-controls="case-step-toc"
            onClick={() => setTocOpen((open) => !open)}
          >
            단계로 이동 ({definition.steps.length})
          </Button>
          {tocOpen && (
            <nav
              id="case-step-toc"
              aria-label="단계 목차"
              className="flex max-h-[min(192px,40dvh)] min-w-0 flex-col overflow-x-hidden overflow-y-auto"
            >
              {definition.steps.map((step, index) => (
                <button
                  key={`${step.stepNo}:${index}`}
                  type="button"
                  aria-label={`S${index + 1} ${step.title}`}
                  className="hover:bg-muted flex min-h-8 w-full min-w-0 shrink-0 items-center gap-3 py-1 text-left text-sm leading-5"
                  onClick={() => chooseStep(index)}
                >
                  <span className="font-mono text-xs leading-4">S{index + 1}</span>
                  <span className="min-w-0 [overflow-wrap:anywhere]">{step.title}</span>
                </button>
              ))}
            </nav>
          )}
        </div>
      )}
      {definition.steps.map((step, index) => (
        <StepSection
          key={`${step.stepNo}:${index}`}
          step={step}
          index={index}
          setTitle={(node) => {
            stepTitles.current[index] = node
          }}
        />
      ))}
    </CatalogCard>
  )
}

function StepSection({
  step,
  index,
  setTitle,
}: {
  step: StepView
  index: number
  setTitle: (node: HTMLHeadingElement | null) => void
}) {
  return (
    <section className="flex min-w-0 flex-col gap-2 border-t pt-2">
      <h3
        ref={setTitle}
        id={`step-S${index + 1}`}
        tabIndex={-1}
        className="flex min-w-0 scroll-mt-6 items-start gap-1 text-sm leading-5 font-semibold outline-none focus-visible:outline-2 focus-visible:outline-offset-4"
      >
        <Badge variant="outline">S{index + 1}</Badge>
        <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{step.title}</span>
      </h3>
      <MarkdownBody>{step.bodyMarkdown}</MarkdownBody>
    </section>
  )
}

function ToolReferences({
  definition,
  project,
  query,
}: {
  definition: CaseDetail
  project: ProjectView
  query: UseQueryResult<ToolListItem[]>
}) {
  const area = useRef<HTMLDivElement>(null)
  const loading = (query.isFetching && (query.isError || !query.data)) || (!query.isError && !query.data)

  function retry(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    void query.refetch({ cancelRefetch: false })
    area.current?.focus()
  }

  let content: ReactNode
  if (definition.toolIds.length === 0) {
    content = <p className="text-muted-foreground text-sm leading-5">참조 Tool 없음</p>
  } else if (loading) {
    content = <InlineLoading />
  } else if (query.isError) {
    content = <InlineFailure onRetry={retry} />
  } else {
    const currentTools = definition.toolIds.flatMap((id) => {
      const tool = query.data?.find((item) => item.id === id)
      return tool ? [tool] : []
    })
    content = (
      <div className="flex min-w-0 flex-col gap-3">
        {currentTools.map((tool) => (
          <div key={tool.id} className="flex min-w-0 flex-col gap-3">
            <div className="flex min-w-0 flex-wrap items-center gap-1">
              <Button
                variant="link"
                size="sm"
                asChild
                className="h-auto min-h-7 max-w-full justify-start text-left [overflow-wrap:anywhere] whitespace-normal"
              >
                <Link to="/tools/$toolId" params={{ toolId: tool.id }} search={{ project: project.key }}>
                  {tool.name}
                </Link>
              </Button>
              <span className="text-muted-foreground text-xs leading-4">rev.{tool.revision}</span>
            </div>
            <p className="min-w-0 text-sm leading-5 [overflow-wrap:anywhere]">{tool.purpose}</p>
          </div>
        ))}
      </div>
    )
  }

  return (
    <div className="flex min-w-0 flex-col gap-3 border-t pt-2">
      <h2 className="text-sm leading-5 font-semibold">참조 Tool ({definition.toolIds.length})</h2>
      <div ref={area} tabIndex={-1} className="min-w-0 outline-none focus-visible:outline-none">
        {content}
      </div>
    </div>
  )
}

function ToolDetail({
  userId,
  project,
  definition,
  revisionExplicit,
  from,
  to,
  revisionTransitionRef,
}: {
  userId: string
  project: ProjectView
  definition: ToolDetail
  revisionExplicit: boolean
  from: number | undefined
  to: number | undefined
  revisionTransitionRef: RevisionTransitionRef
}) {
  const toolList = useQuery({ ...tools(userId, project.id), retry: false })
  const cases = useQuery({ ...testCases(userId, project.id), retry: false })
  const currentRevision = resolveCurrentRevision(
    toolList.isError ? undefined : toolList.data?.find((item) => item.id === definition.id)?.revision,
    definition.revision,
    revisionExplicit,
  )
  const { selectRevision, selectCompare } = useDetailNavigation('tool', definition.id)
  const revisionSelect = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    finishRevisionTransition(revisionTransitionRef, revisionSelect)
  }, [revisionSelect, revisionTransitionRef])

  function chooseRevision(next: number) {
    if (next === definition.revision && revisionExplicit) return
    beginRevisionTransition(revisionTransitionRef)
    selectRevision(next)
  }

  let compareCard: ReactNode = null
  if (currentRevision !== undefined && currentRevision >= 2) {
    const compareFrom = resolveCompareVersion(from, currentRevision, currentRevision - 1)
    const compareTo = resolveCompareVersion(to, currentRevision, currentRevision)
    compareCard = (
      <VersionCompareCard
        kind="tool"
        userId={userId}
        project={project}
        itemId={definition.id}
        currentRevision={currentRevision}
        from={compareFrom}
        to={compareTo}
        onChange={selectCompare}
      />
    )
  }

  return (
    <DetailFrame kind="tool" project={project} itemId={definition.id}>
      <CatalogCard>
        <div className="flex min-w-0 flex-col gap-3">
          <h1 className="min-w-0 text-lg leading-7 font-semibold [overflow-wrap:anywhere]">{definition.name}</h1>
          <div className="flex min-w-0 flex-wrap items-start justify-between gap-x-4 gap-y-4">
            <div className="min-w-0 flex-1 basis-[220px]">
              <DefinitionMeta
                definition={definition}
                currentRevision={currentRevision}
                pendingCount={0}
                project={project}
              />
            </div>
            <RevisionSelect
              label="저장 버전"
              value={definition.revision}
              items={revisionItems(currentRevision, definition.revision)}
              onChange={chooseRevision}
              triggerRef={revisionSelect}
            />
          </div>
        </div>
        <div className="flex min-w-0 flex-col">
          <h2 className="text-sm leading-5 font-semibold">Tool 정의</h2>
          <p className="min-w-0 text-sm leading-5 [overflow-wrap:anywhere] whitespace-pre-wrap">{definition.purpose}</p>
        </div>
        <p className="text-sm leading-5">
          <span className="font-bold">실행에 필요한 브라우저</span> ·{' '}
          {definition.requiresBrowserSession ? '필요' : '불필요'}
        </p>
      </CatalogCard>
      <ToolMarkdownCard title="실행 Agent가 읽는 사용법" body={definition.bodyMarkdown} />
      {compareCard}
      <RelatedCasesCard definition={definition} project={project} query={cases} />
    </DetailFrame>
  )
}

function ToolMarkdownCard({ title, body }: { title: string; body: string }) {
  return (
    <CatalogCard>
      <h2 className="text-sm leading-5 font-semibold">{title}</h2>
      <MarkdownBody>{body}</MarkdownBody>
    </CatalogCard>
  )
}

function RelatedCasesCard({
  definition,
  project,
  query,
}: {
  definition: ToolDetail
  project: ProjectView
  query: UseQueryResult<CatalogItem[]>
}) {
  const area = useRef<HTMLDivElement>(null)
  const loading = (query.isFetching && (query.isError || !query.data)) || (!query.isError && !query.data)
  const failed = !loading && query.isError
  const ready = !loading && !failed
  const cases = ready ? (query.data ?? []).filter((item) => item.tools.some((tool) => tool.id === definition.id)) : []

  function retry(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    void query.refetch({ cancelRefetch: false })
    area.current?.focus()
  }

  let content: ReactNode
  if (loading) {
    content = <InlineLoading />
  } else if (failed) {
    content = <InlineFailure onRetry={retry} />
  } else if (cases.length === 0) {
    content = <p className="text-muted-foreground text-sm leading-5">현재 이 Tool을 쓰는 TC가 없습니다</p>
  } else {
    content = (
      <div className="flex min-w-0 flex-col gap-4">
        <ul className="flex min-w-0 flex-col pl-5">
          {cases.slice(0, 4).map((item) => (
            <li key={item.id} className="min-w-0">
              <Button
                variant="link"
                size="sm"
                asChild
                className="h-auto min-h-7 max-w-full justify-start text-left [overflow-wrap:anywhere] whitespace-normal"
              >
                <Link to="/tcs/$caseId" params={{ caseId: item.id }} search={{ project: project.key }}>
                  {item.key} · {item.name}
                </Link>
              </Button>
            </li>
          ))}
        </ul>
        {cases.length > 4 && (
          <Button variant="link" asChild className="self-start">
            <Link to="/tcs" search={{ project: project.key, tool: definition.id }}>
              TC 목록에서 모두 보기
            </Link>
          </Button>
        )}
      </div>
    )
  }

  return (
    <CatalogCard>
      <h2 className="text-sm leading-5 font-semibold">
        {ready ? `이 Tool을 쓰는 TC (${cases.length})` : '이 Tool을 쓰는 TC'}
      </h2>
      <div ref={area} tabIndex={-1} className="min-w-0 outline-none focus-visible:outline-none">
        {content}
      </div>
    </CatalogCard>
  )
}
