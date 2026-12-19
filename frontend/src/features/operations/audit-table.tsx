import type { AuditItem } from '@/api/schema.gen'
import { Button } from '@/ui/button'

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
        <table aria-label="감사 기록" className="w-full min-w-[700px] table-fixed text-left">
          <thead className="bg-zinc-100">
            <tr>
              <th scope="col" className="w-36 px-3 py-2">
                시각
              </th>
              <th scope="col" className="w-40 px-3 py-2">
                이벤트
              </th>
              <th scope="col" className="w-24 px-3 py-2">
                출처
              </th>
              <th scope="col" className="w-32 px-3 py-2">
                결과
              </th>
              <th scope="col" className="w-24 px-3 py-2">
                행위자
              </th>
              <th scope="col" className="w-24 px-3 py-2">
                대상
              </th>
              <th scope="col" className="w-24 px-3 py-2">
                프로젝트
              </th>
              <th scope="col" className="w-24 px-3 py-2">
                요청 ID
              </th>
            </tr>
          </thead>
          <tbody>
            {items.map((row) => (
              <tr key={row.id} className="border-t border-zinc-200">
                <td className="px-3 py-2 whitespace-nowrap">
                  <time dateTime={row.at} title={fullAuditTime(row.at)}>
                    {formatAuditTime(row.at, reference)}
                  </time>
                </td>
                <th scope="row" className="px-3 py-2 font-medium">
                  {auditEventLabels[row.event]}
                </th>
                <td className="px-3 py-2">{auditSourceLabels[row.source]}</td>
                <td className="px-3 py-2">
                  <Outcome row={row} />
                </td>
                <td className="px-3 py-2">
                  <Id label="행위자 ID" value={row.actorId} copy={copy} />
                </td>
                <td className="px-3 py-2">
                  <Id label="대상 ID" value={row.subjectId} copy={copy} />
                </td>
                <td className="px-3 py-2">
                  <Id label="프로젝트 ID" value={row.projectId} copy={copy} />
                </td>
                <td className="px-3 py-2">
                  <Id label="요청 ID" value={row.requestId} copy={copy} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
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
