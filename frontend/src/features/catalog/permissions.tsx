import { type QueryCacheNotifyEvent, useQuery, useQueryClient, type UseQueryResult } from '@tanstack/react-query'
import { useEffect, useEffectEvent, useId, useLayoutEffect, useRef, useState } from 'react'

import { AccountError, isSessionExpired, tabUser } from '@/api/accounts'
import { accessList, catalogError, projectList, saveAccess, saveRole } from '@/api/catalog'
import { uncertain } from '@/api/rounds'
import type { ProjectView, UserAccess } from '@/api/schema.gen'
import { useAccessBlocked } from '@/domain/access-blocked'
import { ConnectionNotice } from '@/domain/connection-notice'
import { confirmSession, useEnvironment, useServerConnection } from '@/domain/environment-context'
import { offlineButton } from '@/domain/offline-button'
import { roleLabel } from '@/domain/role-label'
import { AccessDenied } from '@/ui/access-denied'
import { Button } from '@/ui/button'
import { Checkbox } from '@/ui/checkbox'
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
import { EmptyValue } from '@/ui/empty-value'
import { lockedButtonClass } from '@/ui/form'
import { PageHeader } from '@/ui/page-header'
import { RetryError } from '@/ui/retry-error'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

function isForbidden(error: unknown) {
  return error instanceof AccountError && error.code === 'FORBIDDEN'
}

function ProjectNames({ member, projects }: { member: UserAccess; projects: ProjectView[] }) {
  if (member.role === 'admin') return <>모든 프로젝트</>
  const names = projects.filter((project) => member.projectIds.includes(project.id)).map((project) => project.name)
  if (names.length === 0) return <EmptyValue />
  return <>{names.join(', ')}</>
}

const accessConflict = '다른 관리자가 먼저 바꿔서 저장하지 않았습니다. 체크를 확인하고 다시 저장하세요.'

function hasUnknownProjects(projects: ProjectView[], ids: Iterable<string>) {
  const known = new Set(projects.map(({ id }) => id))
  return [...ids].some((id) => !known.has(id))
}

function sameProjects(ids: Set<string>, projectIds: string[]) {
  return ids.size === projectIds.length && projectIds.every((id) => ids.has(id))
}

function remainingChanges(changes: Map<string, boolean>, ids: Set<string>) {
  const remaining = new Map([...changes].filter(([id, checked]) => ids.has(id) !== checked))
  return remaining.size === changes.size ? changes : remaining
}

type PermissionChange = Partial<Pick<UserAccess, 'role' | 'projectIds'>>

