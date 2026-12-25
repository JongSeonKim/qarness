// 받은 일 화면이다. 왼쪽은 탭과 목록, 오른쪽은 연 항목의 상세다. 폭이 좁으면 상세가 목록을 덮는다.
import { useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import { cn } from 'cn'
import { Inbox, TriangleAlert, Undo2, X } from 'lucide-react'
import { type KeyboardEvent, type ReactNode, useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from 'react'
import { toast } from 'sonner'

import { isAccessBlockedQuery } from '@/api/access-blocked'
import { AccountError, isSessionFailure, tabUser } from '@/api/accounts'
import { changeInbox, inboxKey, showMoreInbox } from '@/api/inbox'
import type { InboxChange, InboxItem, ProjectView } from '@/api/schema.gen'
import { useEnvironment } from '@/domain/environment-context'
import { loginLostMessage } from '@/domain/failure-messages'
import { offlineButton } from '@/domain/offline-button'
import { Button } from '@/ui/button'
import { formatDateTime, formatRelative } from '@/ui/date-time'
import { EmptyNotice } from '@/ui/empty-notice'
import { lockedButtonClass } from '@/ui/form'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/ui/tabs'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/ui/tooltip'

import { ItemTarget } from './item-target'
import { itemSentence, itemTitle } from './item-text'
import { type InboxTab, tabLabels } from './search'
import { useInbox } from './use-inbox'

const emptyTitles: Record<InboxTab, string> = {
  inbox: '받은 일이 없습니다.',
  snoozed: '미룬 일이 없습니다.',
  done: '완료된 일이 없습니다.',
}

type Mark = Pick<InboxChange, 'snoozed' | 'completed'>

/** 세션이 끝났거나 탭의 계정이 바뀌어 거절됐다. */
function isSessionLost(error: unknown, user: string) {
  return (
    isSessionFailure(error) ||
    (error instanceof AccountError && (error.status === 401 || error.code === 'WRONG_OWNER')) ||
    tabUser() !== user
  )
}

/** 권한이 없거나 탭의 계정이 세션과 다르다. 세션을 다시 읽어야 어느 쪽인지 안다. */
const isForbidden = (error: unknown) => error instanceof AccountError && error.code === 'FORBIDDEN'

/** 바꾼 뒤와 바꾸지 못한 때의 안내, 되돌리는 값이다. */
function moved(change: Mark): { message: string; failure: string; undo: Mark } {
  if (change.completed)
    return { message: '완료했습니다.', failure: '완료하지 못했습니다. 다시 시도하세요.', undo: { completed: false } }
  return change.snoozed
    ? { message: '미룬 일로 이동했습니다.', failure: '미루지 못했습니다. 다시 시도하세요.', undo: { snoozed: false } }
    : {
        message: '받은 일로 이동했습니다.',
        failure: '미룸을 해제하지 못했습니다. 다시 시도하세요.',
        undo: { snoozed: true },
      }
}

/** 그려진 뒤에 초점을 둘 곳이다. 상세 제목은 항목을 읽을 때까지 기다리고, 없는 행은 화면 제목이 대신한다. */
type Wanted = 'title' | 'detail' | { row: string }

export function InboxScreen({
  user,
  project,
  tab,
  itemId,
  refused,
}: {
  user: string
  project: ProjectView
  tab: InboxTab
  /** 주소의 연 항목이다. 읽은 목록에 없으면 상세를 열지 않는다. */
  itemId: string | undefined
  refused: (error: unknown) => ReactNode
}) {
  const client = useQueryClient()
  const navigate = useNavigate()
  const { disconnected, reloadSession } = useEnvironment()
  const { query, blocked, refusal, list, counts } = useInbox(user, project.id, tab)
  const urlTab = tab === 'inbox' ? undefined : tab
  const items = list?.items ?? []

  const found = items.find((item) => item.itemId === itemId)
  // 다시 읽은 목록에서 빠져도 연 상세는 남긴다.
  const [held, setHeld] = useState<InboxItem>()
  if (found && found !== held) setHeld(found)
  if (held && held.itemId !== itemId) setHeld(undefined)
  /** 누른 사이에 해결됐다고 답받은 항목이다. 그 전에 읽은 목록보다 앞선다. */
  const [resolved, setResolved] = useState<InboxItem>()
  const selected = !itemId ? undefined : resolved?.itemId === itemId ? resolved : (found ?? held)

  const title = useRef<HTMLHeadingElement>(null)
  const detailTitle = useRef<HTMLHeadingElement>(null)
  const rows = useRef(new Map<string, HTMLAnchorElement>())
  const wanted = useRef<Wanted>(null)
  /** 저장한 뒤 상세를 닫을 때 연 행 대신 초점을 둘 곳이다. */
  const afterClose = useRef<Wanted>(null)
  const [, setFocusRequest] = useState(0)
  function focusLater(target: Wanted) {
    wanted.current = target
    setFocusRequest((count) => count + 1)
  }

  const previous = useRef<{ tab: InboxTab; itemId: string | undefined }>({ tab, itemId: undefined })
  useLayoutEffect(() => {
    const before = previous.current
    previous.current = { tab, itemId }
    // 탭을 옮기면 초점은 누른 탭에 둔다.
    if (before.tab !== tab) wanted.current = null
    else if (before.itemId === itemId) return
    else if (itemId) wanted.current = 'detail'
    else if (before.itemId) {
      wanted.current = afterClose.current ?? { row: before.itemId }
      afterClose.current = null
    }
  }, [tab, itemId])
  useLayoutEffect(() => {
    const target = wanted.current
    if (!target) return
    const node =
      target === 'title' ? title.current : target === 'detail' ? detailTitle.current : rows.current.get(target.row)
    if (target === 'detail' && !node) return
    wanted.current = null
    const aim = node ?? title.current
    aim?.focus()
    // 폭이 좁아 상세가 목록을 덮으면 목록 안의 것은 초점을 받지 못한다.
    if (document.activeElement !== aim) detailTitle.current?.focus()
  })

  const search = (item?: string) => ({ tab: urlTab, item })
  const close = () => void navigate({ to: '/inbox', search: search(), resetScroll: false })
  /** 저장한 항목의 상세를 닫고 화면 제목으로 간다. */
  function drop() {
    afterClose.current = 'title'
    void navigate({ to: '/inbox', search: search(), replace: true, resetScroll: false })
  }

  const panelOpen = !!selected
  const escape = useEffectEvent((event: globalThis.KeyboardEvent) => {
    if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing) return
    event.preventDefault()
    close()
  })
  useEffect(() => {
    if (!panelOpen) return
    document.addEventListener('keydown', escape)
    return () => document.removeEventListener('keydown', escape)
  }, [panelOpen])

  /** 다른 탭의 값과 건수도 바뀌어, 저장한 뒤에 시작한 조회로 모두 다시 읽는다. */
  const reload = () => client.invalidateQueries({ queryKey: inboxKey(user, project.id) })
  const reread = () => void reloadSession().catch(() => null)

  // 연 항목은 읽은 것으로 표시한다. 실패는 알리지 않고, 접근을 잃은 것만 화면에 반영한다.
  const [seen, setSeen] = useState<ReadonlySet<string>>(new Set())
  const marked = useRef(new Set<string>())
  const unreadId = selected?.unread ? selected.itemId : undefined
  const markRead = useEffectEvent((id: string) => {
    if (marked.current.has(id)) return
    if (tabUser() !== user) return reread()
    marked.current.add(id)
    void changeInbox(project.id, id, { read: true }).then(
      () => setSeen((ids) => new Set(ids).add(id)),
      (error: unknown) => {
        if (isSessionLost(error, user)) reread()
        else if (isForbidden(error))
          void reloadSession().then(
            (current) => {
              if (current === user) void reload()
            },
            () => null,
          )
      },
    )
  })
  useEffect(() => {
    if (unreadId && !disconnected) markRead(unreadId)
  }, [unreadId, disconnected])

  const opened = useRef(itemId)
  const shownTab = useRef(tab)
  useLayoutEffect(() => {
    opened.current = itemId
    shownTab.current = tab
  })
  const mounted = useRef(false)
  /** 「되돌리기」 안내는 늘 하나다. */
  const undoToast = useRef<string | number>(undefined)
  const dismissUndo = () => {
    // ID 없이 부르면 모든 안내가 닫힌다.
    if (undoToast.current !== undefined) toast.dismiss(undoToast.current)
  }
  const leave = useEffectEvent(dismissUndo)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      // 화면을 벗어나거나 프로젝트를 바꾸면 앞 항목을 되돌리는 안내를 거둔다.
      leave()
    }
  }, [])
  useEffect(() => {
    if (blocked) leave()
  }, [blocked])

  function loseSession() {
    toast(loginLostMessage)
    reread()
  }
  /** 다시 읽은 받은 일이 접근 차단으로 바뀌었다. */
  const accessLost = () =>
    client
      .getQueryCache()
      .findAll({ queryKey: inboxKey(user, project.id) })
      .some((cached) => isAccessBlockedQuery(client, cached.queryKey))

  const busy = useRef(false)
  const [pending, setPending] = useState(false)
  /** 보낸 뒤의 처리다. */
  interface Outcome {
    done: () => void
    /** 그 항목을 더 바꿀 수 없다는 답을 받았다. */
    settled?: () => void
    failed: () => void
  }
  /** 보냈으면 true다. 앞 요청의 답을 기다리는 동안과 화면을 벗어난 뒤에는 보내지 않는다. */
  function send(id: string, change: Mark, { done, settled, failed }: Outcome) {
    if (!mounted.current || busy.current) return false
    if (tabUser() !== user) {
      loseSession()
      return false
    }
    busy.current = true
    setPending(true)
    void (async () => {
      try {
        const answer = await changeInbox(project.id, id, change)
        if (!mounted.current) return void reload()
        if (answer.resolved) {
          settled?.()
          toast('이미 처리된 항목입니다.')
          setResolved(answer)
          if (opened.current === id) focusLater('detail')
          void reload()
        } else done()
      } catch (error) {
        if (!mounted.current) return
        if (isSessionLost(error, user)) loseSession()
        else if (isForbidden(error)) {
          const current = await reloadSession().catch(() => undefined)
          if (!mounted.current) return
          // 계정이 바뀌었거나 세션이 끝났으면 앱이 로그인 화면을 보이므로 따로 알리지 않는다.
          if (current === user) void reload()
          else if (current === undefined) failed()
        } else if (error instanceof AccountError && error.status === 404) {
          settled?.()
          if (opened.current === id) drop()
          await reload()
          // 프로젝트 접근을 잃었으면 접근 차단 화면이 알린다.
          if (mounted.current && !accessLost()) toast('더 이상 볼 수 없는 항목입니다.')
        } else failed()
      } finally {
        busy.current = false
        setPending(false)
      }
    })()
    return true
  }

  function move(id: string, change: Mark) {
    const { message, failure, undo } = moved(change)
    const offerUndo = (text: string, failed = false, focused = false) => {
      dismissUndo()
      undoToast.current = toast(text, { action: <UndoButton undo={restore} icon={!failed} focused={focused} /> })
    }
    const restore = (button: HTMLElement, keyboard: boolean) => {
      // 토스트는 안의 초점이 밖으로 나가면 들어오기 전 자리로 되돌린다. 먼저 빼 두어야 되돌린 행에 초점이 간다.
      // 키보드로 누르면 실패할 수 있어 답이 올 때까지 둔다.
      const release = () => button.blur()
      if (!keyboard) release()
      /** 답을 기다리는 동안 초점이 있을 자리다. */
      const rest = document.activeElement
      const pressedTab = shownTab.current
      send(id, undo, {
        done: () => {
          const stayed = [rest, document.body].includes(document.activeElement)
          release()
          dismissUndo()
          const left = document.activeElement
          // 그사이 탭이나 초점을 옮겼으면 초점을 가져오지 않는다.
          void reload().then(() => {
            if (stayed && shownTab.current === pressedTab && [left, document.body].includes(document.activeElement))
              focusLater({ row: id })
          })
        },
        settled: () => {
          const held = document.activeElement === button
          release()
          dismissUndo()
          // 누르던 버튼이 사라지므로 초점을 화면 제목에 둔다.
          if (held) focusLater('title')
        },
        // 안내는 하나만 보여, 따로 알리면 「되돌리기」를 가린 채 시간이 지난다.
        failed: () => offerUndo('되돌리지 못했습니다. 다시 시도하세요.', true, document.activeElement === button),
      })
    }
    send(id, change, {
      done: () => {
        offerUndo(message)
        if (opened.current === id) drop()
        void reload()
      },
      failed: () => toast(failure),
    })
  }

  const reading = !!list && list.pages > list.read && query.isFetching
  async function readMore() {
    if (reading) return
    // 주소의 항목이 이 쪽에 있어 상세가 열려도 초점은 새로 나온 첫 행에 둔다.
    wanted.current = null
    const first = await showMoreInbox(client, user, project.id, tab)
    if (first && mounted.current) focusLater({ row: first })
  }

  function moveRow(event: KeyboardEvent<HTMLUListElement>) {
    const step = { ArrowUp: -1, ArrowDown: 1 }[event.key]
    if (!step || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
    const links = [...event.currentTarget.querySelectorAll<HTMLElement>('a')]
    const index = links.indexOf(document.activeElement as HTMLElement)
    if (index < 0) return
    event.preventDefault()
    links[index + step]?.focus()
  }

  if (blocked) return <div className="stack px-6 py-6">{refused(refusal)}</div>

  const label = (name: InboxTab, value?: number) => (
    <span>
      {tabLabels[name]}
      {!!value && (
        <>
          {' '}
          <span className="tabular-nums">{value}</span>
        </>
      )}
    </span>
  )
  const split = panelOpen || items.length > 0
  return (
    <div className="@container relative min-h-90 min-w-0 flex-1">
      <div className="absolute inset-0 flex">
        <section
          aria-label="받은 일 목록"
          data-scroll-restoration-id="inbox-list"
          className={cn(
            'flex min-w-0 flex-col overflow-y-auto',
            split ? 'w-100 shrink-0 @max-[900px]:w-full' : 'flex-1',
            panelOpen && '@max-[900px]:invisible',
          )}
        >
          <h1 ref={title} tabIndex={-1} className="px-4 pt-4 outline-none">
            받은 일
          </h1>
          <Tabs
            value={tab}
            onValueChange={(next) =>
              void navigate({
                to: '/inbox',
                search: { tab: next === 'inbox' ? undefined : (next as 'snoozed' | 'done') },
                replace: true,
                resetScroll: false,
              })
            }
          >
            <TabsList aria-label="받은 일 보기" className="px-4">
              <TabsTrigger value="inbox">{label('inbox', counts?.actionRequiredCount)}</TabsTrigger>
              <TabsTrigger value="snoozed">{label('snoozed', counts?.snoozedCount)}</TabsTrigger>
              <TabsTrigger value="done">{label('done')}</TabsTrigger>
            </TabsList>
            <TabsContent value={tab}>
              {query.isError && (
                <EmptyNotice
                  icon={TriangleAlert}
                  title="목록을 불러오지 못했습니다."
                  role="alert"
                  titleClassName="text-red-700"
                  bordered={false}
                  action={
                    <Button
                      type="button"
                      variant="outline"
                      onClick={() => {
                        title.current?.focus()
                        void query.refetch()
                      }}
                    >
                      다시 시도
                    </Button>
                  }
                />
              )}
              {!list ? (
                !query.isError && (
                  <p role="status" className="text-muted-foreground px-4 py-2">
                    불러오는 중
                  </p>
                )
              ) : !items.length ? (
                !query.isError && (
                  <EmptyNotice
                    icon={Inbox}
                    title={emptyTitles[tab]}
                    bordered={false}
                    action={
                      <Button asChild className="no-underline hover:no-underline">
                        <Link to="/">홈으로</Link>
                      </Button>
                    }
                  />
                )
              ) : (
                <ul onKeyDown={moveRow}>
                  {items.map((item) => (
                    <li key={item.itemId}>
                      <Row
                        item={item}
                        unread={item.unread && !seen.has(item.itemId)}
                        search={search(item.itemId)}
                        link={(node) => {
                          if (node) rows.current.set(item.itemId, node)
                          else rows.current.delete(item.itemId)
                        }}
                        reopen={() => {
                          if (item.itemId === itemId) focusLater('detail')
                        }}
                      />
                    </li>
                  ))}
                </ul>
              )}
              {list?.nextPage && (
                <div className="flex flex-col items-start gap-2 p-4">
                  {list.failed && (
                    <p role="alert" className="text-sm">
                      다음 항목을 불러오지 못했습니다.
                    </p>
                  )}
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    aria-disabled={reading || undefined}
                    className={lockedButtonClass}
                    onClick={() => void readMore()}
                  >
                    {reading ? '불러오는 중' : list.failed ? '다시 시도' : '더 보기'}
                  </Button>
                </div>
              )}
            </TabsContent>
          </Tabs>
        </section>
        {selected ? (
          <Detail
            key={selected.itemId}
            item={selected}
            project={project}
            tab={tab}
            heading={detailTitle}
            pending={pending}
            close={close}
            move={(change) => move(selected.itemId, change)}
          />
        ) : (
          split && <div aria-hidden="true" className="bg-card min-w-0 flex-1 border-l @max-[900px]:hidden" />
        )}
      </div>
    </div>
  )
}

