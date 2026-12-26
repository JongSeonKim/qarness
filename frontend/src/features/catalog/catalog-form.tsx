import { type QueryKey, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { cn } from 'cn'
import type { FormEvent, ReactNode, Ref } from 'react'
import { useContext, useEffect, useLayoutEffect, useRef, useState } from 'react'

import { blockQueries } from '@/api/access-blocked'
import { AccountError } from '@/api/accounts'
import { caseEditQuery, catalogDetailQueryKey, catalogError, toolEditQuery } from '@/api/catalog'
import { readProposals } from '@/api/proposals'
import type { ProjectView } from '@/api/schema.gen'
import { confirmSession, useEnvironment, useServerConnection } from '@/domain/environment-context'
import { LeaveGuard } from '@/domain/leave-guard'
import { useUnsent } from '@/domain/unsent'
import { Alert } from '@/ui/alert'
import { Button } from '@/ui/button'
import { formatShortDateTime } from '@/ui/date-time'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/ui/dialog'
import { lockedButtonClass } from '@/ui/form'
import { revealInMain } from '@/ui/main-scroll'
import { useSaveShortcut } from '@/ui/save-shortcut'
import { StickyFormHeader } from '@/ui/sticky-form-header'

import type { CatalogKind } from './catalog-notice'
import { isCatalogAccessDenied, ReportRefusalContext } from './catalog-refusal'
import { PENDING_ID, PendingProposalNotice } from './pending-proposal-notice'
import { revisionSearch, toolListSearch } from './revision-search'
import { saveBlockerClass } from './save-blocker'
import {
  blocksSave,
  pendingMessage,
  type PendingProposals,
  type PendingSource,
  usePendingProposals,
} from './use-pending-proposals'

interface CatalogSavedDetail {
  savedByEmail: string
  savedAt: string
  revision: number
}

interface CatalogConflict<TDetail extends CatalogSavedDetail = CatalogSavedDetail> {
  baseRevision: number
  current?: TDetail
  status: 'reading' | 'ready' | 'error'
  approval?: 'none' | 'only' | 'mixed'
}

const CONFLICT_ID = 'catalog-conflict'

function conflictText(kind: CatalogKind, { status, current, approval }: CatalogConflict) {
  const changed = kind === 'tc' ? '이 TC가 바뀌었습니다.' : '이 Tool이 바뀌었습니다.'
  const unknown = `편집하는 동안 ${changed}`
  if (status === 'error') return { title: unknown, body: '바뀐 내용을 불러오지 못했습니다.' }
  if (status === 'reading' || !current) return { title: unknown, body: null }
  if (approval === 'none')
    return {
      title: `${current.savedByEmail} 님이 ${formatShortDateTime(current.savedAt)}에 먼저 저장했습니다.`,
      body: '덮어쓰면 그 내용이 빠집니다.',
    }
  return {
    title: `제안이 승인되어 ${changed}`,
    body:
      approval === 'mixed' ? '덮어쓰면 승인된 내용과 먼저 저장된 내용이 빠집니다.' : '덮어쓰면 승인된 내용이 빠집니다.',
  }
}

function useOverwritePress({
  active,
  allowed,
  revision,
}: {
  active: boolean
  allowed: boolean
  revision: number | undefined
}) {
  const pointers = useRef(new Map<number, number | null>())
  const lastPointer = useRef<number | null | undefined>(undefined)
  const space = useRef<number | null | undefined>(undefined)
  const enter = useRef<number | null | undefined>(undefined)
  const spaceSequence = useRef(0)
  useEffect(() => {
    if (!active) return
    const pressedValue = () => (allowed && revision !== undefined ? revision : null)
    function handlePointerDown(event: PointerEvent) {
      lastPointer.current = pressedValue()
      pointers.current.set(event.pointerId, lastPointer.current)
    }
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key !== ' ' && event.key !== 'Enter') return
      const isSpace = event.key === ' '
      if (event.repeat) {
        if (isSpace) {
          if (space.current === undefined) {
            spaceSequence.current += 1
            space.current = null
          }
        } else {
          enter.current = null
        }
        return
      }
      if (isSpace) {
        spaceSequence.current += 1
        space.current = pressedValue()
      } else {
        enter.current = pressedValue()
      }
    }
    function handleKeyUp(event: KeyboardEvent) {
      if (event.key === 'Enter') {
        enter.current = undefined
        return
      }
      if (event.key !== ' ') return
      const sequence = spaceSequence.current
      window.setTimeout(() => {
        if (spaceSequence.current === sequence) space.current = undefined
      }, 0)
    }
    function handleWindowFocus() {
      spaceSequence.current += 1
      space.current = undefined
      enter.current = undefined
    }
    window.addEventListener('pointerdown', handlePointerDown, true)
    window.addEventListener('keydown', handleKeyDown, true)
    window.addEventListener('keyup', handleKeyUp, true)
    window.addEventListener('focus', handleWindowFocus)
    return () => {
      window.removeEventListener('pointerdown', handlePointerDown, true)
      window.removeEventListener('keydown', handleKeyDown, true)
      window.removeEventListener('keyup', handleKeyUp, true)
      window.removeEventListener('focus', handleWindowFocus)
    }
  }, [active, allowed, revision])
  return function allowOverwriteClick({ detail, pointerId }: { detail: number; pointerId?: number }) {
    if (!active || !allowed || revision === undefined) return false
    if (detail > 1) return false
    if (detail === 1) {
      const pressed = pointerId === undefined ? lastPointer.current : pointers.current.get(pointerId)
      return pressed === undefined || pressed === revision
    }
    if (space.current !== undefined && space.current !== revision) return false
    if (enter.current !== undefined && enter.current !== revision) return false
    return true
  }
}

