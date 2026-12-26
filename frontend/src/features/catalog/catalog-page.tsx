import { useQuery } from '@tanstack/react-query'
import { InboxIcon, X } from 'lucide-react'
import {
  type CompositionEvent,
  type MouseEvent,
  type ReactNode,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from 'react'

import { testCases, tools } from '@/api/catalog'
import { caseRuns } from '@/api/rounds'
import type { CurrentUser, ProjectView } from '@/api/schema.gen'
import { useAccessBlocked } from '@/domain/access-blocked'
import { catalogToolOptions, filterCases, filterTools } from '@/domain/catalog-filter'
import { categoryFilterText, filterIds, UNCATEGORIZED } from '@/domain/category'
import { CategoryFilter } from '@/domain/category-filter'
import { useServerConnection } from '@/domain/environment-context'
import { useListFocus } from '@/domain/list-focus'
import { useFollowProject } from '@/domain/live-context'
import { useTcCategories } from '@/domain/tc-categories'
import { WriteLink } from '@/domain/write-link'
import { Button } from '@/ui/button'
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyTitle } from '@/ui/empty'
import { EmptyNotice } from '@/ui/empty-notice'
import { Input } from '@/ui/input'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'

import { CaseListTable, catalogListTitleId, ToolListTable } from './catalog-lists'
import {
  CatalogFailureNotice,
  type CatalogKind,
  CatalogLoadingNotice,
  CatalogProjectNotices,
  CatalogRefusalNotice,
} from './catalog-notice'
import { isCatalogAccessDenied } from './catalog-refusal'
import type { LatestRuns } from './latest-run'
import type { RevisionSearch } from './revision-search'
import { RunReadFailure } from './run-read-failure'

const ALL_TOOLS = '__all__'

type FilterFocus = 'search' | 'tool' | 'category' | 'chip'

function withCatalogProject(next: RevisionSearch, project: ProjectView): RevisionSearch {
  if (next.project || (!next.q && !next.tool && !next.category)) return next
  return { ...next, project: project.key }
}

