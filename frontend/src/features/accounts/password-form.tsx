import { type FormEvent, useState } from 'react'

import { AccountError, changePassword, logout } from '@/api/accounts'
import { Button } from '@/ui/button'
import { EntryCard } from '@/ui/entry-card'
import { formText } from '@/ui/form'
import { Input } from '@/ui/input'

const rules = '8~64자, 영문자와 숫자를 각각 하나 이상 포함하세요.'
const passwordRules = { passwordrules: 'minlength: 8; maxlength: 64; required: lower, upper; required: digit;' }

export function PasswordForm({ refresh, restricted = false }: { refresh: () => Promise<void>; restricted?: boolean }) {
  const [feedback, setFeedback] = useState('')
  const [success, setSuccess] = useState(false)
  const [pending, setPending] = useState(false)
  const [expired, setExpired] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    const newPassword = formText(data, 'new')
    setSuccess(false)
    const length = Array.from(newPassword).length
    if (length < 8 || length > 64) {
      setFeedback('새 암호는 8~64자로 입력하세요.')
      return
    }
    if (newPassword !== data.get('confirm')) {
      setFeedback('새 암호와 암호 확인이 일치하지 않습니다.')
      return
    }
    setPending(true)
    setFeedback('')
    try {
      await changePassword(restricted ? { newPassword } : { newPassword, currentPassword: formText(data, 'current') })
      form.reset()
      setSuccess(true)
      setFeedback('암호를 바꿨습니다.')
      await refresh()
    } catch (error) {
      if (
        restricted &&
        error instanceof AccountError &&
        ['SESSION_EXPIRED', 'TEMPORARY_PASSWORD_EXPIRED'].includes(error.code)
      ) {
        form.reset()
        setExpired(true)
        setFeedback('암호 변경 시간이 끝났습니다. 관리자에게 새 임시 암호를 요청하세요.')
      } else if (error instanceof AccountError && error.code === 'INVALID_PAYLOAD') {
        setFeedback('암호 규칙을 확인하고 이전 암호와 다른 값을 입력하세요.')
      } else if (error instanceof AccountError && error.code === 'INVALID_CREDENTIALS') {
        setFeedback('현재 암호가 올바르지 않습니다.')
      } else if (error instanceof AccountError && error.code === 'RATE_LIMITED') {
        setFeedback(`암호 확인 시도가 너무 많습니다. ${error.retryAfter}초 후 다시 시도하세요.`)
      } else {
        setFeedback('암호를 바꾸지 못했습니다. 연결 상태를 확인한 뒤 다시 시도하세요.')
      }
    } finally {
      setPending(false)
    }
  }

  async function exit() {
    setPending(true)
    try {
      await logout()
      await refresh()
    } catch {
      setFeedback('로그아웃하지 못했습니다. 연결 상태를 확인한 뒤 다시 시도하세요.')
    } finally {
      setPending(false)
    }
  }

  const Heading = restricted ? 'h1' : 'h2'
  const form = (
    <form className={restricted ? 'stack' : 'account-card stack'} onSubmit={submit}>
      <Heading>암호 바꾸기</Heading>
      {!expired && (
        <>
          {!restricted && (
            <label>
              현재 암호
              <Input name="current" type="password" autoComplete="current-password" required />
            </label>
          )}
          <label>
            새 암호
            <Input
              name="new"
              type="password"
              autoComplete="new-password"
              {...passwordRules}
              aria-describedby="password-rules"
              required
            />
          </label>
          <p className="muted" id="password-rules">
            {rules}
          </p>
          <label>
            새 암호 확인
            <Input name="confirm" type="password" autoComplete="new-password" required />
          </label>
          <Button disabled={pending}>저장</Button>
        </>
      )}
      {feedback && <p role={success ? 'status' : 'alert'}>{feedback}</p>}
      {restricted && (
        <Button variant="outline" type="button" onClick={() => void exit()} disabled={pending}>
          로그아웃
        </Button>
      )}
    </form>
  )

  return restricted ? <EntryCard>{form}</EntryCard> : form
}
