// 실행 확인 창과 만들고 실행 창, 선택 도구줄이 함께 쓰는 조각이다.
import type { EnvironmentLink } from '@/domain/environment'
import { EnvironmentLinkView } from '@/domain/environment-link'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

/** 사유 한 문장과 있으면 그 해결 링크다. */
export function Reason({ text, link }: { text: string; link: EnvironmentLink | null }) {
  return (
    <>
      {text}
      {link && (
        <>
          {' '}
          <EnvironmentLinkView link={link} />
        </>
      )}
    </>
  )
}

export interface ImpactRow {
  id: string
  name: string
  action: string
  excluded: boolean
}

export function ImpactTable({ rows }: { rows: ImpactRow[] }) {
  return (
    <div className="max-h-[30dvh] min-w-0 shrink-0 overflow-auto">
      <Table flush className="table-fixed">
        <caption className="sr-only">영향받는 TC</caption>
        <TableHeader>
          <TableRow>
            <TableHead>TC</TableHead>
            <TableHead className="w-2/5">동작</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => (
            <TableRow key={row.id} className={row.excluded ? 'text-muted-foreground' : undefined}>
              <TableCell className="whitespace-normal">{row.name}</TableCell>
              <TableCell className="whitespace-normal">{row.action}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}
