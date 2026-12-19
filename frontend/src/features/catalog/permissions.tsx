import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import { accessList, catalogError, projectList, saveAccess, saveRole } from '@/api/catalog'
import type { ProjectView, UserAccess } from '@/api/schema.gen'
import { Button } from '@/ui/button'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'

function MemberAccess({ userId, member, projects }: { userId: string; member: UserAccess; projects: ProjectView[] }) {
  const client = useQueryClient()
  const [selected, select] = useState(member.projectIds)
  const [role, setRole] = useState(member.role)
  const roleChange = useMutation({
    mutationFn: () => saveRole(member.id, role),
    onSuccess: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: accessList(userId).queryKey }),
        client.invalidateQueries({ queryKey: ['console-session'] }),
        client.invalidateQueries({ queryKey: ['users', userId] }),
      ])
    },
  })
  const change = useMutation({
    mutationFn: () => saveAccess(member.id, selected),
    onSuccess: () => client.invalidateQueries({ queryKey: accessList(userId).queryKey }),
  })
  return (
    <form
      className="stack rounded-lg border bg-white p-4"
      onSubmit={(event) => {
        event.preventDefault()
        change.mutate()
      }}
    >
      <h2>{member.email}</h2>
      <SelectField>
        역할
        <Select value={role} onValueChange={(value) => setRole(value === 'admin' ? 'admin' : 'user')}>
          <SelectTrigger aria-label="역할" className="w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent aria-label="역할">
            <SelectItem value="admin">관리자</SelectItem>
            <SelectItem value="user">사용자</SelectItem>
          </SelectContent>
        </Select>
      </SelectField>
      <div>
        <Button
          variant="outline"
          type="button"
          disabled={roleChange.isPending || role === member.role}
          onClick={() => roleChange.mutate()}
        >
          역할 저장
        </Button>
      </div>
      {roleChange.isError && <p role="alert">{catalogError(roleChange.error)}</p>}
      {member.role === 'admin' ? (
        <p>관리자 · 모든 프로젝트에 접근할 수 있습니다.</p>
      ) : (
        <>
          <fieldset>
            <legend>접근할 프로젝트</legend>
            {projects.map((project) => (
              <label key={project.id} className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={selected.includes(project.id)}
                  onChange={(event) => {
                    select(
                      event.target.checked ? [...selected, project.id] : selected.filter((id) => id !== project.id),
                    )
                  }}
                />
                {project.name}
              </label>
            ))}
            {projects.length === 0 && <p>프로젝트가 아직 없습니다.</p>}
          </fieldset>
          <div>
            <Button variant="outline" disabled={change.isPending}>
              접근 범위 저장
            </Button>
          </div>
          {change.isError && <p role="alert">{catalogError(change.error)}</p>}
          {change.isSuccess && <p role="status">프로젝트 접근 범위를 저장했습니다.</p>}
        </>
      )}
    </form>
  )
}

export function Permissions({ userId }: { userId: string }) {
  const users = useQuery(accessList(userId))
  const projects = useQuery({ ...projectList(userId), enabled: users.isSuccess })
  if (users.isError || projects.isError) return <p role="alert">{catalogError(users.error ?? projects.error)}</p>
  if (!users.data || !projects.data) return <p role="status">권한을 불러오는 중</p>
  return (
    <section className="stack">
      <h1>권한</h1>
      {users.data.map((member) => (
        <MemberAccess key={member.id} userId={userId} member={member} projects={projects.data} />
      ))}
    </section>
  )
}
