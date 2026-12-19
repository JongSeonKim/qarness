import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'

import { projectList } from '@/api/catalog'
import { proposalList } from '@/api/proposals'
import { Button } from '@/ui/button'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'

import { entityLabels, proposalError, stateLabels, submitterLabels } from './proposal-labels'
import { type ProposalSearch, proposalSearch } from './proposal-search'

const ALL = '__all__'

export function ProposalsPage({
  userId,
  search,
  change,
}: {
  userId: string
  search: ProposalSearch
  change: (next: ProposalSearch) => void
}) {
  const projects = useQuery(projectList(userId))
  const project =
    projects.data?.find(({ id }) => id === search.project) ?? (!search.project ? projects.data?.[0] : undefined)
  const { tab, entity, submitterKind, targetId } = search
  const proposals = useQuery({
    ...proposalList(userId, project?.id ?? '', { tab, entity, submitterKind, targetId }),
    enabled: !!project,
  })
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

  return (
    <section className="stack flex-1">
      <h1>제안</h1>
      {projects.isPending && <p role="status">프로젝트를 불러오는 중</p>}
      {projects.isError && <p role="alert">{proposalError(projects.error)}</p>}
      {projects.data?.length === 0 && <p>접근할 수 있는 프로젝트가 없습니다.</p>}
      {!!projects.data?.length && (
        <div className="flex flex-wrap gap-3">
          <SelectField>
            프로젝트
            <Select
              value={project?.id ?? ''}
              onValueChange={(value) => change({ ...search, project: value, targetId: undefined })}
            >
              <SelectTrigger aria-label="프로젝트" className="w-full">
                <SelectValue placeholder="프로젝트 선택" />
              </SelectTrigger>
              <SelectContent aria-label="프로젝트">
                {projects.data.map(({ id, name }) => (
                  <SelectItem key={id} value={id}>
                    {name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </SelectField>
          <SelectField>
            대상
            <Select
              value={entity ?? ALL}
              onValueChange={(value) =>
                change({ ...search, entity: proposalSearch({ entity: value === ALL ? '' : value }).entity })
              }
            >
              <SelectTrigger aria-label="대상" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent aria-label="대상">
                <SelectItem value={ALL}>전체</SelectItem>
                <SelectItem value="tc">TC</SelectItem>
                <SelectItem value="tool">Tool</SelectItem>
              </SelectContent>
            </Select>
          </SelectField>
          <SelectField>
            제출 주체
            <Select
              value={submitterKind ?? ALL}
              onValueChange={(value) =>
                change({
                  ...search,
                  submitterKind: proposalSearch({ submitterKind: value === ALL ? '' : value }).submitterKind,
                })
              }
            >
              <SelectTrigger aria-label="제출 주체" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent aria-label="제출 주체">
                <SelectItem value={ALL}>전체</SelectItem>
                <SelectItem value="author_agent">작성 Agent</SelectItem>
                <SelectItem value="review_agent">검토 Agent</SelectItem>
              </SelectContent>
            </Select>
          </SelectField>
        </div>
      )}
      {project && (
        <>
          <nav aria-label="제안 상태" className="flex gap-2">
            <Button
              variant="outline"
              type="button"
              aria-pressed={tab !== 'decided'}
              onClick={() => change({ ...search, tab: 'pending' })}
            >
              대기
            </Button>
            <Button
              variant="outline"
              type="button"
              aria-pressed={tab === 'decided'}
              onClick={() => change({ ...search, tab: 'decided' })}
            >
              결정 완료
            </Button>
          </nav>
          {targetId && (
            <Button variant="outline" type="button" onClick={() => change({ ...search, targetId: undefined })}>
              대상 필터 지우기
            </Button>
          )}
          {loading && <p role="status">제안을 불러오는 중</p>}
          {!loading && error && (
            <>
              <p role="alert">{proposalError(error)}</p>
              <Button
                variant="outline"
                type="button"
                onClick={() => void (proposals.isError ? proposals : unfiltered).refetch()}
              >
                다시 시도
              </Button>
            </>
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
                <div className="stack items-center text-center">
                  <span className="grid size-8 place-items-center rounded-xl bg-zinc-100">
                    <svg
                      aria-hidden="true"
                      className="size-4"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    >
                      <path d="M3 13h5l2 3h4l2-3h5M3 13l3-7a2 2 0 0 1 2-1h8a2 2 0 0 1 2 1l3 7v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
                    </svg>
                  </span>
                  <h2 className="text-muted-foreground text-base font-semibold">대기 중인 Agent 제안이 없습니다.</h2>
                  <p className="muted">
                    {entity === 'tool'
                      ? '현재 등록된 Tool은 Tool 목록에서 확인할 수 있습니다.'
                      : '현재 등록된 테스트 케이스는 TC 목록에서 확인할 수 있습니다.'}
                  </p>
                  <Link
                    to={entity === 'tool' ? '/tools' : '/tcs'}
                    search={{ project: project.key }}
                    className="rounded-xl bg-zinc-900 px-2.5 py-1.5 font-medium text-white hover:bg-zinc-700 hover:no-underline"
                  >
                    {entity === 'tool' ? 'Tool 목록 열기' : 'TC 목록 열기'}
                  </Link>
                </div>
              )}
            </div>
          )}
          {!!proposals.data?.items.length && (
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
          )}
        </>
      )}
    </section>
  )
}