function Row({
  item,
  unread,
  search,
  link,
  reopen,
}: {
  item: InboxItem
  unread: boolean
  search: { tab?: 'snoozed' | 'done'; item?: string }
  link: (node: HTMLAnchorElement | null) => void
  /** 이미 연 항목을 다시 눌렀다. */
  reopen: () => void
}) {
  return (
    <Link
      ref={link}
      to="/inbox"
      search={search}
      resetScroll={false}
      activeOptions={{ exact: true }}
      onClick={reopen}
      className="text-foreground hover:bg-muted aria-[current=page]:bg-muted relative grid min-h-14 grid-cols-[minmax(0,1fr)_auto] content-start items-start gap-x-2 gap-y-1 border-b px-4 py-2 no-underline hover:no-underline focus-visible:-outline-offset-2"
    >
      {unread && (
        <>
          <span aria-hidden="true" className="bg-link absolute top-3.5 left-[5px] size-1.5 rounded-full" />
          <span className="sr-only">읽지 않음</span>
        </>
      )}
      <span className={cn('line-clamp-2', unread && 'font-semibold')}>{itemTitle(item)}</span>
      <time
        dateTime={item.updatedAt}
        title={formatDateTime(item.updatedAt)}
        aria-label={formatDateTime(item.updatedAt)}
        className="text-muted-foreground text-xs leading-5 whitespace-nowrap"
      >
        {formatRelative(item.updatedAt)}
      </time>
      <span className="text-muted-foreground col-span-2 text-xs leading-4">
        <ItemTarget item={item} />
      </span>
    </Link>
  )
}

