import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { InboxIcon, X } from 'lucide-react'
import { type CompositionEvent, type MouseEvent, type ReactNode, useEffect, useMemo, useRef, useState } from 'react'

import { testCases, tools } from '@/api/catalog'
import type { CurrentUser, ProjectView } from '@/api/schema.gen'
import { categoryLabel } from '@/domain/category'
import { Button } from '@/ui/button'
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyTitle } from '@/ui/empty'
import { EmptyNotice } from '@/ui/empty-notice'
import { Input } from '@/ui/input'
import { mainElementSelector } from '@/ui/main-scroll'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'

import { catalogToolOptions, categories, filterCases, filterTools } from './catalog-filter'
import { useCatalogHistoryFocus } from './catalog-focus'
import { CaseListTable, catalogListTitleId, ToolListTable } from './catalog-lists'
import {
  CatalogFailureNotice,
  type CatalogKind,
  CatalogLoadingNotice,
  CatalogProjectNotices,
  CatalogRefusalNotice,
} from './catalog-notice'
import { refusalNotice } from './catalog-refusal'
import type { RevisionSearch } from './revision-search'

const ALL_TOOLS = '__all__'

type FilterFocus = 'search' | 'tool' | 'searchChip' | 'toolChip'

interface RestoredScroll {
  link: HTMLAnchorElement
  scrollTop: number
  scrollLeft: number
}

