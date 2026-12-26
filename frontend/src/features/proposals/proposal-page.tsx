import * as Dialog from '@radix-ui/react-dialog'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Inbox, User, X } from 'lucide-react'
import { Fragment, type RefObject, useEffect, useId, useRef, useState } from 'react'

import { AccountError, tabUser } from '@/api/accounts'
import { projectList, tools } from '@/api/catalog'
import { decideProposal, type Decision, proposalDetail } from '@/api/proposals'
import type { AppliedRevision, Proposal } from '@/api/schema.gen'
import { useAccessBlocked } from '@/domain/access-blocked'
import { categoryLabel } from '@/domain/category'
import { CategoryBadges } from '@/domain/category-tags'
import { ConnectionNotice } from '@/domain/connection-notice'
import { DefinitionDiff } from '@/domain/definition-diff'
import { confirmSession, useEnvironment, useServerConnection } from '@/domain/environment-context'
import { objectParticle } from '@/domain/korean-particle'
import { useTcCategories } from '@/domain/tc-categories'
import { AgentMarkdown } from '@/ui/agent-markdown'
import { Badge } from '@/ui/badge'
import { Button } from '@/ui/button'
import { formatDateTime, formatShortDateTime } from '@/ui/date-time'
import { EmptyNotice } from '@/ui/empty-notice'
import { lockedButtonClass } from '@/ui/form'
import { mainScrollSelector, revealInMain } from '@/ui/main-scroll'
import { RetryError } from '@/ui/retry-error'
import { SectionCard } from '@/ui/section-card'
import { Textarea } from '@/ui/textarea'

import { comparisonCategories, hasToolReferences, proposalComparison } from './proposal-compare'
import {
  entityLabels,
  proposalError,
  proposalNotFound,
  proposalTargetId,
  proposalTargetText,
  stateBadgeVariants,
  stateLabels,
  submitterLabels,
} from './proposal-labels'
import type { ProposalSearch } from './proposal-search'

const staleNoticeId = 'proposal-stale-notice'
const blankUsageNoticeId = 'proposal-blank-usage-notice'
const deletedCategoryNoticeId = 'proposal-deleted-category-notice'
const categoryCheckNoticeId = 'proposal-category-check-notice'

/** 제안이 고른 분류를 현재 분류 목록과 ID로 맞춰 본다. 목록을 읽지 못하면 삭제로 보지 않는다. */
function categoryState(row: Proposal | undefined, active: { id: string; name: string }[] | undefined) {
  const submitted = row?.entity === 'tc' ? comparisonCategories(row.replacement.categories) : []
  const names = row?.state === 'pending' && active ? new Map(active.map((item) => [item.id, item.name])) : undefined
  return {
    submitted,
    current: submitted.map((item) => ({ id: item.id, name: names?.get(item.id) ?? item.name })),
    deleted: names ? submitted.filter((item) => !names.has(item.id)) : [],
    renamed: submitted.flatMap((item) => {
      const name = names?.get(item.id)
      return name === undefined || name === item.name ? [] : [{ id: item.id, before: item.name, after: name }]
    }),
  }
}

type CategoryState = ReturnType<typeof categoryState>

function RenamedCategories({ categories }: { categories: CategoryState }) {
  return categories.renamed.map((item) => (
    <p key={item.id} className="text-muted-foreground text-xs leading-4 [overflow-wrap:anywhere]">
      제출 당시 {categoryLabel(item.before)} → 현재 {categoryLabel(item.after)}
    </p>
  ))
}

function scrollTopOf(element: HTMLElement) {
  const scroller = element.closest<HTMLElement>(mainScrollSelector)
  return scroller ? scroller.scrollTop : window.scrollY
}

function hasBlankToolUsage(row: Proposal) {
  if (row.entity !== 'tool') return false
  const body = row.replacement.bodyMarkdown
  return typeof body !== 'string' || body.trim() === ''
}

function focusMoved(origin: Element | null) {
  const active = document.activeElement
  return (
    active !== null &&
    active !== document.body &&
    active !== origin &&
    active instanceof HTMLElement &&
    active.isConnected
  )
}

