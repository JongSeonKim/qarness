import { catalogError } from '@/api/catalog'
import { useEnvironment } from '@/domain/environment-context'

export function Environment({ heading }: { heading: '프로바이더' | 'Agent 프로필' }) {
  const { view: data, error, pending } = useEnvironment()
  return (
    <section className="stack">
      <h1>{heading}</h1>
      {pending && <p role="status">실행 환경을 확인하는 중</p>}
      {!!error && <p role="alert">{catalogError(error)}</p>}
      {data && (
        <>
          {data.connection === 'none' && <p>연결된 실행 환경이 없습니다.</p>}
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
