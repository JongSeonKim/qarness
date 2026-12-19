import { useQuery, useQueryClient } from '@tanstack/react-query'
import { type MouseEvent, useEffect, useRef, useState } from 'react'

import { AccountError } from '@/api/accounts'
import { accessList, catalogError, projectList, saveAccess, saveRole } from '@/api/catalog'
import type { ProjectView, UserAccess } from '@/api/schema.gen'
import { AccessDenied } from '@/ui/access-denied'
import { Button } from '@/ui/button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/ui/dialog'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

function EmptyValue() {
  return (
    <>
      <span aria-hidden="true">—</span>
      <span className="sr-only">없음</span>
    </>
  )
}

function isForbidden(error: unknown) {
  return error instanceof AccountError && error.code === 'FORBIDDEN'
}

function ProjectNames({ member, projects }: { member: UserAccess; projects: ProjectView[] }) {
  if (member.role === 'admin') return <>모든 프로젝트</>
  const names = projects.filter((project) => member.projectIds.includes(project.id)).map((project) => project.name)
  if (names.length === 0) return <EmptyValue />
  return <>{names.join(', ')}</>
}

function RetryError({
  message,
  onRetry,
}: {
  message: string
  onRetry: (event: MouseEvent<HTMLButtonElement>) => void
}) {
  return (
    <div className="flex flex-wrap items-center gap-3">
      <p role="alert">{message}</p>
      <Button variant="outline" type="button" onClick={onRetry}>
        다시 시도
      </Button>
    </div>
  )
}

function PermissionEditor({
  member,
  projects,
  currentUserId,
  refreshSession,
  restoreFocus,
}: {
  member: UserAccess
  projects: ProjectView[]
  currentUserId: string
  refreshSession: () => Promise<void>
  restoreFocus: (event: Event) => void
}) {
  const queryClient = useQueryClient()
  const [role, setRole] = useState<UserAccess['role']>(member.role)
  const [selected, setSelected] = useState<string[]>(member.projectIds)
  const [roleSaving, setRoleSaving] = useState(false)
  const [accessSaving, setAccessSaving] = useState(false)
  const [roleError, setRoleError] = useState('')
  const [accessError, setAccessError] = useState('')
  const [roleSaved, setRoleSaved] = useState(false)
  const [accessSaved, setAccessSaved] = useState(false)
  const saving = roleSaving || accessSaving

  async function submitRole() {
    if (roleSaving || role === member.role) return
    setRoleSaving(true)
    setRoleError('')
    setRoleSaved(false)
    try {
      await saveRole(member.id, role)
      if (member.id === currentUserId && role === 'user') {
        await refreshSession()
        return
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: accessList(currentUserId).queryKey }),
        queryClient.invalidateQueries({ queryKey: ['users', currentUserId] }),
      ])
      setRoleSaved(true)
    } catch (error) {
      setRoleError(catalogError(error))
    } finally {
      setRoleSaving(false)
    }
  }

  async function submitAccess() {
    if (accessSaving) return
    setAccessSaving(true)
    setAccessError('')
    setAccessSaved(false)
    try {
      await saveAccess(member.id, selected)
      await queryClient.invalidateQueries({ queryKey: accessList(currentUserId).queryKey })
      setAccessSaved(true)
    } catch (error) {
      setAccessError(catalogError(error))
    } finally {
      setAccessSaving(false)
    }
  }

  function chooseRole(value: string) {
    setRole(value === 'admin' ? 'admin' : 'user')
    setRoleSaved(false)
    setAccessSaved(false)
  }

  function toggleProject(projectId: string, checked: boolean) {
    setSelected((current) => (checked ? [...current, projectId] : current.filter((id) => id !== projectId)))
    setRoleSaved(false)
    setAccessSaved(false)
  }

  return (
    <DialogContent
      onCloseAutoFocus={restoreFocus}
      onEscapeKeyDown={(event) => {
        if (saving) event.preventDefault()
      }}
      onInteractOutside={(event) => {
        if (saving) event.preventDefault()
      }}
    >
      <DialogHeader>
        <DialogTitle>권한 설정</DialogTitle>
        <DialogDescription className="break-all">{member.email}</DialogDescription>
      </DialogHeader>
      <DialogBody>
        <div className="flex flex-col gap-4">
          <SelectField>
            역할
            <Select value={role} disabled={roleSaving} onValueChange={chooseRole}>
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
              disabled={roleSaving || role === member.role}
              onClick={() => void submitRole()}
            >
              역할 저장
            </Button>
          </div>
          {roleError && <p role="alert">{roleError}</p>}
          {roleSaved && <p role="status">역할을 저장했습니다.</p>}
        </div>
        {member.role === 'admin' ? (
          <p>관리자 · 모든 프로젝트에 접근할 수 있습니다.</p>
        ) : (
          <>
            <fieldset className="flex min-w-0 flex-col gap-2 rounded-[10px] border p-3">
              <legend className="sr-only">접근할 프로젝트</legend>
              <p aria-hidden="true" className="text-sm leading-5 font-medium">
                접근할 프로젝트
              </p>
              {projects.length === 0 ? (
                <p>프로젝트가 아직 없습니다.</p>
              ) : (
                <div className="flex min-w-0 flex-col gap-2">
                  {projects.map((project) => (
                    <label key={project.id} className="flex min-w-0 items-center gap-2 font-normal">
                      <input
                        type="checkbox"
                        checked={selected.includes(project.id)}
                        disabled={accessSaving}
                        onChange={(event) => toggleProject(project.id, event.target.checked)}
                      />
                      <span className="min-w-0 break-words">{project.name}</span>
                    </label>
                  ))}
                </div>
              )}
            </fieldset>
            <div>
              <Button variant="outline" type="button" disabled={accessSaving} onClick={() => void submitAccess()}>
                접근 범위 저장
              </Button>
            </div>
            {accessError && <p role="alert">{accessError}</p>}
            {accessSaved && <p role="status">프로젝트 접근 범위를 저장했습니다.</p>}
          </>
        )}
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button variant="outline" disabled={saving}>
            닫기
          </Button>
        </DialogClose>
      </DialogFooter>
    </DialogContent>
  )
}

