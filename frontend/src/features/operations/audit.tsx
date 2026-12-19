import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { CalendarDays, Clock, InboxIcon, type LucideIcon, Search, TriangleAlert } from 'lucide-react'
import { type FormEvent, type ReactNode, type RefObject, useEffect, useId, useRef, useState } from 'react'

import { AccountError, users } from '@/api/accounts'
import { projectList } from '@/api/catalog'
import { auditEvents, type AuditFilters } from '@/api/operations'
import type { AuditEvent, AuditOutcome } from '@/api/schema.gen'
import { AccessDenied } from '@/ui/access-denied'
import { Button } from '@/ui/button'
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from '@/ui/empty'
import { Input } from '@/ui/input'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'

import { auditEventLabels, auditOutcomeLabels } from './audit-labels'
import { AuditTable } from './audit-table'

const thirtyDays = 720 * 60 * 60 * 1000
const maxPeriod = 90 * 24 * 60 * 60 * 1000
const ALL = '__all__'

type PeriodMode = 'default' | 'specified' | 'all'

interface FilterValues {
  event: string
  outcome: string
  requestId: string
  userId: string
  projectId: string
  from: string
  to: string
}

const emptyValues: FilterValues = {
  event: '',
  outcome: '',
  requestId: '',
  userId: '',
  projectId: '',
  from: '',
  to: '',
}

function validatePeriod(from: string, to: string) {
  if (!!from !== !!to) return '시작과 종료를 함께 입력하세요'
  if (!from || !to) return null
  const start = new Date(from).getTime()
  const end = new Date(to).getTime()
  if (!(end > start)) return '종료는 시작보다 늦어야 합니다'
  if (end - start > maxPeriod) return '기간은 90일까지 조회할 수 있습니다'
  return null
}

function buildQuery(values: FilterValues, reference: Date): { filters: AuditFilters; mode: PeriodMode } {
  const requestId = values.requestId.trim()
  const common = {
    event: (values.event || undefined) as AuditEvent | undefined,
    outcome: (values.outcome || undefined) as AuditOutcome | undefined,
    requestId: requestId || undefined,
    userId: values.userId.trim() || undefined,
    projectId: values.projectId.trim() || undefined,
  }
  if (values.from && values.to) {
    return {
      mode: 'specified',
      filters: {
        ...common,
        from: new Date(values.from).toISOString(),
        to: new Date(values.to).toISOString(),
      },
    }
  }
  if (requestId) return { mode: 'all', filters: common }
  return {
    mode: 'default',
    filters: {
      ...common,
      requestId: undefined,
      from: new Date(reference.getTime() - thirtyDays).toISOString(),
      to: reference.toISOString(),
    },
  }
}

function summaryText(mode: PeriodMode, count: number, hasNextPage: boolean) {
  const period = mode === 'default' ? '최근 30일' : mode === 'specified' ? '지정한 기간' : '전체 기간'
  if (count === 0) return period
  return `${period} · 감사 기록 ${count}건${hasNextPage ? ' 이상' : ''}`
}

function failureDescription(error: Error) {
  if (error instanceof AccountError) {
    if (error.code === 'INVALID_PAYLOAD') return '필터 값과 기간을 확인하세요.'
  }
  return '연결 상태를 확인한 뒤 목록을 다시 불러오세요.'
}

function AuditNotice({
  icon: Icon,
  title,
  description,
  role,
  failure = false,
  action,
}: {
  icon: LucideIcon
  title: string
  description?: string
  role?: 'alert' | 'status'
  failure?: boolean
  action?: ReactNode
}) {
  const heading = (
    <>
      <EmptyTitle className={failure ? 'text-red-700' : undefined}>{title}</EmptyTitle>
      {description && <EmptyDescription>{description}</EmptyDescription>}
    </>
  )
  return (
    <Empty className="border border-solid">
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <Icon aria-hidden="true" />
        </EmptyMedia>
        {role ? (
          <div role={role} className="flex flex-col items-center gap-4">
            {heading}
          </div>
        ) : (
          heading
        )}
      </EmptyHeader>
      {action && <EmptyContent>{action}</EmptyContent>}
    </Empty>
  )
}

function projectLabels(projects: { id: string; key: string; name: string }[]) {
  const counts = new Map<string, number>()
  for (const project of projects) counts.set(project.name, (counts.get(project.name) ?? 0) + 1)
  return new Map(
    projects.map((project) => [
      project.id,
      (counts.get(project.name) ?? 0) > 1 ? `${project.name} (${project.key})` : project.name,
    ]),
  )
}

function focusLost() {
  const active = document.activeElement
  return !active || active === document.body || active === document.documentElement || !active.isConnected
}