function CatalogConflictNotice<TDetail extends CatalogSavedDetail>({
  ref,
  kind,
  conflict,
  pending,
  saveDisabled,
  compareButton,
  onCompare,
  onOverwrite,
  onRetry,
  onDiscard,
}: {
  ref: Ref<HTMLDivElement>
  kind: CatalogKind
  conflict: CatalogConflict<TDetail>
  pending: boolean
  saveDisabled: boolean
  compareButton: Ref<HTMLButtonElement>
  onCompare: () => void
  onOverwrite: () => void
  onRetry: () => void
  onDiscard: () => void
}) {
  const { offlineButton } = useServerConnection()
  const current = conflict.current
  const { title, body } = conflictText(kind, conflict)
  const failed = conflict.status === 'error'
  const ready = conflict.status === 'ready' && current !== undefined
  const compareDisabled = pending || !ready
  const overwriteDisabled = pending || saveDisabled || !ready
  const discardDisabled = pending
  const allowOverwriteClick = useOverwritePress({
    active: true,
    allowed: !overwriteDisabled,
    revision: current?.revision,
  })
  const actionClass = cn(lockedButtonClass, 'bg-card')

  return (
    <Alert
      ref={ref}
      id={CONFLICT_ID}
      role="group"
      variant="warning"
      tabIndex={-1}
      aria-labelledby={`${CONFLICT_ID}-title`}
      aria-describedby={body ? `${CONFLICT_ID}-body` : undefined}
      data-save-blocker=""
      className={saveBlockerClass}
    >
      <div className="grid min-w-0 flex-auto gap-1 [overflow-wrap:anywhere]">
        <h2 id={`${CONFLICT_ID}-title`} className="text-sm leading-5 font-medium">
          {title}
        </h2>
        {body && <p id={`${CONFLICT_ID}-body`}>{body}</p>}
      </div>
      <div className="flex min-w-0 flex-wrap items-center gap-2 max-[501px]:gap-1">
        <Button
          ref={compareButton}
          variant="outline"
          type="button"
          aria-disabled={(failed ? pending : compareDisabled) || undefined}
          className={actionClass}
          onClick={(event) => {
            if (failed ? pending : compareDisabled) {
              event.preventDefault()
              return
            }
            if (failed) onRetry()
            else onCompare()
          }}
        >
          {failed ? '다시 시도' : '비교'}
        </Button>
        <Button
          variant="outline"
          type="button"
          aria-disabled={overwriteDisabled || undefined}
          className={cn(actionClass, 'text-destructive hover:text-destructive')}
          onClick={(event) => {
            if (allowOverwriteClick(event.nativeEvent)) onOverwrite()
          }}
          {...(!overwriteDisabled ? offlineButton('outline', undefined, 'bg-card text-destructive') : undefined)}
        >
          덮어쓰기
        </Button>
        <Button
          variant="outline"
          type="button"
          aria-disabled={discardDisabled || undefined}
          className={actionClass}
          onClick={(event) => {
            if (discardDisabled) {
              event.preventDefault()
              return
            }
            onDiscard()
          }}
        >
          내 수정 버리기
        </Button>
      </div>
    </Alert>
  )
}

