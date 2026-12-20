import { Link } from '@tanstack/react-router'
import { useId } from 'react'

import type { ProjectView, ProposalSummary } from '@/api/schema.gen'
import { Badge } from '@/ui/badge'
import { formatDateTime, formatShortDateTime } from '@/ui/date-time'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

import {
  entityLabels,
  proposalTargetId,
  proposalTargetKey,
  proposalTargetText,
  submitterLabels,
} from './proposal-labels'
import type { ProposalSearch } from './proposal-search'

interface PendingCard {
  key: string
  items: ProposalSummary[]
}

function pendingCardTitle(items: ProposalSummary[]) {
  const first = items[0]!
  const names = new Set(items.map((item) => item.name))
  if (names.size > 1) {
    const key = items.map((item) => item.targetKey ?? item.applied?.key ?? null).find((value) => value)
    return `${entityLabels[first.entity]} · ${key ?? proposalTargetKey(first)}`
  }
  return proposalTargetText(first)
}

function groupPending(items: ProposalSummary[]) {
  const cards: PendingCard[] = []
  const updates = new Map<string, PendingCard>()
  for (const item of items) {
    if (item.operation === 'create') {
      cards.push({
        key: item.proposalId,
        items: [item],
      })
      continue
    }
    const key = `${item.entity}:${item.targetId ?? item.proposalId}`
    const existing = updates.get(key)
    if (existing) {
      existing.items.push(item)
      continue
    }
    const card = { key, items: [item] }
    updates.set(key, card)
    cards.push(card)
  }
  return cards
}

function SubmittedTime({ value }: { value: string }) {
  const label = formatShortDateTime(value)
  if (new Date(value).getFullYear() === new Date().getFullYear()) {
    return (
      <time dateTime={value} title={formatDateTime(value)} className="whitespace-nowrap">
        {label}
      </time>
    )
  }
  const cut = label.lastIndexOf(' ')
  return (
    <time dateTime={value} title={formatDateTime(value)} className="whitespace-nowrap">
      {label.slice(0, cut)} <br />
      {label.slice(cut + 1)}
    </time>
  )
}

function PendingCardView({
  card,
  project,
  search,
}: {
  card: PendingCard
  project: ProjectView
  search: ProposalSearch
}) {
  const titleId = useId()
  const first = card.items[0]!
  const title = pendingCardTitle(card.items)
  const targetId = proposalTargetId(first)
  return (
    <article className="bg-card min-w-0 overflow-hidden rounded-[14px] border">
      <div className="flex items-center justify-between gap-2 px-3 py-3">
        <h2
          id={titleId}
          className={`min-w-0 text-sm leading-5 [overflow-wrap:anywhere] break-words break-keep ${targetId ? 'font-normal' : 'font-medium'}`}
        >
          {targetId ? (
            first.entity === 'tc' ? (
              <Link
                to="/tcs/$caseId"
                params={{ caseId: targetId }}
                search={{ projectId: project.id }}
                className="underline"
              >
                {title}
              </Link>
            ) : (
              <Link
                to="/tools/$toolId"
                params={{ toolId: targetId }}
                search={{ projectId: project.id }}
                className="underline"
              >
                {title}
              </Link>
            )
          ) : (
            title
          )}
        </h2>
        <span className="muted shrink-0 text-xs leading-4 whitespace-nowrap">대기 {card.items.length}</span>
      </div>
      <Table aria-labelledby={titleId} className="min-w-[600px] table-fixed">
        <colgroup>
          <col />
          <col className="w-[112px]" />
          <col className="w-[128px]" />
          <col className="w-[96px]" />
        </colgroup>
        <TableHeader>
          <TableRow>
            <TableHead scope="col" className="pl-3">
              제안
            </TableHead>
            <TableHead scope="col">제출</TableHead>
            <TableHead scope="col">기준 저장 버전</TableHead>
            <TableHead scope="col" className="pr-3">
              제출 시각
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {card.items.map((item) => (
            <TableRow key={item.proposalId} className="h-14">
              <TableCell className="py-1.5 pr-2 pl-3 whitespace-normal">
                <div className="flex min-w-0 flex-col">
                  <Link
                    to="/proposals/$proposalId"
                    params={{ proposalId: item.proposalId }}
                    search={{ ...search, project: project.id }}
                    className="self-start text-sm leading-5 font-normal underline"
                  >
                    {item.proposalKey}
                  </Link>
                  <p className="line-clamp-2 break-words">{item.reason}</p>
                </div>
              </TableCell>
              <TableCell className="px-2 py-1.5">
                <Badge variant="outline">{submitterLabels[item.submitterKind]}</Badge>
              </TableCell>
              <TableCell className="px-2 py-1.5">
                {item.baseRevision === null ? '새로 만듦' : `rev.${item.baseRevision}`}
              </TableCell>
              <TableCell className="py-1.5 pr-3">
                <SubmittedTime value={item.submittedAt} />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </article>
  )
}

export function PendingProposalList({
  items,
  project,
  search,
}: {
  items: ProposalSummary[]
  project: ProjectView
  search: ProposalSearch
}) {
  const cards = groupPending(items)
  return (
    <div className="stack min-w-0">
      {cards.map((card) => (
        <PendingCardView key={card.key} card={card} project={project} search={search} />
      ))}
    </div>
  )
}
