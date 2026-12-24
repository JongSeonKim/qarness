// 종료를 확인하지 못한 실행의 「PC 확인 필요」 상자다.
import { helpLink } from '@/domain/environment'
import { Alert, AlertTitle } from '@/ui/alert'
import { ClockTime } from '@/ui/clock-time'

import type { ExitNotice } from './attempt-rules'
import { Reason } from './run-parts'

export function ExitBox({ notice }: { notice: ExitNotice }) {
  return (
    <Alert variant="warning">
      <AlertTitle>{notice.title}</AlertTitle>
      <p>
        {notice.since && (
          <>
            <ClockTime value={notice.since} /> 이후로 {notice.pc}의 상태를 확인하지 못했습니다.{' '}
          </>
        )}
        <Reason text={notice.text} link={helpLink('exit-unconfirmed')} />
      </p>
    </Alert>
  )
}
