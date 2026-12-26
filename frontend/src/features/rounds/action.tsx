import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Pencil } from 'lucide-react'
import { type MouseEvent, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { toast } from 'sonner'

import { AccountError, tabUser } from '@/api/accounts'
import { modifyRound, options, refusedResend, type RoundDetailRow, roundKey, uncertain } from '@/api/rounds'
import type { AddCases, ReplaceAssignees } from '@/api/schema.gen'
import { useAccessBlocked } from '@/domain/access-blocked'
import { ConnectionNotice } from '@/domain/connection-notice'
import { confirmSession, useEnvironment, useServerConnection } from '@/domain/environment-context'
import { noChange } from '@/domain/round-messages'
import { Button } from '@/ui/button'
import { Checkbox } from '@/ui/checkbox'
import { Dialog, DialogBody, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/ui/dialog'
import { lockedButtonClass } from '@/ui/form'
import { IconButton } from '@/ui/icon-button'

import { Picker } from './picker'
import { Loading, Refusal, type Scope } from './screen'
import { toggle } from './search'

type Props = Scope & {
  kind: 'cases' | 'team'
  frozen: boolean
  freeze: () => void
  row: RoundDetailRow
  refresh: () => Promise<{ data?: RoundDetailRow; isError: boolean }>
}
const connectionId = 'round-action-connection'
interface Retry {
  body: AddCases | ReplaceAssignees
  key: string
}
function addedMessage(added: number, existing: number) {
  if (!added) return '고른 TC는 이미 모두 추가돼 있습니다.'
  return `TC ${added}개를 추가했습니다.` + (existing ? ` ${existing}개는 이미 있습니다.` : '')
}
function reason(row: RoundDetailRow) {
  return row.phase === 'finalized' ? '확정된 회차는 변경할 수 없습니다.' : !row.canWriteRounds ? noChange : ''
}
export function RoundAction(props: Props) {
  const { row, kind } = props
  const [open, setOpen] = useState(false)
  const trigger = useRef<HTMLButtonElement>(null)
  const id = useId()
  const lock = reason(props.frozen ? { ...row, phase: 'finalized' } : row)
  const { offlineButton, disconnected } = useServerConnection()
  const heading = useRef<HTMLElement | null>(null)
  const resultToasts = useRef(new Set<string | number>())
  useEffect(() => {
    const ids = resultToasts.current
    return () => {
      // 창을 닫은 뒤에도 안내를 두고, 회차를 떠날 때 이 안내만 거둔다.
      for (const id of ids) toast.dismiss(id)
      ids.clear()
    }
  }, [])
  function showResult(message: string) {
    const ids = resultToasts.current
    const forget = ({ id }: { id: string | number }) => {
      ids.delete(id)
    }
    ids.add(toast(message, { onDismiss: forget, onAutoClose: forget }))
  }
  function openEditor(event: MouseEvent<HTMLButtonElement>) {
    heading.current = event.currentTarget.closest('header')?.querySelector('h1,h2') ?? null
    setOpen(true)
  }
  const lastEmail = row.assignees.at(-1)?.email ?? ''
  const lastCharacter = Array.from(lastEmail).at(-1) ?? ''
  const lockNotice = lock && (
    <span id={id} className="muted">
      {lock}
    </span>
  )

  return (
    <>
      {kind === 'cases' ? (
        <div className="ml-auto flex min-w-0 flex-wrap items-center justify-end gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            ref={trigger}
            disabled={!!lock}
            aria-describedby={lock ? id : undefined}
            onClick={openEditor}
            {...(!lock ? offlineButton('outline') : undefined)}
          >
            TC 추가
          </Button>
          {lockNotice}
        </div>
      ) : (
        <p className="text-xs leading-4 [overflow-wrap:anywhere]">
          <strong>담당자</strong>{' '}
          {row.assignees.length > 1 &&
            `${row.assignees
              .slice(0, -1)
              .map((a) => a.email)
              .join(', ')}, `}
          <span className="inline-block max-w-full align-middle">
            {lastEmail.slice(0, lastEmail.length - lastCharacter.length)}
            {/* 한 이메일이 줄보다 길어도 마지막 글자와 버튼은 같은 줄에 둔다. */}
            <span className="inline-flex items-center gap-1 align-middle whitespace-nowrap">
              {lastCharacter}
              <IconButton
                label="담당자 변경"
                tooltip={disconnected && !lock ? false : undefined}
                ref={trigger}
                blocked={!!lock}
                aria-describedby={lock ? id : undefined}
                onClick={openEditor}
                {...(!lock ? offlineButton('ghost') : undefined)}
              >
                <Pencil aria-hidden="true" />
              </IconButton>
            </span>
          </span>
          {lock && <> {lockNotice}</>}
        </p>
      )}
      {open && (
        <Editor
          {...props}
          showResult={showResult}
          restore={() => {
            const el = trigger.current
            ;(el && !el.disabled && el.getAttribute('aria-describedby') !== id ? el : heading.current)?.focus()
          }}
          close={(freeze = false) => {
            if (freeze) props.freeze()
            setOpen(false)
          }}
        />
      )}
    </>
  )
}
function Editor({
  row,
  user,
  project,
  kind,
  refresh,
  showResult,
  close,
  restore,
}: Props & { showResult: (message: string) => void; close: (freeze?: boolean) => void; restore: () => void }) {
  const cases = kind === 'cases'
  const config = options(user, project.id)
  const query = useQuery(config)
  const { blocked } = useAccessBlocked(config.queryKey, query)
  const client = useQueryClient()
  const { disconnected, reloadSession, blockWrite } = useEnvironment()
  const [base, setBase] = useState(row)
  const [ids, setIds] = useState(() => (cases ? [] : row.assignees.map((a) => a.userId)))
  const [previousCases, setPreviousCases] = useState(query.data?.cases)
  const [missing, setMissing] = useState<string[]>([])
  const included = new Set(base.cases?.map((tc) => tc.tcId))
  if (cases && query.data && query.data.cases !== previousCases) {
    setPreviousCases(query.data.cases)
    const current = new Set(query.data.cases.map((tc) => tc.tcId))
    const lost = previousCases?.filter((tc) => ids.includes(tc.tcId) && !current.has(tc.tcId))
    if (lost?.length) {
      setIds(ids.filter((id) => current.has(id)))
      setMissing([...missing, ...lost.map((tc) => tc.tcKey + ' ' + tc.name)])
    }
  }
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')
  const [retry, setRetry] = useState<Retry>()
  const [conflict, setConflict] = useState(false)
  const active = useRef(false)
  const refreshOnCancel = useRef(false)
  const busy = useRef(false)
  const guidance = useId()
  const title = useRef<HTMLHeadingElement>(null)
  const lock = reason(row) || (query.data && !query.data.canWriteRounds ? noChange : '')
  const original = base.assignees.map((a) => a.userId)
  const added = ids.filter((id) => !original.includes(id)).length
  const removed = original.filter((id) => !ids.includes(id)).length
  const unavailable = !cases && ids.some((id) => !query.data?.assigneeCandidates.some((a) => a.userId === id))
  const unchanged = !cases && !added && !removed
  const showSelectionHint = cases && !lock && !retry && !ids.length && !!query.data
  const disabled =
    !!lock ||
    blocked ||
    !query.data ||
    query.isError ||
    conflict ||
    (!retry && (!ids.length || unavailable || unchanged))
  useLayoutEffect(() => {
    active.current = true
    return () => {
      active.current = false
    }
  }, [])
  useLayoutEffect(() => {
    if (row.phase === 'finalized' && !pending) close()
  }, [row.phase, pending, close])
  useLayoutEffect(() => {
    if (blocked) title.current?.focus()
  }, [blocked])
  function refreshViews() {
    void client.invalidateQueries({ queryKey: [...roundKey(user, project.id), 'list'] })
    void refresh()
  }
  function cancel() {
    if (busy.current) return
    if (refreshOnCancel.current) refreshViews()
    close()
  }
  function edit(next: string[]) {
    if (!busy.current) {
      setMissing([])
      setIds(next)
      setRetry(undefined)
      setMessage('')
    }
  }
  async function reload() {
    title.current?.focus()
    const [latest, candidates] = await Promise.all([refresh(), query.refetch()])
    if (latest.isError || candidates.isError || !latest.data) {
      setConflict(true)
      return
    }
    if (!cases) {
      setBase(latest.data)
      setIds(latest.data.assignees.map((a) => a.userId))
      setMessage('담당자가 변경되었습니다. 최신 명단을 다시 확인한 뒤 저장하세요.')
    }
    setConflict(false)
  }
  async function submit() {
    if (blockWrite(connectionId)) return
    if (disabled || busy.current || tabUser() !== user) return
    const request = retry ?? {
      key: crypto.randomUUID(),
      body: cases ? { tcIds: ids } : { assigneeIds: ids, expectedAssigneeVersion: base.assigneeVersion },
    }
    busy.current = true
    setPending(true)
    setMessage('')
    try {
      const result = await modifyRound(row.roundId, request.body, request.key)
      if (!active.current || tabUser() !== user) return
      refreshViews()
      showResult(
        'added' in result ? addedMessage(result.added.length, result.existing.length) : '회차 담당자를 변경했습니다.',
      )
      close()
    } catch (error) {
      if (!active.current || tabUser() !== user) return
      const session = await confirmSession(error, user, reloadSession)
      if (session.state === 'left' || !active.current || tabUser() !== user) return
      if (uncertain(error) || (retry && refusedResend(error))) {
        refreshOnCancel.current = true
        setRetry(request)
        if (error instanceof AccountError && error.status === 403 && session.state !== 'failed') {
          void refresh()
          void query.refetch()
        }
        return
      }
      setRetry(undefined)
      if (error instanceof AccountError && error.code === 'NOT_FOUND') {
        setMessage('회차 또는 선택한 항목을 찾을 수 없습니다. 선택을 확인하세요.')
        void refresh()
        void query.refetch()
      } else if (error instanceof AccountError && error.code === 'ROUND_FROZEN') {
        close(true)
        void refresh()
      } else if (error instanceof AccountError && error.code === 'ASSIGNEES_CHANGED') {
        setConflict(true)
        await reload()
      } else if (error instanceof AccountError && error.status === 403) {
        setMessage('저장 요청이 거절되었습니다. 다시 시도하세요.')
        if (session.state === 'failed') return
        void refresh()
        void query.refetch()
      } else setMessage('저장하지 못했습니다. 선택을 확인한 뒤 다시 시도하세요.')
    } finally {
      busy.current = false
      setPending(false)
    }
  }
  return (
    <Dialog
      open
      onOpenChange={(value) => {
        if (!value) cancel()
      }}
    >
      <DialogContent
        aria-describedby={undefined}
        className={
          cases
            ? 'bg-popover border-border max-h-[min(85dvh,780px)] max-w-[min(576px,calc(100vw_-_2rem))] [overflow-wrap:anywhere]'
            : 'max-w-[min(32rem,calc(100vw_-_2rem))]'
        }
        onCloseAutoFocus={(e) => {
          e.preventDefault()
          restore()
        }}
        onKeyDownCapture={(e) => {
          if (
            e.key === 'Enter' &&
            (e.nativeEvent.isComposing || e.keyCode === 229 || e.target instanceof HTMLInputElement)
          )
            e.preventDefault()
        }}
      >
        <DialogHeader>
          <DialogTitle tabIndex={-1} ref={title}>
            {cases ? '회차에 TC 추가' : '회차 담당자 변경'}
          </DialogTitle>
        </DialogHeader>
        <ConnectionNotice id={connectionId} />
        <DialogBody className={cases ? 'pt-1' : undefined}>
          {blocked ? (
            <Refusal error={query.error} />
          ) : (
            <>
              {(query.isError || conflict) && !pending && (
                <div role="alert">
                  최신 정보를 불러오지 못했습니다.{' '}
                  <Button
                    type="button"
                    onClick={() => {
                      title.current?.focus()
                      if (conflict) void reload()
                      else void query.refetch()
                    }}
                  >
                    다시 시도
                  </Button>
                </div>
              )}
              {!query.data ? (
                !query.isError && <Loading area="options" />
              ) : (
                <fieldset disabled={pending || !!lock || conflict} className="min-w-0 space-y-3">
                  {cases ? (
                    <Picker
                      cases={query.data.cases}
                      categories={query.data.categories}
                      fresh={query.isFetchedAfterMount && !query.isFetching && !query.isError}
                      selected={ids}
                      included={included}
                      hintId={showSelectionHint ? guidance : undefined}
                      change={edit}
                    />
                  ) : (
                    <>
                      <p role="status">
                        담당자를 한 명 이상 유지하세요. 추가 {added}명 · 제외 {removed}명
                      </p>
                      {unavailable && (
                        <p role="alert">
                          선택할 수 없는 담당자가 있습니다.{' '}
                          <Button type="button" onClick={() => void reload()}>
                            최신 명단 확인
                          </Button>
                        </p>
                      )}
                      {query.data.assigneeCandidates.map((person) => (
                        <label key={person.userId} className="flex items-center gap-2 text-sm [overflow-wrap:anywhere]">
                          <Checkbox
                            checked={ids.includes(person.userId)}
                            disabled={
                              pending || !!lock || conflict || (ids.length === 1 && ids.includes(person.userId))
                            }
                            onCheckedChange={() => edit(toggle(ids, person.userId))}
                          />
                          {person.email}
                          {person.userId === user ? ' (나)' : ''}
                        </label>
                      ))}
                    </>
                  )}
                </fieldset>
              )}
            </>
          )}
          {!blocked && lock && (
            <p id={guidance} className="muted">
              {lock}
            </p>
          )}
          {!blocked && missing.length > 0 && (
            <p role="alert">더 이상 선택할 수 없어 제외했습니다. {missing.join(', ')}</p>
          )}
          {retry ? (
            <p role="alert">저장 결과를 확인하지 못했습니다. 다시 시도하세요.</p>
          ) : (
            message && <p role="alert">{message}</p>
          )}
        </DialogBody>
        <DialogFooter>
          <Button type="button" variant="outline" disabled={pending} onClick={cancel}>
            취소
          </Button>
          <Button
            type="button"
            className={lockedButtonClass}
            aria-describedby={
              disconnected ? connectionId : !blocked && (lock || showSelectionHint) ? guidance : undefined
            }
            aria-disabled={pending || disabled || disconnected}
            onClick={() => void submit()}
          >
            {pending ? '저장 중' : retry ? '다시 시도' : cases ? 'TC 추가' : '저장'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
