import { useQuery } from '@tanstack/react-query'
import { useId } from 'react'

import { accessList } from '@/api/catalog'
import { userRoster } from '@/api/user-roster'
import { useAccessBlocked } from '@/domain/access-blocked'
import { useEnvironment } from '@/domain/environment-context'
import { WriteLink } from '@/domain/write-link'
import { RetryError } from '@/ui/retry-error'
import { SectionCard } from '@/ui/section-card'

export function ProjectAccessCard({ userId, projectId }: { userId: string; projectId: string }) {
  const titleId = useId()
  const { disconnected } = useEnvironment()
  const accessOptions = accessList(userId)
  const rosterOptions = userRoster(userId)
  const access = useQuery({ ...accessOptions, retry: false })
  const roster = useQuery(rosterOptions)
  const accessState = useAccessBlocked(accessOptions.queryKey, access)
  const rosterState = useAccessBlocked(rosterOptions.queryKey, roster)
  const blocked = accessState.blocked || rosterState.blocked
  const hasData = access.data !== undefined && roster.data !== undefined
  const failed =
    blocked ||
    [access, roster].some((query) => (query.isError && !(hasData && disconnected)) || (!hasData && query.isPaused))
  const fetching = access.isFetching || roster.isFetching

  function retry() {
    if (fetching) return
    void access.refetch({ cancelRefetch: false })
    void roster.refetch({ cancelRefetch: false })
  }

  const activeIds = new Set(roster.data?.filter(({ status }) => status === 'active').map(({ userId }) => userId))
  const members = access.data
    ?.filter(({ id, role, projectIds }) => activeIds.has(id) && (role === 'admin' || projectIds.includes(projectId)))
    .sort((a, b) => a.email.localeCompare(b.email))

  return (
    <SectionCard aria-labelledby={titleId} tabIndex={-1} className="p-4">
      <h2 id={titleId} className="text-base leading-6 font-semibold">
        접근 가능한 사용자
      </h2>
      {failed && (
        <RetryError
          message="접근 가능한 사용자를 불러오지 못했습니다."
          busy={fetching}
          onRetry={retry}
          restoreFocusWithin="section"
        />
      )}
      {!blocked && hasData ? (
        <>
          <ul className="flex flex-col gap-4 text-sm leading-5">
            {members?.map(({ id, email, role }) => (
              <li key={id} className="break-all">
                {email}
                {role === 'admin' && <span className="text-muted-foreground"> · 관리자</span>}
              </li>
            ))}
          </ul>
          <WriteLink to="/admin/permissions" className="text-link self-start py-[3px] text-sm leading-5 underline">
            권한에서 변경
          </WriteLink>
        </>
      ) : (
        !failed && <p role="status">접근 가능한 사용자를 불러오는 중</p>
      )}
    </SectionCard>
  )
}
