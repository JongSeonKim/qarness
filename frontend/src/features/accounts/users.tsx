import * as Dialog from '@radix-ui/react-dialog'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Inbox } from 'lucide-react'
import { type FormEvent, useRef, useState } from 'react'

import { AccountError, createUser, reissuePassword, users } from '@/api/accounts'
import { projectList } from '@/api/catalog'
import type { TemporaryPassword, User } from '@/api/schema.gen'
import { Button } from '@/ui/button'
import { formatDateTime } from '@/ui/date-time'
import { formText } from '@/ui/form'
import { Input } from '@/ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

type Intent =
  | { type: 'create' }
  | { type: 'reset'; user: User }
  | { type: 'result'; action: 'create' | 'reset'; value: TemporaryPassword; email: string }

function EmptyValue() {
  return (
    <>
      <span aria-hidden="true">—</span>
      <span className="sr-only">없음</span>
    </>
  )
}

export function UsersAccessDenied() {
  return (
    <div role="alert" className="text-foreground flex h-48 flex-col items-center justify-center gap-2 text-center">
      <span className="flex size-6 items-center justify-center">
        <Inbox aria-hidden="true" className="size-4" />
      </span>
      <p className="text-foreground text-base leading-6 font-semibold">접근 권한이 없습니다.</p>
      <p className="text-muted-foreground text-sm leading-5">접근이 필요하면 관리자에게 문의하세요.</p>
    </div>
  )
}

