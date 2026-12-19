import { useQuery } from '@tanstack/react-query'
import { useNavigate, useRouterState } from '@tanstack/react-router'
import { cn } from 'cn'
import {
  createContext,
  type MouseEvent,
  type ReactNode,
  type RefObject,
  useCallback,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react'

import { Button } from '@/ui/button'
import { Input } from '@/ui/input'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'

type HelpLayout = 'public' | 'app'

interface HelpSymptom {
  anchor: string
  title: string
  category: string
  search: string
  detail: Node[]
}

interface CommandExample {
  name: string
  command: string
}

type HelpTopic =
  | { kind: 'troubleshooting'; id: string; title: string; symptoms: HelpSymptom[] }
  | { kind: 'install'; id: string; title: string; body: Node[] }
  | {
      kind: 'commands'
      id: string
      title: string
      examples: CommandExample[]
      intro: string
      command: string
      guidance: Node[]
    }

interface HelpDocument {
  title: string
  topics: HelpTopic[]
  legacy: Node[]
}

type FocusTarget =
  { kind: 'search' } | { kind: 'topic' } | { kind: 'detail' } | { kind: 'notice' } | { kind: 'row'; anchor: string }

type FocusRequest = FocusTarget & { seq: number }

interface Selection {
  topic: HelpTopic | undefined
  topicId: string
  symptom: HelpSymptom | null
  unknown: boolean
}

interface HelpContextValue {
  document: HelpDocument
  narrow: boolean
  rootRef: RefObject<HTMLDivElement | null>
  query: string
  setQuery: (value: string) => void
  category: string
  setCategory: (value: string) => void
  categories: string[]
  symptoms: HelpSymptom[]
  filtered: HelpSymptom[]
  selection: Selection
  searchId: string
  searchRef: RefObject<HTMLInputElement | null>
  topicHeadingRef: RefObject<HTMLHeadingElement | null>
  detailHeadingRef: RefObject<HTMLHeadingElement | null>
  noticeRef: RefObject<HTMLParagraphElement | null>
  rowRefs: RefObject<Map<string, HTMLAnchorElement>>
  failed: boolean
  reapplyFocus: () => void
  openTopic: (topicId: string) => void
  openSymptom: (anchor: string) => void
  showList: () => void
  clearFilters: () => void
  onContentClick: (event: MouseEvent<HTMLDivElement>) => void
}

const ALL_CATEGORIES = '__all__'
const NARROW_QUERY = '(width < 768px)'

const HelpContext = createContext<HelpContextValue | null>(null)

function useHelp() {
  const context = useContext(HelpContext)
  if (!context) throw new Error('HelpProvider 안에서 사용해야 합니다.')
  return context
}

let standaloneSnapshot: string | null = null
let standaloneCaptured = false

function takeStandaloneHelp() {
  if (standaloneCaptured) return standaloneSnapshot
  const fallback = document.getElementById('help-fallback')
  const node = fallback?.querySelector('#public-help')
  if (!fallback || !node) return null
  standaloneCaptured = true
  standaloneSnapshot = node.outerHTML
  node.remove()
  fallback.hidden = true
  return standaloneSnapshot
}

function elementChildren(element: Element) {
  return Array.from(element.children)
}

function meaningfulNodes(parent: Element) {
  return Array.from(parent.childNodes).filter(
    (node) =>
      node.nodeType === Node.ELEMENT_NODE || (node.nodeType === Node.TEXT_NODE && Boolean(node.textContent?.trim())),
  )
}

function parseHelpHtml(html: string): HelpDocument | null {
  const parsed = new DOMParser().parseFromString(html, 'text/html')
  const root = parsed.getElementById('public-help')
  if (!root) return null
  const children = elementChildren(root)
  const heading = children.find((child) => child.tagName === 'H1')
  const title = heading?.textContent?.trim() ?? ''
  const sections = children.filter((child) => child.tagName === 'SECTION' && child.hasAttribute('data-help-topic'))
  if (sections.length === 0) {
    const legacy = meaningfulNodes(root).filter((node) => !(node instanceof Element && node === heading))
    return { title, topics: [], legacy }
  }

  const topics: HelpTopic[] = []
  for (const section of sections) {
    const id = section.id
    const topicHeading = elementChildren(section).find((child) => child.tagName === 'H2')
    const topicTitle = topicHeading?.textContent?.trim() ?? ''
    if (!id || !topicTitle) continue

    if (section.hasAttribute('data-command-topic')) {
      const examples = Array.from(section.querySelectorAll('[data-command-example]')).flatMap((example) => {
        const name = example.querySelector('[data-command-name]')?.textContent?.trim() ?? ''
        const command = example.querySelector('code')?.textContent?.trim() ?? ''
        return name && command ? [{ name, command }] : []
      })
      const intro = section.querySelector('[data-command-intro]')?.textContent?.trim() ?? ''
      const command = section.querySelector('[data-help-command] code')?.textContent?.trim() ?? ''
      const guidanceHost = section.querySelector('[data-command-guidance]')
      const guidance = guidanceHost ? meaningfulNodes(guidanceHost) : []
      topics.push({ kind: 'commands', id, title: topicTitle, examples, intro, command, guidance })
      continue
    }

    const symptomElements = Array.from(section.querySelectorAll('article[data-symptom]'))
    if (symptomElements.length > 0) {
      const symptoms = symptomElements.flatMap((element) => {
        const anchor = element.id
        const symptomTitle = element.querySelector('h3')?.textContent?.trim() ?? ''
        const category = element.getAttribute('data-category') ?? ''
        const dl = element.querySelector('dl')
        if (!anchor || !symptomTitle) return []
        const search = [symptomTitle, element.textContent ?? '', element.getAttribute('data-search') ?? '', anchor]
          .join(' ')
          .toLowerCase()
        return [
          {
            anchor,
            title: symptomTitle,
            category,
            search,
            detail: dl ? [dl] : [],
          },
        ]
      })
      topics.push({ kind: 'troubleshooting', id, title: topicTitle, symptoms })
      continue
    }

    const body = meaningfulNodes(section).filter((node) => node !== topicHeading)
    topics.push({ kind: 'install', id, title: topicTitle, body })
  }
  return { title, topics, legacy: [] }
}

function HelpStateProvider({ children }: { children: ReactNode }) {
  const [standaloneHtml] = useState(takeStandaloneHelp)
  const standalone = standaloneHtml !== null
  const help = useQuery({
    queryKey: ['public-help'],
    enabled: !standalone,
    queryFn: async ({ signal }) => {
      const response = await fetch('/settings/help', { signal, cache: 'no-store' })
      if (!response.ok) throw new Error('help unavailable')
      const text = await response.text()
      const node = new DOMParser().parseFromString(text, 'text/html').getElementById('public-help')
      if (!node) throw new Error('help unavailable')
      return text
    },
    staleTime: Infinity,
    retry: false,
  })
  const html = standalone ? standaloneHtml : help.data
  const documentModel = useMemo(() => (html ? parseHelpHtml(html) : null), [html])
  const failed = !standalone && (help.isError || (html !== undefined && documentModel === null))

  const location = useRouterState({ select: (state) => state.location })
  const navigate = useNavigate()
  const [narrow, setNarrow] = useState(() => window.matchMedia(NARROW_QUERY).matches)
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState('')
  const [focusRequest, setFocusRequest] = useState<FocusRequest | null>(null)
  const [initialized, setInitialized] = useState(false)
  const [overrideHash, setOverrideHash] = useState<string | null>(null)

  const rootRef = useRef<HTMLDivElement>(null)
  const searchRef = useRef<HTMLInputElement>(null)
  const topicHeadingRef = useRef<HTMLHeadingElement>(null)
  const detailHeadingRef = useRef<HTMLHeadingElement>(null)
  const noticeRef = useRef<HTMLParagraphElement>(null)
  const rowRefs = useRef(new Map<string, HTMLAnchorElement>())
  const focusSeq = useRef(0)
  const lastAppliedFocus = useRef(0)
  const lastFocusTargetRef = useRef<FocusTarget | null>(null)
  const initializedRef = useRef(false)
  const initialLocationRef = useRef<{ hash: string; reason: string | null } | null>(null)
  if (initialLocationRef.current === null) {
    const params = new URLSearchParams(location.searchStr)
    initialLocationRef.current = { hash: location.hash, reason: params.get('reason') }
  }
  const previousHashRef = useRef<string | null>(null)
  const lastSelectedAnchorRef = useRef<string | null>(null)
  const listScrollRef = useRef(0)
  const searchId = useId()

  const effectiveHash = overrideHash && location.hash !== overrideHash ? overrideHash : location.hash

  const symptoms = useMemo(
    () => documentModel?.topics.flatMap((topic) => (topic.kind === 'troubleshooting' ? topic.symptoms : [])) ?? [],
    [documentModel],
  )
  const symptomMap = useMemo(() => new Map(symptoms.map((symptom) => [symptom.anchor, symptom])), [symptoms])
  const topicMap = useMemo(
    () => new Map(documentModel?.topics.map((topic) => [topic.id, topic]) ?? []),
    [documentModel],
  )
  const categories = useMemo(
    () => Array.from(new Set(symptoms.map((symptom) => symptom.category).filter(Boolean))),
    [symptoms],
  )
  const defaultTopicId = documentModel?.topics[0]?.id ?? ''

  const selection = useMemo<Selection>(() => {
    if (!documentModel) {
      return { topic: undefined, topicId: '', symptom: null, unknown: false }
    }
    if (!effectiveHash || effectiveHash === 'troubleshooting') {
      const topic = topicMap.get('troubleshooting') ?? documentModel.topics[0]
      return { topic, topicId: topic?.id ?? defaultTopicId, symptom: null, unknown: false }
    }
    const topic = topicMap.get(effectiveHash)
    if (topic) return { topic, topicId: topic.id, symptom: null, unknown: false }
    const symptom = symptomMap.get(effectiveHash)
    if (symptom) {
      const troubleshooting = topicMap.get('troubleshooting') ?? documentModel.topics[0]
      return { topic: troubleshooting, topicId: troubleshooting?.id ?? defaultTopicId, symptom, unknown: false }
    }
    const troubleshooting = topicMap.get('troubleshooting') ?? documentModel.topics[0]
    return { topic: troubleshooting, topicId: troubleshooting?.id ?? defaultTopicId, symptom: null, unknown: true }
  }, [defaultTopicId, documentModel, effectiveHash, symptomMap, topicMap])

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return symptoms.filter(
      (symptom) => (!category || symptom.category === category) && (!needle || symptom.search.includes(needle)),
    )
  }, [category, query, symptoms])

  const applyFocus = useCallback((target: FocusTarget) => {
    const element: HTMLElement | null =
      target.kind === 'search'
        ? searchRef.current
        : target.kind === 'topic'
          ? topicHeadingRef.current
          : target.kind === 'detail'
            ? detailHeadingRef.current
            : target.kind === 'notice'
              ? noticeRef.current
              : (rowRefs.current.get(target.anchor) ?? null)
    if (!element) return false
    if (target.kind === 'row') {
      element.focus({ preventScroll: true })
      const container = rootRef.current?.closest<HTMLElement>('main[data-scroll-restoration-id="main"]') ?? null
      if (container) container.scrollTop = listScrollRef.current
      else window.scrollTo(0, listScrollRef.current)
    } else {
      element.focus()
    }
    return true
  }, [])

  const requestFocus = (target: FocusTarget) => {
    lastFocusTargetRef.current = target
    focusSeq.current += 1
    setFocusRequest({ ...target, seq: focusSeq.current })
  }

  const reapplyFocus = useCallback(() => {
    const target = lastFocusTargetRef.current
    if (target) applyFocus(target)
  }, [applyFocus])

  const scrollContainer = () => rootRef.current?.closest<HTMLElement>('main[data-scroll-restoration-id="main"]') ?? null
  const readScroll = () => {
    const container = scrollContainer()
    return container ? container.scrollTop : window.scrollY
  }
  const goHash = (next: string) => {
    if (next === effectiveHash) {
      if (next === 'troubleshooting') requestFocus({ kind: 'search' })
      return
    }
    setOverrideHash(null)
    void navigate({ hash: next, search: true, resetScroll: false, hashScrollIntoView: false })
  }

  const openTopic = (topicId: string) => {
    goHash(topicId)
  }

  const openSymptom = (anchor: string) => {
    lastSelectedAnchorRef.current = anchor
    if (narrow && !selection.symptom) listScrollRef.current = readScroll()
    if (anchor === effectiveHash) {
      requestFocus({ kind: 'detail' })
      return
    }
    goHash(anchor)
  }

  const showList = () => {
    goHash('troubleshooting')
  }

  const clearFilters = () => {
    setQuery('')
    setCategory('')
    searchRef.current?.focus()
  }

  const onContentClick = (event: MouseEvent<HTMLDivElement>) => {
    const target = event.target instanceof Element ? event.target.closest('a') : null
    const href = target?.getAttribute('href')
    if (!href?.startsWith('#')) return
    event.preventDefault()
    const anchor = href.slice(1)
    if (symptomMap.has(anchor)) openSymptom(anchor)
    else if (topicMap.has(anchor)) openTopic(anchor)
  }

  useEffect(() => {
    const media = window.matchMedia(NARROW_QUERY)
    const update = () => setNarrow(media.matches)
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [])

  useLayoutEffect(() => {
    if (!documentModel || initializedRef.current) return
    initializedRef.current = true
    const initial = initialLocationRef.current ?? { hash: '', reason: null }
    let target = initial.hash
    if (initial.hash === 'isolation' && initial.reason) {
      const candidate = `isolation-${initial.reason}`
      target = symptomMap.has(candidate) ? candidate : 'isolation'
    }
    if (symptomMap.has(target)) {
      setQuery('')
      setCategory('')
      lastSelectedAnchorRef.current = target
    }
    if (target !== initial.hash) {
      setOverrideHash(target)
      void navigate({ hash: target, search: true, replace: true, resetScroll: false, hashScrollIntoView: false })
    }
    previousHashRef.current = target
    if (target && target !== initial.hash && symptomMap.has(target)) {
      requestFocus({ kind: 'detail' })
    } else if (target === 'troubleshooting') {
      requestFocus({ kind: 'search' })
    } else if (symptomMap.has(target)) {
      requestFocus({ kind: 'detail' })
    } else if (topicMap.has(target)) {
      requestFocus({ kind: 'topic' })
    } else if (target) {
      requestFocus({ kind: 'notice' })
    }
    setInitialized(true)
    // 초기 앵커는 한 번만 해석한다.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [documentModel])

  useEffect(() => {
    if (!initialized || !documentModel) return
    const nextHash = effectiveHash
    if (previousHashRef.current === null) {
      previousHashRef.current = nextHash
      return
    }
    if (previousHashRef.current === nextHash) return
    const previous = previousHashRef.current
    previousHashRef.current = nextHash
    const previousSelection = symptomMap.has(previous)
      ? { topicId: 'troubleshooting', symptom: symptomMap.get(previous) ?? null, unknown: false }
      : { topicId: topicMap.get(previous) ? previous : 'troubleshooting', symptom: null, unknown: false }
    const nextSelection = symptomMap.has(nextHash)
      ? { topicId: 'troubleshooting', symptom: symptomMap.get(nextHash) ?? null, unknown: false }
      : { topicId: topicMap.get(nextHash) ? nextHash : 'troubleshooting', symptom: null, unknown: false }
    if (symptomMap.has(nextHash)) {
      lastSelectedAnchorRef.current = nextHash
      requestFocus({ kind: 'detail' })
    } else if (!nextHash || topicMap.has(nextHash)) {
      const returningToTroubleshootingList =
        narrow &&
        Boolean(previousSelection.symptom) &&
        previousSelection.topicId === 'troubleshooting' &&
        nextSelection.topicId === 'troubleshooting'
      if (returningToTroubleshootingList && lastSelectedAnchorRef.current) {
        requestFocus({ kind: 'row', anchor: lastSelectedAnchorRef.current })
      } else {
        requestFocus({ kind: 'topic' })
      }
    } else {
      requestFocus({ kind: 'notice' })
    }
  }, [effectiveHash, initialized, documentModel, narrow, symptomMap, topicMap])

  useLayoutEffect(() => {
    if (!focusRequest || lastAppliedFocus.current === focusRequest.seq) return
    if (applyFocus(focusRequest)) lastAppliedFocus.current = focusRequest.seq
  })

  return (
    <HelpContext.Provider
      value={{
        document: documentModel ?? { title: '', topics: [], legacy: [] },
        narrow,
        rootRef,
        query,
        setQuery,
        category,
        setCategory,
        categories,
        symptoms,
        filtered,
        selection,
        searchId,
        searchRef,
        topicHeadingRef,
        detailHeadingRef,
        noticeRef,
        rowRefs,
        failed,
        reapplyFocus,
        openTopic,
        openSymptom,
        showList,
        clearFilters,
        onContentClick,
      }}
    >
      {children}
    </HelpContext.Provider>
  )
}

function ClonedNodes({ nodes, className }: { nodes: Node[]; className?: string }) {
  const host = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const element = host.current
    if (!element) return
    const copies = nodes.map((node) => node.cloneNode(true) as ChildNode)
    element.append(...copies)
    return () => {
      for (const copy of copies) copy.parentNode?.removeChild(copy)
    }
  }, [nodes])
  return <div ref={host} className={className} />
}

