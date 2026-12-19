import { useQuery, type UseQueryResult } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import type { KeyboardEvent, MouseEvent, ReactNode } from 'react'
import { useRef, useState } from 'react'

import { caseDetail, testCases, toolDetail, tools } from '@/api/catalog'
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
import { AgentMarkdown } from '@/ui/agent-markdown'
import { Badge } from '@/ui/badge'
import { Button } from '@/ui/button'
import { formatDateTime, formatShortDateTime } from '@/ui/date-time'

import { CatalogEditLookup, CatalogProjectPage } from './catalog-edit-page'
import { CatalogCard } from './catalog-form'
import type { CatalogKind } from './catalog-notice'

export function CaseDetailPage({
  user,
  project,
  projects,
  projectsError,
  missingProject,
  caseId,
  revision,
}: {
  user: CurrentUser
  project: ProjectView | null
  projects: ProjectView[] | undefined
  projectsError: unknown
  missingProject: boolean
  caseId: string
  revision: number | undefined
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
        <CaseDetailQuery
          key={`${project.id}:${caseId}:${revision ?? 'current'}`}
          userId={user.id}
          project={project}
          caseId={caseId}
          revision={revision}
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
}: {
  userId: string
  project: ProjectView
  caseId: string
  revision: number | undefined
}) {
  const selected = useQuery({
    queryKey: ['catalog-detail', userId, project.id, 'tc', caseId, revision ?? null],
    queryFn: ({ signal }) => caseDetail(project.id, caseId, signal, revision),
    retry: false,
  })
  return (
    <CatalogEditLookup
      query={selected}
      item={selected.data}
      renderForm={(current) => (
        <CaseDetail key={`${current.id}:${current.revision}`} userId={userId} project={project} definition={current} />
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
}: {
  user: CurrentUser
  project: ProjectView | null
  projects: ProjectView[] | undefined
  projectsError: unknown
  missingProject: boolean
  toolId: string
  revision: number | undefined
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
        <ToolDetailQuery
          key={`${project.id}:${toolId}:${revision ?? 'current'}`}
          userId={user.id}
          project={project}
          toolId={toolId}
          revision={revision}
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
}: {
  userId: string
  project: ProjectView
  toolId: string
  revision: number | undefined
}) {
  const selected = useQuery({
    queryKey: ['catalog-detail', userId, project.id, 'tool', toolId, revision ?? null],
    queryFn: ({ signal }) => toolDetail(project.id, toolId, signal, revision),
    retry: false,
  })
  return (
    <CatalogEditLookup
      query={selected}
      item={selected.data}
      renderForm={(current) => (
        <ToolDetail key={`${current.id}:${current.revision}`} userId={userId} project={project} definition={current} />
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
      <div className="flex min-w-0 flex-col gap-3">{children}</div>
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
    <div className="[&_code]:bg-muted [&_pre]:bg-muted flex min-w-0 flex-col gap-2 text-sm leading-5 [overflow-wrap:anywhere] [&_code]:rounded [&_code]:px-1 [&_code]:py-0.5 [&_code]:font-mono [&_code]:text-xs [&_h1]:text-base [&_h1]:leading-6 [&_h1]:font-semibold [&_h2]:text-sm [&_h2]:leading-5 [&_h2]:font-semibold [&_h3]:text-sm [&_h3]:leading-5 [&_h3]:font-semibold [&_ol]:list-decimal [&_ol]:pl-5 [&_pre]:max-w-full [&_pre]:min-w-0 [&_pre]:overflow-x-auto [&_pre]:rounded-md [&_pre]:p-3 [&_pre_code]:bg-transparent [&_pre_code]:p-0 [&_table]:w-full [&_table]:table-fixed [&_table]:border-collapse [&_td]:border [&_td]:px-2 [&_td]:py-1 [&_th]:border [&_th]:px-2 [&_th]:py-1 [&_th]:text-left [&_ul]:list-disc [&_ul]:pl-5">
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

function CaseDetail({ userId, project, definition }: { userId: string; project: ProjectView; definition: CaseDetail }) {
  const cases = useQuery({ ...testCases(userId, project.id), retry: false })
  const toolList = useQuery({ ...tools(userId, project.id), retry: false })
  const proposals = useQuery({
    ...proposalList(userId, project.id, { tab: 'pending', targetId: definition.id }),
    retry: false,
  })
  const current = cases.isError ? undefined : cases.data?.find((item) => item.id === definition.id)
  const pendingCount = proposals.isError ? 0 : (proposals.data?.items.length ?? 0)

  return (
    <DetailFrame kind="tc" project={project} itemId={definition.id}>
      <CatalogCard>
        <div className="flex min-w-0 flex-col gap-2">
          <h1 className="min-w-0 text-lg leading-7 font-semibold [overflow-wrap:anywhere]">{definition.name}</h1>
          <DefinitionMeta
            definition={definition}
            currentRevision={current?.revision}
            pendingCount={pendingCount}
            project={project}
          />
        </div>
        <p className="text-sm leading-5">
          <span className="font-bold">단독 실행</span> · {definition.exclusiveRun ? '예' : '아니요'}
        </p>
        <ToolReferences definition={definition} project={project} query={toolList} />
      </CatalogCard>
      <CaseBodyCard definition={definition} />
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
    target.scrollIntoView({ block: 'nearest' })
    target.focus({ preventScroll: true })
  }

  function closeToc(event: KeyboardEvent<HTMLDivElement>) {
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
                  className="hover:bg-muted flex min-h-8 w-full min-w-0 items-center gap-3 py-1 text-left text-sm leading-5"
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
        className="flex min-w-0 flex-wrap items-center gap-1 text-sm leading-5 font-semibold outline-none focus-visible:outline-2 focus-visible:outline-offset-4"
      >
        <Badge variant="outline">S{index + 1}</Badge>
        <span className="min-w-0 [overflow-wrap:anywhere]">{step.title}</span>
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
  if (loading) {
    content = <InlineLoading />
  } else if (query.isError) {
    content = <InlineFailure onRetry={retry} />
  } else if (definition.toolIds.length === 0) {
    content = <p className="text-muted-foreground text-sm leading-5">참조 Tool 없음</p>
  } else {
    const currentTools = definition.toolIds.flatMap((id) => {
      const tool = query.data?.find((item) => item.id === id)
      return tool ? [tool] : []
    })
    content = (
      <div className="flex min-w-0 flex-col gap-3">
        {currentTools.map((tool) => (
          <div key={tool.id} className="flex min-w-0 flex-col gap-3">
            <div className="flex min-w-0 flex-wrap items-center gap-2">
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

function ToolDetail({ userId, project, definition }: { userId: string; project: ProjectView; definition: ToolDetail }) {
  const toolList = useQuery({ ...tools(userId, project.id), retry: false })
  const cases = useQuery({ ...testCases(userId, project.id), retry: false })
  const current = toolList.isError ? undefined : toolList.data?.find((item) => item.id === definition.id)

  return (
    <DetailFrame kind="tool" project={project} itemId={definition.id}>
      <CatalogCard>
        <div className="flex min-w-0 flex-col gap-2">
          <h1 className="min-w-0 text-lg leading-7 font-semibold [overflow-wrap:anywhere]">{definition.name}</h1>
          <DefinitionMeta
            definition={definition}
            currentRevision={current?.revision}
            pendingCount={0}
            project={project}
          />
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
          <Button variant="link" size="sm" asChild className="h-auto min-h-7 self-start">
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
