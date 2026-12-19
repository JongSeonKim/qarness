import { useQuery, useQueryClient } from '@tanstack/react-query'
import { X } from 'lucide-react'
import { type FormEvent, useEffect, useId, useRef, useState } from 'react'
import { toast } from 'sonner'

import { AccountError, createUser, reactivateUser, reissuePassword, users } from '@/api/accounts'
import { projectList } from '@/api/catalog'
import type { TemporaryPassword, User } from '@/api/schema.gen'
import { AccessDenied } from '@/ui/access-denied'
import { Button } from '@/ui/button'
import { Checkbox } from '@/ui/checkbox'
import { formatDateTime } from '@/ui/date-time'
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
import { formText } from '@/ui/form'
import { Input } from '@/ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

type ConfirmAction = 'reset' | 'reactivate'
type Intent =
  | { type: 'create' }
  | { type: 'confirm'; action: ConfirmAction; user: User; stale: boolean }
  | { type: 'result'; action: 'create' | ConfirmAction; value: TemporaryPassword; email: string }

const lockedButtonClass = 'aria-disabled:opacity-50'
const staleNotice = '사용자 정보가 바뀌었습니다. 최신 목록에서 다시 확인하세요.'

const confirmMeta = {
  reset: {
    title: '암호를 재설정할까요?',
    description:
      '기존 암호를 사용할 수 없고, 모든 세션이 즉시 종료됩니다. 새 임시 암호로 로그인하면 암호를 바꿔야 합니다.',
    submit: '암호 재설정',
    resultTitle: '암호를 재설정했습니다',
  },
  reactivate: {
    title: '계정을 재활성화할까요?',
    description:
      '이 계정으로 다시 로그인할 수 있게 하고 새 임시 암호를 발급합니다. 이전 세션과 작성 키는 다시 쓸 수 없습니다.',
    submit: '재활성화',
    resultTitle: '계정을 재활성화했습니다',
  },
} as const

function EmptyValue() {
  return (
    <>
      <span aria-hidden="true">—</span>
      <span className="sr-only">없음</span>
    </>
  )
}

function roleLabel(role: User['role']) {
  return role === 'admin' ? '관리자' : '사용자'
}

function errorCode(error: unknown) {
  return error instanceof AccountError ? error.code : 'UNAVAILABLE'
}

