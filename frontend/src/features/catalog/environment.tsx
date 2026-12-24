import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'

import { consoleRequest } from '@/api/accounts'
import { catalogError } from '@/api/catalog'
import type { EnvironmentView } from '@/api/schema.gen'

export function Environment({ userId, heading }: { userId: string; heading: string }) {
  const state = useQuery({
    queryKey: ['initial-environment', userId],
    queryFn: ({ signal }) => consoleRequest<EnvironmentView>('/me/daemon', 'GET', undefined, signal),
  })
  const data = state.data
  return (
    <section className="stack">
      <h1>{heading}</h1>
      {state.isPending && <p role="status">실행 환경을 확인하는 중</p>}
      {state.isError && <p role="alert">{catalogError(state.error)}</p>}
      {data && (
        <>
          {heading !== '실행 환경' && data.connection === 'none' && <p>연결된 실행 환경이 없습니다.</p>}
          {heading === '실행 환경' && data.connection === 'none' && (
            <section className="bg-card border-border flex min-w-0 flex-col gap-4 rounded-[14px] border p-[15px]">
              <h2 className="text-base leading-6 font-semibold">연결 상태</h2>
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <span aria-hidden="true" className="size-2 shrink-0 rounded-full bg-[var(--neutral-dot)]" />
                <span className="text-sm leading-5 font-normal">연결 안 됨</span>
                <span className="min-w-0 grow text-sm leading-5 font-semibold">연결된 PC가 없습니다.</span>
                <Link
                  to="/settings/help"
                  hash="s-install"
                  className="text-link ml-auto shrink-0 text-sm leading-5 underline underline-offset-4"
                >
                  도움말 보기
                </Link>
              </div>
            </section>
          )}
          {heading === '프로바이더' && (
            <ul>
              <li>Claude Code · 확인 불가</li>
              <li>Codex CLI · 확인 불가</li>
            </ul>
          )}
          {heading === 'Agent 프로필' && (
            <ul className="stack">
              {data.profiles.map((profile) => (
                <li key={profile.profileId}>
                  {profile.kind === 'tc_default'
                    ? '실행 기본'
                    : profile.kind === 'review_default'
                      ? '검토 기본'
                      : profile.value?.name}{' '}
                  · {profile.value === null ? '모델 미선택' : profile.value.model}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  )
}