function Detail({
  item,
  project,
  tab,
  heading,
  pending,
  close,
  move,
}: {
  item: InboxItem
  project: ProjectView
  tab: InboxTab
  heading: React.RefObject<HTMLHeadingElement | null>
  pending: boolean
  close: () => void
  move: (change: Mark) => void
}) {
  const { disconnected } = useEnvironment()
  const open = item.tab !== 'done'
  const stalled = open && item.kind === 'wait_stalled'
  const closeLabel = `닫기 · ${tabLabels[tab]} 목록으로 돌아가기`
  const { roundNo, tcKey, attemptNo } = item.target

  const write = (label: string, change: Mark) => {
    const lock = disconnected ? offlineButton('outline') : undefined
    return (
      <Button
        type="button"
        variant="outline"
        aria-disabled={pending || undefined}
        {...lock}
        className={cn(lockedButtonClass, lock?.className)}
        onClick={lock?.onClick ?? (() => move(change))}
      >
        {label}
      </Button>
    )
  }

  return (
    <section
      aria-labelledby="inbox-detail-title"
      className="bg-card flex min-w-0 flex-1 flex-col overflow-y-auto border-l [overflow-wrap:anywhere] @max-[900px]:absolute @max-[900px]:inset-0 @max-[900px]:border-l-0"
    >
      <header className="flex flex-col gap-2 border-b p-4">
        <div className="flex items-start justify-between gap-2">
          <p className="text-muted-foreground min-w-0 text-xs leading-4">
            <ItemTarget item={item} />
          </p>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button type="button" variant="ghost" size="icon-sm" aria-label={closeLabel} onClick={close}>
                <X aria-hidden="true" />
              </Button>
            </TooltipTrigger>
            <TooltipContent side="bottom">{closeLabel}</TooltipContent>
          </Tooltip>
        </div>
        {/* 목록을 덮으면 화면 제목이 가려진다. */}
        <h1 className="sr-only hidden @max-[900px]:block">받은 일</h1>
        <h2
          ref={heading}
          id="inbox-detail-title"
          tabIndex={-1}
          className="text-base leading-6 font-semibold outline-none"
        >
          {itemTitle(item)}
        </h2>
      </header>
      <div className="flex flex-col gap-4 p-4">
        <p>{itemSentence(item)}</p>
        <div className="flex flex-wrap gap-2">
          {stalled && (
            <Button asChild className="no-underline hover:no-underline">
              <Link to="/environment">실행 환경 열기</Link>
            </Button>
          )}
          {item.roundId && roundNo && tcKey && attemptNo && (
            <Button asChild variant={stalled ? 'outline' : 'default'} className="no-underline hover:no-underline">
              <Link
                to="/rounds/$no/runs/$tc/$attempt"
                params={{ no: String(roundNo), tc: tcKey, attempt: String(attemptNo) }}
                search={{ project: project.key }}
                state={{
                  roundId: item.roundId,
                  fromInbox: { tab: tab === 'inbox' ? undefined : tab, item: item.itemId, tcKey },
                }}
              >
                실행 상세 열기
              </Link>
            </Button>
          )}
          {open && item.kind === 'execution_failed' && write('완료', { completed: true })}
          {item.tab === 'inbox' && write('미루기', { snoozed: true })}
          {item.tab === 'snoozed' && write('미룸 해제', { snoozed: false })}
        </div>
      </div>
    </section>
  )
}

