import { useQueries, useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { cn } from 'cn'
import { Check, Circle } from 'lucide-react'
import { type ReactElement, type ReactNode, useRef, useState } from 'react'

import { isUnreachable } from '@/api/accounts'
import { catalogError, projectList } from '@/api/catalog'
import { roundList } from '@/api/rounds'
import type { CurrentUser, EnvironmentView, ProjectView } from '@/api/schema.gen'
import { useAccessBlocked } from '@/domain/access-blocked'
import { setupNote, setupWait, unknownValue, unsetTcProfile } from '@/domain/environment'
import { useEnvironment, useServerConnection } from '@/domain/environment-context'
import { offlineButton, offlineLink } from '@/domain/offline-button'
import { PreviousPcNotice } from '@/domain/previous-pc-notice'
import { noProject } from '@/domain/project-messages'
import { noWrite } from '@/domain/round-messages'
import { Button } from '@/ui/button'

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

/** 쓰기 화면으로 가는 바로가기다. 막혔으면 이유를 가리키는 비활성 버튼으로 남는다. */
function RowAction({
  label,
  describedBy,
  offline,
  children,
}: {
  label: string
  describedBy?: string
  offline?: boolean
  children: ReactElement
}) {
  return describedBy ? (
    <Button variant="outline" disabled aria-describedby={describedBy} className="ml-auto">
      {label}
    </Button>
  ) : (
    <Button asChild variant="outline" className={cn('ml-auto', offline && offlineButton('outline').className)}>
      {children}
    </Button>
  )
}

/** 프로젝트마다의 회차 목록으로 첫 회차를 만들었는지와 어디에 만들 수 있는지를 본다. */
function useRounds(userId: string, projects: ProjectView[], caseProjectId: string | undefined) {
  const queries = useQueries({ queries: projects.map((project) => roundList(userId, project.id, '')) })
  const caseProjectQuery = queries[projects.findIndex((project) => project.id === caseProjectId)]
  const withCases = projects.flatMap((project, index) =>
    project.tcCount > 0 ? [{ project, query: queries[index]! }] : [],
  )
  // 목록을 읽지 못한 프로젝트는 막지 않는다. 만들 수 있는지는 회차 만들기 화면이 다시 확인한다.
  const writable =
    withCases.find(({ query }) => query.data?.canWriteRounds) ?? withCases.find(({ query }) => !query.data)
  return {
    pending: queries.some((query) => query.isPending && query.errorUpdateCount === 0),
    created: queries.some((query) => (query.data?.rounds.length ?? 0) > 0),
    fetching: queries.some((query) => query.isFetching),
    read: queries.every((query) => query.data && !query.isFetching),
    // 같은 프로젝트에서 TC와 회차를 만드는 데 같은 쓰기 권한이 필요하다.
    canCreateCase: caseProjectQuery?.isSuccess && caseProjectQuery.data.canWriteRounds,
    target: writable?.project,
  }
}

/** 실행 환경이 준비되지 않아 첫 회차를 만들 수 없는 까닭이다. */
function environmentWait(view: EnvironmentView | undefined) {
  if (!view) return unknownValue
  if (view.connection === 'connected') return setupNote(view) ?? unknownValue
  // 등록한 PC가 없거나 연결이 확인되지 않을 때만 연결을 말하고, 나머지는 「실행 환경」 줄과 같은 사유다.
  const unlinked =
    view.connection === 'none' ||
    view.connection === 'offline' ||
    (view.connection === 'unconfirmed' && !view.pendingPairing)
  return unlinked ? 'PC 연결 필요' : setupNote(view)
}

/** `home`은 네 줄을 모두 마친 사람에게 체크리스트 대신 보이는 화면이다. */
export function StartChecklist({
  user,
  selectedProjectId,
  home,
}: {
  user: CurrentUser
  selectedProjectId: string | undefined
  home: ReactNode
}) {
  const options = projectList(user.id)
  const query = useQuery(options)
  const { blocked: denied, refusal } = useAccessBlocked(options.queryKey, query)
  const projects = query.data ?? []
  const first = projects[0]
  const caseProject = projects.find((project) => project.id === selectedProjectId) ?? first
  // 이번에 홈을 열며 처음 읽어 확인한 결과다. 체크리스트를 보이는 동안 끝난 줄은 다음에 열 때부터 반영한다.
  const [done, setDone] = useState<boolean>()
  const rounds = useRounds(user.id, done ? [] : projects, caseProject?.id)
  const { view, pending } = useEnvironment()
  const { writeBlocked, describedBy: noticeId } = useServerConnection()
  const title = useRef<HTMLHeadingElement>(null)
  const hasCase = projects.some((project) => project.tcCount > 0)
  // 「실행 환경」 줄의 완료는 서버가 기록한 설정 완료만 본다.
  const setup = !!view?.setupCompletedAt
  const complete = !!first && hasCase && setup && rounds.created
  // 홈을 열고 첫 확인이 성공이든 실패든 끝났는지다. 그 뒤의 다시 읽기는 화면을 확인 중으로 되돌리지 않는다.
  const [checked, setChecked] = useState(false)
  if (!checked && !(query.isFetching || pending || rounds.pending || rounds.fetching)) setChecked(true)
  // 이전에 읽어 둔 값으로 미완료를 정하지 않도록 다시 읽기가 끝나기를 기다린다.
  if (done === undefined && (complete || (query.isSuccess && !query.isFetching && !!view && rounds.read)))
    setDone(complete)
  if (done && projects.length > 0 && !denied) return home
  const header = (
    <>
      <h1 ref={title} tabIndex={-1}>
        홈
      </h1>
      <PreviousPcNotice userId={user.id} title={title} />
    </>
  )
  // 읽어 둔 값으로 체크리스트를 먼저 그리면 곧 홈으로 바뀔 수 있다.
  if (!checked || query.isPending)
    return (
      <section className="stack">
        {header}
        <p role="status">시작 상태를 확인하는 중</p>
      </section>
    )
  // 서버에 닿지 않는 동안에는 마지막으로 읽은 체크리스트를 둔다.
  if (denied || (query.isError && !(query.data && isUnreachable(query.error))))
    return (
      <section className="stack">
        {header}
        <p role="alert">{catalogError(denied ? refusal : query.error)}</p>
      </section>
    )
  const blocked = !first ? noProject(user.isAdmin) : !hasCase ? '먼저 TC를 하나 이상 준비하세요.' : null
  const current = !first ? 0 : !hasCase ? 1 : !setup ? 2 : !rounds.created ? 3 : -1
  // 선행 조건과 막는 이유는 끝나지 않은 줄에만 건다.
  const environmentBlocked = setup ? null : blocked
  // 상태를 읽지 못했으면 연결했는지 단정하지 않는다.
  const none = view?.connection === 'none'
  const environmentNote = environmentBlocked ?? (view ? setupNote(view) : unknownValue)
  const connect = !setup && none
  // PC가 켜지기를 기다리는 동안과 모델만 남은 때는 줄의 조작이 다르다.
  const pcWait = view && !environmentBlocked ? setupWait(view) : null
  const unset = view && !environmentBlocked && !setup ? unsetTcProfile(view) : null
  const environmentLabel = none ? '실행 환경 연결하기' : (pcWait?.openLabel ?? '실행 환경 열기')
  const waiting = setup || rounds.created ? null : environmentWait(view)
  const roundNote = blocked ?? waiting ?? (rounds.target ? null : noWrite)
  const projectReason = !first ? 'start-project' : undefined
  const repeatsProjectReason = Boolean(environmentBlocked && projectReason)
  const roundReason = roundNote
    ? (projectReason ?? (roundNote === environmentNote ? 'start-device' : 'start-round'))
    : undefined
  return (
    <section className="stack">
      {header}
      <h2 className="text-base font-semibold">시작 체크리스트</h2>
      <ol className="divide-border bg-card divide-y overflow-hidden rounded-[14px] border">
        <ChecklistRow
          complete={Boolean(first)}
          current={current === 0}
          title="프로젝트"
          descriptionId="start-project"
          description={first ? projects.map((project) => project.name).join(', ') : noProject(user.isAdmin)}
          action={
            !first && user.isAdmin ? (
              <RowAction label="프로젝트 만들기" offline={writeBlocked}>
                <Link to="/admin/projects/new" {...offlineLink(noticeId)}>
                  프로젝트 만들기
                </Link>
              </RowAction>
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
            caseProject && !hasCase ? (
              <RowAction label="TC 만들기" offline={writeBlocked}>
                <Link
                  to={rounds.canCreateCase ? '/tcs/new' : '/tcs'}
                  {...offlineLink(noticeId)}
                  search={{ project: caseProject.key }}
                >
                  TC 만들기
                </Link>
              </RowAction>
            ) : undefined
          }
        />
        <ChecklistRow
          complete={setup}
          current={current === 2}
          title="실행 환경"
          description={
            repeatsProjectReason ? undefined : pcWait?.help ? (
              <>
                <span id="start-device">{environmentNote}</span>{' '}
                <Link to="/settings/help" hash="reconnect-device" className="underline">
                  켜는 방법 보기
                </Link>
              </>
            ) : (
              (environmentNote ?? undefined)
            )
          }
          descriptionId={pcWait?.help ? undefined : 'start-device'}
          action={
            unset ? (
              <RowAction label="모델 고르기">
                <Link to="/environment/profiles" search={{ profile: unset.profileId }}>
                  모델 고르기
                </Link>
              </RowAction>
            ) : (
              <RowAction
                label={environmentBlocked ? '실행 환경 연결하기' : environmentLabel}
                describedBy={environmentBlocked ? (projectReason ?? 'start-device') : undefined}
              >
                {connect ? (
                  <Link to="/settings/help" hash="s-install">
                    {environmentLabel}
                  </Link>
                ) : (
                  <Link to="/environment">{environmentLabel}</Link>
                )}
              </RowAction>
            )
          }
        />
        <ChecklistRow
          complete={rounds.created}
          current={current === 3}
          title="첫 회차"
          description={roundReason === 'start-round' ? roundNote : undefined}
          descriptionId="start-round"
          action={
            <RowAction label="새 회차" describedBy={roundReason ?? (writeBlocked ? noticeId : undefined)}>
              <Link to="/rounds/new" search={{ project: rounds.target?.key }}>
                새 회차
              </Link>
            </RowAction>
          }
        />
      </ol>
    </section>
  )
}