function DateTimeField({
  label,
  pickerLabel,
  name,
  inputRef,
  value,
  onChange,
  invalid,
  describedBy,
}: {
  label: string
  pickerLabel: string
  name: string
  inputRef: RefObject<HTMLInputElement | null>
  value: string
  onChange: (value: string) => void
  invalid: boolean
  describedBy?: string
}) {
  const inputId = useId()
  return (
    <div className="flex w-full max-w-full min-w-0 shrink-0 flex-col gap-2 md:w-[184px]">
      <label htmlFor={inputId} className="text-sm leading-5 font-medium">
        {label}
      </label>
      <div className="relative w-full min-w-0">
        <Input
          id={inputId}
          ref={inputRef}
          name={name}
          type="datetime-local"
          step={60}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          aria-invalid={invalid ? true : undefined}
          aria-describedby={invalid ? describedBy : undefined}
          className="pr-7 [&::-webkit-calendar-picker-indicator]:hidden"
        />
        <button
          type="button"
          aria-label={pickerLabel}
          onClick={(event) => {
            event.preventDefault()
            event.stopPropagation()
            const input = inputRef.current
            if (input && typeof input.showPicker === 'function') input.showPicker()
          }}
          className="text-foreground hover:bg-muted absolute top-1/2 right-1 z-10 flex size-6 -translate-y-1/2 items-center justify-center rounded-md"
        >
          <CalendarDays aria-hidden="true" className="size-4" />
        </button>
      </div>
    </div>
  )
}