function ProposalMarkdown({ children }: { children: string }) {
  return (
    <div className="[&_code]:bg-muted flex min-w-0 flex-col gap-3 text-sm leading-5 [overflow-wrap:anywhere] [&_code]:rounded [&_code]:px-1 [&_code]:py-0.5 [&_code]:font-mono [&_code]:text-xs [&_h1]:text-base [&_h1]:leading-6 [&_h1]:font-semibold [&_h2]:text-sm [&_h2]:leading-5 [&_h2]:font-semibold [&_h3]:text-sm [&_h3]:leading-5 [&_h3]:font-semibold [&_ol]:list-decimal [&_ol]:pl-5 [&_pre]:max-w-full [&_pre]:min-w-0 [&_pre]:overflow-x-auto [&_pre]:rounded-md [&_pre]:p-3 [&_pre_code]:bg-transparent [&_pre_code]:p-0 [&_table]:w-full [&_table]:border-collapse [&_td]:border [&_td]:px-2 [&_td]:py-1 [&_th]:border [&_th]:px-2 [&_th]:py-1 [&_th]:text-left [&_ul]:list-disc [&_ul]:pl-5">
      <AgentMarkdown>{children}</AgentMarkdown>
    </div>
  )
}

function RevisionLink({ proposal, applied }: { proposal: Proposal; applied: AppliedRevision }) {
  const label = `${applied.key} rev.${applied.revision} 보기`
  const className = 'h-auto min-h-8 w-full justify-center text-center whitespace-normal [overflow-wrap:anywhere]'
  if (proposal.entity === 'tc') {
    return (
      <Button variant="link" asChild className={className}>
        <Link
          to="/tcs/$caseId"
          params={{ caseId: applied.id }}
          search={{ projectId: proposal.projectId, rev: applied.revision }}
        >
          {label}
        </Link>
      </Button>
    )
  }
  return (
    <Button variant="link" asChild className={className}>
      <Link
        to="/tools/$toolId"
        params={{ toolId: applied.id }}
        search={{ projectId: proposal.projectId, rev: applied.revision }}
      >
        {label}
      </Link>
    </Button>
  )
}

function StateBadge({ state }: { state: Proposal['state'] }) {
  if (state === 'pending') {
    return (
      <Badge variant="outline" className="border-human-border bg-human text-human-foreground gap-1">
        <User aria-hidden="true" className="size-3" />
        {stateLabels.pending}
      </Badge>
    )
  }
  return <Badge variant={stateBadgeVariants[state]}>{stateLabels[state]}</Badge>
}

function TargetCard({ row }: { row: Proposal }) {
  const targetId = proposalTargetId(row)
  const text = proposalTargetText(row)
  const linkClass =
    'h-auto min-h-8 max-w-full self-start justify-start px-2.5 text-left whitespace-normal [overflow-wrap:anywhere]'
  return (
    <SectionCard className="gap-2">
      {targetId ? (
        row.entity === 'tc' ? (
          <Button variant="link" asChild className={linkClass}>
            <Link to="/tcs/$caseId" params={{ caseId: targetId }} search={{ projectId: row.projectId }}>
              {text}
            </Link>
          </Button>
        ) : (
          <Button variant="link" asChild className={linkClass}>
            <Link to="/tools/$toolId" params={{ toolId: targetId }} search={{ projectId: row.projectId }}>
              {text}
            </Link>
          </Button>
        )
      ) : (
        <p className="text-sm leading-5 [overflow-wrap:anywhere]">{text}</p>
      )}
      <div className="text-muted-foreground flex min-w-0 flex-wrap items-center gap-x-1 gap-y-1 text-xs leading-4">
        <span>제출</span>
        <Badge variant="outline">{submitterLabels[row.submitterKind]}</Badge>
        <span className="min-w-0 [overflow-wrap:anywhere] break-words">
          ·{' '}
          <time dateTime={row.submittedAt} title={formatDateTime(row.submittedAt)} className="whitespace-nowrap">
            {formatShortDateTime(row.submittedAt)}
          </time>{' '}
          · {row.operation === 'create' ? '새로 만듦' : `기준 rev.${row.baseRevision}`}
        </span>
      </div>
    </SectionCard>
  )
}

function ReasonCard({ reason }: { reason: string }) {
  return (
    <SectionCard>
      <h2 className="text-sm leading-5 font-semibold">사유</h2>
      <p className="text-sm leading-5 [overflow-wrap:anywhere] break-words whitespace-pre-wrap">{reason}</p>
    </SectionCard>
  )
}

