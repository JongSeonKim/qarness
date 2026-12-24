import { type ReactNode, useRef } from 'react'

import { isAccessDenied, isServerUnavailable, isUnreachable } from '@/api/accounts'
import type { EnvironmentView } from '@/api/schema.gen'
import { useEnvironment } from '@/domain/environment-context'
import { PreviousPcNotice } from '@/domain/previous-pc-notice'
import { AccessDenied } from '@/ui/access-denied'
import { Button } from '@/ui/button'

/** 「내 환경」 세 화면의 제목과 읽기 상태다. */
export function EnvironmentFrame({
  heading,
  previousPc = false,
  children,
}: {
  heading: string
  /** 제목 아래에 이전 PC를 끄라는 안내를 둔다. */
  previousPc?: boolean
  children: (view: EnvironmentView) => ReactNode
}) {
  const { view, error, pending, retry, userId } = useEnvironment()
  const title = useRef<HTMLHeadingElement>(null)
  // 읽은 값이 있는데 서버에 닿지 않으면 상단 띠만 알린다.
  const failed = !!error && !(view && isUnreachable(error))
  const failure = isServerUnavailable(error)
    ? '서버 상태를 확인할 수 없습니다'
    : '실행 환경 화면을 불러오지 못했습니다.'
  return (
    <section className="stack min-w-0">
      <h1 ref={title} tabIndex={-1}>
        {heading}
      </h1>
      {previousPc && <PreviousPcNotice userId={userId} title={title} />}
      {pending && <p role="status">실행 환경을 확인하는 중</p>}
      {isAccessDenied(error) ? (
        <AccessDenied />
      ) : (
        failed && (
          <>
            <p role="alert">{failure}</p>
            <div>
              <Button variant="outline" type="button" onClick={retry}>
                다시 시도
              </Button>
            </div>
          </>
        )
      )}
      {view && children(view)}
    </section>
  )
}