function PermissionEditor({
  member,
  projects,
  currentUserId,
  refreshSession,
  reloadSession,
  refetchMembers,
  refetchProjects,
  restoreFocus,
}: {
  member: UserAccess
  projects: ProjectView[]
  currentUserId: string
  refreshSession: () => Promise<void>
  reloadSession: () => Promise<void>
  refetchMembers: UseQueryResult<UserAccess[]>['refetch']
  refetchProjects: UseQueryResult<ProjectView[]>['refetch']
  restoreFocus: (event: Event) => void
}) {
  const queryClient = useQueryClient()
  const { reloadSession: confirmUserId } = useEnvironment()
  const heading = useRef<HTMLHeadingElement>(null)
  const accessSave = useRef<HTMLButtonElement>(null)
  const checkboxPrefix = useId()
  const noticeId = useId()
  const { writeBlocked, blockWrite } = useServerConnection(noticeId)
  const [roleDraft, setRoleDraft] = useState<UserAccess['role'] | null>(null)
  const [projectChanges, setProjectChanges] = useState(() => new Map<string, boolean>())
  const [accessReadError, setAccessReadError] = useState('')
  const [savingType, setSavingType] = useState<'role' | 'access' | null>(null)
  const savingRef = useRef(false)
  const pending = useRef<PermissionChange>({})
  const roleSave = useRef<HTMLButtonElement>(null)
  const [roleError, setRoleError] = useState('')
  const [accessError, setAccessError] = useState('')
  const [roleSaved, setRoleSaved] = useState(false)
  const [accessSaved, setAccessSaved] = useState(false)
  const saving = savingType !== null
  const role = roleDraft ?? member.role
  const selected = new Set(member.projectIds)
  for (const [id, checked] of projectChanges) {
    if (checked) selected.add(id)
    else selected.delete(id)
  }

  const addedProjectIds = [...projectChanges].filter(([, checked]) => checked).map(([id]) => id)
  const accessChanged = !sameProjects(selected, member.projectIds)
  const accessUnavailable = !!accessReadError || (!accessChanged && !accessError)
  const unknownProjects = hasUnknownProjects(projects, [...member.projectIds, ...addedProjectIds])

  async function reloadOwnRole(nextRole: UserAccess['role']) {
    if (member.id === currentUserId && nextRole === 'user') {
      await Promise.all([
        reloadSession(),
        queryClient.invalidateQueries({ queryKey: projectList(currentUserId).queryKey }),
      ])
    }
  }

  const onMemberList = useEffectEvent((event: QueryCacheNotifyEvent) => {
    if (event.type !== 'updated' || tabUser() !== currentUserId) return
    // 자기 역할을 늦게 낮춘 경우에도 목록 대신 세션에서 실제 역할을 확인한다.
    if (event.action.type === 'error' && isForbidden(event.action.error)) {
      const attempted = pending.current.role ?? (roleError && roleDraft)
      if (attempted) void reloadOwnRole(attempted)
      return
    }
    if (event.action.type !== 'success' || event.action.manual) return
    const { queryKey } = accessList(currentUserId)
    const latest = queryClient.getQueryData(queryKey)?.find(({ id }) => id === member.id)
    if (!latest) return

    // 초안은 매번 최신 목록과 비교하고, 저장 성공은 실패 뒤 처음 받은 목록으로만 확인한다.
    const sent = pending.current
    pending.current = {}
    const roleConfirmed = sent.role === latest.role
    if (roleDraft === latest.role) setRoleDraft(null)
    if (roleConfirmed || roleDraft === latest.role) setRoleError('')
    if (roleConfirmed) {
      setRoleSaved(true)
      void reloadOwnRole(latest.role)
    }

    const ids = new Set(latest.projectIds)
    const changes = remainingChanges(projectChanges, ids)
    if (changes !== projectChanges) setProjectChanges(changes)
    if (sent.projectIds && sameProjects(ids, sent.projectIds)) {
      setAccessError('')
      setAccessSaved(true)
    } else if (!sent.projectIds && changes.size === 0) {
      setAccessError((current) => (current === accessConflict ? current : ''))
    }
  })

  useLayoutEffect(() => {
    const cache = queryClient.getQueryCache()
    const { queryKey } = accessList(currentUserId)
    const query = cache.find({ queryKey })
    return cache.subscribe((event) => {
      if (event.query === query) onMemberList(event)
    })
  }, [queryClient, currentUserId])

  useLayoutEffect(() => {
    if (roleSaved && member.role === 'admin' && document.activeElement === document.body) {
      roleSave.current?.focus({ preventScroll: true })
    }
  }, [member.role, roleSaved])

  async function refreshAccess(retryButton?: HTMLButtonElement) {
    if (tabUser() !== currentUserId) return
    const [latestMembers, latestProjects] = await Promise.all([refetchMembers(), refetchProjects()])
    if (latestMembers.isError || latestProjects.isError) {
      setAccessReadError(catalogError(latestMembers.error ?? latestProjects.error))
      return
    }

    const latest = latestMembers.data?.find(({ id }) => id === member.id)
    const missing = hasUnknownProjects(latestProjects.data ?? [], [...(latest?.projectIds ?? []), ...addedProjectIds])
    if (!missing && latest && document.activeElement === retryButton) {
      const needsSave =
        latest.role !== 'admin' &&
        (!!accessError || [...projectChanges].some(([id, checked]) => checked !== latest.projectIds.includes(id)))
      const target = needsSave ? accessSave.current : heading.current
      target?.focus({ preventScroll: true })
    }
    setAccessReadError(missing ? catalogError(null) : '')
  }

  async function reflectSaved(patch: PermissionChange) {
    const key = accessList(currentUserId).queryKey
    await queryClient.cancelQueries({ queryKey: key })
    queryClient.setQueryData<UserAccess[]>(key, (current) =>
      current?.map((item) => (item.id === member.id ? { ...item, ...patch } : item)),
    )
    void queryClient.invalidateQueries({ queryKey: key })
  }

  async function handleSaveFailure(error: unknown, sent: PermissionChange) {
    const session = await confirmSession(error, currentUserId, confirmUserId)
    if (session.state === 'left') return
    if (isSessionExpired(error)) {
      await refreshSession()
      return
    }
    if (tabUser() !== currentUserId) return
    const setError = sent.role ? setRoleError : setAccessError
    setError(catalogError(session.state === 'failed' ? session.error : error))
    const needsReadback = uncertain(error)
    if (needsReadback) pending.current = { ...pending.current, ...sent }
    if (needsReadback || session.state === 'same') void refetchMembers()
  }

  async function submitRole() {
    const nextRole = roleDraft ?? member.role
    if (blockWrite() || savingRef.current || nextRole === member.role) return
    delete pending.current.role
    savingRef.current = true
    setSavingType('role')
    setRoleError('')
    setRoleSaved(false)
    try {
      await saveRole(member.id, nextRole)
      if (tabUser() !== currentUserId) return
      setRoleDraft(null)
      setRoleSaved(true)
      await reflectSaved({ role: nextRole })
      await reloadOwnRole(nextRole)
    } catch (error) {
      await handleSaveFailure(error, { role: nextRole })
    } finally {
      savingRef.current = false
      setSavingType(null)
    }
  }

  async function submitAccess(retryButton?: HTMLButtonElement) {
    if (savingRef.current || (!retryButton && (accessUnavailable || blockWrite()))) return
    if (!retryButton) {
      delete pending.current.projectIds
      setProjectChanges(remainingChanges(projectChanges, new Set(member.projectIds)))
      setAccessError('')
    }
    savingRef.current = true
    setSavingType('access')
    setAccessSaved(false)
    const nextProjectIds = projects.filter(({ id }) => selected.has(id)).map(({ id }) => id)
    try {
      // 체크 목록에 아직 보이지 않는 권한이 있다면 목록만 갱신하고 다시 확인할 기회를 준다.
      if (retryButton || unknownProjects) {
        if (!retryButton) setAccessError(accessConflict)
        await refreshAccess(retryButton)
        return
      }
      await saveAccess(member.id, { projectIds: nextProjectIds, expectedProjectIds: member.projectIds })
      if (tabUser() !== currentUserId) return
      setProjectChanges(new Map())
      setAccessSaved(true)
      await reflectSaved({ projectIds: nextProjectIds })
    } catch (error) {
      if (error instanceof AccountError && error.code === 'STALE_REVISION') {
        setAccessError(accessConflict)
        await refreshAccess()
      } else {
        await handleSaveFailure(error, { projectIds: nextProjectIds })
      }
    } finally {
      savingRef.current = false
      setSavingType(null)
    }
  }

  function chooseRole(value: string) {
    const nextRole = value === 'admin' ? 'admin' : 'user'
    setRoleDraft(nextRole === member.role && !pending.current.role ? null : nextRole)
    setRoleSaved(false)
    setRoleError('')
  }

  function toggleProject(projectId: string, checked: boolean) {
    const awaitingReadback = !!pending.current.projectIds
    setProjectChanges((current) => {
      const changes = new Map(current)
      if (checked === member.projectIds.includes(projectId) && !awaitingReadback) changes.delete(projectId)
      else changes.set(projectId, checked)
      return changes
    })
    setAccessSaved(false)
    if (!accessReadError) setAccessError('')
  }

  return (
    <DialogContent
      onCloseAutoFocus={restoreFocus}
      onEscapeKeyDown={(event) => {
        if (savingRef.current) event.preventDefault()
      }}
      onInteractOutside={(event) => {
        if (savingRef.current) event.preventDefault()
      }}
    >
      <DialogHeader>
        <DialogTitle ref={heading} tabIndex={-1}>
          권한 설정
        </DialogTitle>
        <DialogDescription className="break-all">{member.email}</DialogDescription>
      </DialogHeader>
      <ConnectionNotice id={noticeId} />
      <DialogBody>
        <div className="flex flex-col gap-4">
          <SelectField>
            역할
            <Select value={role} disabled={saving} onValueChange={chooseRole}>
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
              ref={roleSave}
              aria-disabled={saving || role === member.role}
              className={lockedButtonClass}
              onClick={() => void submitRole()}
              {...(writeBlocked && !saving && role !== member.role ? offlineButton('outline', noticeId) : undefined)}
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
                  {projects.map((project) => {
                    const checkboxId = `${checkboxPrefix}-${project.id}`
                    return (
                      <div key={project.id} className="flex min-w-0 items-center gap-2">
                        <Checkbox
                          id={checkboxId}
                          checked={selected.has(project.id)}
                          disabled={saving}
                          onCheckedChange={(checked) => toggleProject(project.id, checked === true)}
                        />
                        <label
                          htmlFor={checkboxId}
                          className="min-w-0 flex-1 cursor-pointer text-sm leading-5 font-normal break-words"
                        >
                          {project.name}
                        </label>
                      </div>
                    )
                  })}
                </div>
              )}
            </fieldset>
            <div>
              <Button
                variant="outline"
                type="button"
                ref={accessSave}
                aria-disabled={saving || accessUnavailable}
                className={lockedButtonClass}
                onClick={() => void submitAccess()}
                {...(writeBlocked && !saving && !accessUnavailable ? offlineButton('outline', noticeId) : undefined)}
              >
                접근 범위 저장
              </Button>
            </div>
            {accessError && <p role="alert">{accessError}</p>}
            {accessReadError && (
              <RetryError
                message={accessReadError}
                busy={saving}
                onRetry={(event) => void submitAccess(event.currentTarget)}
              />
            )}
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