function CaseCreationCard({ row, userId, categories }: { row: Proposal; userId: string; categories: CategoryState }) {
  const data = row.replacement
  const name = typeof data.name === 'string' ? data.name : row.name
  const outline = typeof data.outlineMarkdown === 'string' ? data.outlineMarkdown : ''
  const exclusiveRun = data.exclusiveRun === true
  const steps = Array.isArray(data.steps) ? (data.steps as { title?: unknown; bodyMarkdown?: unknown }[]) : []
  const toolIds = Array.isArray(data.toolIds) ? data.toolIds.filter((id): id is string => typeof id === 'string') : []
  const toolList = useQuery({ ...tools(userId, row.projectId), enabled: toolIds.length > 0, retry: false })
  const toolNames = toolIds.map((id) => toolList.data?.find((item) => item.id === id)?.name ?? id)

  return (
    <SectionCard className="gap-3">
      <h2 className="text-sm leading-5 font-semibold">만들 내용</h2>
      <p className="text-sm leading-5 font-bold [overflow-wrap:anywhere]">{name}</p>
      <CategoryBadges categories={categories.current} />
      <RenamedCategories categories={categories} />
      {exclusiveRun && <p className="text-sm leading-5 [overflow-wrap:anywhere]">단독 실행 · 예</p>}
      {toolNames.length > 0 && (
        <p className="text-sm leading-5 [overflow-wrap:anywhere]">참조 Tool · {toolNames.join(', ')}</p>
      )}
      {outline.trim() !== '' && <ProposalMarkdown>{outline}</ProposalMarkdown>}
      {steps.map((step, index) => {
        const title = typeof step.title === 'string' ? step.title : ''
        const body = typeof step.bodyMarkdown === 'string' ? step.bodyMarkdown : ''
        return (
          <Fragment key={index}>
            <h3 className="text-sm leading-5 font-semibold [overflow-wrap:anywhere]">
              S{index + 1} {title}
            </h3>
            {body.trim() !== '' && <ProposalMarkdown>{body}</ProposalMarkdown>}
          </Fragment>
        )
      })}
    </SectionCard>
  )
}

function ToolCreationCard({ row }: { row: Proposal }) {
  const data = row.replacement
  const name = typeof data.name === 'string' ? data.name : row.name
  const purpose = typeof data.purpose === 'string' ? data.purpose : ''
  const requiresBrowserSession = data.requiresBrowserSession === true
  const body = typeof data.bodyMarkdown === 'string' ? data.bodyMarkdown : ''
  return (
    <SectionCard className="gap-3">
      <h2 className="text-sm leading-5 font-semibold">만들 내용</h2>
      <p className="text-sm leading-5 font-bold [overflow-wrap:anywhere]">{name}</p>
      <p className="text-sm leading-5 [overflow-wrap:anywhere]">{purpose}</p>
      <p className="text-sm leading-5">실행에 필요한 브라우저 · {requiresBrowserSession ? '필요' : '불필요'}</p>
      {body.trim() !== '' && <ProposalMarkdown>{body}</ProposalMarkdown>}
    </SectionCard>
  )
}

