import { useInfiniteQuery } from '@tanstack/react-query'
import { type FormEvent, useEffect, useRef, useState } from 'react'

import { AccountError } from '@/api/accounts'
import { auditEvents, type AuditFilters } from '@/api/operations'
import type { AuditEvent, AuditOutcome } from '@/api/schema.gen'
import { Button } from '@/ui/button'
import { formText } from '@/ui/form'
import { Input } from '@/ui/input'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'

import { auditEventLabels, auditOutcomeLabels } from './audit-labels'
import { AuditTable } from './audit-table'

const thirtyDays = 720 * 60 * 60 * 1000
const ALL = '__all__'

function readFilters(data: FormData, reference: Date, clearPeriod: boolean): AuditFilters {
  const event = formText(data, 'event') as AuditEvent | ''
  const outcome = formText(data, 'outcome') as AuditOutcome | ''
  const requestId = formText(data, 'requestId').trim()
  const from = clearPeriod ? '' : formText(data, 'from')
  const to = clearPeriod ? '' : formText(data, 'to')
  return {
    event: event || undefined,
    outcome: outcome || undefined,
    requestId: requestId || undefined,
    userId: formText(data, 'userId').trim() || undefined,
    projectId: formText(data, 'projectId').trim() || undefined,
    ...period(from, to, requestId, reference),
  }
}

function period(from: string, to: string, requestId: string, reference: Date): AuditFilters {
  if (from || to) {
    return {
      from: from ? new Date(from).toISOString() : undefined,
      to: to ? new Date(to).toISOString() : undefined,
    }
  }
  if (requestId) return {}
  return { from: new Date(reference.getTime() - thirtyDays).toISOString(), to: reference.toISOString() }
}

function errorMessage(error: Error) {
  if (error instanceof AccountError) {
    if (error.code === 'FORBIDDEN') return '감사 기록을 볼 권한이 없습니다.'
    if (error.code === 'INVALID_PAYLOAD') return '필터 값과 기간을 확인하세요.'
    if (error.code === 'SESSION_EXPIRED') return '로그인 세션이 만료되었습니다.'
  }
  return '감사 기록을 불러오지 못했습니다.'
}

export function Audit({ userId }: { userId: string }) {
  const [reference] = useState(() => new Date())
  const [applied, setApplied] = useState({ filters: period('', '', '', reference), version: 0 })
  const [copied, setCopied] = useState('')
  const [event, setEvent] = useState('')
  const [outcome, setOutcome] = useState('')
  const form = useRef<HTMLFormElement>(null)
  const resultFocus = useRef<HTMLParagraphElement>(null)
  const focusAfterQuery = useRef(false)

  const query = useInfiniteQuery({
    queryKey: ['audit-events', userId, applied],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam, signal }) => auditEvents(applied.filters, pageParam, signal),
    getNextPageParam: (page) => page.nextCursor,
    gcTime: 0,
    retry: false,
  })

  useEffect(() => {
    if (focusAfterQuery.current && !query.isFetching && resultFocus.current) {
      resultFocus.current.focus()
      focusAfterQuery.current = false
    }
  }, [applied.version, query.isFetching])

  function apply(clearPeriod: boolean) {
    if (!form.current) return
    const filters = readFilters(new FormData(form.current), reference, clearPeriod)
    if (clearPeriod) {
      for (const name of ['from', 'to']) {
        const input = form.current.elements.namedItem(name)
        if (input instanceof HTMLInputElement) input.value = ''
      }
    }
    focusAfterQuery.current = true
    setApplied((previous) => ({ filters, version: previous.version + 1 }))
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    apply(false)
  }

  async function copy(id: string) {
    try {
      await navigator.clipboard.writeText(id)
      setCopied('ID를 복사했습니다.')
    } catch {
      setCopied('ID를 복사하지 못했습니다.')
    }
  }

  const items = query.data?.pages.flatMap((page) => page.items) ?? []

  return (
    <section className="stack">
      <h1>감사 기록</h1>
      <form
        ref={form}
        onSubmit={submit}
        className="grid gap-3 rounded-[10px] border border-zinc-200 bg-white p-4 sm:grid-cols-2 lg:grid-cols-4"
      >
        <input type="hidden" name="event" value={event} />
        <input type="hidden" name="outcome" value={outcome} />
        <SelectField>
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
        <label>
          요청 ID
          <Input name="requestId" />
        </label>
        <SelectField>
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
        <label>
          사용자 ID
          <Input name="userId" />
        </label>
        <label>
          프로젝트 ID
          <Input name="projectId" />
        </label>
        <label>
          시작 시각
          <Input name="from" type="datetime-local" />
        </label>
        <label>
          끝 시각
          <Input name="to" type="datetime-local" />
        </label>
        <div className="flex items-end gap-2">
          <Button type="submit">조회</Button>
          <Button variant="outline" type="button" onClick={() => apply(true)}>
            기간 지우기
          </Button>
        </div>
      </form>
      <section id="results" aria-label="감사 조회 결과" className="stack" aria-busy={query.isFetching}>
        <p ref={resultFocus} role="status" tabIndex={-1}>
          {query.isPending
            ? '감사 기록을 불러오는 중'
            : query.isError
              ? '결과를 확인할 수 없습니다.'
              : `조회 결과 ${items.length}건${query.hasNextPage ? ' 이상' : ''}`}
        </p>
        {query.isError ? (
          <div className="stack items-start rounded-[10px] border border-zinc-200 bg-white p-4">
            <p role="alert">{errorMessage(query.error)}</p>
            <Button variant="outline" onClick={() => void query.refetch()}>
              다시 시도
            </Button>
          </div>
        ) : (
          query.isSuccess &&
          (items.length > 0 ? (
            <AuditTable items={items} reference={reference} copy={(id) => void copy(id)} />
          ) : (
            <p className="muted">조건에 맞는 감사 기록이 없습니다.</p>
          ))
        )}
        {query.hasNextPage && !query.isError && (
          <Button
            variant="outline"
            className="self-start"
            disabled={query.isFetchingNextPage}
            onClick={() => void query.fetchNextPage()}
          >
            더 보기
          </Button>
        )}
        {copied && <p role="status">{copied}</p>}
      </section>
      <p className="muted">인스턴스를 운영하는 동안 감사 기록은 자동으로 만료되지 않습니다.</p>
    </section>
  )
}
