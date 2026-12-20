import { Link } from '@tanstack/react-router'

import type { ProjectView, ProposalSummary } from '@/api/schema.gen'
import { Badge } from '@/ui/badge'
import { formatDateTime, formatShortDateTime } from '@/ui/date-time'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

import {
  proposalTargetId,
  proposalTargetText,
  stateBadgeVariants,
  stateLabels,
  submitterLabels,
} from './proposal-labels'
import type { ProposalSearch } from './proposal-search'

export function DecidedProposalList({
  items,
  project,
  search,
}: {
  items: ProposalSummary[]
  project: ProjectView
  search: ProposalSearch
}) {
  return (
    <div className="bg-card min-w-0 overflow-hidden rounded-[14px] border">
      <Table aria-label="결정 완료한 제안" className="min-w-[600px] table-fixed">
        <colgroup>
          <col className="w-[152px]" />
          <col />
          <col className="w-[248px]" />
          <col className="w-[112px]" />
        </colgroup>
        <TableHeader>
          <TableRow>
            <TableHead scope="col">제안</TableHead>
            <TableHead scope="col">대상</TableHead>
            <TableHead scope="col">결과</TableHead>
            <TableHead scope="col">제출</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {items.map((item) => (
            <TableRow key={item.proposalId} className="h-10">
              <TableCell>
                <Link
                  to="/proposals/$proposalId"
                  params={{ proposalId: item.proposalId }}
                  search={{ ...search, project: project.id }}
                  className="text-sm leading-5 font-normal underline"
                >
                  {item.proposalKey}
                </Link>
              </TableCell>
              <TableCell className="[overflow-wrap:anywhere] break-words whitespace-normal">
                <DecidedTarget item={item} projectId={project.id} />
              </TableCell>
              <TableCell className="whitespace-normal">
                <div className="flex items-start gap-1">
                  <Badge variant={stateBadgeVariants[item.state] ?? 'neutral'}>{stateLabels[item.state]}</Badge>
                  {(item.decidedByEmail ?? item.decidedAt) && (
                    <span className="min-w-0 flex-1 text-sm leading-5 break-words break-keep">
                      {item.decidedByEmail}
                      {item.decidedByEmail && item.decidedAt && ' · '}
                      {item.decidedAt && (
                        <time
                          dateTime={item.decidedAt}
                          title={formatDateTime(item.decidedAt)}
                          className="whitespace-nowrap"
                        >
                          {formatShortDateTime(item.decidedAt)}
                        </time>
                      )}
                    </span>
                  )}
                </div>
              </TableCell>
              <TableCell>
                <Badge variant="outline">{submitterLabels[item.submitterKind]}</Badge>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}

function DecidedTarget({ item, projectId }: { item: ProposalSummary; projectId: string }) {
  const targetId = proposalTargetId(item)
  const text = proposalTargetText(item)
  if (!targetId) return text
  const className = 'text-sm leading-5 underline'
  if (item.entity === 'tc') {
    return (
      <Link to="/tcs/$caseId" params={{ caseId: targetId }} search={{ projectId }} className={className}>
        {text}
      </Link>
    )
  }
  return (
    <Link to="/tools/$toolId" params={{ toolId: targetId }} search={{ projectId }} className={className}>
      {text}
    </Link>
  )
}
