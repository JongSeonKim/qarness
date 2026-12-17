import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'

import { catalogError, projectList } from '@/api/catalog'
import type { CurrentUser } from '@/api/schema.gen'

import { noProject } from './project-messages'

export function StartChecklist({ user }: { user: CurrentUser }) {
  const query = useQuery(projectList(user.id))
  if (query.isPending) return <p role="status">시작 상태를 확인하는 중</p>
  if (query.isError) return <p role="alert">{catalogError(query.error)}</p>
  const projects = query.data
  const first = projects[0]
  const hasCase = projects.some((project) => project.tcCount > 0)
  const blocked = !first ? noProject(user.isAdmin) : !hasCase ? '먼저 TC를 하나 이상 준비하세요.' : null
  return (
    <section className="stack">
      <h1>시작 체크리스트</h1>
      <ol className="stack">
        <li className="rounded-lg border bg-white p-4">
          <strong>프로젝트</strong> · {first ? '완료' : '미완료'}
          {first ? <p>{projects.map((project) => project.name).join(', ')}</p> : <p>{noProject(user.isAdmin)}</p>}
          {!first && user.isAdmin && <Link to="/admin/projects/new">프로젝트 만들기</Link>}
        </li>
        <li className="rounded-lg border bg-white p-4">
          <strong>TC</strong> · {hasCase ? '완료' : '미완료'}
          {first && !hasCase && (
            <p>
              이 프로젝트에 TC가 없습니다.{' '}
              <Link to="/tcs" search={{ project: first.key }}>
                TC 만들기
              </Link>
            </p>
          )}
        </li>
        <li className="rounded-lg border bg-white p-4">
          <strong>실행 환경</strong> · 미완료
          <div className="flex flex-wrap items-center gap-2">
            <button disabled aria-describedby="start-device">
              실행 환경 연결하기
            </button>
            <span id="start-device">{blocked ?? '이 환경에서는 아직 실행 환경을 연결할 수 없습니다.'}</span>
          </div>
        </li>
        <li className="rounded-lg border bg-white p-4">
          <strong>첫 회차</strong> · 미완료
          <div className="flex flex-wrap items-center gap-2">
            <button disabled aria-describedby="start-round">
              새 회차
            </button>
            <span id="start-round">{blocked ?? '이 환경에서는 아직 회차를 만들 수 없습니다.'}</span>
          </div>
        </li>
      </ol>
    </section>
  )
}
