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
          {heading !== '실행 환경' && <p>연결된 실행 환경이 없습니다.</p>}
          {heading === '실행 환경' && (
            <>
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
              <section className="bg-card border-border flex min-w-0 flex-col gap-4 rounded-[10px] border p-[15px]">
                <h2 className="text-base leading-6 font-semibold">설치 대상과 호환 정보</h2>
                {data.installations.length === 0 ? (
                  <p className="text-muted-foreground text-sm leading-5">외부 호환 정보가 제공되지 않았습니다.</p>
                ) : (
                  <ul className="stack min-w-0">
                    {data.installations.map((item) => (
                      <li key={item.linuxPlatform} className="min-w-0">
                        <strong className="break-words">
                          {item.linuxPlatform} · {item.environmentVersion}
                        </strong>
                        <p className="break-words">{item.releaseNotes}</p>
                      </li>
                    ))}
                  </ul>
                )}
                <Link
                  to="/settings/help"
                  hash="s-install"
                  className="text-link self-start text-sm leading-5 underline underline-offset-4"
                >
                  설치 안내
                </Link>
              </section>
              <section className="bg-card border-border flex min-w-0 flex-col gap-4 rounded-[10px] border p-[15px]">
                <h2 className="text-base leading-6 font-semibold">갱신과 복구 정보</h2>
                {data.update === null ? (
                  <p className="text-muted-foreground text-sm leading-5">정보가 제공되지 않았습니다.</p>
                ) : (
                  <>
                    <p>
                      {data.update.phase === 'in_progress'
                        ? '갱신 중'
                        : data.update.phase === 'failed'
                          ? '갱신 실패'
                          : '갱신 대기'}
                    </p>
                    {data.update.phase === 'failed' && (
                      <Link
                        to="/settings/help"
                        hash="update-recovery"
                        className="text-link self-start text-sm leading-5 underline underline-offset-4"
                      >
                        도움말 보기
                      </Link>
                    )}
                    {data.update.error && (
                      <p className="min-w-0 break-words">
                        {data.update.error.reason} {data.update.error.action}
                      </p>
                    )}
                  </>
                )}
              </section>
            </>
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
                  {profile.kind === 'tc_default' ? '실행 기본' : '검토 기본'} · 모델 미선택
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  )
}
