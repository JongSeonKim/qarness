import type { ReactNode } from 'react'

import { AccountError, isAccessDenied, isUnreachable } from '@/api/accounts'
import type { EnvironmentView } from '@/api/schema.gen'
import { useEnvironment } from '@/domain/environment-context'
import { AccessDenied } from '@/ui/access-denied'
import { Button } from '@/ui/button'

/** 「내 환경」 세 화면의 제목과 읽기 상태다. */
export function EnvironmentFrame({
  heading,
  children,
}: {
  heading: string
  children: (view: EnvironmentView) => ReactNode
}) {
  const { view, error, pending, retry } = useEnvironment()
  // 읽은 값이 있는데 서버에 닿지 않으면 상단 띠만 알린다.
  const failed = !!error && !(view && isUnreachable(error))
  const failure =
    error instanceof AccountError && error.answered && error.code === 'UNAVAILABLE'
      ? '서버 상태를 확인할 수 없습니다'
      : '실행 환경 화면을 불러오지 못했습니다.'
  return (
    <section className="stack min-w-0">
      <h1>{heading}</h1>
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
