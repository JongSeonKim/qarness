import type { CurrentUser } from '@/api/schema.gen'
import { roleLabel } from '@/domain/role-label'
import { AccountCard, cardTitleClass } from '@/features/accounts/account-card'
import { Badge } from '@/ui/badge'

export function MyAccount({ user }: { user: CurrentUser }) {
  const projects = user.allProjectsAccess
    ? '모든 프로젝트'
    : user.accessibleProjects.length
      ? user.accessibleProjects.map((project) => project.name).join(', ')
      : '접근 가능한 프로젝트가 없습니다.'
  return (
    <AccountCard aria-labelledby="account-heading">
      <h2 id="account-heading" className={cardTitleClass}>
        내 계정
      </h2>
      <p className="text-sm leading-5 break-words">{user.email}</p>
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <Badge variant="outline">{roleLabel(user.role)}</Badge>
        <span className="min-w-0 text-sm leading-5 break-words">{projects}</span>
      </div>
    </AccountCard>
  )
}
