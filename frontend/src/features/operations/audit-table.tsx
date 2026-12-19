import { Copy } from 'lucide-react'

import type { AuditItem } from '@/api/schema.gen'
import { Badge } from '@/ui/badge'
import { Button } from '@/ui/button'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

import {
  auditEventLabels,
  auditOutcomeLabels,
  auditReason,
  auditSourceLabels,
  auditSubjectLabels,
  formatAuditTime,
  fullAuditTime,
} from './audit-labels'

type CopyId = (id: string) => void

const bodyCell = 'h-auto px-3 py-2 align-top text-sm leading-5 font-normal break-words whitespace-normal'

function shortId(id: string) {
  return `${id.slice(0, 8)}…`
}

function IdLine({ label, value, copy }: { label: string; value: string | null; copy: CopyId }) {
  if (!value) return <>—</>
  return (
    <span className="flex max-w-full min-w-0 items-center gap-0.5">
      <span title={value} className="text-sm leading-5 whitespace-nowrap">
        {shortId(value)}
      </span>
      <Button
        variant="ghost"
        size="icon-sm"
        type="button"
        className="size-7 shrink-0"
        title="전체 ID 복사"
        aria-label={`${label} 복사 ${value}`}
        onClick={() => copy(value)}
      >
        <Copy aria-hidden="true" className="size-4" />
      </Button>
    </span>
  )
}

function roleBadge(role: AuditItem['actorRole']) {
  if (role === 'admin') return '관리자'
  if (role === 'user') return '사용자'
  return null
}

function TimeCell({ row, reference }: { row: AuditItem; reference: Date }) {
  const [date = '', time = ''] = formatAuditTime(row.at, reference).split(' ')
  const withYear = date.length > 5
  return (
    <time dateTime={row.at} title={fullAuditTime(row.at)} className="block whitespace-nowrap tabular-nums">
      {withYear ? (
        <>
          <span className="block whitespace-nowrap">{date}</span>{' '}
          <span className="block whitespace-nowrap">{time}</span>
        </>
      ) : (
        `${date} ${time}`
      )}
    </time>
  )
}

function EventCell({ row }: { row: AuditItem }) {
  return (
    <div className="flex min-w-0 flex-col">
      <span className="max-w-full break-words break-keep">{auditEventLabels[row.event]}</span>
      <span className="max-w-full break-words break-keep">{auditSourceLabels[row.source]}</span>
    </div>
  )
}

function ActorCell({ row, users, copy }: { row: AuditItem; users: Map<string, string>; copy: CopyId }) {
  if (!row.actorId) return <>—</>
  const email = users.get(row.actorId)
  const badge = roleBadge(row.actorRole)
  return (
    <div className="flex min-w-0 flex-col items-start gap-0.5">
      {badge && <Badge variant="outline">{badge}</Badge>}
      {email && <span className="max-w-full break-words break-keep">{email}</span>}
      <IdLine label="행위자 ID" value={row.actorId} copy={copy} />
    </div>
  )
}

function SubjectCell({ row, users, copy }: { row: AuditItem; users: Map<string, string>; copy: CopyId }) {
  if (row.subjectType === 'user') {
    const email = row.subjectId ? users.get(row.subjectId) : undefined
    if (!email && !row.subjectId) return <>—</>
    return (
      <div className="flex min-w-0 flex-col items-start gap-0.5">
        {email && <span className="max-w-full break-words break-keep">{email}</span>}
        <IdLine label="대상 ID" value={row.subjectId} copy={copy} />
      </div>
    )
  }
  if (row.subjectType === 'project') {
    if (!row.projectName && !row.subjectId) return <>—</>
    return (
      <div className="flex min-w-0 flex-col items-start gap-0.5">
        {row.projectName && <span className="max-w-full break-words break-keep">{row.projectName}</span>}
        <IdLine label="대상 ID" value={row.subjectId} copy={copy} />
      </div>
    )
  }
  return (
    <div className="flex min-w-0 flex-col items-start gap-0.5">
      <span className="max-w-full break-words break-keep">{auditSubjectLabels[row.subjectType]}</span>
      <IdLine label="대상 ID" value={row.subjectId} copy={copy} />
    </div>
  )
}

