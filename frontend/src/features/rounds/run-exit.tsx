import type { ReactNode } from 'react'

import type { Cleanup, RunDetail } from '@/api/schema.gen'
import { helpLink } from '@/domain/environment'
import { Alert, AlertTitle } from '@/ui/alert'
import { ClockTime } from '@/ui/clock-time'

import { checkBeforeRerun, type ExitNotice } from './attempt-rules'
import { EndedBy, Reason } from './run-parts'
import { restartToEnd } from './run-rules'

export const cleanupWhyId = 'run-cleanup-why'

export function PcLastContact({ since, pc }: { since: string | null; pc: string }) {
  return (
    <>
      {since && (
        <>
          <ClockTime value={since} /> 이후로{' '}
        </>
      )}
      {pc}의 상태를 확인하지 못했습니다.{' '}
    </>
  )
}

export function ExitBox({
  notice,
  deniedReason,
  action,
}: {
  notice: ExitNotice
  deniedReason: string | null
  action: ReactNode
}) {
  return (
    <Alert variant="warning" className="gap-2">
      <AlertTitle>{notice.title}</AlertTitle>
      <p>
        {notice.lastContact && <PcLastContact {...notice.lastContact} />}
        <Reason text={notice.text} link={helpLink('exit-unconfirmed')} />
      </p>
      {deniedReason === null && <p>{notice.ask}</p>}
      {action}
      {deniedReason !== null && (
        <p id={cleanupWhyId} className="text-muted-foreground text-xs leading-4">
          {deniedReason}
        </p>
      )}
    </Alert>
  )
}

export function CleanedBox({ detail, record }: { detail: RunDetail; record: Cleanup }) {
  const pc = detail.deviceName ?? 'PC'
  const { preservedCount, exitConfirmedAt } = record
  return (
    <Alert variant={exitConfirmedAt ? 'neutral' : 'warning'}>
      <AlertTitle>기록만 중단으로 바꿨습니다</AlertTitle>
      <EndedBy actor={detail.abortActor} at={detail.endedAt} reason={detail.abortReason} />
      <p>{preservedCount ? `저장한 증거 ${preservedCount}개를 남겼습니다.` : '저장된 증거가 없습니다.'}</p>
      {exitConfirmedAt ? (
        <>
          <p>
            PC에서 <ClockTime value={exitConfirmedAt} />에 종료를 확인했습니다.
          </p>
          <p>{checkBeforeRerun}</p>
        </>
      ) : (
        <>
          <p>
            <strong>프로그램이 PC에서 아직 돌고 있을 수 있습니다.</strong> {restartToEnd(pc)}
          </p>
          <p>{checkBeforeRerun} 새 실행은 이전 실행이 끝난 것을 확인한 뒤 시작합니다.</p>
        </>
      )}
    </Alert>
  )
}
