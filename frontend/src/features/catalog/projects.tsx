import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import { ChevronLeft, Clock, InboxIcon, type LucideIcon, TriangleAlert } from 'lucide-react'
import {
  type FormEvent,
  type MouseEvent,
  type ReactNode,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from 'react'
import { toast } from 'sonner'

import { AccountError, isCovered, isSessionExpired, keepsAccount, mayFollowUp, type UnsentAction } from '@/api/accounts'
import {
  catalogError,
  createProject,
  managedProjects,
  projectDetail,
  projectList,
  renameProject,
  saveTargets,
} from '@/api/catalog'
import type { ManagedProject, ProjectDetail, TargetInput } from '@/api/schema.gen'
import { useAccessBlocked } from '@/domain/access-blocked'
import { confirmSession, useEnvironment, useServerConnection } from '@/domain/environment-context'
import { LeaveGuard } from '@/domain/leave-guard'
import { useLive } from '@/domain/live-context'
import { offlineButton } from '@/domain/offline-button'
import { SessionCovered, useUnsent } from '@/domain/unsent'
import { WriteLink } from '@/domain/write-link'
import { Alert, AlertDescription, AlertTitle } from '@/ui/alert'
import { Button } from '@/ui/button'
import { EmptyNotice } from '@/ui/empty-notice'
import { formText, lockedButtonClass } from '@/ui/form'
import { Input } from '@/ui/input'
import { revealErrorInMain } from '@/ui/main-scroll'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'
import { useMountedRef } from '@/ui/use-mounted-ref'

import { CategoryCard, type CategoryCardHandle } from './category-card'
import { ProjectAccessCard } from './project-access-card'

/** 세션을 확인하지 못한 경우에는 권한 안내 대신 저장 실패를 보인다. */
function projectFailure(userId: string, reloadSession: () => Promise<string | null>) {
  return async (error: Error): Promise<never> => {
    const session = await confirmSession(error, userId, reloadSession)
    throw session.state === 'failed' ? session.error : error
  }
}

interface Refusal {
  icon: LucideIcon
  title: string
  description?: string
}

function refusalNotice(error: unknown): Refusal | null {
  if (!(error instanceof AccountError)) return null
  if (error.code !== 'FORBIDDEN') return null
  return { icon: InboxIcon, title: '접근 권한이 없습니다.', description: '접근이 필요하면 관리자에게 문의하세요.' }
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

function ProjectPageTitle({ title }: { title: string }) {
  return (
    <div className="flex flex-col items-start">
      <Button asChild variant="ghost" size="sm" className="border-0 pr-2.5 pl-1.5">
        <Link to="/admin/projects">
          <ChevronLeft aria-hidden="true" className="size-3.5" />
          프로젝트
        </Link>
      </Button>
      <h1>{title}</h1>
    </div>
  )
}

function TargetAddresses({ project }: { project: ManagedProject }) {
  if (!project.defaultSutUrls)
    return (
      <>
        <span className="text-muted-foreground" aria-hidden="true">
          —
        </span>
        <span className="sr-only">없음</span>
      </>
    )
  return (
    <>
      {Object.entries(project.defaultSutUrls).map(([name, url]) => (
        <div key={name}>
          {name} · {url}
        </div>
      ))}
    </>
  )
}

export function Projects({ userId }: { userId: string }) {
  const query = useQuery({ ...managedProjects(userId), retry: false })
  const container = useRef<HTMLDivElement>(null)
  const refusal = refusalNotice(query.error)
  const loading = (query.isFetching && (query.isError || !query.data)) || (!query.isError && !query.data)

  function retry(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    void query.refetch({ cancelRefetch: false })
    container.current?.focus()
  }

  const loadingNotice = (
    <EmptyNotice
      bordered={false}
      icon={Clock}
      title="불러오는 중"
      description="목록이 표시될 때까지 잠시 기다려 주세요."
      role="status"
    />
  )

  let content: ReactNode
  if (refusal) {
    content = (
      <EmptyNotice
        bordered={false}
        icon={refusal.icon}
        title={refusal.title}
        description={refusal.description}
        role="alert"
      />
    )
  } else if (loading) {
    content = loadingNotice
  } else if (query.isError) {
    content = (
      <EmptyNotice
        bordered={false}
        icon={TriangleAlert}
        title="목록을 불러오지 못했습니다."
        description="연결 상태를 확인한 뒤 프로젝트 목록을 다시 불러오세요."
        role="alert"
        titleClassName="text-danger-foreground"
        action={
          <Button variant="outline" type="button" onClick={retry}>
            다시 시도
          </Button>
        }
      />
    )
  } else if (!query.data) {
    content = loadingNotice
  } else if (query.data.length === 0) {
    content = (
      <EmptyNotice
        bordered={false}
        icon={InboxIcon}
        title="아직 프로젝트가 없습니다."
        description="프로젝트를 만든 뒤 테스트할 대상을 등록하세요."
        action={
          <WriteLink button="default" to="/admin/projects/new">
            프로젝트 만들기
          </WriteLink>
        }
      />
    )
  } else {
    content = (
      <div className="bg-card min-w-0 overflow-hidden rounded-[14px] border">
        <Table className="min-w-[966px] table-fixed">
          <colgroup>
            <col className="w-[235px]" />
            <col className="w-[128px]" />
            <col className="w-[510px]" />
            <col className="w-[93px]" />
          </colgroup>
          <TableHeader>
            <TableRow>
              <TableHead scope="col">이름</TableHead>
              <TableHead scope="col">TC 번호 앞글자</TableHead>
              <TableHead scope="col">테스트 대상 주소</TableHead>
              <TableHead scope="col" className="text-center">
                TC
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {query.data.map((project) => (
              <TableRow key={project.id}>
                <TableHead scope="row" className="h-auto py-2 font-normal break-words whitespace-normal">
                  <Link
                    to="/admin/projects/$projectId"
                    params={{ projectId: project.id }}
                    className="text-foreground hover:underline"
                  >
                    {project.name}
                  </Link>
                </TableHead>
                <TableCell>{project.key}</TableCell>
                <TableCell className="break-words whitespace-normal">
                  <TargetAddresses project={project} />
                </TableCell>
                <TableCell className="text-center">{project.tcCount}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    )
  }

  const hasItems = !refusal && !loading && !query.isError && !!query.data && query.data.length > 0
  return (
    <section className="flex min-w-0 flex-1 flex-col gap-4">
      <div className="flex items-center justify-between gap-4">
        <h1>프로젝트</h1>
        {hasItems && (
          <WriteLink button="default" to="/admin/projects/new">
            프로젝트 만들기
          </WriteLink>
        )}
      </div>
      <div
        ref={container}
        tabIndex={-1}
        className="flex min-w-0 flex-1 flex-col gap-4 outline-none focus-visible:outline-none"
      >
        {content}
      </div>
    </section>
  )
}

const emptyTarget = { name: '', url: '', kind: 'none', testAccountRef: null } satisfies TargetInput

export function NewProject({ userId }: { userId: string }) {
  const navigate = useNavigate()
  const client = useQueryClient()
  const unsent = useUnsent(userId)
  const accessOptions = managedProjects(userId)
  const access = useQuery({ ...accessOptions, retry: false })
  const { blocked } = useAccessBlocked(accessOptions.queryKey, access)
  const [created, setCreated] = useState<string | null>(null)
  const [dirty, setDirty] = useState(false)
  const container = useRef<HTMLDivElement>(null)
  const keyInput = useRef<HTMLInputElement>(null)
  const submitting = useRef(false)
  const mounted = useMountedRef()
  const live = useLive()
  const { reloadSession } = useEnvironment()
  const { writeBlocked, blockWrite } = useServerConnection()
  /** 지금 보내는 쓰기다. */
  const sending = useRef<UnsentAction>('create')
  const action = useMutation({
    mutationFn: async (form: FormData) => {
      let id = created
      let lostDuringCreate = false
      if (id === null) {
        // 생성 응답이 복구 뒤에 와도 이 제출에서 테스트 대상 요청은 이어 보내지 않는다.
        const unsubscribe = live.subscribe(() => {
          lostDuringCreate ||= live.state().lost
        })
        id = (
          await createProject({ name: formText(form, 'name'), key: formText(form, 'key') })
            .finally(unsubscribe)
            .catch(projectFailure(userId, reloadSession))
        ).id
        if (mounted.current && keepsAccount(userId)) unsent.dismiss()
        setCreated(id)
        sending.current = 'save'
        void client.invalidateQueries({ queryKey: projectList(userId).queryKey })
      }
      const url = formText(form, 'url').trim()
      if (url) {
        // 만드는 사이 계정이 바뀌었거나 화면이 덮였으면 이어 보내지 않는다.
        if (!mayFollowUp(userId)) throw new AccountError('SESSION_EXPIRED', 0, 401)
        if (lostDuringCreate || live.state().lost) return null
        await saveTargets(id, {
          expectedVersion: 0,
          targets: [{ name: formText(form, 'target'), url, kind: 'none' }],
        }).catch(projectFailure(userId, reloadSession))
        void client.invalidateQueries({ queryKey: managedProjects(userId).queryKey })
      }
      return id
    },
    onSuccess: async (id) => {
      if (id === null || !mounted.current || !keepsAccount(userId)) return
      unsent.dismiss()
      await navigate({ to: '/admin/projects/$projectId', params: { projectId: id }, ignoreBlocker: true })
    },
    onError: (error) => {
      unsent.note(error, sending.current)
    },
    onSettled: () => {
      submitting.current = false
    },
  })
  const pending = action.isPending
  const targetsDeferred = action.isSuccess && action.data === null
  // 만료로 거절된 쓰기는 다시 로그인한 뒤에 알린다.
  const failure = isSessionExpired(action.error) ? '' : catalogError(action.error)
  const keyError =
    created === null && action.error instanceof AccountError && action.error.code === 'PROJECT_KEY_TAKEN' ? failure : ''
  useLayoutEffect(() => {
    if (!keyError || !keyInput.current) return
    keyInput.current.focus({ preventScroll: true })
    revealErrorInMain(keyInput.current, document.getElementById('project-key-error'))
  }, [keyError])
  const refusal = refusalNotice(access.error)
  const accessError = access.isError && !refusal
  const showForm = !blocked && access.data !== undefined
  // 폼이 사라지면 입력도 없다.
  if (!showForm && dirty) setDirty(false)
  /** 만든 뒤에는 테스트 대상만 남는다. 주소 없는 대상 이름은 저장하지 않는다. */
  function hasInput(form: FormData) {
    const url = formText(form, 'url') !== ''
    if (created !== null) return url
    return (
      url || formText(form, 'name') !== '' || formText(form, 'key') !== '' || formText(form, 'target') !== 'default'
    )
  }
  function retryAccess(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    void access.refetch({ cancelRefetch: false })
    container.current?.focus()
  }
  return (
    <section className="flex min-w-0 flex-1 flex-col gap-4">
      <ProjectPageTitle title="새 프로젝트" />
      <div
        ref={container}
        tabIndex={-1}
        className="flex min-w-0 flex-1 flex-col gap-4 outline-none focus-visible:outline-none"
      >
        {(access.isPending || (blocked && access.isSuccess)) && <p role="status">프로젝트 관리 권한을 확인하는 중</p>}
        {refusal && <p role="alert">{catalogError(access.error)}</p>}
        {accessError && <RetryError message={catalogError(access.error)} onRetry={retryAccess} />}
        {showForm && (
          <form
            className="bg-card flex flex-col gap-4 rounded-[14px] border p-4"
            onChange={(event) => setDirty(hasInput(new FormData(event.currentTarget)))}
            onSubmit={(event) => {
              event.preventDefault()
              if (blockWrite() || submitting.current || pending) return
              submitting.current = true
              action.mutate(new FormData(event.currentTarget))
            }}
          >
            <h2 className="text-base leading-6 font-semibold">프로젝트 정보</h2>
            <label>
              이름
              <Input name="name" maxLength={100} required readOnly={created !== null || pending} />
            </label>
            <label>
              TC 번호 앞글자
              <Input
                ref={keyInput}
                name="key"
                pattern="[A-Z][A-Z0-9]{1,11}"
                minLength={2}
                maxLength={12}
                required
                readOnly={created !== null || pending}
                aria-invalid={!!keyError || undefined}
                aria-describedby={keyError ? 'project-key-error project-key-help' : 'project-key-help'}
                onChange={() => {
                  if (keyError) action.reset()
                }}
              />
            </label>
            {keyError && (
              <p id="project-key-error" role="alert" className="text-destructive">
                {keyError}
              </p>
            )}
            <p id="project-key-help" className="text-muted-foreground text-xs leading-4">
              영문 대문자로 시작 · 대문자와 숫자 2~12자 · 생성 후 변경 불가
            </p>
            <fieldset>
              <legend className="text-sm leading-5 font-medium">첫 테스트 대상 (선택)</legend>
              <div className="flex flex-col gap-3 pt-3">
                <label>
                  대상 이름
                  <Input name="target" defaultValue="default" pattern="[a-z][a-z0-9_]*" required readOnly={pending} />
                </label>
                <label>
                  SUT 주소
                  <Input name="url" type="url" placeholder="https://test.example.org" readOnly={pending} />
                </label>
              </div>
            </fieldset>
            {(targetsDeferred || (action.isError && !keyError && (created !== null || failure !== ''))) && (
              <p role="alert">
                {created ? '프로젝트를 만들었습니다. 테스트 대상만 다시 저장할 수 있습니다. ' : ''}
                {action.isError && failure}
              </p>
            )}
            <div className="flex items-center gap-3">
              <Button
                aria-disabled={pending || undefined}
                className={lockedButtonClass}
                {...(writeBlocked && !pending ? offlineButton() : undefined)}
              >
                {created ? '테스트 대상 저장' : '만들기'}
              </Button>
              {created && (
                <Link to="/admin/projects/$projectId" params={{ projectId: created }}>
                  프로젝트 열기
                </Link>
              )}
            </div>
          </form>
        )}
      </div>
      <LeaveGuard dirty={dirty} />
    </section>
  )
}

interface TargetsDraft {
  version: number
  targets: TargetInput[]
  /** 고치기 시작한 때의 목록. */
  base?: TargetInput[]
}

interface TargetsConflict {
  status: 'open' | 'reloading' | 'error'
}

function sameTargets(left: TargetInput[], right: TargetInput[]) {
  const values = (targets: TargetInput[]) =>
    JSON.stringify(
      targets.map((target) => [target.name, target.url, target.kind ?? 'none', target.testAccountRef ?? '']),
    )
  return values(left) === values(right)
}

function Targets({
  item,
  userId,
  reload,
  onDirtyChange,
}: {
  item: ProjectDetail
  userId: string
  reload: () => Promise<boolean>
  onDirtyChange: (dirty: boolean) => void
}) {
  const client = useQueryClient()
  const unsent = useUnsent(userId)
  const covered = useContext(SessionCovered)
  const savedNotice = useRef(false)
  const saved = item.sutTargets
  const savedVersion = saved?.version ?? 0
  const savedTargets = saved?.targets ?? []
  const [draft, setDraft] = useState<TargetsDraft | null>(null)
  const [conflict, setConflict] = useState<TargetsConflict | null>(null)
  const [accountOpen, setAccountOpen] = useState<number | null>(null)
  const { reloadSession } = useEnvironment()
  const { writeBlocked, blockWrite } = useServerConnection()
  const submitting = useRef(false)
  const reloading = useRef(false)
  const mounted = useRef(true)
  const focusOrigin = useRef<Element | null>(null)
  const focusHeading = useRef(false)
  const focusReloaded = useRef(false)
  const heading = useRef<HTMLHeadingElement>(null)
  const reloadButton = useRef<HTMLButtonElement>(null)
  const addButton = useRef<HTMLButtonElement>(null)
  const removeButtons = useRef(new Map<number, HTMLButtonElement>())
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])
  const targets = draft ? draft.targets : savedTargets
  const baseVersion = draft ? draft.version : savedVersion
  const conflictLocked = conflict !== null
  const dirty = draft !== null && !sameTargets(draft.targets, savedTargets)
  useEffect(() => {
    onDirtyChange(dirty)
    return () => onDirtyChange(false)
  }, [dirty, onDirtyChange])
  const action = useMutation({
    mutationFn: (body: TargetsDraft) =>
      saveTargets(item.id, { expectedVersion: body.version, targets: body.targets }).catch(
        projectFailure(userId, reloadSession),
      ),
    onSuccess: (updated) => {
      client.setQueryData<ProjectDetail>(projectDetail(userId, item.id).queryKey, (current) =>
        !current
          ? current
          : current.sutTargets && current.sutTargets.version > updated.version
            ? current
            : {
                ...current,
                defaultSutUrls: updated.targets.length
                  ? Object.fromEntries(updated.targets.map((target) => [target.name, target.url]))
                  : null,
                sutTargets: updated,
              },
      )
      void client.invalidateQueries({ queryKey: projectDetail(userId, item.id).queryKey })
      void client.invalidateQueries({ queryKey: managedProjects(userId).queryKey })
      if (!mounted.current) return
      setDraft(null)
      setConflict(null)
      unsent.dismiss()
      savedNotice.current = true
    },
    onError: (error, body) => {
      if (unsent.note(error, 'save')) return
      if (!(error instanceof AccountError) || error.code !== 'STALE_REVISION') return
      void client.invalidateQueries({ queryKey: projectDetail(userId, item.id).queryKey })
      if (!mounted.current) return
      setAccountOpen(null)
      setDraft((old) => old ?? { version: body.version, targets: body.targets })
      setConflict({ status: 'open' })
    },
    onSettled: () => {
      submitting.current = false
    },
  })
  const pending = action.isPending
  // 덮개가 사라질 때까지 알림을 이 화면에만 둔다. 계정이나 접근 권한이 바뀌어 화면이 내려가면 함께 버린다.
  useEffect(() => {
    if (!action.isSuccess || !savedNotice.current || covered || isCovered()) return
    savedNotice.current = false
    if (keepsAccount(userId)) toast('테스트 대상 목록을 저장했습니다.')
  }, [action.isSuccess, covered, userId])
  useEffect(() => {
    if (conflict?.status !== 'open') return
    const target = reloadButton.current
    if (!target) return
    const active = document.activeElement
    if (
      active !== null &&
      active !== document.body &&
      active !== focusOrigin.current &&
      active instanceof HTMLElement &&
      active.isConnected
    )
      return
    target.focus()
  }, [conflict])
  useEffect(() => {
    if (!focusHeading.current || conflict !== null) return
    focusHeading.current = false
    const active = document.activeElement
    const fromButton = focusReloaded.current
    focusReloaded.current = false
    if (!fromButton && active !== document.body && active !== document.documentElement) return
    heading.current?.focus()
  }, [conflict])
  const staleError = action.error instanceof AccountError && action.error.code === 'STALE_REVISION'
  function updateTargets(update: (current: TargetInput[]) => TargetInput[]) {
    setDraft((old) => {
      const current = old ?? { version: savedVersion, targets: savedTargets, base: savedTargets }
      const next = update(current.targets)
      // 원래대로 되돌리면 초안을 비워 다시 읽은 목록을 따른다.
      if (sameTargets(next, savedTargets) || (current.base && sameTargets(next, current.base))) return null
      return { ...current, targets: next }
    })
  }
  const edit = (index: number, patch: Partial<TargetInput>) =>
    updateTargets((old) => old.map((target, i) => (i === index ? { ...target, ...patch } : target)))
  function reloadLatest() {
    if (reloading.current || !conflict) return
    reloading.current = true
    setConflict((old) => (old ? { ...old, status: 'reloading' } : old))
    void reload()
      .then((ok) => {
        if (!mounted.current) return
        if (ok) {
          focusHeading.current = true
          focusReloaded.current = document.activeElement === reloadButton.current
          setDraft(null)
          setConflict(null)
        } else {
          setConflict((old) => (old ? { ...old, status: 'error' } : old))
        }
      })
      .finally(() => {
        reloading.current = false
      })
  }
  return (
    <form
      className="stack"
      onSubmit={(event) => {
        event.preventDefault()
        if (blockWrite() || submitting.current || pending || conflictLocked) return
        submitting.current = true
        focusOrigin.current = document.activeElement
        action.mutate({ version: baseVersion, targets })
      }}
    >
      <h2 ref={heading} tabIndex={-1} className="outline-none focus-visible:outline-none">
        테스트 대상
      </h2>
      {conflict && (
        <Alert
          id="targets-conflict"
          tabIndex={-1}
          aria-labelledby="targets-conflict-title"
          aria-describedby="targets-conflict-body"
        >
          <AlertTitle id="targets-conflict-title" className="text-base leading-6 font-semibold">
            저장 충돌
          </AlertTitle>
          <AlertDescription id="targets-conflict-body" className="[overflow-wrap:anywhere]">
            다른 곳에서 테스트 대상 목록을 바꿨습니다. 최신 목록을 불러오면 이 화면에서 입력한 변경 사항이 모두
            사라집니다.
          </AlertDescription>
          {conflict.status === 'error' && <p className="[overflow-wrap:anywhere]">최신 목록을 불러오지 못했습니다.</p>}
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <Button
              ref={reloadButton}
              variant="outline"
              type="button"
              aria-disabled={conflict.status === 'reloading' || undefined}
              className={lockedButtonClass}
              onClick={(event) => {
                if (conflict.status === 'reloading') {
                  event.preventDefault()
                  return
                }
                reloadLatest()
              }}
            >
              최신 목록 다시 불러오기
            </Button>
          </div>
        </Alert>
      )}
      {targets.map((target, index) => (
        <fieldset className="stack rounded-md border p-3" key={index}>
          <legend>테스트 대상 {index + 1}</legend>
          <label>
            대상 이름
            <Input
              pattern="[a-z][a-z0-9_]*"
              required
              value={target.name}
              readOnly={conflictLocked || pending}
              onChange={(event) => edit(index, { name: event.target.value })}
            />
          </label>
          <label>
            SUT 주소
            <Input
              type="url"
              required
              value={target.url}
              readOnly={conflictLocked || pending}
              onChange={(event) => edit(index, { url: event.target.value })}
            />
          </label>
          <SelectField>
            테스트 계정
            <Select
              value={target.kind ?? 'none'}
              disabled={pending}
              open={accountOpen === index && !conflictLocked && !pending}
              onOpenChange={(open) => setAccountOpen(open && !conflictLocked && !pending ? index : null)}
              onValueChange={(value) => {
                if (conflictLocked || pending) return
                setAccountOpen(null)
                edit(index, { kind: value as TargetInput['kind'], testAccountRef: null })
              }}
            >
              <SelectTrigger
                aria-label="테스트 계정"
                aria-disabled={conflictLocked || pending || undefined}
                className={`w-full ${lockedButtonClass}`}
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent aria-label="테스트 계정">
                <SelectItem value="none">없음</SelectItem>
                <SelectItem value="account">계정</SelectItem>
                <SelectItem value="api_key">API 키</SelectItem>
              </SelectContent>
            </Select>
          </SelectField>
          {target.kind && target.kind !== 'none' && (
            <label>
              비밀 참조
              <Input
                required
                pattern="secret://[A-Z][A-Z0-9_]{1,127}"
                placeholder="secret://QA_SUT_ACCOUNT"
                value={target.testAccountRef ?? ''}
                readOnly={conflictLocked || pending}
                onChange={(event) => edit(index, { testAccountRef: event.target.value })}
              />
            </label>
          )}
          <div>
            <Button
              ref={(button) => {
                if (button) removeButtons.current.set(index, button)
                else removeButtons.current.delete(index)
              }}
              variant="outline"
              type="button"
              disabled={pending}
              aria-disabled={conflictLocked || undefined}
              className={lockedButtonClass}
              onClick={(event) => {
                if (conflictLocked) {
                  event.preventDefault()
                  return
                }
                // 인덱스로 그리는 중간 행은 다음 대상의 버튼으로 그대로 이어진다.
                if (index === targets.length - 1 && event.currentTarget === document.activeElement) {
                  const next = removeButtons.current.get(index - 1) ?? addButton.current
                  next?.focus()
                }
                updateTargets((old) => old.filter((_, i) => i !== index))
              }}
            >
              대상 제거
            </Button>
          </div>
        </fieldset>
      ))}
      <div className="flex gap-3">
        <Button
          ref={addButton}
          variant="outline"
          type="button"
          disabled={pending}
          aria-disabled={conflictLocked || undefined}
          className={lockedButtonClass}
          onClick={(event) => {
            if (conflictLocked) {
              event.preventDefault()
              return
            }
            updateTargets((old) => [...old, emptyTarget])
          }}
        >
          대상 추가
        </Button>
        <Button
          aria-disabled={pending || conflictLocked || undefined}
          className={lockedButtonClass}
          onClick={(event) => {
            if (pending || conflictLocked) event.preventDefault()
          }}
          {...(writeBlocked && !pending && !conflictLocked ? offlineButton() : undefined)}
        >
          목록 저장
        </Button>
      </div>
      {action.isError && !staleError && !isSessionExpired(action.error) && (
        <p role="alert">{catalogError(action.error)}</p>
      )}
    </form>
  )
}

function ProjectNotFound() {
  return <EmptyNotice icon={InboxIcon} title="프로젝트를 찾을 수 없습니다." role="alert" bordered={false} />
}

export function ProjectEditor({
  userId,
  projectId,
  reloadSession,
}: {
  userId: string
  projectId: string
  reloadSession: () => Promise<string | null>
}) {
  const client = useQueryClient()
  const { writeBlocked, blockWrite } = useServerConnection()
  const unsent = useUnsent(userId)
  const options = projectDetail(userId, projectId)
  const query = useQuery({ ...options, retry: false })
  const { denied, blocked } = useAccessBlocked(options.queryKey, query)
  const container = useRef<HTMLDivElement>(null)
  const saveName = useRef<HTMLButtonElement>(null)
  const submitting = useRef(false)
  // 고치지 않은 칸은 `null`이라 다시 읽은 이름을 따른다.
  const [nameDraft, setNameDraft] = useState<string | null>(null)
  const mutation = useMutation({
    mutationFn: (name: string) => renameProject(projectId, name).catch(projectFailure(userId, reloadSession)),
    onSuccess: (result, name) => {
      if (!keepsAccount(userId)) return
      unsent.dismiss()
      // 서버가 다듬은 이름을 보인다. 보낸 뒤 더 고친 입력은 둔다.
      setNameDraft((current) => (current === name ? result.name : current))
      const detailKey = projectDetail(userId, projectId).queryKey
      client.setQueryData<ProjectDetail>(detailKey, (current) => {
        if (!current) return result
        if (current.sutTargets && (!result.sutTargets || current.sutTargets.version > result.sutTargets.version))
          return { ...result, defaultSutUrls: current.defaultSutUrls, sutTargets: current.sutTargets }
        return result
      })
      void client.invalidateQueries({ queryKey: detailKey })
      void client.invalidateQueries({ queryKey: projectList(userId).queryKey })
      if (saveName.current) toast('프로젝트 이름을 저장했습니다.')
    },
    onError: (error) => {
      unsent.note(error, 'save')
    },
    onSettled: () => {
      submitting.current = false
    },
  })
  const failed = query.isError
  const fatal = failed && denied
  const item = blocked ? undefined : query.data
  if (nameDraft !== null && (!item || (!mutation.isPending && nameDraft === item.name))) setNameDraft(null)
  const [targetsDirty, setTargetsDirty] = useState(false)
  const [categoryDirty, setCategoryDirty] = useState(false)
  const categoryCard = useRef<CategoryCardHandle>(null)
  const nameDirty = !!item && nameDraft !== null && nameDraft !== item.name
  const loading = query.isPending || (blocked && query.isSuccess)
  const title = item?.name ?? '프로젝트 상세'
  const notFound =
    query.error instanceof AccountError &&
    (query.error.code === 'NOT_FOUND' || (query.error.status === 422 && query.data === undefined))
  const generalError = failed && !fatal && !notFound
  function retry(event: MouseEvent<HTMLButtonElement>) {
    if (event.detail > 1) return
    void query.refetch({ cancelRefetch: false })
    container.current?.focus()
  }
  function rename(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (blockWrite() || submitting.current || mutation.isPending) return
    submitting.current = true
    mutation.mutate(formText(new FormData(event.currentTarget), 'name'))
  }
  async function reloadDetail() {
    const result = await query.refetch({ cancelRefetch: false })
    return result.isSuccess && result.data?.sutTargets != null
  }
  return (
    <section className="flex min-w-0 flex-1 flex-col gap-4">
      <ProjectPageTitle title={title} />
      <div
        ref={container}
        tabIndex={-1}
        className="flex min-w-0 flex-1 flex-col gap-4 outline-none focus-visible:outline-none"
      >
        {loading && <p role="status">프로젝트를 불러오는 중</p>}
        {failed && notFound && <ProjectNotFound />}
        {failed && fatal && !notFound && <p role="alert">{catalogError(query.error)}</p>}
        {generalError && <RetryError message={catalogError(query.error)} onRetry={retry} />}
        {item &&
          (item.sutTargets === null ? (
            <p role="alert">프로젝트 관리 권한이 없습니다.</p>
          ) : (
            <>
              <form className="stack" onSubmit={rename}>
                <label>
                  프로젝트 이름
                  <Input
                    name="name"
                    maxLength={100}
                    required
                    value={nameDraft ?? item.name}
                    onChange={(event) => setNameDraft(event.target.value)}
                  />
                </label>
                <div>
                  <Button
                    ref={saveName}
                    variant="outline"
                    aria-disabled={mutation.isPending || undefined}
                    className={lockedButtonClass}
                    {...(writeBlocked && !mutation.isPending ? offlineButton('outline') : undefined)}
                  >
                    프로젝트 이름 저장
                  </Button>
                </div>
              </form>
              {mutation.isError && !isSessionExpired(mutation.error) && (
                <p role="alert">{catalogError(mutation.error)}</p>
              )}
              <dl className="rounded-lg border bg-white p-4">
                <dt>TC 번호 앞글자</dt>
                <dd className="font-semibold">{item.key}</dd>
              </dl>
              <Targets item={item} userId={userId} reload={reloadDetail} onDirtyChange={setTargetsDirty} />
              <CategoryCard
                ref={categoryCard}
                key={item.id}
                userId={userId}
                projectId={item.id}
                reloadSession={reloadSession}
                onDirtyChange={setCategoryDirty}
              />
              <ProjectAccessCard userId={userId} projectId={item.id} />
              <div>
                <Link to="/tcs" search={{ project: item.key }}>
                  TC 열기
                </Link>{' '}
                ·{' '}
                <Link to="/tools" search={{ project: item.key }}>
                  Tool 정의 열기
                </Link>
              </div>
            </>
          ))}
      </div>
      <LeaveGuard
        dirty={nameDirty || targetsDirty || categoryDirty}
        onBlock={() => categoryCard.current?.closeDialogForLeave() ?? null}
      />
    </section>
  )
}
