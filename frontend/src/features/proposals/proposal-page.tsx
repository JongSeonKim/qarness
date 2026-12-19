import * as Dialog from '@radix-ui/react-dialog'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useRef, useState } from 'react'

import { AccountError, tabUser } from '@/api/accounts'
import { decideProposal, type Decision, isProposalDenied, proposalDetail } from '@/api/proposals'
import type { AppliedRevision, Proposal } from '@/api/schema.gen'
import { AgentMarkdown } from '@/ui/agent-markdown'
import { Badge } from '@/ui/badge'
import { Button } from '@/ui/button'
import { formatDateTime, formatShortDateTime } from '@/ui/date-time'
import { Textarea } from '@/ui/textarea'

import { entityLabels, proposalError, stateBadgeVariants, stateLabels, submitterLabels } from './proposal-labels'
import type { ProposalSearch } from './proposal-search'

function Definition({ title, data }: { title: string; data: Record<string, unknown> }) {
  const outline = data.outlineMarkdown ?? data.bodyMarkdown
  return (
    <section className="stack rounded-md border bg-white p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h2>{title}</h2>
        {typeof data.revision === 'number' && <span className="muted">리비전 {data.revision}</span>}
      </div>
      {typeof data.name === 'string' && <p className="font-medium">{data.name}</p>}
      {typeof data.purpose === 'string' && <p>{data.purpose}</p>}
      {typeof data.requiresBrowserSession === 'boolean' && (
        <p>브라우저 세션 {data.requiresBrowserSession ? '필요' : '불필요'}</p>
      )}
      {typeof data.exclusiveRun === 'boolean' && <p>단독 실행 {data.exclusiveRun ? '필요' : '불필요'}</p>}
      {typeof outline === 'string' && <AgentMarkdown>{outline}</AgentMarkdown>}
      {Array.isArray(data.steps) && (
        <ol className="stack list-decimal pl-5">
          {data.steps.map((step: { title?: string; bodyMarkdown?: string; stepNo?: number }, index) => (
            <li key={step.stepNo ?? index}>
              {step.title && <h3>{step.title}</h3>}
              {step.bodyMarkdown && <AgentMarkdown>{step.bodyMarkdown}</AgentMarkdown>}
            </li>
          ))}
        </ol>
      )}
      {Array.isArray(data.toolIds) && data.toolIds.length > 0 && (
        <ul aria-label="참조 Tool">
          {data.toolIds.map((id: string) => (
            <li className="font-mono text-sm break-all" key={id}>
              {id}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function RevisionLink({ proposal, applied }: { proposal: Proposal; applied: AppliedRevision }) {
  if (proposal.entity === 'tc') {
    return (
      <Link
        to="/tcs/$caseId"
        params={{ caseId: applied.id }}
        search={{ projectId: proposal.projectId, rev: applied.revision }}
      >
        {applied.key} · 리비전 {applied.revision} 보기
      </Link>
    )
  }
  return (
    <Link
      to="/tools/$toolId"
      params={{ toolId: applied.id }}
      search={{ projectId: proposal.projectId, rev: applied.revision }}
    >
      {applied.key} · 리비전 {applied.revision} 보기
    </Link>
  )
}

function RejectDialog({
  active,
  proposalKey,
  pending,
  error,
  close,
  reject,
}: {
  active: boolean
  proposalKey: string
  pending: boolean
  error: string | null
  close: () => void
  reject: (reason: string) => void
}) {
  const [draft, setDraft] = useState('')
  const reason = draft.trim()
  const length = Array.from(reason).length
  const valid = length >= 1 && length <= 1000

  return (
    <Dialog.Root
      open={active}
      onOpenChange={(open) => {
        if (!open && !pending) close()
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="dialog-overlay bg-black/10" />
        <Dialog.Content
          className="dialog-content max-h-[calc(100dvh-2rem)] max-w-sm overflow-y-auto rounded-xl p-0"
          onCloseAutoFocus={(event) => {
            event.preventDefault()
            document.getElementById('proposal-reject-trigger')?.focus()
          }}
        >
          <div className="space-y-1.5 px-4 pt-4">
            <Dialog.Title className="text-base leading-5 font-semibold">제안 {proposalKey}을 거절할까요?</Dialog.Title>
            <Dialog.Description className="text-muted-foreground">
              거절한 제안은 사유와 함께 남고 다시 승인할 수 없습니다.
            </Dialog.Description>
          </div>
          <form
            onSubmit={(event) => {
              event.preventDefault()
              if (valid && !pending) reject(reason)
            }}
          >
            <div className="grid gap-1.5 p-4">
              <label htmlFor="proposal-rejection-reason">거절 사유</label>
              <Textarea
                id="proposal-rejection-reason"
                className="min-h-[90px]"
                required
                aria-describedby="proposal-rejection-limit proposal-rejection-length"
                aria-invalid={length > 1000}
                value={draft}
                disabled={pending}
                onChange={(event) => setDraft(event.target.value)}
              />
              <p className="text-muted-foreground flex flex-wrap justify-between gap-x-2 text-xs">
                <span id="proposal-rejection-limit">1~1,000자</span>
                <span id="proposal-rejection-length">{length.toLocaleString('ko-KR')}/1,000</span>
              </p>
              {error && <p role="alert">{error}</p>}
            </div>
            <div className="bg-background flex min-h-16 items-center justify-end gap-2 border-t border-zinc-200 px-4 py-3">
              <Dialog.Close asChild>
                <Button variant="outline" disabled={pending}>
                  취소
                </Button>
              </Dialog.Close>
              <Button type="submit" variant="destructive" disabled={!valid || pending}>
                거절
              </Button>
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

export function ProposalPage({
  userId,
  proposalId,
  back,
}: {
  userId: string
  proposalId: string
  back: ProposalSearch
}) {
  const client = useQueryClient()
  const options = proposalDetail(userId, proposalId)
  const proposal = useQuery(options)
  const [rejecting, setRejecting] = useState(false)
  const attempt = useRef<{ body: string; key: string } | null>(null)
  const decision = useMutation({
    mutationFn: (body: Decision) => {
      if (tabUser() !== userId) throw new AccountError('FORBIDDEN', 0)
      const fingerprint = JSON.stringify(body)
      if (attempt.current?.body !== fingerprint) attempt.current = { body: fingerprint, key: crypto.randomUUID() }
      return decideProposal(proposalId, body, attempt.current.key)
    },
    retry: false,
    onSuccess: (data) => {
      setRejecting(false)
      client.setQueryData<Proposal>(options.queryKey, (current) => {
        if (!current) return current
        const updated: Proposal = {
          ...current,
          state: data.state,
          decidedBy: data.decidedBy,
          decidedAt: data.decidedAt,
          rejectionReason: data.rejectionReason,
          applied: data.applied,
          canDecide: false,
        }
        delete updated.decidedByEmail
        return updated
      })
      if (proposal.data) {
        const projectId = proposal.data.projectId
        void Promise.all([
          client.invalidateQueries({ queryKey: options.queryKey }),
          client.invalidateQueries({ queryKey: ['proposals', userId, projectId] }),
          client.invalidateQueries({
            queryKey: [proposal.data.entity === 'tc' ? 'test-cases' : 'tools', userId, projectId],
          }),
        ]).catch(() => undefined)
      }
    },
    onError: async (error) => {
      if (
        error instanceof AccountError &&
        ['ALREADY_DECIDED', 'STALE_REVISION', 'REQUEST_CHANGED', 'FORBIDDEN', 'NOT_FOUND'].includes(error.code)
      ) {
        await client.invalidateQueries({ queryKey: options.queryKey })
        const refreshed = client.getQueryData(options.queryKey)
        if (refreshed && refreshed.state !== 'pending') setRejecting(false)
      }
    },
  })
  const denied = isProposalDenied(proposal.error)
  const row = denied ? undefined : proposal.data
  const state = row?.state
  const stateBadge = state ? stateBadgeVariants[state] : null
  const showRejectDialog = rejecting && state === 'pending'
  const applied = row?.applied
  const rejectionReason = row?.rejectionReason
  const canDecide =
    !!row?.canDecide && state === 'pending' && !proposal.isError && !proposal.isFetching && tabUser() === userId
  const stale = row?.operation === 'update' && row.current?.revision !== row.baseRevision
  const error = decision.isError ? proposalError(decision.error) : null
  const refreshFailed =
    proposal.isError && !denied && (decision.isSuccess || (row !== undefined && row.state !== 'pending'))

  return (
    <section className="stack">
      <Link to="/proposals" search={{ ...back, project: row?.projectId ?? back.project }}>
        제안 목록
      </Link>
      {proposal.isPending && <p role="status">제안을 불러오는 중</p>}
      {proposal.isError && !refreshFailed && <p role="alert">{proposalError(proposal.error)}</p>}
      {row && state && (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <h1>
              {row.proposalKey} {row.name}
            </h1>
            <span className="rounded-full bg-zinc-100 px-2 py-1 text-sm">{submitterLabels[row.submitterKind]}</span>
            {stateBadge ? <Badge variant={stateBadge}>{stateLabels[state]}</Badge> : <span>{stateLabels[state]}</span>}
          </div>
          <dl className="grid gap-2 rounded-md border bg-white p-4 sm:grid-cols-2">
            <div>
              <dt className="muted">대상</dt>
              <dd>
                {entityLabels[row.entity]} {row.targetKey ?? '새 항목'}
              </dd>
            </div>
            <div>
              <dt className="muted">제출 시각</dt>
              <dd>
                <time dateTime={row.submittedAt}>{new Date(row.submittedAt).toLocaleString('ko-KR')}</time>
              </dd>
            </div>
            <div className="sm:col-span-2">
              <dt className="muted">제출 이유</dt>
              <dd>{row.reason}</dd>
            </div>
          </dl>
          {stale && state === 'pending' && <p role="status">기준 리비전이 바뀌었습니다. 현재 내용과 비교하세요.</p>}
          <div className={row.operation === 'update' ? 'grid gap-3 lg:grid-cols-3' : 'stack'}>
            {row.base && <Definition title="제출 당시 기준" data={row.base} />}
            {row.current && <Definition title="현재" data={row.current} />}
            <Definition title="제안 내용" data={row.replacement} />
          </div>
          {state !== 'pending' && row.decidedByEmail && row.decidedAt && (
            <div className="flex flex-wrap items-center gap-2 text-sm leading-5">
              <Badge variant={stateBadge ?? 'neutral'}>{stateLabels[state]}</Badge>
              <span className="min-w-0 break-words break-keep">· {row.decidedByEmail} ·</span>
              <time dateTime={row.decidedAt} title={formatDateTime(row.decidedAt)} className="whitespace-nowrap">
                {formatShortDateTime(row.decidedAt)}
              </time>
            </div>
          )}
          {applied && (
            <p role="status">
              <RevisionLink proposal={row} applied={applied} />
            </p>
          )}
          {rejectionReason && (
            <dl>
              <dt>거절 사유</dt>
              <dd className="break-words whitespace-pre-wrap">
                {Array.from(rejectionReason).length > 160 || rejectionReason.split('\n').length > 3 ? (
                  <details>
                    <summary>거절 사유 보기</summary>
                    <p className="mt-2">{rejectionReason}</p>
                  </details>
                ) : (
                  rejectionReason
                )}
              </dd>
            </dl>
          )}
          {error && !showRejectDialog && <p role="alert">{error}</p>}
          {row.canDecide && state === 'pending' && (
            <div className="flex gap-2">
              <Button
                type="button"
                disabled={!canDecide || decision.isPending || stale}
                onClick={() => decision.mutate({ decision: 'approve' })}
              >
                승인
              </Button>
              <Button
                variant="outline"
                type="button"
                id="proposal-reject-trigger"
                disabled={!canDecide || decision.isPending}
                onClick={() => {
                  decision.reset()
                  setRejecting(true)
                }}
              >
                거절
              </Button>
            </div>
          )}
          {showRejectDialog && (
            <RejectDialog
              active={showRejectDialog}
              proposalKey={row.proposalKey}
              pending={decision.isPending}
              error={error}
              close={() => setRejecting(false)}
              reject={(reason) => {
                if (canDecide) decision.mutate({ decision: 'reject', reason })
              }}
            />
          )}
        </>
      )}
    </section>
  )
}