export function CatalogEditHeading({
  title,
  actions,
  sticky = false,
}: {
  title: string
  actions?: ReactNode
  sticky?: boolean
}) {
  if (sticky)
    return (
      <StickyFormHeader className="flex flex-nowrap items-center gap-2 py-2">
        <h1 className="min-w-0 flex-1 truncate" title={title}>
          {title}
        </h1>
        {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
      </StickyFormHeader>
    )
  return (
    <header className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="min-w-0 flex-1 basis-[12rem] [overflow-wrap:anywhere]">{title}</h1>
      {actions && <div className="ml-auto flex shrink-0 items-center gap-2">{actions}</div>}
    </header>
  )
}

export function BaseRevision({ revision }: { revision: number }) {
  return <p className="text-muted-foreground text-xs leading-4">기준 rev.{revision}</p>
}

export function CatalogForm<TDetail extends CatalogSavedDetail = CatalogSavedDetail>({
  title,
  kind,
  userId,
  project,
  itemId,
  creating,
  baseRevision,
  loadLatest,
  compare,
  save,
  onSaved,
  notice,
  saveDescription,
  refresh,
  validate,
  noValidate,
  saveDisabled = false,
  loadError,
  onError,
  withheld = false,
  dirty,
  children,
}: {
  title: string
  kind: CatalogKind
  userId: string
  project: ProjectView
  itemId?: string
  creating: boolean
  baseRevision?: number
  loadLatest?: (signal: AbortSignal) => Promise<TDetail>
  compare?: (latest: TDetail) => ReactNode
  save: (form: FormData, latest?: TDetail) => Promise<TDetail>
  onSaved?: (detail: TDetail) => boolean
  notice?: ReactNode
  saveDescription?: string
  refresh: QueryKey[]
  validate?: () => boolean
  noValidate?: boolean
  saveDisabled?: boolean
  loadError?: unknown
  onError?: (error: unknown) => boolean
  // 비교 창은 폼 밖에 렌더링되므로 폼을 감춰도 내용이 남을 수 있다.
  withheld?: boolean
  dirty: boolean
  children: ReactNode | ((saving: boolean) => ReactNode)
}) {
  const client = useQueryClient()
  const reportRefusal = useContext(ReportRefusalContext)
  const navigate = useNavigate()
  const { reloadSession } = useEnvironment()
  const { offlineButton, writeBlocked, blockWrite } = useServerConnection()
  const unsent = useUnsent(userId)
  const formRef = useRef<HTMLFormElement>(null)
  const compareButton = useRef<HTMLButtonElement>(null)
  const [pending, setPending] = useState(false)
  const [saved, setSaved] = useState(false)
  const [actionError, setActionError] = useState<unknown>(null)
  const [failureCount, setFailureCount] = useState(0)
  const [conflict, setConflict] = useState<CatalogConflict<TDetail> | null>(null)
  const [compareOpen, setCompareOpen] = useState(false)
  const compareClosedForLeave = useRef(false)
  const [focusRequest, setFocusRequest] = useState<{ target: 'blocker' | 'link' | 'save' } | null>(null)
  const [announcement, setAnnouncement] = useState('')
  const blockerNotice = useRef<HTMLDivElement>(null)
  const saveButton = useRef<HTMLButtonElement>(null)
  if (withheld && compareOpen) setCompareOpen(false)
  const failureNotice = useRef<HTMLParagraphElement>(null)
  const submitting = useRef(false)
  const mounted = useRef(true)
  const conflictRequest = useRef<AbortController | null>(null)
  const readingConflict = useRef(false)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])
  useEffect(
    () => () => {
      conflictRequest.current?.abort()
    },
    [],
  )

  useLayoutEffect(() => {
    if (failureCount === 0) return
    revealInMain(failureNotice.current)
  }, [failureCount])

  useLayoutEffect(() => {
    if (!focusRequest) return
    const notice = blockerNotice.current
    // 「저장」으로 보내기 전에 충돌 안내가 이미 그려졌으면 그 안내가 초점을 받는다.
    if (focusRequest.target === 'save' && !notice) {
      const save = saveButton.current
      if (save?.getAttribute('aria-disabled') !== 'true') save?.focus()
      else formRef.current?.querySelector<HTMLInputElement>('input[name="name"]')?.focus()
      return
    }
    if (focusRequest.target === 'link') {
      notice?.querySelector('a')?.focus()
      return
    }
    revealInMain(notice)
    notice?.focus({ preventScroll: true })
  }, [focusRequest])

  // 조회가 거절됐으면 폼을 감추고 권한 안내로 바꾸는 일은 상세 조회가 맡는다.
  // 다시 읽기가 다른 까닭으로 실패해도 거절을 기억해야 쓰기가 다시 열리지 않는다.
  function recheckAccess(error: unknown) {
    if (!itemId) return
    const { queryKey } = (kind === 'tc' ? caseEditQuery : toolEditQuery)(userId, project.id, itemId)
    blockQueries(client, { queryKey, exact: true }, error)
    reportRefusal?.(error)
    void client.refetchQueries({ queryKey, exact: true })
  }

  function handlePendingRead(
    previous: PendingProposals,
    next: PendingProposals,
    source: PendingSource,
    failed: boolean,
  ) {
    const focusInNotice = !!blockerNotice.current?.contains(document.activeElement)
    const blocked = blocksSave(previous)
    if (blocksSave(next)) {
      const known = new Set(previous.items.map((item) => item.proposalId))
      const added = next.items.some((item) => !known.has(item.proposalId))
      const changed = !blocked || added || next.items.length !== previous.items.length
      const moves = source !== 'rejected' && changed && (focusInNotice || compareOpen)
      if (moves) setFocusRequest({ target: 'link' })
      else if (source === 'return' && added && previous.rejection === null) setAnnouncement(pendingMessage(next))
      // 앞서 알린 말은 막힘이 새로 생긴 지금과 맞지 않는다.
      else if (!blocked) setAnnouncement('')
      return
    }
    if (!blocked) return
    setAnnouncement('')
    if (focusInNotice) setFocusRequest({ target: conflict ? 'blocker' : 'save' })
    if (!failed) readConflict('released', focusInNotice)
  }

  const proposals = usePendingProposals({
    projectId: project.id,
    kind,
    itemId,
    onRead: handlePendingRead,
    onRefused: recheckAccess,
  })
  const proposalsBlock = blocksSave(proposals.state)
  if (proposalsBlock && compareOpen) setCompareOpen(false)

  const invalidate = () => Promise.all(refresh.map((queryKey) => client.invalidateQueries({ queryKey })))

  function goToList(ignoreBlocker = false) {
    const state = { catalogFocus: itemId }
    if (kind === 'tc')
      void navigate({
        to: '/tcs',
        search: (prev) => ({ ...revisionSearch(prev), project: project.key }),
        state,
        ignoreBlocker,
      })
    else
      void navigate({
        to: '/tools',
        search: (prev) => ({ ...toolListSearch(prev), project: project.key }),
        state,
        ignoreBlocker,
      })
  }

  // 최신 버전보다 결정 목록을 먼저 읽으면 그사이의 승인을 다른 사람의 저장으로 안내한다.
  async function readApproval(latest: TDetail, opened: number, signal: AbortSignal) {
    const filters = { tab: 'decided', entity: kind, targetId: itemId } as const
    const { items } = await readProposals(project.id, filters, signal)
    const approved = new Set(
      items.flatMap((item) =>
        item.state === 'approved' && item.applied && item.applied.revision > opened ? [item.applied.revision] : [],
      ),
    )
    if (approved.size === 0) return 'none'
    for (let revision = opened + 1; revision <= latest.revision; revision += 1) {
      if (!approved.has(revision)) return 'mixed'
    }
    return 'only'
  }

  function readConflict(mode: 'start' | 'retry' | 'released', focusInNotice = false) {
    if (!loadLatest || baseRevision === undefined) return
    const opened = baseRevision
    let shown = mode !== 'released' || conflict !== null
    conflictRequest.current?.abort()
    const controller = new AbortController()
    const { signal } = controller
    conflictRequest.current = controller
    readingConflict.current = true
    if (mode === 'start') {
      setCompareOpen(false)
      setConflict({ baseRevision: opened, status: 'reading' })
      setFocusRequest({ target: 'blocker' })
    } else if (shown) {
      setConflict((old) => (old ? { ...old, status: 'reading' } : old))
    }

    // 막힌 안내가 사라져 「저장」에 둔 초점은 뒤늦게 뜬 충돌 안내가 이어받는다.
    function takeOverFocus() {
      if (focusInNotice && document.activeElement === saveButton.current) setFocusRequest({ target: 'blocker' })
    }

    function settle(result: Pick<CatalogConflict<TDetail>, 'current' | 'status' | 'approval'>) {
      if (signal.aborted) return
      readingConflict.current = false
      const next = { baseRevision: opened, ...result }
      setConflict(next)
      // 그사이 대기 제안 안내가 떴으면 화면에 없는 충돌을 알리지 않는다.
      if (mode !== 'released' || blockerNotice.current?.id === PENDING_ID) return
      if (!blockerNotice.current?.contains(document.activeElement)) setAnnouncement(conflictText(kind, next).title)
    }

    void (async () => {
      let latest: TDetail | undefined
      try {
        latest = await loadLatest(signal)
        if (signal.aborted) return
        if (!shown) {
          if (latest.revision === opened) {
            readingConflict.current = false
            return
          }
          // 승인 여부를 읽는 동안에도 저장을 막는다.
          shown = true
          setConflict({ baseRevision: opened, status: 'reading', current: latest })
          takeOverFocus()
        }
        const approval = await readApproval(latest, opened, signal)
        settle({ current: latest, status: 'ready', approval })
      } catch (error) {
        if (signal.aborted) return
        if (isCatalogAccessDenied(error)) recheckAccess(error)
        if (shown || latest) settle({ current: latest, status: 'error' })
        else readingConflict.current = false
      }
    })()
  }

  function beginConflict() {
    if (!loadLatest || baseRevision === undefined) return false
    readConflict('start')
    return true
  }

  function retryConflict() {
    if (readingConflict.current || !conflict) return
    readConflict('retry')
  }

  async function handleSaveFailure(error: unknown) {
    const stale = error instanceof AccountError && error.code === 'STALE_REVISION'
    if (stale) void invalidate()
    if (!mounted.current || unsent.note(error, creating ? 'create' : 'save')) return
    const session = await confirmSession(error, userId, reloadSession)
    if (session.state === 'left' || !mounted.current) return
    if (error instanceof AccountError && error.code === 'PROPOSAL_PENDING' && !creating) {
      proposals.reject()
      setFocusRequest({ target: 'blocker' })
      return
    }
    if (conflict && isCatalogAccessDenied(error)) recheckAccess(error)
    const handled = stale ? beginConflict() : (onError?.(error) ?? false)
    if (!handled) {
      setActionError(session.state === 'failed' ? session.error : error)
      setFailureCount((count) => count + 1)
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (blockWrite() || submitting.current || pending || saveDisabled || withheld || held) return
    return saveForm(event.currentTarget)
  }

  async function overwrite() {
    if (!conflict?.current || conflict.status !== 'ready') return
    if (blockWrite() || submitting.current || pending || saveDisabled || withheld || proposalsBlock) return
    const formElement = formRef.current
    if (!formElement) return
    return saveForm(formElement, conflict.current)
  }

  async function saveForm(formElement: HTMLFormElement, latest?: TDetail) {
    setActionError(null)
    if (validate && !validate()) return
    const form = new FormData(formElement)
    submitting.current = true
    setPending(true)
    try {
      const detail = latest ? await save(form, latest) : await save(form)
      unsent.dismiss()
      if (mounted.current) setSaved(true)
      await invalidate()
      if (mounted.current && (latest || !onSaved?.(detail))) goToList(true)
    } catch (error) {
      await handleSaveFailure(error)
    } finally {
      submitting.current = false
      if (mounted.current) setPending(false)
    }
  }

  function discard() {
    if (!itemId) return
    const detailKey = catalogDetailQueryKey(userId, project.id, kind, itemId)
    if (conflict?.current) client.setQueryData(detailKey, conflict.current)
    else client.removeQueries({ queryKey: detailKey, exact: true })
    if (kind === 'tc') {
      void navigate({
        to: '/tcs/$caseId',
        params: { caseId: itemId },
        search: (prev) => ({ ...revisionSearch(prev), project: project.key }),
        ignoreBlocker: true,
      })
    } else {
      void navigate({
        to: '/tools/$toolId',
        params: { toolId: itemId },
        search: (prev) => ({ ...toolListSearch(prev), project: project.key }),
        ignoreBlocker: true,
      })
    }
  }

  const error = actionError ?? loadError
  const held = proposalsBlock || !!conflict
  const blocked = pending || saveDisabled || held
  const blockerId = proposalsBlock ? PENDING_ID : conflict ? CONFLICT_ID : undefined
  const focusBlocker = () => setFocusRequest({ target: 'blocker' })
  const handleSaveShortcut = useSaveShortcut(blocked || withheld || writeBlocked, () => {
    if (held) focusBlocker()
    else blockWrite()
  })

  return (
    <>
      <form
        ref={formRef}
        noValidate={noValidate}
        className="flex min-w-0 flex-1 flex-col gap-4"
        onSubmit={(event) => void submit(event)}
        onKeyDown={handleSaveShortcut}
      >
        <CatalogEditHeading
          sticky
          title={title}
          actions={
            <>
              <span
                aria-hidden="true"
                className={cn(
                  'text-muted-foreground hidden items-center gap-0.5 text-xs leading-4 whitespace-nowrap min-[501px]:flex',
                  blocked && !held && 'invisible',
                )}
              >
                <span>Ctrl</span>
                <span>/</span>
                <span>⌘</span>
                <span>+</span>
                <span>Enter</span>
              </span>
              <Button variant="outline" type="button" onClick={() => goToList()}>
                취소
              </Button>
              <Button
                ref={saveButton}
                type="submit"
                aria-keyshortcuts="Control+Enter Meta+Enter"
                aria-disabled={blocked || undefined}
                aria-describedby={blockerId ?? saveDescription}
                className={blocked ? 'opacity-50' : undefined}
                onClick={(event) => {
                  if (!blocked) return
                  event.preventDefault()
                  if (held) focusBlocker()
                }}
                {...(!blocked && !withheld ? offlineButton() : undefined)}
              >
                {creating ? '만들기' : '저장'}
              </Button>
            </>
          }
        />
        {itemId && (
          <p role="status" className="sr-only">
            {announcement}
          </p>
        )}
        {itemId && proposalsBlock && (
          <PendingProposalNotice
            ref={blockerNotice}
            state={proposals.state}
            kind={kind}
            projectId={project.id}
            itemId={itemId}
          />
        )}
        {conflict && !proposalsBlock && (
          <CatalogConflictNotice
            ref={blockerNotice}
            kind={kind}
            conflict={conflict}
            pending={pending}
            saveDisabled={saveDisabled}
            compareButton={compareButton}
            onCompare={() => {
              compareClosedForLeave.current = false
              setCompareOpen(true)
            }}
            onOverwrite={() => void overwrite()}
            onRetry={retryConflict}
            onDiscard={discard}
          />
        )}
        {notice}
        {!!error && !notice && (
          <p ref={failureNotice} role="alert">
            {catalogError(error)}
          </p>
        )}
        {typeof children === 'function' ? children(pending) : children}
      </form>
      <LeaveGuard
        dirty={dirty && !saved}
        onBlock={() => {
          if (!compareOpen) return null
          compareClosedForLeave.current = true
          setCompareOpen(false)
          return compareButton.current
        }}
      />
      <Dialog
        open={compareOpen && !!conflict?.current}
        onOpenChange={(open) => {
          if (!pending) setCompareOpen(open)
        }}
      >
        {compareOpen && conflict?.current && compare && (
          <DialogContent
            className="max-w-[min(56rem,calc(100vw_-_2rem))]"
            onCloseAutoFocus={(event) => {
              event.preventDefault()
              if (!compareClosedForLeave.current)
                (compareButton.current ?? blockerNotice.current?.querySelector('a'))?.focus()
            }}
          >
            <DialogHeader>
              <DialogTitle>바뀐 내용</DialogTitle>
              <DialogDescription>
                기준 저장 버전 rev.{conflict.baseRevision} ↔ 현재 저장 버전 rev.{conflict.current.revision}
              </DialogDescription>
            </DialogHeader>
            <DialogBody>{compare(conflict.current)}</DialogBody>
            <DialogFooter>
              <DialogClose asChild>
                <Button variant="outline" type="button">
                  닫기
                </Button>
              </DialogClose>
            </DialogFooter>
          </DialogContent>
        )}
      </Dialog>
    </>
  )
}