function CompareCard({ row, userId, categories }: { row: Proposal; userId: string; categories: CategoryState }) {
  const [basis, setBasis] = useState<'current' | 'base'>('current')
  const pending = row.state === 'pending'
  const stale = row.current?.revision !== row.baseRevision
  const before = pending ? (stale && basis === 'base' ? 'base' : 'current') : 'base'
  const comparison = proposalComparison(row, before)
  // 지금 내용과 비교할 때는 제안의 분류도 현재 이름으로 맞춰 개명이 변경으로 보이지 않게 한다.
  if (comparison.kind === 'tc' && before === 'current') comparison.after.categories = categories.current
  const needsTools = row.entity === 'tc' && [row.base, row.current, row.replacement].some(hasToolReferences)
  const toolList = useQuery({ ...tools(userId, row.projectId), enabled: needsTools, retry: false })
  const targetId = proposalTargetId(row)
  const compareLink =
    pending && stale && targetId && row.baseRevision !== null && row.current?.revision !== undefined
      ? { targetId, from: row.baseRevision, to: row.current.revision }
      : null

  return (
    <SectionCard>
      <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-2 gap-y-1">
        <h2 className="text-sm leading-5 font-semibold">변경 전후 비교</h2>
        {pending && stale ? (
          <div role="group" aria-label="비교 기준" className="flex flex-wrap items-center gap-1">
            <Button
              type="button"
              size="xs"
              variant={basis === 'current' ? 'secondary' : 'ghost'}
              aria-pressed={basis === 'current'}
              onClick={() => setBasis('current')}
            >
              지금 내용과 비교
            </Button>
            <Button
              type="button"
              size="xs"
              variant={basis === 'base' ? 'secondary' : 'ghost'}
              aria-pressed={basis === 'base'}
              onClick={() => setBasis('base')}
            >
              제안을 낸 때와 비교
            </Button>
          </div>
        ) : (
          <span className="text-muted-foreground text-xs leading-4">
            {pending ? '지금 내용과 비교' : '제안을 낸 때와 비교'}
          </span>
        )}
      </div>
      {compareLink && (
        <Link
          to={row.entity === 'tc' ? '/tcs/$caseId' : '/tools/$toolId'}
          params={row.entity === 'tc' ? { caseId: compareLink.targetId } : { toolId: compareLink.targetId }}
          search={{ projectId: row.projectId, from: compareLink.from, to: compareLink.to }}
          className="text-link self-start text-sm leading-5 [overflow-wrap:anywhere] underline underline-offset-4"
        >
          제안을 낸 뒤 바뀐 내용 보기
        </Link>
      )}
      {comparison.kind === 'tc' ? (
        <DefinitionDiff
          kind="tc"
          before={comparison.before}
          after={comparison.after}
          tools={toolList.isError ? undefined : toolList.data}
          groupCategories
          deletedCategoryIds={new Set(categories.deleted.map((item) => item.id))}
        />
      ) : (
        <DefinitionDiff kind="tool" before={comparison.before} after={comparison.after} />
      )}
      <RenamedCategories categories={categories} />
    </SectionCard>
  )
}