export function Users({ userId, refreshSession }: { userId: string; refreshSession: () => Promise<void> }) {
  const queryClient = useQueryClient()
  const queryKey = ['users', userId] as const
  const roster = useQuery({ queryKey, queryFn: ({ signal }) => users(signal), retry: false })
  const [intent, setIntent] = useState<Intent | null>(null)
  const projects = useQuery({ ...projectList(userId), enabled: intent?.type === 'create', retry: false })
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [pending, setPending] = useState(false)
  const [acknowledged, setAcknowledged] = useState(false)
  const [copyStatus, setCopyStatus] = useState('')
  const trigger = useRef<HTMLButtonElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)

  function open(next: Intent | null) {
    setIntent(next)
    setError('')
    setAcknowledged(false)
    setCopyStatus('')
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!intent || intent.type === 'result') return
    const form = new FormData(event.currentTarget)
    const email = intent.type === 'create' ? formText(form, 'email') : intent.user.email
    const projectIds = form.getAll('project').map(String)
    setPending(true)
    setError('')
    setNotice('')
    try {
      const value =
        intent.type === 'create'
          ? await createUser(projectIds.length ? { email, projectIds } : { email })
          : await reissuePassword(intent.user.userId, { expectedVersion: intent.user.version })
      open({ type: 'result', action: intent.type, value, email })
      void queryClient.invalidateQueries({ queryKey })
    } catch (error) {
      const code = error instanceof AccountError ? error.code : 'UNAVAILABLE'
      if (code === 'EMAIL_IN_USE') {
        setError('이미 사용 중인 이메일입니다.')
      } else if (['STALE_REVISION', 'ACCOUNT_DISABLED', 'NOT_FOUND'].includes(code)) {
        open(null)
        setNotice('사용자 정보가 바뀌었습니다. 최신 목록에서 다시 확인하세요.')
        void queryClient.invalidateQueries({ queryKey })
      } else if (code === 'SESSION_EXPIRED' || code === 'PASSWORD_CHANGE_REQUIRED') {
        await refreshSession()
      } else if (code === 'FORBIDDEN') {
        setError('이 사용자에 대해 작업할 권한이 없습니다.')
      } else {
        setError('요청을 완료하지 못했습니다. 다시 시도하세요.')
      }
    } finally {
      setPending(false)
    }
  }

  async function copy(value: string) {
    try {
      await navigator.clipboard.writeText(value)
      setCopyStatus('임시 암호를 복사했습니다.')
    } catch {
      setCopyStatus('임시 암호를 선택해 직접 복사하세요.')
    }
  }

  const resultOpen = intent?.type === 'result'
  const canClose = !pending && (!resultOpen || acknowledged)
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
      {roster.isError && (forbidden ? <UsersAccessDenied /> : <p role="alert">사용자 목록을 불러오지 못했습니다.</p>)}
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
                  <TableCell>{user.role === 'admin' ? '관리자' : '사용자'}</TableCell>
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
                        onClick={(event) => {
                          trigger.current = event.currentTarget
                          open({ type: 'reset', user })
                        }}
                      >
                        암호 재설정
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
      <Dialog.Root
        open={intent !== null}
        onOpenChange={(active) => {
          if (!active && canClose) open(null)
        }}
      >
        {intent && (
          <Dialog.Portal>
            <Dialog.Overlay className="dialog-overlay" />
            <Dialog.Content
              className="dialog-content stack"
              onCloseAutoFocus={(event) => {
                const target = trigger.current?.isConnected ? trigger.current : heading.current
                if (!target) return
                event.preventDefault()
                target.focus()
              }}
              onInteractOutside={(event) => {
                if (!canClose) event.preventDefault()
              }}
              onEscapeKeyDown={(event) => {
                if (!canClose) event.preventDefault()
              }}
            >
              <Dialog.Title className="text-lg font-semibold">
                {resultOpen
                  ? intent.action === 'create'
                    ? '사용자를 만들었습니다'
                    : '암호를 재설정했습니다'
                  : intent.type === 'create'
                    ? '사용자 만들기'
                    : '암호를 재설정할까요?'}
              </Dialog.Title>
              {resultOpen ? (
                <>
                  <Dialog.Description>
                    이 임시 암호는 지금 한 번만 볼 수 있습니다. 사용자에게 안전하게 전달하세요.
                  </Dialog.Description>
                  <p>{intent.email}</p>
                  <code className="rounded-md bg-zinc-100 p-3 font-mono">{intent.value.temporaryPassword}</code>
                  <p>
                    만료{' '}
                    <time dateTime={intent.value.expiresAt}>
                      {new Date(intent.value.expiresAt).toLocaleString('ko-KR')}
                    </time>
                  </p>
                  <Button variant="outline" onClick={() => void copy(intent.value.temporaryPassword)}>
                    임시 암호 복사
                  </Button>
                  {copyStatus && <p role="status">{copyStatus}</p>}
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={acknowledged}
                      onChange={(event) => setAcknowledged(event.target.checked)}
                    />
                    복사했거나 전달했습니다
                  </label>
                  <Dialog.Close asChild>
                    <Button disabled={!canClose}>닫기</Button>
                  </Dialog.Close>
                </>
              ) : (
                <form className="stack" onSubmit={submit}>
                  {intent.type === 'create' ? (
                    <>
                      <Dialog.Description>이메일을 입력하면 첫 로그인용 임시 암호가 발급됩니다.</Dialog.Description>
                      <label>
                        이메일
                        <Input type="email" name="email" required maxLength={254} />
                      </label>
                      {!!projects.data?.length && (
                        <fieldset>
                          <legend>접근할 프로젝트 (선택)</legend>
                          {projects.data.map((project) => (
                            <label key={project.id} className="flex items-center gap-2">
                              <input type="checkbox" name="project" value={project.id} />
                              {project.name}
                            </label>
                          ))}
                        </fieldset>
                      )}
                    </>
                  ) : (
                    <>
                      <p>{intent.user.email}</p>
                      <Dialog.Description>
                        이 사용자의 기존 암호는 더 이상 사용할 수 없고, 모든 세션이 즉시 종료됩니다. 새 임시 암호로
                        로그인하면 암호를 바꿔야 합니다.
                      </Dialog.Description>
                    </>
                  )}
                  {error && <p role="alert">{error}</p>}
                  <div className="flex justify-end gap-2">
                    <Dialog.Close asChild>
                      <Button variant="outline" disabled={!canClose}>
                        취소
                      </Button>
                    </Dialog.Close>
                    <Button disabled={pending}>{intent.type === 'create' ? '만들기' : '암호 재설정'}</Button>
                  </div>
                </form>
              )}
            </Dialog.Content>
          </Dialog.Portal>
        )}
      </Dialog.Root>
    </section>
  )
}