export function Permissions({ userId, refreshSession }: { userId: string; refreshSession: () => Promise<void> }) {
  const members = useQuery(accessList(userId))
  const projects = useQuery(projectList(userId))
  const [editingId, setEditingId] = useState<string | null>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)

  const forbidden = isForbidden(members.error) || isForbidden(projects.error)
  const dialogMember =
    forbidden || editingId === null ? null : (members.data?.find((member) => member.id === editingId) ?? null)

  // 사라진 계정의 편집 상태를 지워 목록에 다시 나타나도 창이 저절로 열리지 않게 한다.
  useEffect(() => {
    if (editingId === null) return
    if (forbidden || (members.data && !members.data.some((member) => member.id === editingId))) {
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setEditingId(null)
    }
  }, [editingId, forbidden, members.data])

  function restoreFocus(event: Event) {
    const target = trigger.current?.isConnected ? trigger.current : heading.current
    if (!target) return
    event.preventDefault()
    target.focus()
  }

  function retry(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    if (members.isError) void members.refetch({ cancelRefetch: false })
    if (projects.isError) void projects.refetch({ cancelRefetch: false })
  }

  const hasData = members.data !== undefined && projects.data !== undefined
  const failed = members.isError || projects.isError
  const loading = !forbidden && !hasData && (failed ? members.isFetching || projects.isFetching : true)
  const error = members.error ?? projects.error

  return (
    <section className="stack">
      <h1 id="permissions-title" ref={heading} tabIndex={-1}>
        권한
      </h1>
      {forbidden ? (
        <AccessDenied />
      ) : (
        <>
          {loading && <p role="status">권한을 불러오는 중</p>}
          {!loading && failed && <RetryError message={catalogError(error)} onRetry={retry} />}
          {hasData && (
            <div className="border-border bg-card overflow-hidden rounded-[14px] border">
              <Table aria-labelledby="permissions-title" className="min-w-[966px] table-fixed">
                <colgroup>
                  <col className="w-[310px]" />
                  <col className="w-[145px]" />
                  <col className="w-[360px]" />
                  <col className="w-[151px]" />
                </colgroup>
                <TableHeader>
                  <TableRow>
                    <TableHead scope="col">이메일</TableHead>
                    <TableHead scope="col">역할</TableHead>
                    <TableHead scope="col">접근 프로젝트</TableHead>
                    <TableHead scope="col">동작</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {members.data.map((member) => (
                    <TableRow key={member.id}>
                      <TableHead scope="row" className="py-2 font-normal break-all whitespace-normal">
                        {member.email}
                        {member.id === userId && ' 나'}
                      </TableHead>
                      <TableCell>{member.role === 'admin' ? '관리자' : '사용자'}</TableCell>
                      <TableCell className="break-words whitespace-normal">
                        <ProjectNames member={member} projects={projects.data} />
                      </TableCell>
                      <TableCell>
                        <Button
                          variant="outline"
                          size="sm"
                          aria-label={`${member.email} 권한 설정`}
                          onClick={(event) => {
                            trigger.current = event.currentTarget
                            setEditingId(member.id)
                          }}
                        >
                          권한 설정
                        </Button>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </>
      )}
      <Dialog
        open={dialogMember !== null}
        onOpenChange={(active) => {
          if (!active) setEditingId(null)
        }}
      >
        {dialogMember && (
          <PermissionEditor
            key={dialogMember.id}
            member={dialogMember}
            projects={projects.data ?? []}
            currentUserId={userId}
            refreshSession={refreshSession}
            restoreFocus={restoreFocus}
          />
        )}
      </Dialog>
    </section>
  )
}
