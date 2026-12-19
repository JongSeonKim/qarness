import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Clock, InboxIcon, TriangleAlert } from 'lucide-react'
import { useEffect, useRef } from 'react'

import { proposalList } from '@/api/proposals'
import type { ProjectView } from '@/api/schema.gen'
import { Button } from '@/ui/button'
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from '@/ui/empty'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'

import { DecidedProposalList } from './proposal-decided-list'
import { entityLabels, proposalError, stateLabels, submitterLabels } from './proposal-labels'
import { type ProposalSearch, proposalSearch } from './proposal-search'

const ALL = '__all__'

function ToggleButton({ pressed, className, ...props }: React.ComponentProps<'button'> & { pressed: boolean }) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      className={['h-8 rounded-[10px] px-2.5 text-sm leading-5 font-medium', pressed && 'bg-muted', className]
        .filter(Boolean)
        .join(' ')}
      {...props}
    />
  )
}

function LoadingNotice() {
  return (
    <Empty className="border-0">
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <Clock aria-hidden="true" />
        </EmptyMedia>
        <div role="status" className="flex flex-col items-center gap-4">
          <EmptyTitle>불러오는 중</EmptyTitle>
          <EmptyDescription>목록이 표시될 때까지 잠시 기다려 주세요.</EmptyDescription>
        </div>
      </EmptyHeader>
    </Empty>
  )
}

function FailureNotice({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <Empty className="border border-solid">
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <TriangleAlert aria-hidden="true" />
        </EmptyMedia>
        <div role="alert" className="flex flex-col items-center gap-4">
          <EmptyTitle className="text-red-700">불러오지 못했습니다.</EmptyTitle>
          <EmptyDescription>{message}</EmptyDescription>
        </div>
      </EmptyHeader>
      <EmptyContent>
        <Button variant="outline" type="button" onClick={onRetry}>
          다시 시도
        </Button>
      </EmptyContent>
    </Empty>
  )
}

