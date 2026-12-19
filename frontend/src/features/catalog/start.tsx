import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'

import { catalogError, projectList } from '@/api/catalog'
import type { CurrentUser } from '@/api/schema.gen'
import { Button } from '@/ui/button'

import { noProject } from './project-messages'

function ChecklistStatus({ complete }: { complete: boolean }) {
  return complete ? (
    <span className="inline-flex items-center gap-1">
      <span aria-hidden="true" className="text-green-700">
        ✓
      </span>
      완료
    </span>
  ) : (
    <span>미완료</span>
  )
}

export function StartChecklist({ user }: { user: CurrentUser }) {
  const query = useQuery(projectList(user.id))
  if (query.isPending)
    return (
      <section className="stack">
        <h1>홈</h1>
        <p role="status">시작 상태를 확인하는 중</p>
      </section>
    )
  if (query.isError)
    return (
      <section className="stack">
        <h1>홈</h1>
        <p role="alert">{catalogError(query.error)}</p>
      </section>
    )
  const projects = query.data
  const first = projects[0]
  const hasCase = projects.some((project) => project.tcCount > 0)
  const blocked = !first ? noProject(user.isAdmin) : !hasCase ? '먼저 TC를 하나 이상 준비하세요.' : null
  return (
    <section className="stack">
      <h1>홈</h1>
      <h2 className="text-base font-semibold">시작 체크리스트</h2>
      <ol className="stack">
        <li className="rounded-lg border bg-white p-4">
          <strong>프로젝트</strong> · <ChecklistStatus complete={Boolean(first)} />
          {first ? <p>{projects.map((project) => project.name).join(', ')}</p> : <p>{noProject(user.isAdmin)}</p>}
          {!first && user.isAdmin && <Link to="/admin/projects/new">프로젝트 만들기</Link>}
        </li>
        <li className="rounded-lg border bg-white p-4">
          <strong>TC</strong> · <ChecklistStatus complete={hasCase} />
          {first && !hasCase && (
            <>
              <p>
                이 프로젝트에 TC가 없습니다.{' '}
                <Link to="/tcs" search={{ project: first.key }}>
                  TC 만들기
                </Link>
              </p>
              <p>
                작성 Agent로 TC를 제안받으려면 <Link to="/account">계정 설정</Link>의 작성 키가 필요합니다.
              </p>
            </>
          )}
        </li>
        <li className="rounded-lg border bg-white p-4">
          <strong>실행 환경</strong> · <ChecklistStatus complete={false} />
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="outline" disabled aria-describedby="start-device">
              실행 환경 연결하기
            </Button>
            <span id="start-device">{blocked ?? '이 환경에서는 아직 실행 환경을 연결할 수 없습니다.'}</span>
          </div>
        </li>
        <li className="rounded-lg border bg-white p-4">
          <strong>첫 회차</strong> · <ChecklistStatus complete={false} />
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="outline" disabled aria-describedby="start-round">
              새 회차
            </Button>
            <span id="start-round">{blocked ?? '이 환경에서는 아직 회차를 만들 수 없습니다.'}</span>
          </div>
        </li>
      </ol>
    </section>
  )
}