function TopicHeading({ topic, headingRef }: { topic: HelpTopic; headingRef: RefObject<HTMLHeadingElement | null> }) {
  return (
    <h2 ref={headingRef} tabIndex={-1} className="text-base leading-6 font-semibold">
      {topic.title}
    </h2>
  )
}

function TopicTabs({ layout }: { layout: HelpLayout }) {
  const { document, selection, openTopic } = useHelp()
  return (
    <nav className="flex flex-wrap gap-2">
      {document.topics.map((topic) => {
        const current = topic.id === selection.topicId
        return (
          <a
            key={topic.id}
            href={`#${topic.id}`}
            aria-current={current ? 'true' : undefined}
            onClick={(event) => {
              event.preventDefault()
              openTopic(topic.id)
            }}
            className={
              layout === 'public'
                ? cn(
                    'text-foreground inline-flex h-7 items-center rounded-[8px] border px-[10px] text-[12.8px] leading-5 font-medium no-underline hover:no-underline',
                    current ? 'border-border' : 'border-transparent',
                  )
                : cn(
                    'text-link text-sm leading-5 underline underline-offset-4',
                    current ? 'font-semibold' : 'font-normal',
                  )
            }
          >
            {topic.title}
          </a>
        )
      })}
    </nav>
  )
}