export function Audit({ userId, reloadSession }: { userId: string; reloadSession: () => Promise<void> }) {
  const [reference] = useState(() => new Date())
  const [applied, setApplied] = useState(() => ({ ...buildQuery(emptyValues, reference), version: 0 }))
  const [event, setEvent] = useState('')
  const [outcome, setOutcome] = useState('')
  const [userIdFilter, setUserIdFilter] = useState('')
  const [projectIdFilter, setProjectIdFilter] = useState('')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [requestId, setRequestId] = useState('')
  const [periodError, setPeriodError] = useState<string | null>(null)
  const [copied, setCopied] = useState<{ text: string; seq: number } | null>(null)
  const [retryingError, setRetryingError] = useState<Error | null>(null)
  const copySeq = useRef(0)
  const fromInput = useRef<HTMLInputElement>(null)
  const toInput = useRef<HTMLInputElement>(null)
  const resultFocus = useRef<HTMLParagraphElement>(null)
  const moreButton = useRef<HTMLButtonElement>(null)
  const focusAfterQuery = useRef<{ element: Element | null } | null>(null)
  const focusAfterAction = useRef<{ button: HTMLElement; target: 'summary' | 'more' } | null>(null)
  const handledSessionError = useRef<{ error: Error; updatedAt: number } | null>(null)
  const periodErrorId = useId()
  const queryClient = useQueryClient()

  const usersQuery = useQuery({ queryKey: ['users', userId], queryFn: ({ signal }) => users(signal), retry: false })
  const projectsQuery = useQuery({ ...projectList(userId), retry: false })

  const auditQueryKey = ['audit-events', userId, applied] as const
  const query = useInfiniteQuery({
    queryKey: auditQueryKey,
    initialPageParam: null as string | null,
    queryFn: ({ pageParam, signal }) => auditEvents(applied.filters, pageParam, signal),
    getNextPageParam: (page) => page.nextCursor,
    gcTime: 0,
    retry: false,
  })

  const errorCode = query.error instanceof AccountError ? query.error.code : null
  const forbidden = errorCode === 'FORBIDDEN'
  const sessionError = errorCode === 'SESSION_EXPIRED' || errorCode === 'PASSWORD_CHANGE_REQUIRED' ? errorCode : null
  const nextPageError = query.isFetchNextPageError
  const retrying = retryingError !== null

  useEffect(() => {
    const error = query.error
    if (!sessionError || !error) return
    const handled = handledSessionError.current
    if (handled?.error === error && handled.updatedAt === query.errorUpdatedAt) return
    handledSessionError.current = { error, updatedAt: query.errorUpdatedAt }
    void reloadSession()
  }, [query.error, query.errorUpdatedAt, reloadSession, sessionError])

  useEffect(() => {
    if (query.isFetching || retrying) return
    if (focusAfterAction.current) {
      const action = focusAfterAction.current
      focusAfterAction.current = null
      if (action.button.isConnected || !focusLost()) return
      if (action.target === 'more' && moreButton.current?.isConnected) moreButton.current.focus()
      else resultFocus.current?.focus()
      return
    }
    const pending = focusAfterQuery.current
    if (!pending) return
    focusAfterQuery.current = null
    if (document.activeElement === pending.element || focusLost()) resultFocus.current?.focus()
  }, [applied.version, nextPageError, query.data, query.error, query.isFetching, query.isFetchingNextPage, retrying])

  useEffect(
    () => () => {
      copySeq.current += 1
    },
    [],
  )

  function apply(clearPeriod: boolean) {
    const nextFrom = clearPeriod ? '' : from
    const nextTo = clearPeriod ? '' : to
    const problem = validatePeriod(nextFrom, nextTo)
    if (problem) {
      setPeriodError(problem)
      fromInput.current?.focus()
      return
    }
    setPeriodError(null)
    if (clearPeriod) {
      if (fromInput.current) fromInput.current.value = ''
      if (toInput.current) toInput.current.value = ''
      setFrom('')
      setTo('')
    }
    const next = buildQuery(
      {
        event,
        outcome,
        requestId,
        userId: usersQuery.isError ? '' : userIdFilter,
        projectId: projectsQuery.isError ? '' : projectIdFilter,
        from: nextFrom,
        to: nextTo,
      },
      reference,
    )
    setRetryingError(null)
    focusAfterAction.current = null
    focusAfterQuery.current = { element: document.activeElement }
    setApplied((previous) => ({ ...next, version: previous.version + 1 }))
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    apply(false)
  }

  async function copy(id: string) {
    const token = ++copySeq.current
    let text: string
    try {
      await navigator.clipboard.writeText(id)
      text = 'ID를 복사했습니다.'
    } catch {
      text = 'ID를 복사하지 못했습니다.'
    }
    if (token === copySeq.current) setCopied({ text, seq: token })
  }

  const header = (
    <>
      <h1 className="flex h-8 items-center">감사 기록</h1>
      <p className="text-muted-foreground text-xs leading-4">감사 기록은 인스턴스 운영 기간 동안 보존합니다.</p>
    </>
  )

  if (forbidden) {
    return (
      <section className="flex flex-col gap-4">
        {header}
        <AccessDenied />
      </section>
    )
  }
  const userOptions = usersQuery.isError ? [] : (usersQuery.data ?? [])
  const projects = projectsQuery.isError ? [] : (projectsQuery.data ?? [])
  const projectNames = projectLabels(projects)
  const selectedUserId = usersQuery.isError ? '' : userIdFilter
  const selectedProjectId = projectsQuery.isError ? '' : projectIdFilter
  const userEmails = new Map<string, string>()
  if (usersQuery.isSuccess) {
    for (const user of usersQuery.data) userEmails.set(user.userId, user.email)
  }

  const items = query.data?.pages.flatMap((page) => page.items) ?? []
  const failed =
    (query.isError && !nextPageError) || sessionError !== null || (nextPageError && errorCode === 'INVALID_PAYLOAD')
  const failure = failed ? query.error : retryingError
  const hasResults = !query.isPending && !failed && !retrying
  const lockedButtonClass = 'aria-disabled:opacity-50'

  function retryFailed(button: HTMLButtonElement) {
    if (query.isFetching || retryingError || focusAfterAction.current || !query.error) return
    focusAfterAction.current = { button, target: 'summary' }
    setRetryingError(query.error)
    void queryClient.resetQueries({ queryKey: auditQueryKey, exact: true }).finally(() => setRetryingError(null))
  }

  function retryNextPage(button: HTMLButtonElement) {
    if (query.isFetchingNextPage || focusAfterAction.current) return
    focusAfterAction.current = { button, target: 'more' }
    void query.fetchNextPage()
  }

  function loadNextPage(button: HTMLButtonElement) {
    if (query.isFetchingNextPage || focusAfterAction.current) return
    focusAfterAction.current = { button, target: 'more' }
    void query.fetchNextPage()
  }

  return (
    <section className="flex flex-col gap-4">
      {header}
      <form onSubmit={submit} className="flex flex-col gap-4">
        <div className="flex flex-wrap items-end gap-3">
          <DateTimeField
            label="시작 날짜·시각"
            pickerLabel="시작 날짜·시각 달력 열기"
            name="from"
            inputRef={fromInput}
            value={from}
            onChange={(value) => {
              setFrom(value)
              setPeriodError(null)
            }}
            invalid={periodError !== null}
            describedBy={periodErrorId}
          />
          <DateTimeField
            label="종료 날짜·시각 (제외)"
            pickerLabel="종료 날짜·시각 달력 열기"
            name="to"
            inputRef={toInput}
            value={to}
            onChange={(value) => {
              setTo(value)
              setPeriodError(null)
            }}
            invalid={periodError !== null}
            describedBy={periodErrorId}
          />
          <SelectField className="w-full max-w-full shrink-0 md:w-[156px]">
            이벤트
            <Select value={event || ALL} onValueChange={(value) => setEvent(value === ALL ? '' : value)}>
              <SelectTrigger aria-label="이벤트" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent aria-label="이벤트">
                <SelectItem value={ALL}>전체</SelectItem>
                {Object.entries(auditEventLabels).map(([eventValue, label]) => (
                  <SelectItem key={eventValue} value={eventValue}>
                    {label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </SelectField>
          <label className="w-full max-w-full shrink-0 md:w-[184px]">
            요청 ID
            <div className="relative w-full min-w-0">
              <Input
                name="requestId"
                value={requestId}
                onChange={(event) => setRequestId(event.target.value)}
                className="pr-9"
              />
              <Search
                aria-hidden="true"
                className="text-foreground pointer-events-none absolute top-1/2 right-2.5 size-4 -translate-y-1/2"
              />
            </div>
          </label>
        </div>
        <div className="flex flex-wrap items-end gap-3">
          <SelectField className="w-full max-w-full shrink-0 md:w-[156px]">
            결과
            <Select value={outcome || ALL} onValueChange={(value) => setOutcome(value === ALL ? '' : value)}>
              <SelectTrigger aria-label="결과" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent aria-label="결과">
                <SelectItem value={ALL}>전체</SelectItem>
                {Object.entries(auditOutcomeLabels).map(([outcomeValue, label]) => (
                  <SelectItem key={outcomeValue} value={outcomeValue}>
                    {label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </SelectField>
          <SelectField className="w-full max-w-full shrink-0 md:w-[156px]">
            사용자
            <Select
              value={selectedUserId || ALL}
              disabled={usersQuery.isError}
              onValueChange={(value) => setUserIdFilter(value === ALL ? '' : value)}
            >
              <SelectTrigger aria-label="사용자" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent aria-label="사용자">
                <SelectItem value={ALL}>전체</SelectItem>
                {userOptions.map((user) => (
                  <SelectItem key={user.userId} value={user.userId}>
                    {user.email}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </SelectField>
          <SelectField className="w-full max-w-full shrink-0 md:w-[156px]">
            프로젝트
            <Select
              value={selectedProjectId || ALL}
              disabled={projectsQuery.isError}
              onValueChange={(value) => setProjectIdFilter(value === ALL ? '' : value)}
            >
              <SelectTrigger aria-label="프로젝트" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent aria-label="프로젝트">
                <SelectItem value={ALL}>전체</SelectItem>
                {projects.map((project) => (
                  <SelectItem key={project.id} value={project.id}>
                    {projectNames.get(project.id)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </SelectField>
          <Button type="submit">조회</Button>
          <Button variant="outline" type="button" onClick={() => apply(true)}>
            기간 지우기
          </Button>
        </div>
        {periodError && (
          <p id={periodErrorId} role="alert" className="text-destructive text-sm leading-5 font-normal">
            {periodError}
          </p>
        )}
      </form>
      <section id="results" aria-label="감사 조회 결과" className="flex flex-col gap-4" aria-busy={query.isFetching}>
        {(!query.isPending || retrying) && (
          <p ref={resultFocus} role="status" tabIndex={-1} className="text-muted-foreground text-xs leading-4">
            {summaryText(applied.mode, failed || retrying ? 0 : items.length, query.hasNextPage)}
          </p>
        )}
        {query.isPending && !retrying && (
          <AuditNotice
            icon={Clock}
            title="불러오는 중"
            description="목록이 표시될 때까지 잠시 기다려 주세요."
            role="status"
          />
        )}
        {failure && (
          <AuditNotice
            icon={TriangleAlert}
            title="불러오지 못했습니다."
            description={failureDescription(failure)}
            role="alert"
            failure
            action={
              <Button
                variant="outline"
                type="button"
                aria-disabled={query.isFetching || retrying}
                className={lockedButtonClass}
                onClick={(event) => retryFailed(event.currentTarget)}
              >
                다시 시도
              </Button>
            }
          />
        )}
        {hasResults &&
          (items.length > 0 ? (
            <AuditTable items={items} reference={reference} users={userEmails} copy={(id) => void copy(id)} />
          ) : (
            <AuditNotice icon={InboxIcon} title="조건에 맞는 감사 기록이 없습니다." />
          ))}
        {hasResults && nextPageError && (
          <AuditNotice
            icon={TriangleAlert}
            title="불러오지 못했습니다."
            description={failureDescription(query.error)}
            role="alert"
            failure
            action={
              <Button
                variant="outline"
                type="button"
                aria-disabled={query.isFetchingNextPage}
                className={lockedButtonClass}
                onClick={(event) => retryNextPage(event.currentTarget)}
              >
                다시 시도
              </Button>
            }
          />
        )}
        {hasResults && query.hasNextPage && !nextPageError && (
          <Button
            ref={moreButton}
            variant="outline"
            className="self-start aria-disabled:opacity-50"
            aria-disabled={query.isFetchingNextPage}
            onClick={(event) => loadNextPage(event.currentTarget)}
          >
            더 보기
          </Button>
        )}
        {copied && (
          <p role="status" key={copied.seq}>
            {copied.text}
          </p>
        )}
      </section>
    </section>
  )
}
