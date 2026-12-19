import { useQuery } from '@tanstack/react-query'
import { useNavigate, useRouterState } from '@tanstack/react-router'
import { cn } from 'cn'
import {
  createContext,
  Fragment,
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
}

interface Selection {
  topic: HelpTopic | undefined
  topicId: string
  symptom: HelpSymptom | null
  unknown: boolean
}

type AddressFocusTarget =
  { kind: 'search' } | { kind: 'topic' } | { kind: 'detail' } | { kind: 'notice' } | { kind: 'row'; anchor: string }

interface HelpContextValue {
  document: HelpDocument | null
  narrow: boolean
  rootRef: RefObject<HTMLDivElement | null>
  query: string
  setQuery: (value: string) => void
  category: string
  setCategory: (value: string) => void
  categories: string[]
  filtered: HelpSymptom[]
  selection: Selection
  searchId: string
  searchRef: RefObject<HTMLInputElement | null>
  topicHeadingRef: RefObject<HTMLHeadingElement | null>
  detailHeadingRef: RefObject<HTMLHeadingElement | null>
  noticeRef: RefObject<HTMLParagraphElement | null>
  rowRefs: RefObject<Map<string, HTMLAnchorElement>>
  focusMemoryRef: RefObject<string | null>
  failed: boolean
  applyPendingFocus: () => void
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

function readStandaloneHelp() {
  const fallback = document.getElementById('help-fallback')
  const node = fallback?.querySelector('#public-help')
  return node ? node.outerHTML : null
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
  if (sections.length === 0) return null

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
  return topics.length > 0 ? { title, topics } : null
}

function focusKey(element: Element | Node | null) {
  if (!(element instanceof HTMLElement)) return null
  if (element.dataset.helpFocus) return element.dataset.helpFocus
  if (element instanceof HTMLAnchorElement) {
    const href = element.getAttribute('href')
    if (href) return `href:${href}`
  }
  return null
}

function findFocusTarget(root: HTMLElement, key: string) {
  for (const element of root.querySelectorAll<HTMLElement>('[data-help-focus], a')) {
    if (focusKey(element) === key) return element
  }
  return null
}

export function HelpProvider({ children }: { children: ReactNode }) {
  const [standaloneHtml] = useState(readStandaloneHelp)
  const standalone = standaloneHtml !== null
  useLayoutEffect(() => {
    if (!standalone) return
    const fallback = document.getElementById('help-fallback')
    fallback?.querySelector('#public-help')?.remove()
    if (fallback) fallback.hidden = true
  }, [standalone])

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
  const failed = !documentModel && (standalone || help.isError || html !== undefined)

  const location = useRouterState({ select: (state) => state.location })
  const navigate = useNavigate()
  const addressHash = location.hash
  const [narrow, setNarrow] = useState(() => window.matchMedia(NARROW_QUERY).matches)
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState('')

  const rootRef = useRef<HTMLDivElement>(null)
  const searchRef = useRef<HTMLInputElement>(null)
  const topicHeadingRef = useRef<HTMLHeadingElement>(null)
  const detailHeadingRef = useRef<HTMLHeadingElement>(null)
  const noticeRef = useRef<HTMLParagraphElement>(null)
  const rowRefs = useRef(new Map<string, HTMLAnchorElement>())
  const focusMemoryRef = useRef<string | null>(null)
  const addressFocusRef = useRef<AddressFocusTarget | null>(null)
  const pendingFocusRef = useRef<AddressFocusTarget | null>(null)
  const previousHashRef = useRef<string | null>(null)
  const listScrollRef = useRef(0)
  const searchId = useId()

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
  const troubleshooting = useMemo(
    () => documentModel?.topics.find((topic) => topic.kind === 'troubleshooting') ?? documentModel?.topics[0],
    [documentModel],
  )

  const selection = useMemo<Selection>(() => {
    if (!documentModel || !troubleshooting) {
      return { topic: undefined, topicId: '', symptom: null, unknown: false }
    }
    if (!addressHash || addressHash === 'troubleshooting') {
      const topic = topicMap.get('troubleshooting') ?? troubleshooting
      return { topic, topicId: topic.id, symptom: null, unknown: false }
    }
    const topic = topicMap.get(addressHash)
    if (topic) return { topic, topicId: topic.id, symptom: null, unknown: false }
    const symptom = symptomMap.get(addressHash)
    if (symptom) return { topic: troubleshooting, topicId: troubleshooting.id, symptom, unknown: false }
    return { topic: troubleshooting, topicId: troubleshooting.id, symptom: null, unknown: true }
  }, [addressHash, documentModel, symptomMap, topicMap, troubleshooting])

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return symptoms.filter(
      (symptom) => (!category || symptom.category === category) && (!needle || symptom.search.includes(needle)),
    )
  }, [category, query, symptoms])

  const reasonParam = addressHash === 'isolation' ? new URLSearchParams(location.searchStr).get('reason') : null
  const reasonTarget =
    reasonParam === null ? null : symptomMap.has(`isolation-${reasonParam}`) ? `isolation-${reasonParam}` : 'isolation'

  useLayoutEffect(() => {
    if (!documentModel || reasonTarget === null) return
    const nextSearch = { ...(location.search as Record<string, unknown>) }
    delete nextSearch.reason
    void navigate({
      hash: reasonTarget,
      search: nextSearch as never,
      replace: true,
      resetScroll: false,
      hashScrollIntoView: false,
    })
  }, [documentModel, location.search, navigate, reasonTarget])

  const scrollElement = useCallback(
    () => rootRef.current?.closest<HTMLElement>('main[data-scroll-restoration-id="main"]') ?? null,
    [],
  )
  const readScroll = () => {
    const element = scrollElement()
    return element ? element.scrollTop : window.scrollY
  }

  const applyAddressFocus = useCallback(
    (target: AddressFocusTarget) => {
      if (target.kind === 'search') {
        const search = searchRef.current
        if (!search) return false
        search.focus()
        return true
      }
      if (target.kind === 'topic') {
        const heading = topicHeadingRef.current
        if (!heading) return false
        heading.focus()
        return true
      }
      if (target.kind === 'detail') {
        const heading = detailHeadingRef.current
        if (!heading) return false
        heading.focus()
        return true
      }
      if (target.kind === 'notice') {
        const notice = noticeRef.current
        if (!notice) return false
        notice.focus()
        return true
      }
      const row = rowRefs.current.get(target.anchor)
      if (!row) {
        const search = searchRef.current
        if (!search) return false
        search.focus()
        return true
      }
      row.focus({ preventScroll: true })
      const element = scrollElement()
      if (element) element.scrollTop = listScrollRef.current
      else window.scrollTo(0, listScrollRef.current)
      return true
    },
    [scrollElement],
  )

  const applyPendingFocus = useCallback(() => {
    const target = pendingFocusRef.current
    if (!target) return
    if (applyAddressFocus(target)) pendingFocusRef.current = null
  }, [applyAddressFocus])

  useLayoutEffect(() => {
    if (!documentModel) return
    const currentHash = addressHash
    const previousHash = previousHashRef.current
    if (previousHash === currentHash) return
    previousHashRef.current = currentHash

    let target: AddressFocusTarget | null = null
    if (previousHash === null) {
      if ((reasonTarget === null || reasonTarget === currentHash) && currentHash) {
        if (currentHash === 'troubleshooting') {
          target = { kind: 'search' }
        } else if (symptomMap.has(currentHash)) {
          target = { kind: 'detail' }
        } else if (topicMap.has(currentHash)) {
          target = { kind: 'topic' }
        } else {
          target = { kind: 'notice' }
        }
      }
    } else if (symptomMap.has(currentHash)) {
      target = { kind: 'detail' }
    } else if (!currentHash || topicMap.has(currentHash)) {
      target =
        narrow && previousHash && symptomMap.has(previousHash) && selection.topicId === 'troubleshooting'
          ? { kind: 'row', anchor: previousHash }
          : { kind: 'topic' }
    } else {
      target = { kind: 'notice' }
    }
    addressFocusRef.current = target
    if (!target) {
      pendingFocusRef.current = null
      return
    }
    if (applyAddressFocus(target)) pendingFocusRef.current = null
    else pendingFocusRef.current = target
  }, [addressHash, applyAddressFocus, documentModel, narrow, reasonTarget, selection.topicId, symptomMap, topicMap])

  useEffect(() => {
    const onHashChange = () => {
      if (document.activeElement !== document.body && document.activeElement !== document.documentElement) return
      const target = addressFocusRef.current
      if (target && !applyAddressFocus(target)) pendingFocusRef.current = target
    }
    window.addEventListener('hashchange', onHashChange)
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [applyAddressFocus])

  useEffect(() => {
    const media = window.matchMedia(NARROW_QUERY)
    const update = () => setNarrow(media.matches)
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [])

  useEffect(() => {
    const onFocusIn = (event: FocusEvent) => {
      const root = rootRef.current
      const target = event.target
      if (!root || !(target instanceof Node) || !root.contains(target)) {
        if (target !== document.body) focusMemoryRef.current = null
        return
      }
      focusMemoryRef.current = focusKey(target)
    }
    const onFocusOut = (event: FocusEvent) => {
      const root = rootRef.current
      const target = event.target
      if (!root || !(target instanceof Node) || !root.contains(target)) return
      const next = event.relatedTarget
      if (next instanceof Node && root.contains(next)) return
      queueMicrotask(() => {
        if (!rootRef.current) return
        const active = document.activeElement
        if (active === document.body || active === document.documentElement) focusMemoryRef.current = null
      })
    }
    document.addEventListener('focusin', onFocusIn)
    document.addEventListener('focusout', onFocusOut)
    return () => {
      document.removeEventListener('focusin', onFocusIn)
      document.removeEventListener('focusout', onFocusOut)
    }
  }, [])

  const navigateHash = (next: string) => {
    if (next === addressHash) return
    void navigate({ hash: next, search: true, resetScroll: false, hashScrollIntoView: false })
  }

  const openTopic = (topicId: string) => {
    navigateHash(topicId)
  }

  const openSymptom = (anchor: string) => {
    if (anchor === addressHash) {
      detailHeadingRef.current?.focus()
      return
    }
    if (narrow && !selection.symptom) listScrollRef.current = readScroll()
    navigateHash(anchor)
  }

  const showList = () => {
    navigateHash('troubleshooting')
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

  return (
    <HelpContext.Provider
      value={{
        document: documentModel,
        narrow,
        rootRef,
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
        detailHeadingRef,
        noticeRef,
        rowRefs,
        focusMemoryRef,
        failed,
        applyPendingFocus,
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
    <h2 ref={headingRef} tabIndex={-1} data-help-focus="topic-heading" className="help-topic-title">
      {topic.title}
    </h2>
  )
}

function TopicTabs({ layout }: { layout: HelpLayout }) {
  const { document, selection, openTopic } = useHelp()
  if (!document) return null
  return (
    <nav aria-label="도움말 주제" className={cn('flex flex-wrap gap-2', layout === 'public' && 'min-h-8 items-center')}>
      {document.topics.map((topic) => {
        const current = topic.id === selection.topicId
        return (
          <a
            key={topic.id}
            href={`#${topic.id}`}
            data-help-focus={`topic:${topic.id}`}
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
    <div id={symptom.anchor} className={cn('help-symptom', layout === 'app' && 'help-symptom-app')}>
      <h3
        ref={detailHeadingRef}
        tabIndex={-1}
        data-help-focus="detail-heading"
        className={layout === 'public' ? 'help-symptom-title' : 'help-detail-title-app'}
      >
        {symptom.title}
      </h3>
      <div onClick={onContentClick} className="help-content">
        <ClonedNodes nodes={symptom.detail} />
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
  } = useHelp()
  const selectedAnchor = selection.symptom?.anchor ?? null
  const listVisible = !narrow || !selection.symptom
  const detailVisible = !narrow || Boolean(selection.symptom)
  const headingInLeft = layout === 'app' && !narrow
  const notice = selection.unknown ? (
    <p ref={noticeRef} tabIndex={-1} data-help-focus="notice" className="text-sm leading-5">
      항목을 찾을 수 없습니다.
    </p>
  ) : null

  const left = (
    <div
      className={cn(
        'flex flex-col gap-2',
        !narrow && (layout === 'public' ? 'w-[394px] shrink-0' : 'w-[310px] shrink-0'),
      )}
    >
      {headingInLeft && <TopicHeading topic={topic} headingRef={topicHeadingRef} />}
      <label htmlFor={searchId}>
        증상 검색
        <Input
          ref={searchRef}
          id={searchId}
          data-help-focus="search"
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
          <SelectTrigger aria-label="주제" data-help-focus="topic-select" className="w-full">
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
      {narrow && notice}
      <p role="status" className="text-muted-foreground text-xs leading-4">
        {filtered.length}개 결과
      </p>
      {filtered.length === 0 ? (
        <div className="flex flex-col items-start gap-2">
          <p className="text-sm leading-5">검색 조건에 맞는 증상이 없습니다.</p>
          <Button variant="outline" type="button" onClick={clearFilters}>
            검색 조건 지우기
          </Button>
        </div>
      ) : (
        <div
          className={cn('flex flex-col', layout === 'app' ? 'border-border rounded-[10px] border p-[2px]' : undefined)}
        >
          {filtered.map((symptom, index) => {
            const selected = symptom.anchor === selectedAnchor
            return (
              <Fragment key={symptom.anchor}>
                {layout === 'app' && index > 0 && <div aria-hidden="true" className="bg-border h-px shrink-0" />}
                <a
                  href={`#${symptom.anchor}`}
                  data-help-row={symptom.anchor}
                  data-help-focus={`row:${symptom.anchor}`}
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
                    'text-link flex min-h-9 shrink-0 items-center px-2 py-2 text-sm leading-5 no-underline hover:no-underline',
                    selected ? 'bg-muted font-semibold' : 'font-normal',
                    layout === 'app' &&
                      (index === 0 ? 'rounded-t-[7px]' : index === filtered.length - 1 ? 'rounded-b-[7px]' : ''),
                    layout === 'app' && index === 0 && index === filtered.length - 1 && 'rounded-[7px]',
                  )}
                >
                  {symptom.title}
                </a>
              </Fragment>
            )
          })}
        </div>
      )}
    </div>
  )

  const right = (
    <div className={cn('min-w-0', narrow ? 'w-full' : 'flex-1 pl-6')}>
      {narrow && selection.symptom && (
        <a
          href={`#${topic.id}`}
          data-help-focus="back-to-list"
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

  const grid = (
    <div className={narrow ? 'flex min-w-0 flex-col gap-4' : 'flex min-w-0 items-start gap-6'}>
      {listVisible && left}
      {detailVisible && right}
    </div>
  )
  return (
    <section
      id={topic.id}
      className={cn(
        'flex min-w-0 flex-col',
        headingInLeft ? undefined : layout === 'public' && !narrow ? 'gap-4' : 'gap-2',
      )}
    >
      {!headingInLeft && <TopicHeading topic={topic} headingRef={topicHeadingRef} />}
      {grid}
    </section>
  )
}

function InstallTopic({ topic }: { topic: Extract<HelpTopic, { kind: 'install' }> }) {
  const { topicHeadingRef } = useHelp()
  return (
    <section id={topic.id} className="flex min-w-0 flex-col gap-4">
      <TopicHeading topic={topic} headingRef={topicHeadingRef} />
      <ClonedNodes nodes={topic.body} className="help-content flex flex-col gap-4 text-sm leading-5" />
    </section>
  )
}

function CommandTopic({ topic }: { topic: Extract<HelpTopic, { kind: 'commands' }> }) {
  const { topicHeadingRef } = useHelp()
  const [copyStatus, setCopyStatus] = useState('')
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
        <div key={example.name} className="help-command-box">
          <p className="help-command-name">{example.name}</p>
          <pre className="help-command-entry">
            <code>{example.command}</code>
          </pre>
        </div>
      ))}
      <p className="help-command-intro">{topic.intro}</p>
      <pre className="help-single-command">
        <code>{topic.command}</code>
      </pre>
      <div className="flex flex-col items-start">
        <Button
          variant="outline"
          type="button"
          data-help-focus={`copy:${topic.id}`}
          aria-label={`명령 복사, ${topic.title}`}
          onClick={copyCommand}
        >
          명령 복사
        </Button>
        <p role="status" className={cn(copyStatus && 'mt-2')}>
          {copyStatus}
        </p>
      </div>
      <ClonedNodes nodes={topic.guidance} className="help-content help-guidance" />
    </section>
  )
}

export function HelpPage({ layout }: { layout: HelpLayout }) {
  const help = useHelp()
  const { document: helpDocument, selection, rootRef, failed, focusMemoryRef, applyPendingFocus } = help

  useLayoutEffect(() => {
    if (helpDocument) applyPendingFocus()
  }, [applyPendingFocus, helpDocument, selection])

  useLayoutEffect(() => {
    const key = focusMemoryRef.current
    if (!key) return
    const root = rootRef.current
    if (!root) return
    findFocusTarget(root, key)?.focus()
  }, [focusMemoryRef, layout, rootRef])

  useLayoutEffect(() => {
    const root = rootRef.current
    return () => {
      if (!root?.isConnected) return
      const active = document.activeElement
      focusMemoryRef.current = active instanceof Node && root.contains(active) ? focusKey(active) : null
    }
  }, [focusMemoryRef, layout, rootRef])

  if (failed) {
    return (
      <div className={layout === 'public' ? 'p-6' : undefined}>
        <p role="alert">
          도움말을 열 수 없습니다. <a href="/settings/help">다시 열기</a>
        </p>
      </div>
    )
  }
  if (!helpDocument) return null
  const topic = selection.topic
  const className = layout === 'public' ? 'bg-background min-h-screen p-6' : 'min-w-0'
  return (
    <div className={className}>
      <div ref={rootRef} className="flex min-w-0 flex-col gap-4">
        <h1 className="help-page-title">{helpDocument.title}</h1>
        <TopicTabs layout={layout} />
        {topic?.kind === 'troubleshooting' && <TroubleshootingTopic topic={topic} layout={layout} />}
        {topic?.kind === 'install' && <InstallTopic topic={topic} />}
        {topic?.kind === 'commands' && <CommandTopic key={topic.id} topic={topic} />}
      </div>
    </div>
  )
}
