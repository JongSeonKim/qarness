import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Ellipsis } from 'lucide-react'
import { type FormEvent, useEffect, useId, useRef, useState } from 'react'
import { toast } from 'sonner'

import { AccountError, createUser, disableUser, reactivateUser, reissuePassword, tabUser } from '@/api/accounts'
import { projectList } from '@/api/catalog'
import { uncertain } from '@/api/rounds'
import type { TemporaryPassword, User } from '@/api/schema.gen'
import { userRoster } from '@/api/user-roster'
import { useAccessBlocked } from '@/domain/access-blocked'
import { ConnectionNotice } from '@/domain/connection-notice'
import { confirmSession, useEnvironment, useServerConnection } from '@/domain/environment-context'
import { roleLabel } from '@/domain/role-label'
import { AccessDenied } from '@/ui/access-denied'
import { Badge } from '@/ui/badge'
import { Button } from '@/ui/button'
import { Checkbox } from '@/ui/checkbox'
import { formatDateTime, formatMonthDayTime } from '@/ui/date-time'
import { Dialog, DialogBody, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/ui/dialog'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/ui/dropdown-menu'
import { EmptyValue } from '@/ui/empty-value'
import { formText } from '@/ui/form'
import { Input } from '@/ui/input'
import { PageHeader } from '@/ui/page-header'
import { RetryError } from '@/ui/retry-error'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/ui/tooltip'

import { ConfirmFooter } from './confirm-footer'
import { SecretResult } from './secret-result'
import { useSecretResult } from './use-secret-result'

type ConfirmAction = 'disable' | 'reset' | 'reactivate'
/** 확인 창에서 거절된 까닭이다. */
type Rejection = 'changed' | 'targetDisabled' | 'alreadyDisabled' | 'assignee'
interface ConfirmIntent {
  type: 'confirm'
  action: ConfirmAction
  user: User
  rejection: Rejection | null
}
type Intent =
  | { type: 'create' }
  | ConfirmIntent
  | { type: 'result'; action: 'create' | 'reset' | 'reactivate'; value: TemporaryPassword; email: string }

const staleNotice = '사용자 정보가 바뀌었습니다. 최신 목록에서 다시 확인하세요.'

const confirmMeta = {
  disable: {
    title: '사용자를 비활성화할까요?',
    submit: '비활성화',
    changed: '그사이 계정 정보가 바뀌어 비활성화하지 않았습니다. 계속하려면 「비활성화」를 다시 누르세요.',
  },
  reset: {
    title: '암호를 재설정할까요?',
    submit: '암호 재설정',
    changed: '그사이 계정 정보가 바뀌어 암호를 재설정하지 않았습니다. 계속하려면 「암호 재설정」을 다시 누르세요.',
  },
  reactivate: {
    title: '사용자를 재활성화할까요?',
    submit: '재활성화',
    changed: '그사이 계정 정보가 바뀌어 재활성화하지 않았습니다. 계속하려면 「재활성화」를 다시 누르세요.',
  },
} as const

const resultTitles = {
  create: '사용자를 만들었습니다',
  reset: '암호를 재설정했습니다',
  reactivate: '사용자를 재활성화했습니다',
} as const

function ConfirmDescription({ intent: { action, user, rejection } }: { intent: ConfirmIntent }) {
  return (
    <DialogDescription asChild className="text-foreground">
      <div className="flex flex-col gap-4">
        <p>
          <span className="font-bold break-all">{user.email}</span>
          {' · '}
          {roleLabel(user.role)}
        </p>
        {rejection === 'assignee' ? (
          <p>
            이 사용자만 담당하는 확정 전 회차를 맡을 사람이 없습니다. 회차에서 담당자를 추가한 뒤 다시 비활성화하세요.
          </p>
        ) : action === 'disable' && rejection !== 'alreadyDisabled' ? (
          <>
            <p>
              이 사용자는 바로 로그아웃되고 다시 로그인할 수 없습니다. PC와 작성 Agent 연결도 끊기며, 다시 활성화해도
              새로 연결해야 합니다.
            </p>
            <p>
              진행 중인 실행은 PC에서 계속 돌 수 있습니다. 끝나지 않은 실행은 다른 사람이 취소하거나 기록만 중단으로
              바꿔야 합니다. 이 사용자만 담당하던 확정 전 회차는 만든 사람이나 관리자가 맡습니다.
            </p>
          </>
        ) : action === 'reset' ? (
          <p>이 사용자는 바로 로그아웃되고 기존 암호를 쓸 수 없습니다. 새 임시 암호로 로그인해 암호를 바꿔야 합니다.</p>
        ) : action === 'reactivate' ? (
          <p>새 임시 암호를 발급합니다. 이 사용자는 그 암호로 로그인한 뒤 PC와 작성 Agent를 새로 연결해야 합니다.</p>
        ) : null}
      </div>
    </DialogDescription>
  )
}

function errorCode(error: unknown) {
  return error instanceof AccountError ? error.code : 'UNAVAILABLE'
}

function UserActions({
  user,
  open,
  onOpenChange,
  suppressTooltip,
  onSelect,
}: {
  user: User
  open: boolean
  onOpenChange: (open: boolean) => void
  suppressTooltip: boolean
  onSelect: (trigger: HTMLButtonElement, action: ConfirmAction) => void
}) {
  const { blockWrite, describedBy, disconnected, offlineButton, writeBlocked } = useServerConnection()
  const [tooltipOpen, setTooltipOpen] = useState(false)
  if (suppressTooltip && tooltipOpen) setTooltipOpen(false)
  const trigger = useRef<HTMLButtonElement>(null)
  const restoreOnClose = useRef(true)
  const actions: ConfirmAction[] = user.status === 'active' ? ['reset', 'disable'] : ['reactivate']

  return (
    <DropdownMenu
      modal={false}
      open={open}
      onOpenChange={(next) => {
        if (next) {
          if (blockWrite()) return
          restoreOnClose.current = true
        }
        onOpenChange(next)
      }}
    >
      <Tooltip
        disableHoverableContent
        open={tooltipOpen && !suppressTooltip}
        onOpenChange={(next) => setTooltipOpen(next && !suppressTooltip)}
      >
        <TooltipTrigger asChild>
          <DropdownMenuTrigger asChild>
            <Button
              ref={trigger}
              variant="ghost"
              size="icon-sm"
              aria-label={`${user.email} 동작`}
              {...offlineButton('ghost')}
            >
              <Ellipsis aria-hidden="true" />
            </Button>
          </DropdownMenuTrigger>
        </TooltipTrigger>
        <TooltipContent side="bottom" sideOffset={4} className="data-closed:animate-none!">
          동작
        </TooltipContent>
      </Tooltip>
      <DropdownMenuContent
        align="end"
        // 확인 창을 바로 닫아도 다음에 열리는 메뉴가 새로 초점을 받는다.
        className="border-border border shadow-[0_4px_12px_rgb(0_0_0/0.12)] data-closed:animate-none!"
        onCloseAutoFocus={(event) => {
          // 다른 행의 메뉴가 먼저 초점을 받았다면 닫히는 메뉴가 가져가지 않는다.
          if (!restoreOnClose.current || document.activeElement !== document.body) event.preventDefault()
        }}
      >
        {actions.map((action) => (
          <DropdownMenuItem
            key={action}
            aria-disabled={disconnected || undefined}
            aria-describedby={describedBy}
            className="aria-disabled:opacity-50"
            onSelect={() => {
              // 확인 창이나 연결 안내로 옮긴 초점을 메뉴가 다시 가져가지 않게 한다.
              restoreOnClose.current = false
              const button = trigger.current
              // 연결 안내가 사라지면 초점을 돌려줄 곳으로 행 버튼을 기억하게 한다.
              if (writeBlocked) button?.focus({ preventScroll: true })
              if (!blockWrite() && button) onSelect(button, action)
            }}
          >
            {confirmMeta[action].submit}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function UserStatus({ user, now, menuOpen }: { user: User; now: number; menuOpen: boolean }) {
  if (user.status === 'disabled') return <Badge variant="neutral">비활성</Badge>
  if (!user.mustChangePassword) return <span className="sr-only">활성</span>
  if (!user.expiresAt) return <Badge variant="warning">암호 변경 필요</Badge>

  const expired = Date.parse(user.expiresAt) <= now
  const description = `임시 암호는 ${formatMonthDayTime(user.expiresAt)}에 ${expired ? '만료됐습니다' : '만료됩니다'}.`
  return (
    <Tooltip disableHoverableContent>
      <TooltipTrigger asChild>
        <Badge
          variant="warning"
          tabIndex={0}
          aria-description={description}
          className="focus-visible:ring-ring focus-visible:ring-2 focus-visible:outline-none"
        >
          {expired ? '임시 암호 만료' : '암호 변경 필요'}
        </Badge>
      </TooltipTrigger>
      {!menuOpen && (
        <TooltipContent sideOffset={4} aria-hidden="true" className="data-closed:animate-none!">
          {description}
        </TooltipContent>
      )}
    </Tooltip>
  )
}

const actionColumn = 'bg-card sticky right-0 last:px-2'

const rosterReadFailure = '사용자 목록을 불러오지 못했습니다.'

export function Users({ userId, refreshSession }: { userId: string; refreshSession: () => Promise<void> }) {
  const queryClient = useQueryClient()
  const rosterOptions = userRoster(userId)
  const { queryKey } = rosterOptions
  const roster = useQuery(rosterOptions)
  const { blocked, refusal } = useAccessBlocked(queryKey, roster)
  const { disconnected, reloadSession, blockWrite } = useEnvironment()
  const { offlineButton } = useServerConnection()
  const [intent, setIntent] = useState<Intent | null>(null)
  const [openMenu, setOpenMenu] = useState<Pick<User, 'userId' | 'status'> | null>(null)
  const projects = useQuery({ ...projectList(userId), enabled: intent?.type === 'create', retry: false })
  const [error, setError] = useState('')
  const [emailError, setEmailError] = useState('')
  const [notice, setNotice] = useState('')
  const [pending, setPending] = useState(false)
  const pendingRef = useRef(false)
  const resultClosingRef = useRef(false)
  const returnFocus = useRef<HTMLButtonElement | null>(null)
  const title = useRef<HTMLHeadingElement>(null)
  const rejectionMessage = useRef<HTMLParagraphElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const emailInput = useRef<HTMLInputElement>(null)
  const emailErrorId = useId()
  const dialogNoticeId = useId()
  const { resetResult, allowClose, onInteractOutside, result } = useSecretResult(intent?.type === 'result', pendingRef)
  const projectPrefix = useId()

  useEffect(() => {
    if (emailError) emailInput.current?.focus()
  }, [emailError])

  const rejection = intent?.type === 'confirm' ? intent.rejection : null
  // 이 거절은 제목이 바뀌고 더 보낼 수 없다. 나머지 거절은 본문에 까닭을 덧붙인다.
  const final = rejection === 'assignee' || rejection === 'alreadyDisabled'
  // 거절되면 누른 버튼이 잠기거나 사라질 수 있어 바뀐 내용으로 초점을 옮긴다.
  useEffect(() => {
    if (rejection) (final ? title : rejectionMessage).current?.focus()
  }, [rejection, final])

  function open(next: Intent | null) {
    resetResult()
    if (next?.type === 'result') resultClosingRef.current = false
    setIntent(next)
    setError('')
    setEmailError('')
  }

  function openFrom(focus: HTMLButtonElement, next: Intent) {
    returnFocus.current = focus
    open(next)
  }

  function restoreFocus(event: Event) {
    const target = returnFocus.current?.isConnected ? returnFocus.current : heading.current
    if (!target) return
    event.preventDefault()
    target.focus()
  }

  function finishResultClose() {
    if (resultClosingRef.current) return
    resultClosingRef.current = true
    open(null)
  }

  function handleOpenChange(active: boolean) {
    if (active || !allowClose()) return
    if (intent?.type === 'result') finishResultClose()
    else open(null)
  }

  async function handleSessionEnd(code: string) {
    if (code !== 'SESSION_EXPIRED' && code !== 'PASSWORD_CHANGE_REQUIRED') return false
    await refreshSession()
    return true
  }

  async function reloadRoster() {
    if (tabUser() !== userId) return 'session' as const
    const refreshed = await roster.refetch({ cancelRefetch: true })
    if (!refreshed.isError && refreshed.data) return refreshed.data
    if (await handleSessionEnd(errorCode(refreshed.error))) return 'session' as const
    return null
  }

  function closeAsStale() {
    open(null)
    setNotice(staleNotice)
  }

  async function reloadAfterConflict(current: ConfirmIntent) {
    const reloaded = await reloadRoster()
    if (reloaded === 'session') return
    const latest = reloaded?.find((user) => user.userId === current.user.userId)
    if (!latest) return closeAsStale()
    if ((latest.status === 'disabled') === (current.action === 'reactivate')) {
      setIntent({ ...current, user: latest, rejection: 'changed' })
    } else if (current.action === 'reactivate') {
      open(null)
      toast('이미 활성화된 사용자입니다.')
    } else {
      const rejection = current.action === 'reset' ? 'targetDisabled' : 'alreadyDisabled'
      setIntent({ ...current, user: latest, rejection })
    }
  }

  async function send(current: Exclude<Intent, { type: 'result' }>, form: FormData) {
    if (current.type === 'create') {
      const email = formText(form, 'email')
      const projectIds = form.getAll('project').map(String)
      const value = await createUser(projectIds.length ? { email, projectIds } : { email })
      if (tabUser() !== userId) return
      open({ type: 'result', action: 'create', value, email })
    } else {
      const { action, user } = current
      const version = { expectedVersion: user.version }
      if (action === 'disable') {
        await disableUser(user.userId, version)
        if (tabUser() !== userId) return
        if ((await reloadRoster()) === 'session' || tabUser() !== userId) return
        open(null)
        toast('사용자를 비활성화했습니다.')
        return
      }
      const value = await (action === 'reset' ? reissuePassword : reactivateUser)(user.userId, version)
      if (tabUser() !== userId) return
      open({ type: 'result', action, value, email: user.email })
    }
    void queryClient.invalidateQueries({ queryKey })
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!intent || intent.type === 'result' || pendingRef.current) return
    if (blockWrite(dialogNoticeId)) return
    const current = intent
    if (current.type === 'confirm' && current.rejection) setIntent({ ...current, rejection: null })
    pendingRef.current = true
    setPending(true)
    setError('')
    setEmailError('')
    setNotice('')
    try {
      await send(current, new FormData(event.currentTarget))
    } catch (error) {
      const session = await confirmSession(error, userId, reloadSession)
      if (session.state === 'left') return
      const code = errorCode(error)
      if (current.type === 'create' && code === 'EMAIL_IN_USE') {
        setEmailError('이미 사용 중인 이메일입니다.')
      } else if (current.type === 'confirm' && (code === 'STALE_REVISION' || code === 'ACCOUNT_DISABLED')) {
        await reloadAfterConflict(current)
      } else if (current.type === 'confirm' && code === 'ROUND_ASSIGNEE_REQUIRED') {
        const reloaded = await reloadRoster()
        if (reloaded === 'session') return
        const latest = reloaded?.find((user) => user.userId === current.user.userId)
        setIntent({ ...current, user: latest ?? current.user, rejection: 'assignee' })
      } else if (code === 'NOT_FOUND') {
        if ((await reloadRoster()) !== 'session') closeAsStale()
      } else if (session.state === 'other' && (await handleSessionEnd(code))) {
        return
      } else if (session.state === 'same') {
        setError('이 사용자에 대해 작업할 권한이 없습니다.')
      } else {
        setError('요청을 완료하지 못했습니다. 다시 시도하세요.')
        if (uncertain(error)) void reloadRoster()
      }
    } finally {
      pendingRef.current = false
      setPending(false)
    }
  }

  const dangerous = intent?.type === 'confirm' && intent.action === 'disable'
  const forbidden = refusal instanceof AccountError && refusal.code === 'FORBIDDEN'
  const rows = blocked ? undefined : roster.data
  // 목록을 다시 그릴 때 같은 시각을 기준으로 모든 행의 만료 여부를 판단한다.
  // eslint-disable-next-line react-hooks/purity
  const now = Date.now()
  // 재조회로 동작이 달라지면 열린 메뉴 안에서 항목을 바꾸지 않는다.
  if (openMenu && !rows?.some((user) => user.userId === openMenu.userId && user.status === openMenu.status)) {
    setOpenMenu(null)
  }

  return (
    <section className="stack">
      <PageHeader>
        <h1 id="users-title" ref={heading} tabIndex={-1}>
          사용자
        </h1>
        {rows && (
          <Button onClick={(event) => openFrom(event.currentTarget, { type: 'create' })} {...offlineButton()}>
            사용자 만들기
          </Button>
        )}
      </PageHeader>
      {notice && !forbidden && <p role="status">{notice}</p>}
      {forbidden ? (
        <AccessDenied focusable />
      ) : roster.isPending ? (
        <p role="status">사용자 목록을 불러오는 중</p>
      ) : roster.isError && !rows ? (
        <p role="alert">{rosterReadFailure}</p>
      ) : roster.isError && !disconnected ? (
        <RetryError
          message={rosterReadFailure}
          busy={roster.isFetching}
          onRetry={() => void roster.refetch({ cancelRefetch: false })}
          restoreFocusWithin="section"
        />
      ) : null}
      {rows && (
        <div className="border-border bg-card overflow-hidden rounded-[14px] border">
          <Table aria-labelledby="users-title" className="min-w-[340px] table-fixed">
            <colgroup>
              <col />
              <col className="w-[96px]" />
              <col className="w-[152px]" />
              <col className="w-[44px]" />
            </colgroup>
            <TableHeader>
              <TableRow>
                <TableHead scope="col">이메일</TableHead>
                <TableHead scope="col">역할</TableHead>
                <TableHead scope="col">상태</TableHead>
                <TableHead scope="col" className={actionColumn}>
                  <span className="sr-only">동작</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((user) => (
                <TableRow key={user.userId} className="group h-[45px]">
                  <TableHead scope="row" className="py-2 font-normal break-all whitespace-normal">
                    {user.email}
                    {user.userId === userId && ' 나'}
                  </TableHead>
                  <TableCell>{roleLabel(user.role)}</TableCell>
                  <TableCell>
                    <UserStatus user={user} now={now} menuOpen={openMenu !== null} />
                  </TableCell>
                  <TableCell
                    className={`${actionColumn} transition-colors group-hover:bg-[color-mix(in_srgb,var(--card),var(--muted))] group-has-aria-expanded:bg-[color-mix(in_srgb,var(--card),var(--muted))]`}
                  >
                    {user.userId === userId ? (
                      <div className="flex h-7 items-center justify-center">
                        <EmptyValue />
                      </div>
                    ) : (
                      <UserActions
                        user={user}
                        open={openMenu?.userId === user.userId}
                        onOpenChange={(open) =>
                          setOpenMenu((current) => {
                            if (open) return { userId: user.userId, status: user.status }
                            return current?.userId === user.userId ? null : current
                          })
                        }
                        suppressTooltip={openMenu !== null}
                        onSelect={(trigger, action) =>
                          openFrom(trigger, { type: 'confirm', action, user, rejection: null })
                        }
                      />
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      <Dialog open={intent !== null} onOpenChange={handleOpenChange}>
        {intent && (
          <DialogContent
            {...(dangerous && { role: 'alertdialog' })}
            onCloseAutoFocus={restoreFocus}
            onEscapeKeyDown={allowClose}
            onInteractOutside={dangerous ? (event) => event.preventDefault() : onInteractOutside}
          >
            {intent.type === 'result' ? (
              <SecretResult
                state={result}
                title={resultTitles[intent.action]}
                description="이 임시 암호는 지금 한 번만 볼 수 있습니다. 사용자에게 안전하게 전달하세요."
                value={intent.value.temporaryPassword}
                copyLabel="임시 암호 복사"
                copiedMessage="임시 암호를 복사했습니다."
                copyErrorMessage="임시 암호를 선택해 직접 복사하세요."
                afterCopy={<p className="text-muted-foreground text-xs leading-4">잃어버리면 암호를 재설정하세요.</p>}
              >
                <div className="flex flex-col gap-2">
                  <p className="text-sm leading-5 break-all">{intent.email}</p>
                  <p className="font-mono text-sm leading-5 break-all">{intent.value.temporaryPassword}</p>
                  <p className="text-muted-foreground text-xs leading-4">
                    <time dateTime={intent.value.expiresAt}>{formatDateTime(intent.value.expiresAt)}</time>까지
                    로그인해야 합니다.
                  </p>
                </div>
              </SecretResult>
            ) : intent.type === 'create' ? (
              <>
                <DialogHeader>
                  <DialogTitle>사용자 만들기</DialogTitle>
                  <DialogDescription className="sr-only">
                    이메일을 입력하면 첫 로그인용 임시 암호가 발급됩니다.
                  </DialogDescription>
                </DialogHeader>
                <ConnectionNotice id={dialogNoticeId} />
                <form onSubmit={submit}>
                  <DialogBody>
                    <div className="grid gap-2">
                      <label>
                        이메일
                        <Input
                          ref={emailInput}
                          type="email"
                          name="email"
                          required
                          maxLength={254}
                          disabled={pending}
                          aria-invalid={emailError ? true : undefined}
                          aria-describedby={emailError ? emailErrorId : undefined}
                          onChange={() => {
                            if (emailError) setEmailError('')
                          }}
                        />
                      </label>
                      {emailError && (
                        <p id={emailErrorId} role="alert" className="text-destructive">
                          {emailError}
                        </p>
                      )}
                    </div>
                    {!!projects.data?.length && (
                      <fieldset className="flex min-w-0 flex-col gap-2 rounded-[10px] border p-3">
                        <legend className="sr-only">접근 가능한 프로젝트 (선택)</legend>
                        <p aria-hidden="true" className="text-sm leading-5 font-medium">
                          접근 가능한 프로젝트 (선택)
                        </p>
                        {projects.data.map((project) => {
                          const checkboxId = `${projectPrefix}-${project.id}`
                          return (
                            <div key={project.id} className="flex min-w-0 items-center gap-2">
                              <Checkbox id={checkboxId} name="project" value={project.id} disabled={pending} />
                              <label
                                htmlFor={checkboxId}
                                className="min-w-0 flex-1 cursor-pointer text-sm leading-5 font-normal break-words"
                              >
                                {project.name}
                              </label>
                            </div>
                          )
                        })}
                      </fieldset>
                    )}
                    <p className="text-muted-foreground text-xs leading-4">사용자 역할로 생성합니다.</p>
                    {error && <p role="alert">{error}</p>}
                  </DialogBody>
                  <ConfirmFooter
                    pending={pending}
                    pendingRef={pendingRef}
                    label="만들기"
                    offlineNoticeId={dialogNoticeId}
                  />
                </form>
              </>
            ) : (
              <>
                <DialogHeader>
                  <DialogTitle ref={title} tabIndex={-1}>
                    {rejection === 'assignee'
                      ? '비활성화하지 못했습니다'
                      : rejection === 'alreadyDisabled'
                        ? '이미 비활성화된 사용자입니다'
                        : confirmMeta[intent.action].title}
                  </DialogTitle>
                </DialogHeader>
                <ConnectionNotice id={dialogNoticeId} />
                <form onSubmit={submit}>
                  <DialogBody className="[overflow-wrap:anywhere]">
                    <ConfirmDescription intent={intent} />
                    {rejection && !final && (
                      <p ref={rejectionMessage} tabIndex={-1} className="text-danger-foreground text-xs leading-4">
                        {rejection === 'changed'
                          ? confirmMeta[intent.action].changed
                          : '그사이 비활성화된 사용자라 암호를 재설정하지 않았습니다. 재활성화하면 새 임시 암호가 발급됩니다.'}
                      </p>
                    )}
                    {error && <p role="alert">{error}</p>}
                  </DialogBody>
                  <ConfirmFooter
                    pending={pending}
                    pendingRef={pendingRef}
                    label={final ? undefined : confirmMeta[intent.action].submit}
                    destructive={intent.action !== 'reactivate'}
                    disabled={rejection === 'targetDisabled'}
                    offlineNoticeId={dialogNoticeId}
                  />
                </form>
              </>
            )}
          </DialogContent>
        )}
      </Dialog>
    </section>
  )
}