function withCatalogProject(next: RevisionSearch, project: ProjectView): RevisionSearch {
  if (next.project || (!next.q && !next.tool)) return next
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
  const searchInputRef = useRef<HTMLInputElement>(null)
  const toolFieldRef = useRef<HTMLDivElement>(null)
  const searchChipRef = useRef<HTMLButtonElement>(null)
  const toolChipRef = useRef<HTMLButtonElement>(null)
  const linkRefs = useRef<Map<string, HTMLAnchorElement>>(new Map())
  const pendingFocusRef = useRef<FilterFocus | null>(null)
  const restoreScrollRef = useRef<RestoredScroll | null>(null)
  const cases = useQuery({ ...testCases(user.id, project.id), enabled: kind === 'tc', retry: false })
  const definitions = useQuery({ ...tools(user.id, project.id), enabled: kind === 'tool', retry: false })
  const active = kind === 'tc' ? cases : definitions
  const createLabel = kind === 'tc' ? 'TC 만들기' : 'Tool 만들기'
  const refusal = refusalNotice(active.error)
  const loading = (active.isFetching && (active.isError || !active.data)) || (!active.isError && !active.data)
  const hasItems = !refusal && !loading && !active.isError && !!active.data && active.data.length > 0
  const { restoreIdRef, rememberClicked } = useCatalogHistoryFocus()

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
  const options = useMemo(() => categories(tcItems ?? []), [tcItems])
  const requestedCategory = kind === 'tc' ? search.category : undefined
  const category =
    requestedCategory === 'none' || options.some((name) => requestedCategory === `name:${name}`)
      ? requestedCategory
      : undefined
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
  const conditionsActive = searchActive || toolActive || !!category
  const settled = active.isSuccess && active.isFetchedAfterMount && !active.isFetching

  useEffect(() => {
    if (!settled || (!invalidToolId && requestedCategory === category)) return
    change({ ...search, tool: selectedToolId, category })
  }, [change, invalidToolId, search, settled, requestedCategory, category, selectedToolId])

  useEffect(() => {
    const id = restoreIdRef.current
    if (!id || active.data === undefined) return
    restoreIdRef.current = null
    const link = linkRefs.current.get(id)
    if (!link) {
      searchInputRef.current?.focus()
      return
    }
    link.focus()
    const box = link.closest<HTMLElement>(mainElementSelector)
    restoreScrollRef.current = {
      link,
      scrollTop: box ? box.scrollTop : window.scrollY,
      scrollLeft: box ? box.scrollLeft : window.scrollX,
    }
  }, [active.data, restoreIdRef])

  useEffect(() => {
    const restored = restoreScrollRef.current
    if (!restored || !settled || invalidToolId) return
    restoreScrollRef.current = null
    const { link } = restored
    if (document.activeElement !== link || !link.isConnected) return
    const box = link.closest<HTMLElement>(mainElementSelector)
    const scrollTop = box ? box.scrollTop : window.scrollY
    const scrollLeft = box ? box.scrollLeft : window.scrollX
    if (scrollTop !== restored.scrollTop || scrollLeft !== restored.scrollLeft) return
    link.scrollIntoView({ block: 'nearest' })
  }, [invalidToolId, settled])

  useEffect(() => {
    const target = pendingFocusRef.current
    if (!target) return
    let element: HTMLElement | null
    if (target === 'search') element = searchInputRef.current
    else if (target === 'tool')
      element = toolFieldRef.current?.querySelector<HTMLElement>('[data-slot="select-trigger"]') ?? null
    else if (target === 'searchChip') element = searchChipRef.current
    else element = toolChipRef.current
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

  function clearQuery() {
    pendingFocusRef.current =
      kind === 'tc'
        ? filterCases(tcItems ?? [], '', selectedToolId, category).length > 0 || !toolActive
          ? 'search'
          : 'toolChip'
        : 'search'
    setQuery('')
    lastSentQuery.current = ''
    change({ ...search, q: undefined })
  }

  function clearTool() {
    pendingFocusRef.current =
      filterCases(tcItems ?? [], query, undefined, category).length > 0 || !searchActive ? 'tool' : 'searchChip'
    change({ ...search, tool: undefined })
  }

  function clearAll() {
    pendingFocusRef.current = 'search'
    setQuery('')
    lastSentQuery.current = ''
    change({ ...search, q: undefined, tool: undefined, category: undefined })
  }

  function retry(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    void active.refetch({ cancelRefetch: false })
    container.current?.focus()
  }

  function createLink(className?: string) {
    return (
      <Button asChild className={className}>
        <Link to={kind === 'tc' ? '/tcs/new' : '/tools/new'} search={{ project: project.key }}>
          {createLabel}
        </Link>
      </Button>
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
            <SelectField className="w-[156px]">
              분류
              <Select
                value={category ?? 'all'}
                onValueChange={(value) => change({ ...search, category: value === 'all' ? undefined : value })}
              >
                <SelectTrigger aria-label="분류" className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent aria-label="분류">
                  <SelectItem value="all">모든 분류</SelectItem>
                  {options.map((name) => (
                    <SelectItem
                      key={name}
                      value={`name:${name}`}
                      className="[overflow-wrap:anywhere] whitespace-normal"
                    >
                      {categoryLabel(name)}
                    </SelectItem>
                  ))}
                  <SelectItem value="none">분류 없음</SelectItem>
                </SelectContent>
              </Select>
            </SelectField>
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
          <p
            role="status"
            className="text-muted-foreground ml-auto flex h-8 items-center text-xs leading-4 tabular-nums"
          >
            {conditionsActive ? `${filtered.length} / ${total}개` : `${total}개`}
          </p>
        </div>
        {filtered.length === 0 ? (
          kind === 'tc' ? (
            <Empty className="border border-solid">
              <EmptyHeader>
                <EmptyTitle>조건에 맞는 TC가 없습니다</EmptyTitle>
                <EmptyDescription>아래 조건을 해제하면 다시 찾아볼 수 있습니다.</EmptyDescription>
              </EmptyHeader>
              <EmptyContent className="-mt-1 flex-row flex-wrap justify-center gap-1.5">
                {searchActive && (
                  <Button
                    ref={searchChipRef}
                    variant="outline"
                    size="xs"
                    type="button"
                    className="max-w-full"
                    aria-label={`검색: ${trimmedQuery} 조건 해제`}
                    onClick={clearQuery}
                  >
                    <span className="min-w-0 truncate">검색: {trimmedQuery}</span>
                    <X aria-hidden="true" className="size-3 shrink-0" />
                  </Button>
                )}
                {toolActive && (
                  <Button
                    ref={toolChipRef}
                    variant="outline"
                    size="xs"
                    type="button"
                    className="max-w-full"
                    aria-label={`참조 Tool: ${selectedToolName} 조건 해제`}
                    onClick={clearTool}
                  >
                    <span className="min-w-0 truncate">참조 Tool: {selectedToolName}</span>
                    <X aria-hidden="true" className="size-3 shrink-0" />
                  </Button>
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
                <Button variant="outline" type="button" onClick={clearQuery}>
                  검색어 지우기
                </Button>
              </EmptyContent>
            </Empty>
          )
        ) : kind === 'tc' ? (
          <CaseListTable
            search={search}
            items={filteredCases}
            project={project}
            linkRefs={linkRefs}
            onOpen={rememberClicked}
          />
        ) : (
          <ToolListTable items={filteredTools} project={project} linkRefs={linkRefs} onOpen={rememberClicked} />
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
        <h1 id={catalogListTitleId}>{title}</h1>
        {hasItems && createLink('ml-auto')}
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
