import { type FormEvent, useEffect, useRef, useState } from 'react'

import { AccountError, login } from '@/api/accounts'
import { Alert, AlertDescription, AlertTitle } from '@/ui/alert'
import { Button } from '@/ui/button'
import { EntryCard } from '@/ui/entry-card'
import { formText } from '@/ui/form'
import { Input } from '@/ui/input'

type Notice = { kind: 'danger'; message: string } | { kind: 'warning'; message: string } | { kind: 'rate-limited' }

export function SignIn({ refresh }: { refresh: () => Promise<void> }) {
  const [email, setEmail] = useState('')
  const [notice, setNotice] = useState<Notice | null>(null)
  const [pending, setPending] = useState(false)
  const [retryAt, setRetryAt] = useState<number | null>(null)
  const [now, setNow] = useState(() => Date.now())
  const passwordInput = useRef<HTMLInputElement>(null)
  const noticeBox = useRef<HTMLDivElement>(null)
  const focusAfterRender = useRef<'password' | 'notice' | null>(null)
  const remaining = retryAt === null ? 0 : Math.max(0, Math.ceil((retryAt - now) / 1000))

  useEffect(() => {
    const target = focusAfterRender.current
    if (!target) return
    focusAfterRender.current = null
    if (target === 'password') passwordInput.current?.focus()
    else noticeBox.current?.focus()
  })

  useEffect(() => {
    if (retryAt === null) return
    let timeout: number | undefined
    const clear = () => {
      if (timeout === undefined) return
      window.clearTimeout(timeout)
      timeout = undefined
    }
    const tick = () => {
      const current = Date.now()
      setNow(current)
      const left = retryAt - current
      if (left <= 0) return
      timeout = window.setTimeout(tick, left % 1000 || 1000)
    }
    tick()
    const restore = () => {
      clear()
      tick()
    }
    document.addEventListener('visibilitychange', restore)
    return () => {
      clear()
      document.removeEventListener('visibilitychange', restore)
    }
  }, [retryAt])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    const submittedEmail = formText(data, 'email')
    const submittedPassword = formText(data, 'password')
    setPending(true)
    setNotice(null)
    setRetryAt(null)
    setEmail(submittedEmail)
    try {
      await login({ email: submittedEmail, password: submittedPassword })
      form.reset()
      await refresh()
    } catch (error) {
      const password = form.elements.namedItem('password')
      if (password instanceof HTMLInputElement) password.value = ''
      if (error instanceof AccountError && error.code === 'RATE_LIMITED') {
        const deadline = error.retryAfter > 0 ? Date.now() + error.retryAfter * 1000 : null
        setRetryAt(deadline)
        setNow(Date.now())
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
      setPending(false)
    }
  }

  function returnToForm() {
    setNotice(null)
    setRetryAt(null)
    focusAfterRender.current = 'password'
  }

  const waiting = notice?.kind === 'rate-limited' && remaining > 0

  return (
    <EntryCard>
      <div className="stack">
        <h1>로그인</h1>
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
              <Input name="email" autoComplete="username" type="email" required maxLength={254} defaultValue={email} />
            </label>
            <label>
              암호
              <Input ref={passwordInput} name="password" type="password" autoComplete="current-password" required />
            </label>
            <Button disabled={pending}>로그인</Button>
            <p className="text-muted-foreground text-xs leading-4">암호를 잊었으면 관리자에게 문의하세요.</p>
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
      </div>
    </EntryCard>
  )
}