export function Users({ userId, refreshSession }: { userId: string; refreshSession: () => Promise<void> }) {
  const queryClient = useQueryClient()
  const queryKey = ['users', userId] as const
  const roster = useQuery({ queryKey, queryFn: ({ signal }) => users(signal), retry: false })
  const [intent, setIntent] = useState<Intent | null>(null)
  const projects = useQuery({ ...projectList(userId), enabled: intent?.type === 'create', retry: false })
  const [error, setError] = useState('')
  const [emailError, setEmailError] = useState('')
  const [notice, setNotice] = useState('')
  const [pending, setPending] = useState(false)
  const [acknowledged, setAcknowledged] = useState(false)
  const [copyStatus, setCopyStatus] = useState('')
  const [closeHint, setCloseHint] = useState('')
  const pendingRef = useRef(false)
  const resultClosingRef = useRef(false)
  const copyToken = useRef(0)
  const trigger = useRef<HTMLButtonElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const emailInput = useRef<HTMLInputElement>(null)
  const acknowledgement = useRef<HTMLButtonElement>(null)
  const emailErrorId = useId()
  const acknowledgementId = useId()
  const projectPrefix = useId()

  useEffect(() => {
    if (emailError) emailInput.current?.focus()
  }, [emailError])

  function open(next: Intent | null) {
    copyToken.current += 1
    if (next?.type === 'result') resultClosingRef.current = false
    setIntent(next)
    setError('')
    setEmailError('')
    setAcknowledged(false)
    setCopyStatus('')
    setCloseHint('')
  }

  function restoreFocus(event: Event) {
    const target = trigger.current?.isConnected ? trigger.current : heading.current
    if (!target) return
    event.preventDefault()
    target.focus()
  }

  function explainAcknowledgement() {
    if (intent?.type !== 'result' || acknowledged) return
    setCloseHint('닫으려면 복사했거나 전달했는지 확인하세요.')
    acknowledgement.current?.focus()
  }

  function finishResultClose() {
    if (resultClosingRef.current) return
    resultClosingRef.current = true
    if (intent?.type === 'result' && intent.action === 'create') toast('사용자를 만들었습니다.')
    open(null)
  }

  function handleOpenChange(active: boolean) {
    if (active) return
    if (pendingRef.current) return
    if (intent?.type === 'result') {
      if (!acknowledged) {
        explainAcknowledgement()
        return
      }
      finishResultClose()
      return
    }
    open(null)
  }

  async function handleSessionEnd(code: string) {
    if (code !== 'SESSION_EXPIRED' && code !== 'PASSWORD_CHANGE_REQUIRED') return false
    await refreshSession()
    return true
  }

  async function reloadRoster() {
    const refreshed = await roster.refetch({ cancelRefetch: true })
    if (!refreshed.isError && refreshed.data) return refreshed.data
    if (await handleSessionEnd(errorCode(refreshed.error))) return 'session' as const
    return null
  }

  async function reloadAfterConflict(current: Exclude<Intent, { type: 'result' }>, stale: boolean) {
    const reloaded = await reloadRoster()
    if (reloaded === 'session') return
    if (stale && current.type === 'confirm' && reloaded) {
      const latest = reloaded.find((user) => user.userId === current.user.userId)
      const eligible =
        latest && (current.action === 'reset' ? latest.status === 'active' : latest.status === 'disabled')
      if (latest && eligible) {
        setIntent({ type: 'confirm', action: current.action, user: latest, stale: true })
        return
      }
    }
    open(null)
    setNotice(staleNotice)
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!intent || intent.type === 'result' || pendingRef.current) return
    const current = intent
    const form = new FormData(event.currentTarget)
    const email = current.type === 'create' ? formText(form, 'email') : current.user.email
    const projectIds = current.type === 'create' ? form.getAll('project').map(String) : []
    if (current.type === 'confirm' && current.stale) setIntent({ ...current, stale: false })
    pendingRef.current = true
    setPending(true)
    setError('')
    setEmailError('')
    setNotice('')
    try {
      const value =
        current.type === 'create'
          ? await createUser(projectIds.length ? { email, projectIds } : { email })
          : current.action === 'reset'
            ? await reissuePassword(current.user.userId, { expectedVersion: current.user.version })
            : await reactivateUser(current.user.userId, { expectedVersion: current.user.version })
      const action = current.type === 'create' ? 'create' : current.action
      open({ type: 'result', action, value, email })
      void queryClient.invalidateQueries({ queryKey })
    } catch (error) {
      const code = errorCode(error)
      if (current.type === 'create' && code === 'EMAIL_IN_USE') {
        setEmailError('이미 사용 중인 이메일입니다.')
      } else if (current.type === 'confirm' && code === 'STALE_REVISION') {
        await reloadAfterConflict(current, true)
      } else if (code === 'ACCOUNT_DISABLED' || code === 'NOT_FOUND') {
        await reloadAfterConflict(current, false)
      } else if (await handleSessionEnd(code)) {
        return
      } else if (code === 'FORBIDDEN') {
        setError('이 사용자에 대해 작업할 권한이 없습니다.')
      } else {
        setError('요청을 완료하지 못했습니다. 다시 시도하세요.')
      }
    } finally {
      pendingRef.current = false
      setPending(false)
    }
  }

  async function copy(value: string) {
    const token = ++copyToken.current
    let status: string
    try {
      await navigator.clipboard.writeText(value)
      status = '임시 암호를 복사했습니다.'
    } catch {
      status = '임시 암호를 선택해 직접 복사하세요.'
    }
    if (token === copyToken.current) setCopyStatus(status)
  }

  const forbidden = roster.error instanceof AccountError && roster.error.code === 'FORBIDDEN'

  return (
    <section className="stack">
      <div className="flex items-center justify-between gap-4">
        <h1 id="users-title" ref={heading} tabIndex={-1}>
          사용자
        </h1>
        {roster.isSuccess && (
          <Button
            onClick={(event) => {
              trigger.current = event.currentTarget
              open({ type: 'create' })
            }}
          >
            사용자 만들기
          </Button>
        )}
      </div>
      {notice && !forbidden && <p role="status">{notice}</p>}
      {roster.isPending && <p role="status">사용자 목록을 불러오는 중</p>}
      {roster.isError && (forbidden ? <AccessDenied /> : <p role="alert">사용자 목록을 불러오지 못했습니다.</p>)}
      {roster.isSuccess && (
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
              {roster.data.map((user) => (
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
                    {user.userId !== userId && user.status === 'active' ? (
                      <Button
                        variant="outline"
                        size="sm"
                        aria-label={`${user.email} 암호 재설정`}
                        onClick={(event) => {
                          trigger.current = event.currentTarget
                          open({ type: 'confirm', action: 'reset', user, stale: false })
                        }}
                      >
                        암호 재설정
                      </Button>
                    ) : user.userId !== userId && user.status === 'disabled' ? (
                      <Button
                        variant="outline"
                        size="sm"
                        aria-label={`${user.email} 재활성화`}
                        onClick={(event) => {
                          trigger.current = event.currentTarget
                          open({ type: 'confirm', action: 'reactivate', user, stale: false })
                        }}
                      >
                        재활성화
                      </Button>
                    ) : (
                      <EmptyValue />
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
            onCloseAutoFocus={restoreFocus}
            onEscapeKeyDown={(event) => {
              if (pendingRef.current) {
                event.preventDefault()
                return
              }
              if (intent.type === 'result' && !acknowledged) {
                event.preventDefault()
                explainAcknowledgement()
              }
            }}
            onInteractOutside={(event) => {
              if (pendingRef.current) {
                event.preventDefault()
                return
              }
              if (intent.type === 'result' && !acknowledged) {
                event.preventDefault()
                explainAcknowledgement()
              }
            }}
          >
            {intent.type === 'result' ? (
              <>
                <DialogHeader>
                  <DialogTitle>
                    {intent.action === 'create' ? '사용자를 만들었습니다' : confirmMeta[intent.action].resultTitle}
                  </DialogTitle>
                  <DialogDescription>
                    이 임시 암호는 지금 한 번만 볼 수 있습니다. 사용자에게 안전하게 전달하세요.
                  </DialogDescription>
                </DialogHeader>
                <DialogClose asChild>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    aria-label="결과 창 닫기"
                    className="absolute top-3.5 right-2"
                  >
                    <X aria-hidden="true" />
                  </Button>
                </DialogClose>
                <DialogBody>
                  <div className="flex flex-col gap-2">
                    <p className="text-sm leading-5 break-all">{intent.email}</p>
                    <p className="font-mono text-sm leading-5 break-all">{intent.value.temporaryPassword}</p>
                    <p className="text-muted-foreground text-xs leading-4">
                      만료 · <time dateTime={intent.value.expiresAt}>{formatDateTime(intent.value.expiresAt)}</time>
                    </p>
                  </div>
                  <Button
                    variant="outline"
                    type="button"
                    className="self-start"
                    onClick={() => void copy(intent.value.temporaryPassword)}
                  >
                    임시 암호 복사
                  </Button>
                  <p role="status" className={copyStatus ? undefined : 'sr-only'}>
                    {copyStatus}
                  </p>
                  <div className="flex items-center gap-2">
                    <Checkbox
                      ref={acknowledgement}
                      id={acknowledgementId}
                      checked={acknowledged}
                      onCheckedChange={(checked) => {
                        const next = checked === true
                        setAcknowledged(next)
                        if (next) setCloseHint('')
                      }}
                    />
                    <label htmlFor={acknowledgementId} className="cursor-pointer text-sm leading-5 font-normal">
                      복사했거나 전달했습니다
                    </label>
                  </div>
                  <p role="status" className={closeHint ? undefined : 'sr-only'}>
                    {closeHint}
                  </p>
                </DialogBody>
                <DialogFooter>
                  <DialogClose asChild>
                    <Button type="button" disabled={!acknowledged}>
                      닫기
                    </Button>
                  </DialogClose>
                </DialogFooter>
              </>
            ) : intent.type === 'create' ? (
              <>
                <DialogHeader>
                  <DialogTitle>사용자 만들기</DialogTitle>
                  <DialogDescription className="sr-only">
                    이메일을 입력하면 첫 로그인용 임시 암호가 발급됩니다.
                  </DialogDescription>
                </DialogHeader>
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
                  <DialogFooter>
                    <DialogClose asChild>
                      <Button
                        variant="outline"
                        type="button"
                        aria-disabled={pending}
                        className={lockedButtonClass}
                        onClick={(event) => {
                          if (pendingRef.current) event.preventDefault()
                        }}
                      >
                        취소
                      </Button>
                    </DialogClose>
                    <Button type="submit" aria-disabled={pending} className={lockedButtonClass}>
                      만들기
                    </Button>
                  </DialogFooter>
                </form>
              </>
            ) : (
              <>
                <DialogHeader>
                  <DialogTitle>{confirmMeta[intent.action].title}</DialogTitle>
                </DialogHeader>
                <form onSubmit={submit}>
                  <DialogBody>
                    <p className="text-sm leading-5 break-words">
                      <span className="font-bold break-all">{intent.user.email}</span>
                      {' · '}
                      {roleLabel(intent.user.role)}
                      {intent.stale && ` · 최신 버전 ${intent.user.version}`}
                    </p>
                    <DialogDescription>{confirmMeta[intent.action].description}</DialogDescription>
                    {intent.stale && (
                      <p role="alert" className="text-danger-foreground text-xs leading-4">
                        다른 변경이 먼저 저장됐습니다. 최신 정보를 확인하고 다시 시도하세요.
                      </p>
                    )}
                    {error && <p role="alert">{error}</p>}
                  </DialogBody>
                  <DialogFooter>
                    <DialogClose asChild>
                      <Button
                        variant="outline"
                        type="button"
                        aria-disabled={pending}
                        className={lockedButtonClass}
                        onClick={(event) => {
                          if (pendingRef.current) event.preventDefault()
                        }}
                      >
                        취소
                      </Button>
                    </DialogClose>
                    <Button type="submit" aria-disabled={pending} className={lockedButtonClass}>
                      {confirmMeta[intent.action].submit}
                    </Button>
                  </DialogFooter>
                </form>
              </>
            )}
          </DialogContent>
        )}
      </Dialog>
    </section>
  )
}