export function ProposalsPage({
  userId,
  search,
  change,
  project,
  projects,
  projectsLoading,
  projectsError,
  missingProject,
}: {
  userId: string
  search: ProposalSearch
  change: (next: ProposalSearch) => void
  project: ProjectView | null
  projects: ProjectView[] | undefined
  projectsLoading: boolean
  projectsError: unknown
  missingProject: boolean
}) {
  const { tab, entity, submitterKind, targetId } = search
  const proposals = useQuery({
    ...proposalList(userId, project?.id ?? '', { tab, entity, submitterKind, targetId }),
    enabled: !!project,
  })
  const pending = useQuery({
    ...proposalList(userId, project?.id ?? '', { tab: 'pending', entity, submitterKind, targetId }),
    enabled: !!project,
  })
  const pendingCount = pending.data?.items.length ?? 0
  const empty = proposals.isSuccess && proposals.data.items.length === 0
  const filteredEmpty = empty && Boolean(entity ?? submitterKind ?? targetId)
  const checkingFilters = proposals.fetchStatus !== 'idle'
  const unfiltered = useQuery({
    ...proposalList(userId, project?.id ?? '', { tab }),
    enabled: !!project && filteredEmpty && !checkingFilters,
    // 필터 조회가 끝난 뒤에만 전체 목록을 읽는다.
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
  })
  const loading =
    proposals.isPending || (filteredEmpty && (checkingFilters || unfiltered.isPending || unfiltered.isFetching))
  const error = proposals.error ?? (filteredEmpty ? unfiltered.error : null)
  const kindGroup = useRef<HTMLDivElement>(null)
  const restoreKindFocus = useRef(false)
  useEffect(() => {
    if (!targetId && restoreKindFocus.current) {
      restoreKindFocus.current = false
      kindGroup.current?.querySelector<HTMLButtonElement>('button[aria-pressed="true"]')?.focus()
    }
  }, [targetId])
  const first = proposals.data?.items[0]
  const targetName =
    first &&
    (first.targetKey && first.name
      ? first.targetKey === first.name
        ? first.targetKey
        : `${first.targetKey} · ${first.name}`
      : (first.targetKey ?? first.name))

  return (
    <section className="stack flex-1">
      <h1>Agent 제안</h1>
      {projectsLoading && <p role="status">프로젝트를 불러오는 중</p>}
      {!!projectsError && <p role="alert">{proposalError(projectsError)}</p>}
      {!missingProject && projects?.length === 0 && <p>접근할 수 있는 프로젝트가 없습니다.</p>}
      {missingProject && (
        <Empty className="border border-solid">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <InboxIcon aria-hidden="true" />
            </EmptyMedia>
            <EmptyTitle>프로젝트를 찾을 수 없습니다.</EmptyTitle>
            <EmptyDescription>사이드바에서 다른 프로젝트를 선택하세요.</EmptyDescription>
          </EmptyHeader>
        </Empty>
      )}
      {project && (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div ref={kindGroup} role="group" aria-label="제안 종류" className="flex flex-wrap items-center gap-2">
              <ToggleButton pressed={!entity} onClick={() => change({ ...search, entity: undefined })}>
                전체
              </ToggleButton>
              <ToggleButton pressed={entity === 'tc'} onClick={() => change({ ...search, entity: 'tc' })}>
                TC 제안
              </ToggleButton>
              <ToggleButton pressed={entity === 'tool'} onClick={() => change({ ...search, entity: 'tool' })}>
                Tool 제안
              </ToggleButton>
            </div>
            <div role="group" aria-label="제안 상태" className="flex flex-wrap items-center gap-2">
              <ToggleButton pressed={tab !== 'decided'} onClick={() => change({ ...search, tab: 'pending' })}>
                {pendingCount > 0 ? `대기 ${pendingCount}` : '대기'}
              </ToggleButton>
              <ToggleButton pressed={tab === 'decided'} onClick={() => change({ ...search, tab: 'decided' })}>
                결정 완료
              </ToggleButton>
            </div>
          </div>
          <SelectField className="w-[156px]">
            제출
            <Select
              value={submitterKind ?? ALL}
              onValueChange={(value) =>
                change({
                  ...search,
                  submitterKind: proposalSearch({ submitterKind: value === ALL ? '' : value }).submitterKind,
                })
              }
            >
              <SelectTrigger aria-label="제출" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent aria-label="제출">
                <SelectItem value={ALL}>전체</SelectItem>
                <SelectItem value="author_agent">작성 Agent</SelectItem>
                <SelectItem value="review_agent">검토 Agent</SelectItem>
              </SelectContent>
            </Select>
          </SelectField>
          {targetId && (
            <div className="flex flex-wrap items-center gap-2">
              {targetName && <span className="muted min-w-0 text-xs leading-4 break-words">{targetName}</span>}
              <Button
                variant="outline"
                type="button"
                onClick={() => {
                  restoreKindFocus.current = true
                  change({ ...search, targetId: undefined })
                }}
              >
                대상 필터 지우기
              </Button>
            </div>
          )}
          {loading && <LoadingNotice />}
          {!loading && error && (
            <FailureNotice
              message={proposalError(error)}
              onRetry={() => void (proposals.isError ? proposals : unfiltered).refetch()}
            />
          )}
          {empty && !loading && !error && (
            <div className="grid flex-1 place-items-center py-6">
              {filteredEmpty && !!unfiltered.data?.items.length ? (
                <div className="stack items-center text-center">
                  <h2 className="text-muted-foreground text-base font-semibold">조건에 맞는 제안이 없습니다</h2>
                  <Button variant="outline" type="button" onClick={() => change({ project: project.id, tab })}>
                    필터 초기화
                  </Button>
                </div>
              ) : tab === 'decided' ? (
                <p>결정된 제안이 없습니다.</p>
              ) : (
                <Empty className="p-0 text-wrap">
                  <EmptyHeader>
                    <EmptyMedia variant="icon">
                      <InboxIcon aria-hidden="true" />
                    </EmptyMedia>
                    <EmptyTitle>대기 중인 Agent 제안이 없습니다.</EmptyTitle>
                    <EmptyDescription>
                      {entity === 'tool'
                        ? '현재 등록된 Tool은 Tool 목록에서 확인할 수 있습니다.'
                        : '현재 등록된 테스트 케이스는 TC 목록에서 확인할 수 있습니다.'}
                    </EmptyDescription>
                  </EmptyHeader>
                  <EmptyContent>
                    <Link
                      to={entity === 'tool' ? '/tools' : '/tcs'}
                      search={{ project: project.key }}
                      className="rounded-xl bg-zinc-900 px-2.5 py-1.5 font-medium text-white hover:bg-zinc-700 hover:no-underline"
                    >
                      {entity === 'tool' ? 'Tool 목록 열기' : 'TC 목록 열기'}
                    </Link>
                  </EmptyContent>
                </Empty>
              )}
            </div>
          )}
          {!!proposals.data?.items.length &&
            (tab === 'decided' ? (
              <DecidedProposalList items={proposals.data.items} project={project} search={search} />
            ) : (
              <ul className="stack">
                {proposals.data.items.map((row) => (
                  <li key={row.proposalId} className="stack rounded-md border bg-white p-3">
                    <div className="flex flex-wrap items-center gap-3">
                      <Link
                        to="/proposals/$proposalId"
                        params={{ proposalId: row.proposalId }}
                        search={{ ...search, project: project.id }}
                        className="font-semibold"
                      >
                        {row.proposalKey} {row.name}
                      </Link>
                      <span className="rounded-full bg-zinc-100 px-2 py-1 text-xs">
                        {submitterLabels[row.submitterKind]}
                      </span>
                      <span>{stateLabels[row.state]}</span>
                      <span className="muted">
                        {entityLabels[row.entity]} {row.operation === 'create' ? '생성' : '수정'}
                      </span>
                    </div>
                    <p>{row.reason}</p>
                  </li>
                ))}
              </ul>
            ))}
        </>
      )}
    </section>
  )
}