function ProjectCell({ row, copy }: { row: AuditItem; copy: CopyId }) {
  if (!row.projectId && !row.projectName) return <>—</>
  return (
    <div className="flex min-w-0 flex-col items-start gap-0.5">
      {row.projectName && <span className="max-w-full break-words break-keep">{row.projectName}</span>}
      <IdLine label="프로젝트 ID" value={row.projectId} copy={copy} />
    </div>
  )
}

function OutcomeCell({ row }: { row: AuditItem }) {
  const reason = auditReason(row.reasonCode)
  return (
    <div className="flex min-w-0 flex-col items-start">
      <span className="max-w-full break-words break-keep">{auditOutcomeLabels[row.outcome]}</span>
      {reason && <span className="max-w-full break-words break-keep">{reason}</span>}
    </div>
  )
}

export function AuditTable({
  items,
  reference,
  users,
  copy,
}: {
  items: AuditItem[]
  reference: Date
  users: Map<string, string>
  copy: CopyId
}) {
  return (
    <>
      <div className="hidden rounded-[14px] bg-white shadow-[inset_0_0_0_1px_var(--border)] min-[641px]:block">
        <Table aria-label="감사 기록" className="w-full min-w-[968px] table-fixed text-left">
          <colgroup>
            <col className="w-[98px]" />
            <col className="w-[190px]" />
            <col className="w-[130px]" />
            <col className="w-[154px]" />
            <col className="w-[129px]" />
            <col className="w-[134px]" />
            <col className="w-[133px]" />
          </colgroup>
          <TableHeader>
            <TableRow>
              <TableHead scope="col" className="px-3 py-2 leading-5">
                시각
              </TableHead>
              <TableHead scope="col" className="px-3 py-2 leading-5">
                이벤트
              </TableHead>
              <TableHead scope="col" className="px-3 py-2 leading-5">
                행위자
              </TableHead>
              <TableHead scope="col" className="px-3 py-2 leading-5">
                대상
              </TableHead>
              <TableHead scope="col" className="px-3 py-2 leading-5">
                프로젝트
              </TableHead>
              <TableHead scope="col" className="px-3 py-2 leading-5">
                결과
              </TableHead>
              <TableHead scope="col" className="px-3 py-2 leading-5">
                요청 ID
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody className="[&_tr:last-child]:shadow-none">
            {items.map((row) => (
              <TableRow key={row.id} className="border-b-0 shadow-[inset_0_-1px_0_var(--border)]">
                <TableCell className={bodyCell}>
                  <TimeCell row={row} reference={reference} />
                </TableCell>
                <TableHead scope="row" className={bodyCell}>
                  <EventCell row={row} />
                </TableHead>
                <TableCell className={bodyCell}>
                  <ActorCell row={row} users={users} copy={copy} />
                </TableCell>
                <TableCell className={bodyCell}>
                  <SubjectCell row={row} users={users} copy={copy} />
                </TableCell>
                <TableCell className={bodyCell}>
                  <ProjectCell row={row} copy={copy} />
                </TableCell>
                <TableCell className={bodyCell}>
                  <OutcomeCell row={row} />
                </TableCell>
                <TableCell className={bodyCell}>
                  <IdLine label="요청 ID" value={row.requestId} copy={copy} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <ul aria-label="감사 기록" className="grid gap-3 min-[641px]:hidden">
        {items.map((row) => (
          <li key={row.id} className="border-border min-w-0 rounded-[14px] border bg-white p-3">
            <dl className="grid grid-cols-[auto_minmax(0,1fr)] items-start gap-x-3 gap-y-2 text-sm leading-5">
              <dt>시각</dt>
              <dd className="min-w-0">
                <TimeCell row={row} reference={reference} />
              </dd>
              <dt>이벤트</dt>
              <dd className="min-w-0">
                <EventCell row={row} />
              </dd>
              <dt>행위자</dt>
              <dd className="min-w-0">
                <ActorCell row={row} users={users} copy={copy} />
              </dd>
              <dt>대상</dt>
              <dd className="min-w-0">
                <SubjectCell row={row} users={users} copy={copy} />
              </dd>
              <dt>프로젝트</dt>
              <dd className="min-w-0">
                <ProjectCell row={row} copy={copy} />
              </dd>
              <dt>결과</dt>
              <dd className="min-w-0">
                <OutcomeCell row={row} />
              </dd>
              <dt>요청 ID</dt>
              <dd className="min-w-0">
                <IdLine label="요청 ID" value={row.requestId} copy={copy} />
              </dd>
            </dl>
          </li>
        ))}
      </ul>
    </>
  )
}
