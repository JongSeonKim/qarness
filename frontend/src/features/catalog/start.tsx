import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Check, Circle } from 'lucide-react'
import type { ReactNode } from 'react'

import { catalogError, projectList } from '@/api/catalog'
import type { CurrentUser } from '@/api/schema.gen'
import { Button } from '@/ui/button'

import { noProject } from './project-messages'

function ChecklistStatus({ complete }: { complete: boolean }) {
  return complete ? (
    <Check role="img" aria-label="완료" className="text-success-foreground size-4" />
  ) : (
    <Circle role="img" aria-label="미완료" className="text-muted-foreground size-4" />
  )
}

function ChecklistRow({
  complete,
  current = false,
  title,
  description,
  descriptionId,
  action,
}: {
  complete: boolean
  current?: boolean
  title: string
  description?: ReactNode
  descriptionId?: string
  action?: ReactNode
}) {
  return (
    <li className={['flex items-start gap-2.5 px-4 py-3', current ? 'bg-muted' : ''].join(' ')}>
      <span className="mt-0.5 w-5 shrink-0">
        <ChecklistStatus complete={complete} />
      </span>
      <div className="flex min-w-0 flex-auto flex-wrap items-start gap-2.5">
        <div className="flex min-w-0 flex-auto flex-col">
          <p className="text-sm leading-5 font-semibold">{title}</p>
          {description && (
            <div id={descriptionId} className="text-muted-foreground mt-2 text-xs leading-4 break-words">
              {description}
            </div>
          )}
        </div>
        {action}
      </div>
    </li>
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
  const current = !first ? 0 : !hasCase ? 1 : 2
  return (
    <section className="stack">
      <h1>홈</h1>
      <h2 className="text-base font-semibold">시작 체크리스트</h2>
      <ol className="divide-border bg-card divide-y overflow-hidden rounded-[14px] border">
        <ChecklistRow
          complete={Boolean(first)}
          current={current === 0}
          title="프로젝트"
          description={first ? projects.map((project) => project.name).join(', ') : noProject(user.isAdmin)}
          action={
            !first && user.isAdmin ? (
              <Button asChild variant="outline" className="ml-auto">
                <Link to="/admin/projects/new">프로젝트 만들기</Link>
              </Button>
            ) : undefined
          }
        />
        <ChecklistRow
          complete={hasCase}
          current={current === 1}
          title="TC"
          description={
            first && !hasCase ? (
              <>
                <span>이 프로젝트에 TC가 없습니다.</span>
                <span className="block">
                  작성 Agent로 TC를 제안받으려면{' '}
                  <Link to="/account" className="underline">
                    계정 설정
                  </Link>
                  의 작성 키가 필요합니다.
                </span>
              </>
            ) : undefined
          }
          action={
            first && !hasCase ? (
              <Button asChild variant="outline" className="ml-auto">
                <Link to="/tcs" search={{ project: first.key }}>
                  TC 만들기
                </Link>
              </Button>
            ) : undefined
          }
        />
        <ChecklistRow
          complete={false}
          current={current === 2}
          title="실행 환경"
          description={blocked ?? '이 환경에서는 아직 실행 환경을 연결할 수 없습니다.'}
          descriptionId="start-device"
          action={
            <Button variant="outline" disabled aria-describedby="start-device" className="ml-auto">
              실행 환경 연결하기
            </Button>
          }
        />
        <ChecklistRow
          complete={false}
          title="첫 회차"
          description={blocked ?? '이 환경에서는 아직 회차를 만들 수 없습니다.'}
          descriptionId="start-round"
          action={
            <Button variant="outline" disabled aria-describedby="start-round" className="ml-auto">
              새 회차
            </Button>
          }
        />
      </ol>
    </section>
  )
}
