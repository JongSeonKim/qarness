import type { EnvironmentView } from '@/api/schema.gen'
import type { EnvironmentLink } from '@/domain/environment'
import { EnvironmentLinkView } from '@/domain/environment-link'
import { Button } from '@/ui/button'
import { ClockTime } from '@/ui/clock-time'
import { SelectItem } from '@/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

import { builtinValue, profileSummary, runProfiles, usable } from './run-rules'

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

export function EndedBy({
  actor,
  at,
  reason,
  action,
}: {
  actor?: string | null
  at?: string | null
  reason?: string | null
  action?: string
}) {
  return (
    <>
      {(actor != null || at != null || action) && (
        <p>
          {actor}
          {actor != null && at != null && ' · '}
          {at && <ClockTime value={at} />}
          {action && (
            <>
              {at ? '에 ' : actor ? ' · ' : ''}
              {action}
            </>
          )}
        </p>
      )}
      {reason?.trim() && <p>사유: {reason}</p>}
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

export function ProfileOptions({ view, selected }: { view: EnvironmentView; selected: string }) {
  return runProfiles(view).map((profile) => {
    const value = profile.kind === 'tc_default' ? builtinValue : profile.profileId
    const open = usable(profile)
    return (
      <SelectItem key={value} value={value} disabled={!open && value !== selected}>
        {profileSummary(profile)}
        {!open && ' · 사용할 수 없음'}
      </SelectItem>
    )
  })
}

export function LoadFailed({ id, retry }: { id: string; retry: () => void }) {
  return (
    <p role="alert" id={id}>
      최신 정보를 불러오지 못했습니다.{' '}
      <Button type="button" variant="outline" onClick={retry}>
        다시 시도
      </Button>
    </p>
  )
}
