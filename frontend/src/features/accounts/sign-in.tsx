import { type FormEvent, useEffect, useState } from 'react'

import { AccountError, login } from '@/api/accounts'
import { Button } from '@/ui/button'
import { EntryCard } from '@/ui/entry-card'
import { formText } from '@/ui/form'
import { Input } from '@/ui/input'

export function SignIn({ refresh }: { refresh: () => Promise<void> }) {
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const [wait, setWait] = useState(0)

  useEffect(() => {
    if (wait === 0) return
    const timeout = window.setTimeout(() => setWait((remaining) => remaining - 1), 1000)
    return () => window.clearTimeout(timeout)
  }, [wait])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    setPending(true)
    setError('')
    try {
      await login({ email: formText(data, 'email'), password: formText(data, 'password') })
      form.reset()
      await refresh()
    } catch (error) {
      if (error instanceof AccountError && error.code === 'RATE_LIMITED') {
        setWait(error.retryAfter)
        setError('로그인 시도가 너무 많습니다.')
      } else if (error instanceof AccountError && error.code === 'TEMPORARY_PASSWORD_EXPIRED') {
        setError('임시 암호가 만료되었습니다.')
      } else if (error instanceof AccountError && error.code === 'INVALID_CREDENTIALS') {
        setError('이메일 또는 암호가 올바르지 않습니다.')
      } else {
        setError('로그인하지 못했습니다. 연결 상태를 확인한 뒤 다시 시도하세요.')
      }
    } finally {
      setPending(false)
    }
  }

  return (
    <EntryCard>
      <form className="stack" onSubmit={submit}>
        <h1>로그인</h1>
        <label>
          이메일
          <Input name="email" autoComplete="username" type="email" required maxLength={254} />
        </label>
        <label>
          암호
          <Input name="password" type="password" autoComplete="current-password" required />
        </label>
        {error && (
          <p role="alert">
            {error}
            {wait > 0 ? ` ${wait}초 후 다시 시도하세요.` : ''}
          </p>
        )}
        <Button disabled={pending || wait > 0}>{error ? '다시 로그인' : '로그인'}</Button>
        <p className="muted">암호를 잊었으면 관리자에게 문의하세요.</p>
      </form>
    </EntryCard>
  )
}