/** 토스트의 「되돌리기」다. 연결이 끊기면 토스트를 남긴 채 막는다. */
function UndoButton({
  undo,
  icon,
  focused,
}: {
  undo: (button: HTMLElement, keyboard: boolean) => void
  /** 실패 안내에서는 글자로 둔다. */
  icon: boolean
  /** 다시 보인 안내라 누르던 초점을 이어 받는다. */
  focused: boolean
}) {
  const { disconnected } = useEnvironment()
  const lock = disconnected ? offlineButton('ghost') : undefined
  const button = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (focused) button.current?.focus()
  }, [focused])
  const content = (
    <Button
      ref={button}
      type="button"
      variant="ghost"
      size={icon ? 'icon' : 'default'}
      aria-label={icon ? '되돌리기' : undefined}
      data-icon-action={icon || undefined}
      {...lock}
      className={cn('hover:bg-accent ml-auto shrink-0 rounded-md', !icon && 'px-2', lock?.className)}
      // 키보드로 누른 click은 detail이 0이다.
      onClick={lock?.onClick ?? ((event) => undo(event.currentTarget, event.detail === 0))}
    >
      {icon ? <Undo2 aria-hidden="true" /> : '되돌리기'}
    </Button>
  )
  if (!icon) return content
  return (
    <Tooltip>
      <TooltipTrigger asChild>{content}</TooltipTrigger>
      {/* 토스트 위에 보여야 한다. 화살표 높이 10px이 더해져 상자는 버튼 아래 6px에 온다. */}
      <TooltipContent side="bottom" sideOffset={-4} className="z-[1000000000]">
        되돌리기
      </TooltipContent>
    </Tooltip>
  )
}
