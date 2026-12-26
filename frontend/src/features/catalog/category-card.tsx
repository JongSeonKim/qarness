import { onlineManager, useQueryClient } from '@tanstack/react-query'
import { useLocation } from '@tanstack/react-router'
import { PencilIcon, Trash2Icon } from 'lucide-react'
import {
  type KeyboardEvent,
  type ReactNode,
  type Ref,
  useEffect,
  useId,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  useState,
} from 'react'
import { toast } from 'sonner'

import {
  AccountError,
  isAccessDenied,
  isSessionExpired,
  keepsAccount,
  needsSessionCheck,
  tabUser,
} from '@/api/accounts'
import { createCategory, deleteCategory, renameCategory, tcCategories } from '@/api/catalog'
import { uncertain } from '@/api/rounds'
import type { CategoryItem } from '@/api/schema.gen'
import { categoryError, categoryKey, categoryLabel, cleanCategory, sortCategories } from '@/domain/category'
import { ConnectionNotice } from '@/domain/connection-notice'
import { confirmSession, useServerConnection } from '@/domain/environment-context'
import { offlineButton } from '@/domain/offline-button'
import { useTcCategories } from '@/domain/tc-categories'
import { useUnsent } from '@/domain/unsent'
import { CatalogRefusalNotice } from '@/features/catalog/catalog-notice'
import { isCatalogAccessDenied } from '@/features/catalog/catalog-refusal'
import { Button } from '@/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/ui/dialog'
import { lockedButtonClass } from '@/ui/form'
import { Input } from '@/ui/input'
import { SectionCard } from '@/ui/section-card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/ui/tooltip'

const anchor = 's-tc-categories'
const takenMessage = '같은 이름의 분류가 이미 있습니다.'
const failedMessage = '저장하지 못했습니다. 다시 시도하세요.'
const deletedNotice = '다른 사람이 이 분류를 먼저 삭제했습니다.'

/** 받침에 맞는 조사를 고른다. 「로」는 ㄹ 받침 뒤에도 그대로 쓴다. */
function particle(name: string, kind: '을' | '로') {
  const code = Array.from(name).at(-1)?.codePointAt(0) ?? 0
  const final = code >= 0xac00 && code <= 0xd7a3 ? (code - 0xac00) % 28 : -1
  if (kind === '로') return final > 0 && final !== 8 ? '으로' : '로'
  return final === 0 ? '를' : '을'
}

const quoted = (name: string) => `‘${categoryLabel(name)}’`

interface Draft {
  /** 새 분류면 없다. */
  id?: string
  /** 편집을 시작할 때의 이름. 저장할 때 그사이 바뀌지 않았는지 확인한다. */
  expectedName: string
  value: string
}

type Target = Draft | null
type FocusTarget = { id: string; control: 'rename' | 'delete' } | 'add' | 'refusal'

function composing(event: KeyboardEvent) {
  return event.nativeEvent.isComposing || event.keyCode === 229
}

function RowButton({
  label,
  control,
  id,
  locked,
  onClick,
  children,
}: {
  label: string
  control: 'rename' | 'delete'
  id: string
  locked: boolean
  onClick: () => void
  children: ReactNode
}) {
  const { writeBlocked } = useServerConnection()
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          aria-label={label}
          data-category-control={`${control}:${id}`}
          aria-disabled={locked || undefined}
          className={lockedButtonClass}
          onClick={onClick}
          {...(writeBlocked && !locked ? offlineButton('ghost') : undefined)}
        >
          {children}
        </Button>
      </TooltipTrigger>
      {!writeBlocked && <TooltipContent>{label}</TooltipContent>}
    </Tooltip>
  )
}

export interface CategoryCardHandle {
  closeDialogForLeave: () => HTMLElement | (() => HTMLElement | null) | null
}