function CatalogItems({
  user,
  project,
  projects,
  projectsError,
  missingProject,
  kind,
  title,
  search,
  change,
}: {
  user: CurrentUser
  project: ProjectView
  projects: ProjectView[] | undefined
  projectsError: unknown
  missingProject: boolean
  kind: CatalogKind
  title: string
  search: RevisionSearch
  change: (next: RevisionSearch) => void
}) {
  const container = useRef<HTMLDivElement>(null)
  const toolFieldRef = useRef<HTMLDivElement>(null)
  const categoryFieldRef = useRef<HTMLDivElement>(null)
  const chipsRef = useRef<HTMLDivElement>(null)
  const pendingFocusRef = useRef<FilterFocus | null>(null)
  const cases = useQuery({ ...testCases(user.id, project.id), enabled: kind === 'tc', retry: false })
  const definitions = useQuery({ ...tools(user.id, project.id), enabled: kind === 'tool', retry: false })
  const { reconnecting } = useServerConnection()
  const refreshCreateNoticeId = useId()
  const refreshingCases = kind === 'tc' && reconnecting
  const active = kind === 'tc' ? cases : definitions
  const createLabel = kind === 'tc' ? 'TC 만들기' : 'Tool 만들기'
  const refusal = isCatalogAccessDenied(active.error)
  const loading = (active.isFetching && (active.isError || !active.data)) || (!active.isError && !active.data)
  const hasItems = !refusal && !loading && !active.isError && !!active.data && active.data.length > 0

  // 최근 실행은 목록과 따로 읽어, 읽는 중이거나 실패해도 목록을 막지 않는다.
  const runsConfig = caseRuns(user.id, project.id)
  const runs = useQuery({ ...runsConfig, enabled: kind === 'tc' })
  const { blocked: runsBlocked } = useAccessBlocked(runsConfig.queryKey, runs)
  useFollowProject(kind !== 'tc' || runsBlocked || refusal ? null : project.id, runs.data, runs.isFetchedAfterMount)
  const runsData = runsBlocked ? undefined : runs.data
  // 읽은 값이 없으면 다시 읽는 동안에도 안내를 두어, 누른 버튼이 사라지지 않게 한다.
  const runsFailed = runsBlocked || runs.isError || (!runsData && runs.errorUpdateCount > 0)
  const latestRuns = useMemo<LatestRuns | undefined>(
    () => runsData && new Map(runsData.items.map((run) => [run.tcId, run])),
    [runsData],
  )
  const runsColumn = latestRuns ?? (runsBlocked || runs.isError ? 'failed' : 'loading')
  const tableRef = useRef<HTMLTableElement>(null)

  const urlQuery = search.q ?? ''
  const [query, setQuery] = useState(urlQuery)
  const lastSentQuery = useRef(urlQuery)
  const composing = useRef(false)

  useEffect(() => {
    if (urlQuery === lastSentQuery.current) return
    lastSentQuery.current = urlQuery
    setQuery(urlQuery)
  }, [urlQuery])

  const tcItems = kind === 'tc' ? cases.data : undefined
  const toolItems = kind === 'tool' ? definitions.data : undefined
  const toolOptions = useMemo(() => (tcItems ? catalogToolOptions(tcItems) : []), [tcItems])
  const requestedToolId = kind === 'tc' && search.tool ? search.tool : undefined
  const toolExists = requestedToolId !== undefined && toolOptions.some((tool) => tool.id === requestedToolId)
  const selectedToolId = toolExists ? requestedToolId : undefined
  const invalidToolId = requestedToolId !== undefined && !toolExists ? requestedToolId : undefined
  const category = kind === 'tc' ? search.category : undefined
  const categoryList = useTcCategories(user.id, project.id, kind === 'tc')
  const categoryOptions = categoryList.data ?? []
  // 목록을 새로 읽는 데 성공했을 때만 사라진 분류를 조건에서 뺀다.
  const categoriesSettled = categoryList.isSuccess && categoryList.isFetchedAfterMount && !categoryList.isFetching
  const activeIds = new Set(categoryOptions.map((item) => item.id))
  const keptIds = filterIds(category).filter((id) => activeIds.has(id))
  const deletedCondition = categoriesSettled && keptIds.length < filterIds(category).length
  const keptCategory = category === UNCATEGORIZED ? category : keptIds.join(',') || undefined
  const [filterNotice, setFilterNotice] = useState('')
  const filteredCases = useMemo(
    () => (tcItems ? filterCases(tcItems, query, selectedToolId, category) : []),
    [query, selectedToolId, tcItems, category],
  )
  const filteredTools = useMemo(() => (toolItems ? filterTools(toolItems, query) : []), [query, toolItems])
  const filtered = kind === 'tc' ? filteredCases : filteredTools
  const total = active.data?.length ?? 0
  const trimmedQuery = query.trim()
  const searchActive = trimmedQuery !== ''
  const toolActive = kind === 'tc' && selectedToolId !== undefined
  const selectedToolName = toolActive ? (toolOptions.find((tool) => tool.id === selectedToolId)?.name ?? '') : ''
  const selectedCategoryName = categoryFilterText(category, categoryOptions).short
  const unusedCategory = categoryOptions.some((item) => item.tcCount === 0 && filterIds(category).includes(item.id))
  const conditionsActive = searchActive || toolActive || !!category
  const settled = active.isSuccess && active.isFetchedAfterMount && !active.isFetching

  useEffect(() => {
    if (!settled || !invalidToolId) return
    change({ ...search, tool: selectedToolId })
  }, [change, invalidToolId, search, settled, selectedToolId])

  const removedNotice = keptCategory
    ? '삭제된 분류의 필터를 해제했습니다.'
    : '선택한 분류가 삭제되어 모든 분류로 돌아갔습니다.'
  if (deletedCondition && filterNotice !== removedNotice) setFilterNotice(removedNotice)
  useEffect(() => {
    if (deletedCondition) change({ ...search, category: keptCategory })
  }, [change, deletedCondition, keptCategory, search])

  const emptyList = active.isSuccess && active.data.length === 0
  const { linkRefs, searchInputRef, rememberClicked } = useListFocus(active.data, settled && !invalidToolId, emptyList)
  useEffect(() => {
    const target = pendingFocusRef.current
    if (!target) return
    let element: HTMLElement | null
    if (target === 'search') element = searchInputRef.current
    else if (target === 'chip') element = chipsRef.current?.querySelector('button') ?? null
    else if (target === 'category') element = categoryFieldRef.current?.querySelector('button') ?? null
    else element = toolFieldRef.current?.querySelector<HTMLElement>('[data-slot="select-trigger"]') ?? null
    if (!element) return
    pendingFocusRef.current = null
    element.focus()
  })

  function writeQuery(nextValue: string) {
    const next = nextValue.trim()
    if (next === lastSentQuery.current) return
    lastSentQuery.current = next
    change({ ...search, q: next || undefined })
  }

  function changeQuery(nextValue: string) {
    setQuery(nextValue)
    if (!composing.current) writeQuery(nextValue)
  }

  function endComposition(event: CompositionEvent<HTMLInputElement>) {
    composing.current = false
    writeQuery(event.currentTarget.value)
  }

  function clearCondition(target: 'search' | 'category' | 'tool') {
    const next = { ...search }
    if (target === 'search') {
      setQuery('')
      lastSentQuery.current = ''
      next.q = undefined
    } else next[target] = undefined
    pendingFocusRef.current =
      kind === 'tc' && filterCases(tcItems ?? [], next.q ?? '', next.tool, next.category).length === 0 ? 'chip' : target
    setFilterNotice('')
    change(next)
  }

  function clearAll() {
    pendingFocusRef.current = 'search'
    setQuery('')
    lastSentQuery.current = ''
    setFilterNotice('')
    change({ ...search, q: undefined, tool: undefined, category: undefined })
  }

  function retry(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    void active.refetch({ cancelRefetch: false })
    container.current?.focus()
  }

  function createLink(inHeading = false) {
    return (
      <div
        className={
          inHeading
            ? 'ml-auto flex min-w-0 items-center gap-3'
            : 'grid w-full grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-x-3'
        }
      >
        {refreshingCases && (
          <p
            id={refreshCreateNoticeId}
            className="text-muted-foreground sr-only text-right text-sm leading-4 sm:not-sr-only"
          >
            목록을 다시 확인한 뒤 만들 수 있습니다.
          </p>
        )}
        <WriteLink
          button="default"
          className={inHeading ? undefined : 'col-start-2 row-start-1'}
          to={kind === 'tc' ? '/tcs/new' : '/tools/new'}
          search={{ project: project.key }}
          aria-describedby={refreshingCases ? refreshCreateNoticeId : undefined}
        >
          {createLabel}
        </WriteLink>
      </div>
    )
  }

  let content: ReactNode
  if (refusal) {
    content = <CatalogRefusalNotice error={active.error} />
  } else if (loading) {
    content = <CatalogLoadingNotice />
  } else if (active.isError) {
    content = <CatalogFailureNotice kind={kind} onRetry={retry} />
  } else if (!active.data) {
    content = <CatalogLoadingNotice />
  } else if (active.data.length === 0) {
    content = (
      <EmptyNotice
        icon={InboxIcon}
        title={kind === 'tc' ? '이 프로젝트에 TC가 없습니다.' : '등록된 Tool이 없습니다'}
        description={
          kind === 'tc'
            ? '계정 설정에서 작성 키를 발급하면 작성 Agent의 제안을 받을 수 있습니다.'
            : 'TC에서 참조할 Tool을 등록하세요.'
        }
        action={createLink()}
      />
    )
  } else {
    content = (
      <>
        <div className="flex min-h-[60px] flex-wrap items-end gap-3">
          <label className="w-[256px] max-w-full">
            {kind === 'tc' ? '이름 · 키 검색' : '이름 또는 용도 검색'}
            <Input
              ref={searchInputRef}
              value={query}
              onChange={(event) => changeQuery(event.target.value)}
              onCompositionStart={() => {
                composing.current = true
              }}
              onCompositionEnd={endComposition}
            />
          </label>
          {kind === 'tc' && (
            <div ref={categoryFieldRef} className="w-[156px] max-w-full">
              <CategoryFilter
                value={category}
                options={categoryOptions}
                onChange={(value) => {
                  setFilterNotice('')
                  change({ ...search, category: value })
                }}
              />
            </div>
          )}
          {kind === 'tc' && (
            <div ref={toolFieldRef} className="w-[156px] max-w-full">
              <SelectField className="w-full">
                참조 Tool
                <Select
                  value={selectedToolId ?? ALL_TOOLS}
                  onValueChange={(value) => change({ ...search, tool: value === ALL_TOOLS ? undefined : value })}
                >
                  <SelectTrigger aria-label="참조 Tool" className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent aria-label="참조 Tool">
                    <SelectItem value={ALL_TOOLS}>전체</SelectItem>
                    {toolOptions.map((tool) => (
                      <SelectItem key={tool.id} value={tool.id}>
                        {tool.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </SelectField>
            </div>
          )}
        </div>
        {kind === 'tc' && filterNotice && (
          <p role="status" className="text-muted-foreground text-sm leading-5">
            {filterNotice}
          </p>
        )}
        {kind === 'tc' && categoryList.isError && (
          <div className="flex flex-wrap items-center gap-2">
            <p role="alert" className="text-sm leading-5">
              분류를 불러오지 못했습니다.
            </p>
            <Button variant="outline" type="button" onClick={() => void categoryList.refetch()}>
              다시 시도
            </Button>
          </div>
        )}
        {kind === 'tc' && runsFailed && (
          <RunReadFailure
            onRetry={() => void runs.refetch({ cancelRefetch: false })}
            onRecovered={() => (tableRef.current ?? container.current)?.focus()}
          >
            최근 실행을 불러오지 못했습니다.
          </RunReadFailure>
        )}
        {filtered.length === 0 ? (
          kind === 'tc' ? (
            <Empty className="border border-solid">
              <EmptyHeader>
                <EmptyTitle>
                  {unusedCategory ? '이 분류를 쓰는 TC가 없습니다.' : '조건에 맞는 TC가 없습니다'}
                </EmptyTitle>
                <EmptyDescription>아래 조건을 해제하면 다시 찾아볼 수 있습니다.</EmptyDescription>
              </EmptyHeader>
              <EmptyContent ref={chipsRef} className="-mt-1 flex-row flex-wrap justify-center gap-1.5">
                {(
                  [
                    ['search', searchActive && `검색: ${trimmedQuery}`],
                    ['category', category && `분류: ${selectedCategoryName}`],
                    ['tool', toolActive && `참조 Tool: ${selectedToolName}`],
                  ] as const
                ).map(
                  ([field, label]) =>
                    label && (
                      <Button
                        key={field}
                        variant="outline"
                        size="xs"
                        type="button"
                        className="max-w-full min-w-0"
                        aria-label={`${label} 조건 해제`}
                        onClick={() => clearCondition(field)}
                      >
                        <span className="min-w-0 truncate">{label}</span>
                        <X aria-hidden="true" className="size-3 shrink-0" />
                      </Button>
                    ),
                )}
                {conditionsActive && (
                  <Button variant="link" size="xs" type="button" onClick={clearAll}>
                    모든 조건 해제
                  </Button>
                )}
              </EmptyContent>
            </Empty>
          ) : (
            <Empty className="border border-solid">
              <EmptyHeader>
                <EmptyTitle>검색 결과가 없습니다</EmptyTitle>
              </EmptyHeader>
              <EmptyContent>
                <Button variant="outline" type="button" onClick={() => clearCondition('search')}>
                  검색어 지우기
                </Button>
              </EmptyContent>
            </Empty>
          )
        ) : kind === 'tc' ? (
          <CaseListTable
            runs={runsColumn}
            tableRef={tableRef}
            search={search}
            items={filteredCases}
            project={project}
            linkRefs={linkRefs}
            onOpen={rememberClicked}
          />
        ) : (
          <ToolListTable
            items={filteredTools}
            search={search}
            project={project}
            linkRefs={linkRefs}
            onOpen={rememberClicked}
          />
        )}
      </>
    )
  }

  return (
    <div
      ref={container}
      tabIndex={-1}
      className="flex min-w-0 flex-1 flex-col gap-4 outline-none focus-visible:outline-none"
    >
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-baseline gap-2">
          <h1 id={catalogListTitleId}>{title}</h1>
          {hasItems && (
            <>
              <span aria-hidden="true" className="text-muted-foreground text-lg leading-7 tabular-nums">
                {conditionsActive ? `${filtered.length} / ${total}` : total}
              </span>
              <p role="status" className="sr-only">
                {`${kind === 'tc' ? 'TC' : 'Tool'} ${total}개${conditionsActive ? ` 중 ${filtered.length}개` : ''}`}
              </p>
            </>
          )}
        </div>
        {hasItems && createLink(true)}
      </div>
      <CatalogProjectNotices
        user={user}
        projects={projects}
        projectsError={projectsError}
        missingProject={missingProject}
      />
      {content}
    </div>
  )
}

export function CatalogPage({
  kind,
  user,
  project,
  projects,
  projectsError,
  missingProject,
  search,
  change,
}: {
  kind: CatalogKind
  user: CurrentUser
  project: ProjectView | null
  projects: ProjectView[] | undefined
  projectsError: unknown
  missingProject: boolean
  search: RevisionSearch
  change: (next: RevisionSearch) => void
}) {
  const title = kind === 'tc' ? 'TC 목록' : 'Tool 목록'
  return (
    <section className="flex min-w-0 flex-1 flex-col gap-4">
      {project ? (
        <CatalogItems
          key={project.id}
          user={user}
          project={project}
          projects={projects}
          projectsError={projectsError}
          missingProject={missingProject}
          kind={kind}
          title={title}
          search={search}
          change={(next) => change(withCatalogProject(next, project))}
        />
      ) : (
        <>
          <h1 id={catalogListTitleId}>{title}</h1>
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