function SymptomDetail({ symptom, layout }: { symptom: HelpSymptom; layout: HelpLayout }) {
  const { detailHeadingRef, onContentClick } = useHelp()
  return (
    <div id={symptom.anchor} className="flex min-w-0 flex-col gap-4">
      <h3
        ref={detailHeadingRef}
        tabIndex={-1}
        className={cn('font-semibold', layout === 'public' ? 'text-base leading-6' : 'text-sm leading-5')}
      >
        {symptom.title}
      </h3>
      <div onClick={onContentClick}>
        <ClonedNodes
          nodes={symptom.detail}
          className={cn(
            '[&_dl]:grid [&_dl]:grid-cols-[110px_minmax(0,1fr)] [&_dl]:gap-x-4 [&_dl]:gap-y-3',
            '[&_dt]:text-xs [&_dt]:leading-4 [&_dt]:font-semibold',
            '[&_dd]:min-w-0 [&_dd]:text-sm [&_dd]:leading-5 [&_dd]:break-words',
            '[&_dd_code]:bg-muted [&_dd_code]:rounded [&_dd_code]:px-1.5 [&_dd_code]:py-0.5',
          )}
        />
      </div>
    </div>
  )
}

function TroubleshootingTopic({
  topic,
  layout,
}: {
  topic: Extract<HelpTopic, { kind: 'troubleshooting' }>
  layout: HelpLayout
}) {
  const help = useHelp()
  const {
    narrow,
    query,
    setQuery,
    category,
    setCategory,
    categories,
    filtered,
    selection,
    searchId,
    searchRef,
    topicHeadingRef,
    noticeRef,
    rowRefs,
    openSymptom,
    showList,
    clearFilters,
  } = help
  const selectedAnchor = selection.symptom?.anchor ?? null
  const listVisible = !narrow || !selection.symptom
  const detailVisible = !narrow || Boolean(selection.symptom)
  const notice = selection.unknown ? (
    <p ref={noticeRef} tabIndex={-1} className="text-sm leading-5">
      항목을 찾을 수 없습니다.
    </p>
  ) : null

  const controls = (
    <div className="flex flex-col gap-4">
      <label htmlFor={searchId}>
        증상 검색
        <Input
          ref={searchRef}
          id={searchId}
          type="search"
          placeholder="증상 또는 오류 문구"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
      </label>
      <SelectField>
        주제
        <Select
          value={category || ALL_CATEGORIES}
          onValueChange={(value) => setCategory(value === ALL_CATEGORIES ? '' : value)}
        >
          <SelectTrigger aria-label="주제" className="w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent aria-label="주제">
            <SelectItem value={ALL_CATEGORIES}>모든 주제</SelectItem>
            {categories.map((each) => (
              <SelectItem key={each} value={each}>
                {each}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </SelectField>
    </div>
  )

  const list = (
    <div className="flex flex-col">
      <p role="status" className="text-muted-foreground mt-4 text-xs leading-4">
        {filtered.length}개 결과
      </p>
      {filtered.length === 0 ? (
        <div className="mt-2 flex flex-col items-start gap-2">
          <p className="text-sm leading-5">검색 조건에 맞는 증상이 없습니다.</p>
          <Button variant="outline" type="button" onClick={clearFilters}>
            검색 조건 지우기
          </Button>
        </div>
      ) : (
        <div
          className={cn('mt-2 flex flex-col', layout === 'app' ? 'border-border rounded-[10px] border p-[2px]' : '')}
        >
          {filtered.map((symptom, index) => {
            const selected = symptom.anchor === selectedAnchor
            return (
              <a
                key={symptom.anchor}
                href={`#${symptom.anchor}`}
                data-help-row={symptom.anchor}
                aria-current={selected ? 'true' : undefined}
                ref={(element) => {
                  if (element) rowRefs.current.set(symptom.anchor, element)
                  else rowRefs.current.delete(symptom.anchor)
                }}
                onClick={(event) => {
                  event.preventDefault()
                  openSymptom(symptom.anchor)
                }}
                className={cn(
                  'text-link flex h-9 shrink-0 items-center px-2 text-sm leading-5 no-underline hover:no-underline',
                  selected ? 'bg-muted font-semibold' : 'font-normal',
                  layout === 'app' && index > 0 ? 'border-border border-t' : '',
                )}
              >
                {symptom.title}
              </a>
            )
          })}
        </div>
      )}
    </div>
  )

  const headingInLeft = layout === 'app' && !narrow
  const left = (
    <div
      className={cn('flex flex-col', !narrow && (layout === 'public' ? 'w-[394px] shrink-0' : 'w-[310px] shrink-0'))}
    >
      {headingInLeft && (
        <div className="mb-4">
          <TopicHeading topic={topic} headingRef={topicHeadingRef} />
        </div>
      )}
      {controls}
      {narrow && notice}
      {listVisible && list}
    </div>
  )

  const right = (
    <div className={cn('min-w-0', narrow ? 'w-full' : 'flex-1 pl-6')}>
      {narrow && selection.symptom && (
        <a
          href={`#${topic.id}`}
          onClick={(event) => {
            event.preventDefault()
            showList()
          }}
          className="text-link mb-4 inline-block text-sm leading-5 underline underline-offset-4"
        >
          증상 목록
        </a>
      )}
      {!narrow && notice}
      {selection.symptom ? (
        <SymptomDetail symptom={selection.symptom} layout={layout} />
      ) : (
        !selection.unknown && (
          <p className="text-muted-foreground text-sm leading-5">해결 방법을 보려면 증상을 선택하세요.</p>
        )
      )}
    </div>
  )

  return (
    <section id={topic.id} className="flex min-w-0 flex-col gap-4">
      {!headingInLeft && <TopicHeading topic={topic} headingRef={topicHeadingRef} />}
      <div className={narrow ? 'flex min-w-0 flex-col gap-4' : 'flex min-w-0 items-start gap-6'}>
        {listVisible && left}
        {detailVisible && right}
      </div>
    </section>
  )
}

function InstallTopic({ topic }: { topic: Extract<HelpTopic, { kind: 'install' }> }) {
  const { topicHeadingRef } = useHelp()
  return (
    <section id={topic.id} className="flex min-w-0 flex-col gap-4">
      <TopicHeading topic={topic} headingRef={topicHeadingRef} />
      <ClonedNodes
        nodes={topic.body}
        className="[&_a]:text-link flex flex-col gap-4 text-sm leading-5 [&_a]:underline-offset-4"
      />
    </section>
  )
}

function CommandTopic({ topic }: { topic: Extract<HelpTopic, { kind: 'commands' }> }) {
  const { topicHeadingRef } = useHelp()
  const [copyStatus, setCopyStatus] = useState<string | null>(null)
  const copyIdRef = useRef(0)
  useEffect(
    () => () => {
      copyIdRef.current += 1
    },
    [],
  )
  const copyCommand = () => {
    const id = ++copyIdRef.current
    void (async () => {
      let message: string
      try {
        if (!navigator.clipboard?.writeText) throw new Error('clipboard unavailable')
        await navigator.clipboard.writeText(topic.command)
        message = '명령을 복사했습니다.'
      } catch {
        message = '명령을 선택해 직접 복사하세요.'
      }
      if (id !== copyIdRef.current) return
      setCopyStatus(message)
    })()
  }
  return (
    <section id={topic.id} className="flex min-w-0 flex-col gap-4">
      <TopicHeading topic={topic} headingRef={topicHeadingRef} />
      {topic.examples.map((example) => (
        <div
          key={example.name}
          className="border-border bg-card flex w-full max-w-[1200px] flex-col gap-2 rounded-[10px] border p-4"
        >
          <p className="text-sm leading-5 font-medium">{example.name}</p>
          <pre className="font-mono text-xs leading-4 break-words whitespace-pre-wrap">
            <code>{example.command}</code>
          </pre>
        </div>
      ))}
      <p className="text-sm leading-5">{topic.intro}</p>
      <pre className="font-mono text-xs leading-4 break-words whitespace-pre-wrap">
        <code>{topic.command}</code>
      </pre>
      <div className="flex flex-col items-start gap-2">
        <Button variant="outline" type="button" aria-label={`명령 복사, ${topic.title}`} onClick={copyCommand}>
          명령 복사
        </Button>
        {copyStatus && <p role="status">{copyStatus}</p>}
      </div>
      <ClonedNodes nodes={topic.guidance} className="flex flex-col gap-4 text-sm leading-5" />
    </section>
  )
}

function HelpInterior({ layout }: { layout: HelpLayout }) {
  const help = useHelp()
  const { document, selection, rootRef, failed, reapplyFocus } = help
  useLayoutEffect(() => {
    reapplyFocus()
  }, [layout, reapplyFocus])
  if (failed) {
    return (
      <div className={layout === 'public' ? 'p-6' : undefined}>
        <p role="alert">
          도움말을 열 수 없습니다. <a href="/settings/help">다시 열기</a>
        </p>
      </div>
    )
  }
  if (!document.topics.length && !document.title && !document.legacy.length) return null
  if (document.topics.length === 0) {
    return (
      <div ref={rootRef} className="flex flex-col gap-4">
        <h1 className="text-lg leading-7 font-semibold">{document.title}</h1>
        <ClonedNodes nodes={document.legacy} className="[&_a]:text-link flex flex-col gap-4 text-sm leading-5" />
      </div>
    )
  }
  const topic = selection.topic
  const className = layout === 'public' ? 'bg-background min-h-screen p-6' : 'min-w-0'
  return (
    <div className={className}>
      <div ref={rootRef} className="flex min-w-0 flex-col gap-4">
        <h1 className="text-lg leading-7 font-semibold">{document.title}</h1>
        <TopicTabs layout={layout} />
        {topic?.kind === 'troubleshooting' && <TroubleshootingTopic topic={topic} layout={layout} />}
        {topic?.kind === 'install' && <InstallTopic topic={topic} />}
        {topic?.kind === 'commands' && <CommandTopic key={topic.id} topic={topic} />}
      </div>
    </div>
  )
}

export function HelpProvider({ children }: { children: ReactNode }) {
  return <HelpStateProvider>{children}</HelpStateProvider>
}

export function HelpPage({ layout }: { layout: HelpLayout }) {
  useHelp()
  return <HelpInterior layout={layout} />
}
