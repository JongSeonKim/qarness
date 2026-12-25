// 종료를 확인하지 못한 실행의 「PC 확인 필요」 상자와, 기록만 중단으로 바꾼 뒤의 안내다.
import type { ReactNode } from 'react'

import type { Cleanup, RunDetail } from '@/api/schema.gen'
import { helpLink } from '@/domain/environment'
import { Alert, AlertTitle } from '@/ui/alert'
import { ClockTime } from '@/ui/clock-time'

import type { ExitNotice } from './attempt-rules'
import { Reason } from './run-parts'
import { deviceParticle } from './run-rules'

export const cleanupWhyId = 'run-cleanup-why'

export function ExitBox({
  notice,
  deniedReason,
  action,
}: {
  notice: ExitNotice
  /** 기록만 바꿀 수 없는 사유다. 바꿀 수 있으면 null이다. */
  deniedReason: string | null
  /** 「기록만 중단으로 바꾸기」 버튼이다. */
  action: ReactNode
}) {
  return (
    <Alert variant="warning" className="gap-2">
      <AlertTitle>{notice.title}</AlertTitle>
      <p>
        {notice.since && (
          <>
            <ClockTime value={notice.since} /> 이후로 {notice.pc}의 상태를 확인하지 못했습니다.{' '}
          </>
        )}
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

const again = '이번 실행으로 바뀐 내용이 테스트 대상에 남아 있는지 확인한 뒤 다시 실행하세요.'

/** 기록만 중단으로 바꾼 시도의 안내다. PC에서 종료를 확인하기 전에는 경고다. */
export function CleanedBox({ detail, record }: { detail: RunDetail; record: Cleanup }) {
  const pc = detail.deviceName ?? 'PC'
  const { preservedCount, exitConfirmedAt } = record
  return (
    <Alert variant={exitConfirmedAt ? 'neutral' : 'warning'}>
      <AlertTitle>기록만 중단으로 바꿨습니다</AlertTitle>
      <p>
        {detail.abortActor}
        {detail.abortActor && detail.endedAt && ' · '}
        {detail.endedAt && <ClockTime value={detail.endedAt} />}
      </p>
      {detail.abortReason?.trim() && <p>사유: {detail.abortReason}</p>}
      <p>{preservedCount ? `저장한 증거 ${preservedCount}개를 남겼습니다.` : '저장된 증거가 없습니다.'}</p>
      {exitConfirmedAt ? (
        <>
          <p>
            PC에서 <ClockTime value={exitConfirmedAt} />에 종료를 확인했습니다.
          </p>
          <p>{again}</p>
        </>
      ) : (
        <>
          <p>
            <strong>프로그램이 PC에서 아직 돌고 있을 수 있습니다.</strong> PC를 쓸 수 있으면 {pc}
            {deviceParticle(pc)} 다시 시작해 끝내세요. 그 PC의 다른 실행도 멈춥니다.
          </p>
          <p>{again} 새 실행은 이전 실행이 끝난 것을 확인한 뒤 시작합니다.</p>
        </>
      )}
    </Alert>
  )
}