export function Permissions({
  userId,
  isAdmin,
  refreshSession,
  reloadSession,
}: {
  userId: string
  isAdmin: boolean
  refreshSession: () => Promise<void>
  reloadSession: () => Promise<void>
}) {
  const { writeBlocked } = useServerConnection()
  const memberOptions = accessList(userId)
  const projectOptions = projectList(userId)
  const members = useQuery({ ...memberOptions, retry: false, enabled: isAdmin })
  const projects = useQuery({ ...projectOptions, retry: false, enabled: isAdmin })
  const membersAccess = useAccessBlocked(memberOptions.queryKey, members)
  const projectsAccess = useAccessBlocked(projectOptions.queryKey, projects)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [retrying, setRetrying] = useState(false)
  const retryingRef = useRef(false)
  const trigger = useRef<HTMLButtonElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)

  const forbidden = isAdmin && (isForbidden(members.error) || isForbidden(projects.error))
  const blocked = isAdmin && (membersAccess.blocked || projectsAccess.blocked)
  const dialogMember =
    !isAdmin || forbidden || blocked || editingId === null
      ? null
      : (members.data?.find((member) => member.id === editingId) ?? null)

  useEffect(() => {
    if (!isAdmin) heading.current?.focus()
  }, [isAdmin])

  // 사라진 계정의 편집 상태를 지워 목록에 다시 나타나도 창이 저절로 열리지 않게 한다.
  useEffect(() => {
    if (editingId === null) return
    if (!isAdmin || forbidden || blocked || (members.data && !members.data.some((member) => member.id === editingId))) {
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setEditingId(null)
    }
  }, [editingId, isAdmin, forbidden, blocked, members.data])

  function restoreFocus(event: Event) {
    const target = trigger.current?.isConnected ? trigger.current : heading.current
    if (!target) return
    event.preventDefault()
    target.focus()
  }

  async function retry() {
    if (retryingRef.current) return
    retryingRef.current = true
    setRetrying(true)
    try {
      const pending: Promise<unknown>[] = []
      if (members.isError) pending.push(members.refetch({ cancelRefetch: false }))
      if (projects.isError) pending.push(projects.refetch({ cancelRefetch: false }))
      await Promise.all(pending)
    } finally {
      retryingRef.current = false
      setRetrying(false)
    }
  }

  const hasData = !blocked && members.data !== undefined && projects.data !== undefined
  const failed = members.isError || projects.isError
  const loading =
    isAdmin && !forbidden && !hasData && (failed ? retrying || members.isFetching || projects.isFetching : true)
  const error = members.error ?? projects.error

  return (
    <section className="stack">
      <PageHeader>
        <h1 id="permissions-title" ref={heading} tabIndex={-1}>
          권한
        </h1>
      </PageHeader>
      {!isAdmin || forbidden ? (
        <AccessDenied />
      ) : (
        <>
          {loading && <p role="status">권한을 불러오는 중</p>}
          {!loading && failed && (
            <RetryError message={catalogError(error)} busy={retrying} onRetry={() => void retry()} />
          )}
          {hasData && (
            <div className="border-border bg-card overflow-hidden rounded-[14px] border">
              <Table aria-labelledby="permissions-title" className="min-w-[966px] table-fixed">
                <colgroup>
                  <col className="w-[318px]" />
                  <col className="w-[137px]" />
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
                      <TableCell>{roleLabel(member.role)}</TableCell>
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
                          {...(writeBlocked ? offlineButton('outline') : undefined)}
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
            reloadSession={reloadSession}
            refetchMembers={members.refetch}
            refetchProjects={projects.refetch}
            restoreFocus={restoreFocus}
          />
        )}
      </Dialog>
    </section>
  )
}
