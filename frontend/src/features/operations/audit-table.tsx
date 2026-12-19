import type { AuditItem } from '@/api/schema.gen'
import { Button } from '@/ui/button'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

import {
  auditEventLabels,
  auditOutcomeLabels,
  auditReason,
  auditSourceLabels,
  formatAuditTime,
  fullAuditTime,
} from './audit-labels'

type CopyId = (id: string) => void

function Id({ label, value, copy }: { label: string; value: string | null; copy: CopyId }) {
  if (!value) return '—'
  return (
    <Button
      variant="ghost"
      type="button"
      className="h-5 border-0 bg-transparent px-1 py-0.5 font-mono text-xs"
      title={value}
      aria-label={`${label} 복사 ${value}`}
      onClick={() => copy(value)}
    >
      {value.slice(0, 8)}…
    </Button>
  )
}

function Outcome({ row }: { row: AuditItem }) {
  const reason = auditReason(row.reasonCode)
  return (
    <>
      <span className="font-medium">{auditOutcomeLabels[row.outcome]}</span>
      {reason && <span className="muted block text-xs">{reason}</span>}
    </>
  )
}

export function AuditTable({ items, reference, copy }: { items: AuditItem[]; reference: Date; copy: CopyId }) {
  return (
    <>
      <div className="hidden overflow-x-auto rounded-[10px] border border-zinc-200 bg-white min-[641px]:block">
        <Table aria-label="감사 기록" className="w-full min-w-[700px] table-fixed text-left">
          <TableHeader>
            <TableRow>
              <TableHead scope="col" className="w-36">
                시각
              </TableHead>
              <TableHead scope="col" className="w-40">
                이벤트
              </TableHead>
              <TableHead scope="col" className="w-24">
                출처
              </TableHead>
              <TableHead scope="col" className="w-32">
                결과
              </TableHead>
              <TableHead scope="col" className="w-24">
                행위자
              </TableHead>
              <TableHead scope="col" className="w-24">
                대상
              </TableHead>
              <TableHead scope="col" className="w-24">
                프로젝트
              </TableHead>
              <TableHead scope="col" className="w-24">
                요청 ID
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((row) => (
              <TableRow key={row.id}>
                <TableCell className="whitespace-nowrap">
                  <time dateTime={row.at} title={fullAuditTime(row.at)}>
                    {formatAuditTime(row.at, reference)}
                  </time>
                </TableCell>
                <TableHead scope="row" className="break-words whitespace-normal">
                  {auditEventLabels[row.event]}
                </TableHead>
                <TableCell className="break-words whitespace-normal">{auditSourceLabels[row.source]}</TableCell>
                <TableCell className="break-words whitespace-normal">
                  <Outcome row={row} />
                </TableCell>
                <TableCell className="break-words whitespace-normal">
                  <Id label="행위자 ID" value={row.actorId} copy={copy} />
                </TableCell>
                <TableCell className="break-words whitespace-normal">
                  <Id label="대상 ID" value={row.subjectId} copy={copy} />
                </TableCell>
                <TableCell className="break-words whitespace-normal">
                  <Id label="프로젝트 ID" value={row.projectId} copy={copy} />
                </TableCell>
                <TableCell className="break-words whitespace-normal">
                  <Id label="요청 ID" value={row.requestId} copy={copy} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <ul aria-label="감사 기록" className="grid gap-3 min-[641px]:hidden">
        {items.map((row) => (
          <li key={row.id} className="rounded-[10px] border border-zinc-200 bg-white p-3">
            <p className="font-semibold">{auditEventLabels[row.event]}</p>
            <p className="muted mt-1">
              <time dateTime={row.at} title={fullAuditTime(row.at)}>
                {formatAuditTime(row.at, reference)}
              </time>{' '}
              · {auditSourceLabels[row.source]}
            </p>
            <div className="mt-1">
              <Outcome row={row} />
            </div>
            <dl className="mt-2 grid grid-cols-[auto_1fr] items-center gap-x-2">
              <dt>행위자</dt>
              <dd>
                <Id label="행위자 ID" value={row.actorId} copy={copy} />
              </dd>
              <dt>대상</dt>
              <dd>
                <Id label="대상 ID" value={row.subjectId} copy={copy} />
              </dd>
              <dt>프로젝트</dt>
              <dd>
                <Id label="프로젝트 ID" value={row.projectId} copy={copy} />
              </dd>
              <dt>요청 ID</dt>
              <dd>
                <Id label="요청 ID" value={row.requestId} copy={copy} />
              </dd>
            </dl>
          </li>
        ))}
      </ul>
    </>
  )
}
