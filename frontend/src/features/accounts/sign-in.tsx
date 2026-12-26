import { type FormEvent, useEffect, useRef, useState } from 'react'

import { AccountError, login } from '@/api/accounts'
import { Alert, AlertDescription, AlertTitle } from '@/ui/alert'
import { Button } from '@/ui/button'
import { EntryCard } from '@/ui/entry-card'
import { formText, lockedButtonClass } from '@/ui/form'
import { Input } from '@/ui/input'
import { PasswordField } from '@/ui/password-field'
import { useRetryCountdown } from '@/ui/use-retry-countdown'

type Notice = { kind: 'danger'; message: string } | { kind: 'warning'; message: string } | { kind: 'rate-limited' }

/** 로그인 폼과 오류 안내다. `fixedEmail`을 주면 그 계정으로만 다시 로그인한다. */
export function SignInForm({
  fixedEmail,
  locked = false,
  onPendingChange,
  onSignedIn,
}: {
  fixedEmail?: string
  /** 보내는 중이 아니어도 잠근다. */
  locked?: boolean
  onPendingChange?: (pending: boolean) => void
  onSignedIn: () => Promise<void>
}) {
  const [email, setEmail] = useState('')
  const [notice, setNotice] = useState<Notice | null>(null)
  const [sending, setSending] = useState(false)
  const pending = sending || locked
  const submitting = useRef(false)
  const { remaining, start: startCountdown, reset: resetCountdown } = useRetryCountdown()
  const passwordInput = useRef<HTMLInputElement>(null)
  const noticeBox = useRef<HTMLDivElement>(null)
  const focusAfterRender = useRef<'password' | 'notice' | null>(null)

  useEffect(() => {
    const target = focusAfterRender.current
    if (!target) return
    focusAfterRender.current = null
    if (target === 'password') passwordInput.current?.focus()
    else noticeBox.current?.focus()
  })

  function mark(value: boolean) {
    setSending(value)
    onPendingChange?.(value)
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting.current || pending) return
    const form = event.currentTarget
    const data = new FormData(form)
    const submittedEmail = formText(data, 'email')
    const submittedPassword = formText(data, 'password')
    submitting.current = true
    mark(true)
    setNotice(null)
    resetCountdown()
    setEmail(submittedEmail)
    try {
      // 기다리는 사이 이 탭의 계정이 바뀌었으면 늦은 답으로 화면을 바꾸지 않는다.
      if (!(await login({ email: submittedEmail, password: submittedPassword }))) return
      form.reset()
      await onSignedIn()
    } catch (error) {
      const password = form.elements.namedItem('password')
      if (password instanceof HTMLInputElement) password.value = ''
      if (error instanceof AccountError && error.code === 'RATE_LIMITED') {
        startCountdown(error.retryAfter)
        setNotice({ kind: 'rate-limited' })
        focusAfterRender.current = 'notice'
      } else if (error instanceof AccountError && error.code === 'TEMPORARY_PASSWORD_EXPIRED') {
        setNotice({ kind: 'warning', message: '임시 암호가 만료되었습니다. 관리자에게 새 암호를 요청하세요.' })
        focusAfterRender.current = 'notice'
      } else if (error instanceof AccountError && error.code === 'INVALID_CREDENTIALS') {
        setNotice({ kind: 'danger', message: '이메일 또는 암호가 올바르지 않습니다.' })
        focusAfterRender.current = 'password'
      } else if (
        error instanceof AccountError &&
        error.code === 'INVALID_PAYLOAD' &&
        Array.from(submittedPassword).length > 1024
      ) {
        setNotice({ kind: 'danger', message: '암호는 1,024자까지 입력할 수 있습니다.' })
        focusAfterRender.current = 'password'
      } else {
        setNotice({ kind: 'danger', message: '로그인하지 못했습니다. 연결 상태를 확인한 뒤 다시 시도하세요.' })
        focusAfterRender.current = 'password'
      }
    } finally {
      mark(false)
      submitting.current = false
    }
  }

  function returnToForm() {
    setNotice(null)
    resetCountdown()
    focusAfterRender.current = 'password'
  }

  const waiting = notice?.kind === 'rate-limited' && remaining > 0

  return (
    <>
      {notice?.kind === 'danger' && (
        <Alert ref={noticeBox} tabIndex={-1} variant="danger">
          <AlertDescription>{notice.message}</AlertDescription>
        </Alert>
      )}
      {notice?.kind === 'warning' && (
        <Alert ref={noticeBox} tabIndex={-1} variant="warning">
          <AlertDescription>{notice.message}</AlertDescription>
        </Alert>
      )}
      {notice?.kind === 'rate-limited' && (
        <Alert variant="danger" role={undefined}>
          <AlertTitle ref={noticeBox} tabIndex={-1} role="alert">
            로그인 시도가 너무 많습니다.
          </AlertTitle>
          {remaining > 0 && <AlertDescription>{remaining}초 뒤에 다시 로그인하세요.</AlertDescription>}
        </Alert>
      )}
      {!notice || notice.kind === 'danger' ? (
        <form className="stack" onSubmit={submit}>
          <label>
            이메일
            <Input
              name="email"
              autoComplete="username"
              type="email"
              required
              maxLength={254}
              {...(fixedEmail === undefined ? { defaultValue: email } : { value: fixedEmail, readOnly: true })}
            />
          </label>
          <PasswordField
            ref={passwordInput}
            label="암호"
            name="password"
            autoComplete="current-password"
            required
            readOnly={pending}
          />
          <Button aria-disabled={pending || undefined} className={lockedButtonClass}>
            로그인
          </Button>
          {fixedEmail === undefined && (
            <p className="text-muted-foreground text-xs leading-4">암호를 잊었으면 관리자에게 문의하세요.</p>
          )}
        </form>
      ) : notice?.kind === 'warning' ? (
        <Button variant="outline" type="button" onClick={returnToForm}>
          로그인으로
        </Button>
      ) : (
        <Button type="button" disabled={waiting || pending} onClick={returnToForm}>
          다시 로그인
        </Button>
      )}
    </>
  )
}

export function SignIn({ refresh }: { refresh: () => Promise<void> }) {
  return (
    <EntryCard>
      <div className="stack">
        <h1>로그인</h1>
        <SignInForm onSignedIn={refresh} />
      </div>
    </EntryCard>
  )
}