function DecisionCard({
  row,
  decisionAllowed,
  checking,
  permission,
  deciding,
  stale,
  blankUsage,
  deletedCategories,
  categoryCheck,
  onRetryCategories,
  conflictPending,
  error,
  resultRef,
  permissionRef,
  errorRef,
  onApprove,
  onReject,
}: {
  row: Proposal
  decisionAllowed: boolean
  checking: boolean
  permission: boolean
  deciding: boolean
  stale: boolean
  blankUsage: boolean
  deletedCategories: CategoryState['deleted']
  /** 제안이 고른 분류를 아직 확인하지 못했으면 그 사정을 담는다. */
  categoryCheck: 'loading' | 'refreshing' | 'failed' | null
  onRetryCategories: () => void
  conflictPending: boolean
  error: string | null
  resultRef: RefObject<HTMLDivElement | null>
  permissionRef: RefObject<HTMLParagraphElement | null>
  errorRef: RefObject<HTMLParagraphElement | null>
  onApprove: () => void
  onReject: () => void
}) {
  const { offlineButton, writeBlocked } = useServerConnection()
  const state = row.state
  const rejectionReason = row.rejectionReason
  const longReason =
    !!rejectionReason && (Array.from(rejectionReason).length > 160 || rejectionReason.split('\n').length > 3)
  const categoryDeleted = deletedCategories.length > 0
  const decisionDisabled = !decisionAllowed || deciding || (checking && !writeBlocked)
  const categoriesUnconfirmed = categoryCheck !== null && (categoryCheck !== 'refreshing' || !writeBlocked)
  const approvalDisabled = decisionDisabled || stale || blankUsage || categoryDeleted || categoriesUnconfirmed
  const describedBy = [
    stale ? staleNoticeId : null,
    blankUsage ? blankUsageNoticeId : null,
    categoryDeleted ? deletedCategoryNoticeId : null,
    categoryCheck === 'loading' || categoryCheck === 'failed' ? categoryCheckNoticeId : null,
  ]
    .filter(Boolean)
    .join(' ')
  return (
    <SectionCard className="gap-3">
      <h2 className="text-sm leading-5 font-semibold">결정</h2>
      {state === 'pending' && !conflictPending && permission && (
        <>
          <p className="text-sm leading-5 [overflow-wrap:anywhere]">
            {row.operation === 'create'
              ? `승인하면 새 ${entityLabels[row.entity]} ‘${row.name}’${objectParticle(row.name)} 저장 버전 1로 등록합니다.`
              : `승인하면 ${row.targetKey ?? row.name}의 새 저장 버전으로 저장합니다.`}
          </p>
          {stale && (
            <p id={staleNoticeId} role="status" className="text-sm leading-5">
              기준 리비전이 바뀌었습니다. 현재 내용과 비교하세요.
            </p>
          )}
          {blankUsage && (
            <p id={blankUsageNoticeId} className="text-sm leading-5">
              사용법이 비어 있어 승인할 수 없습니다.
            </p>
          )}
          {categoryDeleted && (
            <p id={deletedCategoryNoticeId} role="status" className="text-sm leading-5 [overflow-wrap:anywhere]">
              삭제된 분류가 있어 승인할 수 없습니다.{' '}
              {deletedCategories.map((item) => categoryLabel(item.name)).join(', ')}
            </p>
          )}
          {categoryCheck === 'loading' && (
            <p id={categoryCheckNoticeId} role="status" className="text-sm leading-5">
              분류를 불러오는 중
            </p>
          )}
          {categoryCheck === 'failed' && (
            <div className="flex flex-wrap items-center gap-2">
              <p id={categoryCheckNoticeId} role="alert" className="text-sm leading-5">
                분류를 불러오지 못했습니다.
              </p>
              <Button variant="outline" type="button" onClick={onRetryCategories}>
                다시 시도
              </Button>
            </div>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="outline"
              type="button"
              id="proposal-reject-trigger"
              disabled={decisionDisabled}
              onClick={onReject}
              {...(!decisionDisabled ? offlineButton('outline') : undefined)}
            >
              거절
            </Button>
            <Button
              type="button"
              disabled={approvalDisabled && !deciding}
              aria-disabled={deciding || undefined}
              aria-describedby={describedBy === '' ? undefined : describedBy}
              className={lockedButtonClass}
              onClick={() => {
                if (!approvalDisabled) onApprove()
              }}
              {...(!approvalDisabled ? offlineButton() : undefined)}
            >
              승인
            </Button>
          </div>
        </>
      )}
      {state === 'pending' && !conflictPending && !permission && (
        <p ref={permissionRef} tabIndex={-1} className="text-sm leading-5 outline-none">
          이 제안을 결정할 권한이 없습니다.
        </p>
      )}
      {state !== 'pending' && (
        <>
          <div
            ref={resultRef}
            tabIndex={-1}
            className="flex min-w-0 flex-wrap items-center gap-2 text-sm leading-5 outline-none"
          >
            <Badge variant={stateBadgeVariants[state] ?? 'neutral'}>{stateLabels[state]}</Badge>
            {row.decidedByEmail && (
              <span className="min-w-0 [overflow-wrap:anywhere] break-words">· {row.decidedByEmail} ·</span>
            )}
            {row.decidedAt && (
              <time dateTime={row.decidedAt} title={formatDateTime(row.decidedAt)} className="whitespace-nowrap">
                {formatShortDateTime(row.decidedAt)}
              </time>
            )}
          </div>
          {state === 'approved' && row.applied && <RevisionLink proposal={row} applied={row.applied} />}
          {state === 'rejected' && rejectionReason && (
            <>
              <h3 className="text-sm leading-5 font-semibold">거절 사유</h3>
              <div className="min-w-0 text-sm leading-5 [overflow-wrap:anywhere] break-words whitespace-pre-wrap">
                {longReason ? (
                  <details>
                    <summary>거절 사유 보기</summary>
                    <p className="mt-2 [overflow-wrap:anywhere] break-words whitespace-pre-wrap">{rejectionReason}</p>
                  </details>
                ) : (
                  rejectionReason
                )}
              </div>
            </>
          )}
        </>
      )}
      {error && (
        <p
          ref={errorRef}
          role="alert"
          tabIndex={-1}
          className="text-sm leading-5 [overflow-wrap:anywhere] outline-none"
        >
          {error}
        </p>
      )}
    </SectionCard>
  )
}

function RejectDialog({
  active,
  proposalKey,
  pending,
  decidable,
  error,
  close,
  reject,
}: {
  active: boolean
  proposalKey: string
  pending: boolean
  decidable: boolean
  error: string | null
  close: () => void
  reject: (reason: string) => void
}) {
  const noticeId = useId()
  const { offlineButton, disconnected, writeBlocked, blockWrite } = useServerConnection(noticeId)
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
            <Dialog.Title className="text-base leading-5 font-semibold">
              제안 {proposalKey}
              {objectParticle(proposalKey)} 거절할까요?
            </Dialog.Title>
            <Dialog.Description className="text-muted-foreground">
              거절한 제안은 사유와 함께 남고 다시 승인할 수 없습니다.
            </Dialog.Description>
          </div>
          <ConnectionNotice id={noticeId} className="mx-4 mt-3" />
          <form
            onSubmit={(event) => {
              event.preventDefault()
              if (!blockWrite() && valid && !pending && decidable) reject(reason)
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
                readOnly={pending}
                onChange={(event) => setDraft(event.target.value)}
              />
              <p className="text-muted-foreground flex flex-wrap justify-between gap-x-2 text-xs">
                <span id="proposal-rejection-limit">1~1,000자</span>
                <span id="proposal-rejection-length">{length.toLocaleString('ko-KR')}/1,000</span>
              </p>
              {error && <p role="alert">{error}</p>}
            </div>
            <div className="bg-background border-border flex min-h-16 items-center justify-end gap-2 border-t px-4 py-3">
              <Dialog.Close asChild>
                <Button variant="outline" disabled={pending}>
                  취소
                </Button>
              </Dialog.Close>
              <Button
                type="submit"
                variant="destructive"
                disabled={!valid && !disconnected}
                aria-disabled={pending || (!decidable && !writeBlocked) || undefined}
                className={lockedButtonClass}
                {...(!pending ? offlineButton('destructive') : undefined)}
              >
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
  const { reloadSession } = useEnvironment()
  const options = proposalDetail(userId, proposalId)
  const proposal = useQuery(options)
  const { denied, blocked } = useAccessBlocked(options.queryKey, proposal)
  const [rejecting, setRejecting] = useState(false)
  const [conflictPending, setConflictPending] = useState(false)
  const [conflictError, setConflictError] = useState<string | null>(null)
  const [permissionLostAfterForbidden, setPermissionLostAfterForbidden] = useState(false)
  const [focusRequest, setFocusRequest] = useState<'result' | 'conflict' | null>(null)
  const attempt = useRef<{ body: string; key: string } | null>(null)
  const submitting = useRef(false)
  const resultRef = useRef<HTMLDivElement>(null)
  const permissionRef = useRef<HTMLParagraphElement>(null)
  const errorRef = useRef<HTMLParagraphElement>(null)
  const focusOrigin = useRef<Element | null>(null)
  const conflictDataAt = useRef(0)
  const emailScroll = useRef<{ element: HTMLElement; scrollTop: number; waitEmail: boolean } | null>(null)
  const decision = useMutation({
    mutationFn: (body: Decision) => {
      focusOrigin.current = document.activeElement
      if (tabUser() !== userId) throw new AccountError('FORBIDDEN', 0)
      const fingerprint = JSON.stringify(body)
      if (attempt.current?.body !== fingerprint) attempt.current = { body: fingerprint, key: crypto.randomUUID() }
      return decideProposal(proposalId, body, attempt.current.key)
    },
    retry: false,
    onSuccess: (data) => {
      setFocusRequest('result')
      setConflictPending(false)
      setConflictError(null)
      setPermissionLostAfterForbidden(false)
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
          // 승인하면 분류별 사용 수와 회차 선택지도 바뀐다.
          client.invalidateQueries({ queryKey: ['tc-categories', userId, projectId] }),
          client.invalidateQueries({ queryKey: ['round-options', userId, projectId] }),
          // 프로젝트 목록에는 TC 수가 있어 새 TC를 승인하면 바뀐다.
          ...(proposal.data.entity === 'tc' && data.state === 'approved'
            ? [client.invalidateQueries({ queryKey: projectList(userId).queryKey, exact: true })]
            : []),
        ]).catch(() => undefined)
      }
    },
    onError: async (error) => {
      if (
        !(error instanceof AccountError) ||
        ![
          'ALREADY_DECIDED',
          'STALE_REVISION',
          'REQUEST_CHANGED',
          'FORBIDDEN',
          'PASSWORD_CHANGE_REQUIRED',
          'NOT_FOUND',
          'CATEGORY_DELETED',
        ].includes(error.code)
      ) {
        return
      }
      const session = await confirmSession(error, userId, reloadSession)
      if (session.state === 'left' || tabUser() !== userId) return
      if (session.state === 'failed') {
        setConflictError(proposalError(session.error))
        return
      }
      // 기준 리비전 충돌은 분류 삭제보다 먼저 보고되므로 그때도 분류를 다시 읽는다.
      if (error.code === 'CATEGORY_DELETED' || error.code === 'STALE_REVISION')
        void client.invalidateQueries({ queryKey: ['tc-categories', userId] })
      if (error.code === 'ALREADY_DECIDED') {
        conflictDataAt.current = client.getQueryState(options.queryKey)?.dataUpdatedAt ?? 0
        setConflictError(proposalError(error))
        setPermissionLostAfterForbidden(false)
        setRejecting(false)
        setConflictPending(true)
        setFocusRequest('conflict')
      }
      await client.invalidateQueries({ queryKey: options.queryKey })
      const queryState = client.getQueryState(options.queryKey)
      const refreshed = client.getQueryData<Proposal>(options.queryKey)
      if (error.code === 'ALREADY_DECIDED') {
        if (queryState?.status === 'success') setConflictPending(false)
        if (refreshed?.state !== 'pending') setFocusRequest('result')
        return
      }
      if (error.code === 'FORBIDDEN' && refreshed?.state === 'pending' && !refreshed.canDecide) {
        setPermissionLostAfterForbidden(true)
      }
      if (refreshed && refreshed.state !== 'pending') setRejecting(false)
    },
    onSettled: () => {
      submitting.current = false
    },
  })
  const row = blocked ? undefined : proposal.data
  const state = row?.state
  const conflictDecided = conflictPending && state === 'pending'
  const permission = !!row?.canDecide && state === 'pending'
  const decisionAllowed = permission && !conflictDecided && !proposal.isError && tabUser() === userId
  const canDecide = decisionAllowed && !proposal.isFetching
  const stale = row?.operation === 'update' && row.current?.revision !== row.baseRevision
  const blankUsage = row ? hasBlankToolUsage(row) : false
  const categoryList = useTcCategories(userId, row?.projectId ?? '', row?.entity === 'tc')
  const categories = categoryState(row, categoryList.data)
  // 제안이 고른 분류는 지금 목록에서 확인한 뒤에만 승인한다.
  const categoryCheck =
    !categories.submitted.length || (categoryList.isSuccess && !categoryList.isFetching)
      ? null
      : categoryList.isError
        ? 'failed'
        : categoryList.data
          ? 'refreshing'
          : 'loading'
  const decisionError = decision.isError ? proposalError(decision.error) : null
  const error = conflictError ?? decisionError
  const forbiddenError =
    decision.isError && decision.error instanceof AccountError && decision.error.code === 'FORBIDDEN'
  const refreshFailed =
    proposal.isError && !denied && !blocked && (decision.isSuccess || (row !== undefined && row.state !== 'pending'))
  const closeRejectForPermission =
    rejecting && state === 'pending' && !!row && !row.canDecide && !decision.isPending && !proposal.isFetching
  const showRejectDialog = rejecting && state === 'pending' && !conflictDecided && !closeRejectForPermission
  const resetDecision = decision.reset

  useEffect(() => {
    if (!conflictPending || !proposal.isSuccess || proposal.isFetching) return
    if (proposal.dataUpdatedAt > conflictDataAt.current) setConflictPending(false)
  }, [conflictPending, proposal.isSuccess, proposal.isFetching, proposal.dataUpdatedAt])

  useEffect(() => {
    if (!permissionLostAfterForbidden || !forbiddenError) return
    if (row?.state !== 'pending' || !row.canDecide) return
    resetDecision()
  }, [permissionLostAfterForbidden, forbiddenError, row?.state, row?.canDecide, resetDecision])

  useEffect(() => {
    if (!closeRejectForPermission) return
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setRejecting(false)
  }, [closeRejectForPermission])

  useEffect(() => {
    if (!closeRejectForPermission) return
    const target = permissionRef.current
    if (!target) return
    target.focus({ preventScroll: true })
    revealInMain(target)
  }, [closeRejectForPermission])

  useEffect(() => {
    if (!focusRequest) return
    // 그사이 새로 들어온 요청은 지우지 않는다.
    const done = () => setFocusRequest((current) => (current === focusRequest ? null : current))
    if (focusRequest === 'result') {
      if (!row || row.state === 'pending') return
      const target = resultRef.current
      if (!target) return
      if (focusMoved(focusOrigin.current)) {
        done()
        return
      }
      done()
      target.focus({ preventScroll: true })
      revealInMain(target)
      focusOrigin.current = target
      emailScroll.current = {
        element: target,
        scrollTop: scrollTopOf(target),
        waitEmail: !row.decidedByEmail,
      }
      return
    }
    const target = errorRef.current
    if (!target) return
    if (document.activeElement === target) {
      focusOrigin.current = target
      done()
      return
    }
    if (focusMoved(focusOrigin.current)) {
      done()
      return
    }
    done()
    target.focus({ preventScroll: true })
    revealInMain(target)
    focusOrigin.current = target
  }, [focusRequest, row, error])

  useEffect(() => {
    const armed = emailScroll.current
    if (!armed || !armed.waitEmail || !row?.decidedByEmail) return
    const target = resultRef.current
    if (!target || target !== armed.element || document.activeElement !== target) {
      emailScroll.current = null
      return
    }
    if (scrollTopOf(target) !== armed.scrollTop) {
      emailScroll.current = null
      return
    }
    emailScroll.current = null
    revealInMain(target)
  }, [row?.decidedByEmail])

  const missing =
    proposal.error instanceof AccountError &&
    (proposal.error.code === 'NOT_FOUND' || (proposal.error.status === 422 && proposal.data === undefined))
  return (
    <section className="stack flex-1">
      <div className="flex h-8 min-w-0 items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2">
          <h1 tabIndex={-1} className="min-w-0 truncate">
            {row ? `제안 ${row.proposalKey}` : '제안'}
          </h1>
          {row && state && !conflictDecided && <StateBadge state={state} />}
        </div>
        <Button variant="ghost" size="icon" asChild className="shrink-0">
          <Link
            to="/proposals"
            search={{ ...back, project: row?.projectId ?? back.project }}
            aria-label="닫기 · 제안 목록으로 돌아가기"
          >
            <X aria-hidden="true" />
          </Link>
        </Button>
      </div>
      {(proposal.isPending || (blocked && proposal.isSuccess)) && <p role="status">제안을 불러오는 중</p>}
      {proposal.isError &&
        !refreshFailed &&
        (missing ? (
          <EmptyNotice icon={Inbox} title={proposalNotFound} role="alert" bordered={false} />
        ) : denied || blocked || row ? (
          <p role="alert">{proposalError(proposal.error)}</p>
        ) : (
          <RetryError
            message={proposalError(proposal.error)}
            busy={proposal.isFetching}
            onRetry={() => void proposal.refetch({ cancelRefetch: false })}
            restoreFocusWithin="section"
          />
        ))}
      {row && state && (
        <>
          <div className="grid min-w-0 gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
            <div className="flex min-w-0 flex-col gap-4">
              <TargetCard row={row} />
              <ReasonCard reason={row.reason} />
              {row.operation === 'create' ? (
                row.entity === 'tc' ? (
                  <CaseCreationCard row={row} userId={userId} categories={categories} />
                ) : (
                  <ToolCreationCard row={row} />
                )
              ) : (
                <CompareCard row={row} userId={userId} categories={categories} />
              )}
            </div>
            <div className="flex min-w-0 flex-col gap-4">
              <DecisionCard
                row={row}
                decisionAllowed={decisionAllowed}
                checking={proposal.isFetching}
                permission={permission}
                deciding={decision.isPending}
                stale={stale}
                blankUsage={blankUsage}
                deletedCategories={categories.deleted}
                categoryCheck={categoryCheck}
                onRetryCategories={() => void categoryList.refetch()}
                conflictPending={conflictDecided}
                error={showRejectDialog ? null : error}
                resultRef={resultRef}
                permissionRef={permissionRef}
                errorRef={errorRef}
                onApprove={() => {
                  if (submitting.current) return
                  submitting.current = true
                  setPermissionLostAfterForbidden(false)
                  setConflictError(null)
                  decision.mutate({ decision: 'approve' })
                }}
                onReject={() => {
                  setPermissionLostAfterForbidden(false)
                  setConflictError(null)
                  decision.reset()
                  setRejecting(true)
                }}
              />
            </div>
          </div>
          {showRejectDialog && (
            <RejectDialog
              active={showRejectDialog}
              proposalKey={row.proposalKey}
              pending={decision.isPending}
              decidable={canDecide}
              error={error}
              close={() => setRejecting(false)}
              reject={(reason) => {
                if (canDecide && !submitting.current && !decision.isPending) {
                  submitting.current = true
                  setPermissionLostAfterForbidden(false)
                  setConflictError(null)
                  decision.mutate({ decision: 'reject', reason })
                }
              }}
            />
          )}
        </>
      )}
    </section>
  )
}