/** 관리자 프로젝트 상세의 TC 분류 관리. 프로젝트 이름과 테스트 대상의 입력은 건드리지 않는다. */
export function CategoryCard({
  ref,
  userId,
  projectId,
  reloadSession,
  onDirtyChange,
}: {
  ref?: Ref<CategoryCardHandle>
  userId: string
  projectId: string
  reloadSession: () => Promise<string | null>
  /** 화면을 떠날 때의 확인은 프로젝트 상세가 한 번에 묻는다. */
  onDirtyChange: (dirty: boolean) => void
}) {
  const client = useQueryClient()
  const dialogNoticeId = useId()
  const { writeBlocked, blockWrite } = useServerConnection()
  const { blockWrite: blockDialogWrite } = useServerConnection(dialogNoticeId)
  const id = useId()
  const unsent = useUnsent(userId)
  const hintId = `${id}-hint`
  const errorId = `${id}-error`
  const list = useTcCategories(userId, projectId)
  const items = sortCategories(list.data ?? [])
  const [draft, setDraft] = useState<Target>(null)
  const [invalid, setInvalid] = useState('')
  const [feedback, setFeedback] = useState('')
  const [saving, setSaving] = useState(false)
  const [switching, setSwitching] = useState<{ to: Draft } | null>(null)
  const [removal, setRemoval] = useState<{ item: CategoryItem; position: number } | null>(null)
  const [removalError, setRemovalError] = useState<{ id: string; message: string } | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [refusal, setRefusal] = useState<unknown>(null)
  const locked = saving || deleting
  const listRefused = isCatalogAccessDenied(list.error)
  const showRefusal = listRefused || !!refusal
  const busy = useRef(false)
  const removalCheck = useRef<{ dismissed: boolean } | null>(null)
  const card = useRef<HTMLElement>(null)
  const input = useRef<HTMLInputElement>(null)
  const addButton = useRef<HTMLButtonElement>(null)
  const refusalArea = useRef<HTMLDivElement>(null)
  const pendingFocus = useRef<FocusTarget | null>(null)
  const closedForLeave = useRef(false)
  const afterLeaveRemoval = useRef<FocusTarget | null>(null)
  const scrolled = useRef(false)
  const hash = useLocation({ select: (location) => location.hash })
  /** 따로 들고 있던 이름과 사용 수를 버리고, 열린 창과 입력을 닫는다. */
  function discardOpen() {
    setDraft(null)
    setSwitching(null)
    setRemoval(null)
    setRemovalError(null)
    setInvalid('')
    setFeedback('')
  }
  if (list.blocked && (draft || switching || removal || removalError)) discardOpen()
  if (removalError && list.data && !items.some(({ id }) => id === removalError.id)) setRemovalError(null)
  const dirty = !!draft && draft.value !== draft.expectedName
  useEffect(() => {
    onDirtyChange(dirty)
    return () => onDirtyChange(false)
  }, [dirty, onDirtyChange])
  const loaded = list.data !== undefined

  useEffect(() => {
    if (scrolled.current || !loaded || hash !== anchor) return
    scrolled.current = true
    card.current?.scrollIntoView({ block: 'start' })
  }, [hash, loaded])

  const editing = draft ? (draft.id ?? '') : null
  useLayoutEffect(() => {
    if (editing !== null) input.current?.focus()
  }, [editing])

  function focusElement(target: FocusTarget) {
    return target === 'refusal'
      ? refusalArea.current
      : target === 'add'
        ? addButton.current
        : (card.current?.querySelector<HTMLElement>(`[data-category-control="${target.control}:${target.id}"]`) ?? null)
  }

  useImperativeHandle(ref, () => ({
    closeDialogForLeave() {
      if (removal) {
        closedForLeave.current = true
        setRemoval(null)
        return () => focusElement(afterLeaveRemoval.current ?? { id: removal.item.id, control: 'delete' })
      }
      if (switching) {
        closedForLeave.current = true
        setSwitching(null)
        return focusElement(switching.to.id ? { id: switching.to.id, control: 'rename' } : 'add')
      }
      return null
    },
  }))

  useLayoutEffect(() => {
    const target = pendingFocus.current
    if (!target) return
    const element = focusElement(target)
    if (!element) return
    pendingFocus.current = null
    element.focus()
  })

  /** 분류를 바꾸면 같은 탭에서 열어 둔 TC와 제안, 회차 선택지가 새 값을 읽어야 한다. */
  function invalidate() {
    for (const key of [
      ['tc-categories', userId, projectId],
      ['test-cases', userId, projectId],
      ['test-case', userId, projectId],
      ['catalog-detail', userId, projectId],
      ['round-options', userId, projectId],
      ['proposal', userId],
    ])
      // 데이터가 없는 첫 조회는 무효화해도 그대로 쓰이므로, 쓰기 전에 시작한 조회를 먼저 취소한다.
      void client.cancelQueries({ queryKey: key }).then(() => client.invalidateQueries({ queryKey: key }))
  }

  function open(next: Draft) {
    setDraft(next)
    setInvalid('')
    setFeedback('')
  }

  function startEdit(next: Draft) {
    if (busy.current) return
    removalCheck.current = null
    setRemovalError(null)
    setRefusal(null)
    // 이미 열린 입력은 다시 열지 않고 초점만 보낸다. 다시 열면 입력하던 이름이 사라진다.
    if (draft && draft.id === next.id) input.current?.focus()
    else if (dirty) {
      closedForLeave.current = false
      setSwitching({ to: next })
    } else open(next)
  }

  function finish(target: FocusTarget) {
    pendingFocus.current = target
    setDraft(null)
    setInvalid('')
    setFeedback('')
  }

  function cancel() {
    if (busy.current || !draft) return
    finish(draft.id ? { id: draft.id, control: 'rename' } : 'add')
  }

  // 만료 응답이 탭 ID를 지워도 접근을 다시 확인해야 로그인 화면으로 넘어간다.
  function shouldHandleFailure(error: unknown) {
    return keepsAccount(userId) || (isSessionExpired(error) && tabUser() === null)
  }

  async function refuse(error: unknown) {
    const session = await confirmSession(error, userId, reloadSession)
    if (session.state === 'failed') {
      if (removal) setRemovalError({ id: removal.item.id, message: failedMessage })
      else {
        setFeedback(failedMessage)
        input.current?.focus()
      }
      return
    }
    if (session.state !== 'same') return
    setRefusal(error)
    discardOpen()
    pendingFocus.current = 'refusal'
    invalidate()
  }

  /** 쓰기 뒤에 시작한 조회가 성공했을 때의 목록만 돌려준다. */
  async function reload() {
    // 오프라인에서는 조회가 연결될 때까지 멈추므로 기다리지 않는다.
    if (!onlineManager.isOnline()) return
    // 첫 조회가 진행 중이면 refetch가 그 요청을 함께 쓰므로 먼저 취소한다.
    await client.cancelQueries({ queryKey: tcCategories(userId, projectId).queryKey, exact: true })
    const result = await list.refetch()
    return result.isSuccess ? result.data : undefined
  }

  async function save() {
    if (blockWrite() || !draft || busy.current) return
    setRemovalError(null)
    const name = cleanCategory(draft.value)
    const taken = items.some((item) => item.id !== draft.id && categoryKey(item.name) === categoryKey(name))
    const message = categoryError(draft.value) ?? (taken ? takenMessage : '')
    setFeedback('')
    setInvalid(message)
    if (message) {
      input.current?.focus()
      return
    }
    busy.current = true
    setSaving(true)
    const complete = (saved: CategoryItem) => {
      unsent.dismiss()
      if (!draft.id) toast(`${quoted(saved.name)}${particle(saved.name, '을')} 추가했습니다.`)
      else if (saved.name !== draft.expectedName)
        toast(`이름을 ${quoted(saved.name)}${particle(saved.name, '로')} 바꿨습니다.`)
      finish({ id: saved.id, control: 'rename' })
    }
    const gone = () => {
      toast(deletedNotice)
      finish('add')
    }
    try {
      const saved = draft.id
        ? await renameCategory(projectId, draft.id, { name, expectedName: draft.expectedName })
        : await createCategory(projectId, { name })
      if (!keepsAccount(userId)) return
      complete(saved)
      invalidate()
    } catch (error) {
      if (!shouldHandleFailure(error) || unsent.note(error, 'save')) return
      const code = error instanceof AccountError ? error.code : null
      if (needsSessionCheck(error)) {
        await refuse(error)
      } else if (code === 'CATEGORY_NAME_TAKEN') {
        setInvalid(takenMessage)
        invalidate()
        input.current?.focus()
      } else if (code === 'STALE_REVISION') {
        // 다른 사람이 바꾼 이름을 알리고, 입력한 이름은 남겨 다시 저장하게 한다.
        const latest = (await reload())?.find((item) => item.id === draft.id)
        invalidate()
        if (!latest) {
          setFeedback(failedMessage)
        } else {
          setDraft((current) => current && { ...current, expectedName: latest.name })
          setFeedback(
            `다른 사람이 ${quoted(latest.name)}${particle(latest.name, '로')} 바꿨습니다. 계속하려면 다시 저장하세요.`,
          )
          input.current?.focus()
        }
      } else if (code === 'CATEGORY_DELETED' || code === 'NOT_FOUND') {
        gone()
        invalidate()
      } else {
        // 결과를 알 수 없는 요청은 반영됐을 수 있다. 다시 보내지 않고 목록을 읽어 확인한다.
        const rows = uncertain(error) ? await reload() : undefined
        // 쓰기가 거절되면 목록도 다시 읽어 접근을 확인한다.
        if (uncertain(error) || isAccessDenied(error)) invalidate()
        const applied = rows?.find((item) => item.name === name && (!draft.id || item.id === draft.id))
        if (applied) complete(applied)
        else if (draft.id && rows && !rows.some((item) => item.id === draft.id)) gone()
        else {
          setFeedback(failedMessage)
          input.current?.focus()
        }
      }
    } finally {
      busy.current = false
      setSaving(false)
    }
  }

  /** 삭제한 자리의 다음 행, 마지막이었으면 앞 행으로 초점을 옮긴다. */
  function afterRemoval(removedId: string, position: number, categories = items): FocusTarget {
    const rest = categories.filter((item) => item.id !== removedId)
    const next = rest[Math.min(position, rest.length - 1)]
    return next ? { id: next.id, control: 'delete' } : 'add'
  }

  function closeRemoval(target: FocusTarget) {
    if (removalCheck.current) removalCheck.current.dismissed = true
    pendingFocus.current = target
    setRemoval(null)
    setRemovalError(null)
  }

  async function remove() {
    if (blockDialogWrite() || !removal || busy.current) return
    const { item, position } = removal
    removalCheck.current = null
    busy.current = true
    setDeleting(true)
    setRemovalError(null)
    const done = (target: FocusTarget, dismissed = false) => {
      if (draft?.id === item.id) setDraft(null)
      if (closedForLeave.current || dismissed) {
        afterLeaveRemoval.current = target
        const focused = document.activeElement
        const row = focusElement({ id: item.id, control: 'delete' })?.closest('tr')
        if (focused === document.body || row?.contains(focused)) {
          const element = focusElement(target)
          if (element) element.focus()
          else pendingFocus.current = target
        }
      } else closeRemoval(target)
    }
    try {
      const result = await deleteCategory(projectId, item.id, {
        expectedName: item.name,
        expectedTcCount: item.tcCount,
      })
      if (!keepsAccount(userId)) return
      toast(
        `${quoted(item.name)}${particle(item.name, '을')} 삭제했습니다.` +
          (result.removedCount ? ` TC ${result.removedCount}개에서 이 분류가 빠졌습니다.` : ''),
      )
      done(afterRemoval(item.id, position))
      invalidate()
    } catch (error) {
      if (!shouldHandleFailure(error)) return
      const code = error instanceof AccountError ? error.code : null
      if (needsSessionCheck(error)) {
        await refuse(error)
      } else if (code === 'CATEGORY_DELETED' || code === 'NOT_FOUND') {
        toast(deletedNotice)
        done(afterRemoval(item.id, position))
        invalidate()
      } else if (code === 'STALE_REVISION' || uncertain(error)) {
        setRemovalError({ id: item.id, message: failedMessage })
        // 창을 닫아도 삭제는 확인한다. 다른 편집을 시작하면 옛 결과로 창을 바꾸지 않는다.
        const check = { dismissed: false }
        removalCheck.current = check
        void reload().then((rows) => {
          if (!card.current || !keepsAccount(userId) || removalCheck.current !== check) return
          removalCheck.current = null
          invalidate()
          if (!rows) return
          const latest = rows.find((other) => other.id === item.id)
          if (code === 'STALE_REVISION' && latest && !check.dismissed) {
            // 새 값은 다시 확인받기 전에는 보내지 않는다.
            setRemoval((current) => (current ? { item: latest, position } : null))
            setRemovalError({ id: item.id, message: '분류가 바뀌었습니다. 다시 확인해 주세요.' })
          } else if (!latest && (code !== 'STALE_REVISION' || check.dismissed || closedForLeave.current)) {
            toast(
              code === 'STALE_REVISION'
                ? deletedNotice
                : `${quoted(item.name)}${particle(item.name, '을')} 삭제했습니다.`,
            )
            done(afterRemoval(item.id, position, sortCategories(rows)), check.dismissed)
          }
        })
      } else {
        setRemovalError({ id: item.id, message: failedMessage })
        if (isAccessDenied(error)) invalidate()
      }
    } finally {
      busy.current = false
      setDeleting(false)
    }
  }

  const renaming = draft?.id ? items.find((item) => item.id === draft.id) : undefined
  const usage =
    renaming && renaming.tcCount > 0 && !invalid && !feedback
      ? `이 분류를 쓰는 TC ${renaming.tcCount}개에 새 이름이 표시됩니다.`
      : ''

  function nameInput(label?: string) {
    if (!draft) return null
    return (
      <Input
        ref={input}
        id={`${id}-name`}
        aria-label={label}
        aria-invalid={invalid ? true : undefined}
        aria-describedby={invalid ? errorId : hintId}
        readOnly={saving}
        value={draft.value}
        onChange={(event) => {
          setDraft({ ...draft, value: event.target.value })
          setInvalid('')
          setFeedback('')
        }}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            event.preventDefault()
            if (!composing(event)) void save()
          } else if (event.key === 'Escape' && !composing(event)) {
            event.preventDefault()
            cancel()
          }
        }}
      />
    )
  }

  const messages = (hint: string) => (
    <>
      {invalid ? (
        <p id={errorId} role="alert" className="text-destructive text-sm leading-5">
          {invalid}
        </p>
      ) : feedback ? (
        <p id={hintId} role="alert" className="text-sm leading-5 [overflow-wrap:anywhere]">
          {feedback}
        </p>
      ) : (
        <p id={hintId} className="text-muted-foreground text-xs leading-4">
          {hint}
        </p>
      )}
    </>
  )

  const actions = (
    <>
      <Button
        type="button"
        size="sm"
        aria-disabled={saving || undefined}
        className={lockedButtonClass}
        onClick={() => void save()}
        {...(writeBlocked && !saving ? offlineButton() : undefined)}
      >
        {saving ? '저장 중…' : '저장'}
      </Button>
      <Button
        type="button"
        size="sm"
        variant="outline"
        aria-disabled={saving || undefined}
        className={lockedButtonClass}
        onClick={cancel}
      >
        취소
      </Button>
    </>
  )

  return (
    <SectionCard ref={card} id={anchor} aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`} className="text-sm leading-5 font-semibold">
        TC 분류
      </h2>
      {!list.blocked && (
        <Button
          ref={addButton}
          type="button"
          aria-disabled={locked || undefined}
          className={`self-start ${lockedButtonClass}`}
          onClick={() => startEdit({ expectedName: '', value: '' })}
          {...(writeBlocked && !locked ? offlineButton('default', undefined, 'self-start') : undefined)}
        >
          분류 추가
        </Button>
      )}
      {draft && !draft.id && (
        <div className="flex min-w-0 flex-col gap-2 rounded-[10px] border p-3">
          <label htmlFor={`${id}-name`} className="text-sm leading-5 font-medium">
            새 분류 이름
          </label>
          {nameInput()}
          {messages('공백을 정리한 뒤 최대 50자')}
          <div className="flex flex-wrap gap-2">{actions}</div>
        </div>
      )}
      {showRefusal && (
        <div ref={refusalArea} tabIndex={-1} className="outline-none">
          <CatalogRefusalNotice error={listRefused ? list.error : refusal} />
        </div>
      )}
      {!showRefusal && list.isError && !list.isFetching && !(loaded && writeBlocked) && (
        <div className="flex flex-wrap items-center gap-2">
          <p role="alert" className="text-sm leading-5">
            분류를 불러오지 못했습니다.
          </p>
          <Button type="button" variant="outline" onClick={() => void list.refetch()}>
            다시 시도
          </Button>
        </div>
      )}
      {listRefused ? null : !list.data ? (
        (!list.isError || list.isFetching) && <p role="status">분류를 불러오는 중</p>
      ) : items.length === 0 ? (
        <div className="text-sm leading-5">
          <p>아직 분류가 없습니다.</p>
          <p className="text-muted-foreground">분류를 추가하면 TC에 지정할 수 있습니다.</p>
        </div>
      ) : (
        <TooltipProvider>
          <div className="min-w-0 overflow-hidden rounded-[14px] border">
            <Table aria-labelledby={`${id}-title`} className="table-fixed">
              <TableHeader>
                <TableRow>
                  <TableHead className="w-[53%]">이름</TableHead>
                  <TableHead className="w-1/5 text-center whitespace-normal">사용 중인 TC</TableHead>
                  <TableHead className="text-center">관리</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {items.map((item) => {
                  const renamingRow = draft?.id === item.id
                  const label = categoryLabel(item.name)
                  return (
                    <TableRow key={item.id}>
                      <TableCell className="[overflow-wrap:anywhere] whitespace-normal">
                        {renamingRow ? (
                          <div className="flex min-w-0 flex-col gap-1">
                            {/* 입력의 글자 시작선을 다른 행의 이름에 맞춘다. */}
                            <div className="-ml-[11px]">{nameInput(`${label}의 새 이름`)}</div>
                            {messages(usage)}
                          </div>
                        ) : (
                          label
                        )}
                        {!removal && removalError?.id === item.id && (
                          <p role="alert" className="text-sm leading-5">
                            {removalError.message}
                          </p>
                        )}
                      </TableCell>
                      <TableCell className="text-center">{item.tcCount}개</TableCell>
                      <TableCell className="text-center whitespace-normal">
                        <div className="flex flex-wrap items-center justify-center gap-1">
                          {renamingRow ? (
                            actions
                          ) : (
                            <>
                              <RowButton
                                label={`${label} 이름 변경`}
                                control="rename"
                                id={item.id}
                                locked={locked}
                                onClick={() => startEdit({ id: item.id, expectedName: item.name, value: item.name })}
                              >
                                <PencilIcon aria-hidden="true" className="size-4" />
                              </RowButton>
                              <RowButton
                                label={`${label} 삭제`}
                                control="delete"
                                id={item.id}
                                locked={locked}
                                onClick={() => {
                                  if (busy.current) return
                                  removalCheck.current = null
                                  setRefusal(null)
                                  closedForLeave.current = false
                                  afterLeaveRemoval.current = null
                                  setRemovalError(null)
                                  setRemoval({ item, position: items.indexOf(item) })
                                }}
                              >
                                <Trash2Icon aria-hidden="true" className="size-4" />
                              </RowButton>
                            </>
                          )}
                        </div>
                      </TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
          </div>
        </TooltipProvider>
      )}
      <Dialog
        open={!!removal}
        onOpenChange={(value) => {
          if (!value && removal && !busy.current) closeRemoval({ id: removal.item.id, control: 'delete' })
        }}
      >
        {removal && (
          <DialogContent onCloseAutoFocus={(event) => event.preventDefault()}>
            <DialogHeader>
              <DialogTitle className="[overflow-wrap:anywhere]">{quoted(removal.item.name)} 삭제</DialogTitle>
              <DialogDescription>
                {removal.item.tcCount
                  ? `TC ${removal.item.tcCount}개에서 이 분류가 빠집니다. TC마다 새 저장 버전이 생깁니다.`
                  : '이 분류를 쓰는 TC가 없습니다.'}
              </DialogDescription>
              {removalError?.id === removal.item.id && (
                <p role="alert" className="text-sm leading-5">
                  {removalError.message}
                </p>
              )}
            </DialogHeader>
            <ConnectionNotice id={dialogNoticeId} />
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                aria-disabled={deleting || undefined}
                className={lockedButtonClass}
                onClick={() => {
                  if (!busy.current) closeRemoval({ id: removal.item.id, control: 'delete' })
                }}
              >
                취소
              </Button>
              <Button
                type="button"
                variant="destructive"
                aria-disabled={deleting || undefined}
                className={lockedButtonClass}
                onClick={() => void remove()}
                {...(writeBlocked && !deleting ? offlineButton('destructive', dialogNoticeId) : undefined)}
              >
                {deleting ? '삭제 중…' : '삭제'}
              </Button>
            </DialogFooter>
          </DialogContent>
        )}
      </Dialog>
      <Dialog
        open={!!switching}
        onOpenChange={(value) => {
          if (!value) setSwitching(null)
        }}
      >
        {switching && (
          <DialogContent
            onCloseAutoFocus={(event) => {
              event.preventDefault()
              if (!closedForLeave.current) input.current?.focus()
            }}
          >
            <DialogHeader>
              <DialogTitle>저장하지 않은 변경을 버릴까요?</DialogTitle>
              <DialogDescription>다른 분류를 편집하면 지금 입력한 변경이 사라집니다.</DialogDescription>
            </DialogHeader>
            <ConnectionNotice id={dialogNoticeId} />
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setSwitching(null)}>
                편집 계속
              </Button>
              <Button
                type="button"
                onClick={() => {
                  open(switching.to)
                  setSwitching(null)
                }}
                {...(writeBlocked ? offlineButton('default', dialogNoticeId) : undefined)}
              >
                변경 버리기
              </Button>
            </DialogFooter>
          </DialogContent>
        )}
      </Dialog>
    </SectionCard>
  )
}
