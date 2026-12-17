import { useQuery } from '@tanstack/react-query'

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
          <p>연결된 실행 환경이 없습니다.</p>
          {heading === '실행 환경' && (
            <>
              <section className="stack rounded-lg border bg-white p-4">
                <h2>설치 대상과 호환 정보</h2>
                {data.installations.length === 0 ? (
                  <p>외부 호환 정보가 제공되지 않았습니다.</p>
                ) : (
                  <ul className="stack">
                    {data.installations.map((item) => (
                      <li key={item.linuxPlatform}>
                        <strong>
                          {item.linuxPlatform} · {item.environmentVersion}
                        </strong>
                        <p>{item.releaseNotes}</p>
                      </li>
                    ))}
                  </ul>
                )}
                <a href="/settings/help#s-install">설치 안내</a>
              </section>
              <section className="stack rounded-lg border bg-white p-4">
                <h2>갱신과 복구 정보</h2>
                {data.update === null ? (
                  <p>정보가 제공되지 않았습니다.</p>
                ) : (
                  <>
                    <p>
                      {data.update.phase === 'in_progress'
                        ? '갱신 중'
                        : data.update.phase === 'failed'
                          ? '갱신 실패'
                          : '갱신 대기'}
                    </p>
                    {data.update.phase === 'failed' && <a href="/settings/help#update-recovery">도움말 보기</a>}
                    {data.update.error && (
                      <p>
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
