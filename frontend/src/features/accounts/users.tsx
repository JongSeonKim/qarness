import { useQuery, useQueryClient } from '@tanstack/react-query'
import { type FormEvent, useEffect, useId, useRef, useState } from 'react'
import { toast } from 'sonner'

import { AccountError, createUser, disableUser, reactivateUser, reissuePassword, tabUser } from '@/api/accounts'
import { projectList } from '@/api/catalog'
import { uncertain } from '@/api/rounds'
import type { TemporaryPassword, User } from '@/api/schema.gen'
import { userRoster } from '@/api/user-roster'
import { useAccessBlocked } from '@/domain/access-blocked'
import { ConnectionNotice } from '@/domain/connection-notice'
import { confirmSession, useEnvironment } from '@/domain/environment-context'
import { offlineButton } from '@/domain/offline-button'
import { roleLabel } from '@/domain/role-label'
import { AccessDenied } from '@/ui/access-denied'
import { Button } from '@/ui/button'
import { Checkbox } from '@/ui/checkbox'
import { formatDateTime } from '@/ui/date-time'
import { Dialog, DialogBody, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/ui/dialog'
import { EmptyValue } from '@/ui/empty-value'
import { formText } from '@/ui/form'
import { Input } from '@/ui/input'
import { PageHeader } from '@/ui/page-header'
import { RetryError } from '@/ui/retry-error'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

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

const rosterReadFailure = '사용자 목록을 불러오지 못했습니다.'

export function Users({ userId, refreshSession }: { userId: string; refreshSession: () => Promise<void> }) {
  const queryClient = useQueryClient()
  const rosterOptions = userRoster(userId)
  const { queryKey } = rosterOptions
  const roster = useQuery(rosterOptions)
  const { blocked, refusal } = useAccessBlocked(queryKey, roster)
  const { disconnected, reloadSession } = useEnvironment()
  const [intent, setIntent] = useState<Intent | null>(null)
  const projects = useQuery({ ...projectList(userId), enabled: intent?.type === 'create', retry: false })
  const [error, setError] = useState('')
  const [emailError, setEmailError] = useState('')
  const [notice, setNotice] = useState('')
  const [pending, setPending] = useState(false)
  const pendingRef = useRef(false)
  const resultClosingRef = useRef(false)
  const section = useRef<HTMLElement>(null)
  // 목록을 다시 그려도 같은 자리를 찾도록 누른 버튼을 `data-focus` 값으로 기억한다.
  const returnFocus = useRef('')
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

  function openFrom(focus: string, next: Intent) {
    returnFocus.current = focus
    open(next)
  }

  function restoreFocus(event: Event) {
    const target =
      section.current?.querySelector<HTMLElement>(`[data-focus="${returnFocus.current}"]`) ?? heading.current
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
        // 행의 버튼이 바뀐 뒤에 닫아야 그 버튼으로 초점이 간다.
        if ((await reloadRoster()) === 'session' || tabUser() !== userId) return
        returnFocus.current = `status:${user.userId}`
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
    if (disconnected) {
      document.getElementById(dialogNoticeId)?.focus()
      return
    }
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

  return (
    <section ref={section} className="stack">
      <PageHeader>
        <h1 id="users-title" ref={heading} tabIndex={-1}>
          사용자
        </h1>
        {rows && (
          <Button
            data-focus="create"
            onClick={() => openFrom('create', { type: 'create' })}
            {...(disconnected ? offlineButton() : undefined)}
          >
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
          <Table aria-labelledby="users-title" className="min-w-[966px] table-fixed">
            <colgroup>
              <col className="w-[240px]" />
              <col className="w-[108px]" />
              <col className="w-[140px]" />
              <col className="w-[210px]" />
              <col className="w-[268px]" />
            </colgroup>
            <TableHeader>
              <TableRow>
                <TableHead scope="col">이메일</TableHead>
                <TableHead scope="col">역할</TableHead>
                <TableHead scope="col">상태</TableHead>
                <TableHead scope="col">임시 암호 만료</TableHead>
                <TableHead scope="col">동작</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((user) => (
                <TableRow key={user.userId}>
                  <TableHead scope="row" className="py-2 font-normal break-all whitespace-normal">
                    {user.email}
                    {user.userId === userId && ' 나'}
                  </TableHead>
                  <TableCell>{roleLabel(user.role)}</TableCell>
                  <TableCell>
                    {user.status === 'disabled' ? '비활성' : user.mustChangePassword ? '암호 변경 필요' : '활성'}
                  </TableCell>
                  <TableCell>
                    {user.expiresAt ? (
                      <time dateTime={user.expiresAt}>{formatDateTime(user.expiresAt)}</time>
                    ) : (
                      <EmptyValue />
                    )}
                  </TableCell>
                  <TableCell>
                    {user.userId === userId ? (
                      <div className="flex h-7 items-center">
                        <EmptyValue />
                      </div>
                    ) : (
                      <div className="flex gap-2">
                        {user.status === 'active' && (
                          <Button
                            variant="outline"
                            size="sm"
                            aria-label={`${user.email} 암호 재설정`}
                            data-focus={`reset:${user.userId}`}
                            onClick={() =>
                              openFrom(`reset:${user.userId}`, {
                                type: 'confirm',
                                action: 'reset',
                                user,
                                rejection: null,
                              })
                            }
                            {...(disconnected ? offlineButton('outline') : undefined)}
                          >
                            암호 재설정
                          </Button>
                        )}
                        {/* 상태가 바뀌어도 같은 버튼으로 남아 초점이 유지된다. */}
                        <Button
                          variant="outline"
                          size="sm"
                          aria-label={`${user.email} ${user.status === 'active' ? '비활성화' : '재활성화'}`}
                          data-focus={`status:${user.userId}`}
                          onClick={() =>
                            openFrom(`status:${user.userId}`, {
                              type: 'confirm',
                              action: user.status === 'active' ? 'disable' : 'reactivate',
                              user,
                              rejection: null,
                            })
                          }
                          {...(disconnected ? offlineButton('outline') : undefined)}
                        >
                          {user.status === 'active' ? '비활성화' : '재활성화'}
                        </Button>
                      </div>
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
                    offlineNoticeId={disconnected ? dialogNoticeId : undefined}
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
                    offlineNoticeId={disconnected ? dialogNoticeId : undefined}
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
